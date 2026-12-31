"""AB84D B4.2b-R01 — External Watcher Entrypoint (Synchronized Admission Fence).

Corrective revision R01 addressing ADP-E01 and related hardening while
preserving 100% of R02 and R03 core unmodified:
- Synchronized `admission_fence.lock` between Controller revocation and
  Watcher lease acquisition + READY publication (closes ADP-E01 late
  admission race).
- Fresh checks UNDER `admission_fence.lock` before acquiring LiveRoleLease
  AND again before writing `watcher.ready.json`: verifies revocation absent,
  handoff armed, remaining deadline valid, AuthorityStore in READY_NO_DISPATCH,
  and Controller lease active with matching role_id & PID.
- Binds effective hold duration to `min(args.hold_seconds, armed['bound_hold_seconds'])`
  and exits early (`HANDOFF_REVOKED_DURING_HOLD`) if handoff is revoked.
- Zero network, zero permit issuance, zero AI dispatch, zero secret printing.
"""
import argparse
import ctypes
import errno
import hashlib
import json
import os
import shutil
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from https_rehearsal import utc_text
from plan_protocol import Invalid, canonical, load, need, timestamp
from unified_live_candidate import (
    AuthorityStore,
    LiveRoleLease,
    canonical_role_lock_path,
    check_watcher_context,
    redact_text,
    validate_session_manifest,
)

ADMISSION_FENCE_FILE = 'admission_fence.lock'
MAX_WATCHER_HOLD_SECONDS = 15.0
MIN_WATCHER_HOLD_SECONDS = 0.05
POLL_INTERVAL = 0.05


def _is_fence_contention(exc):
    if os.name == 'nt':
        winerr = getattr(exc, 'winerror', None)
        if winerr in (32, 33):
            return True
        if winerr is None and getattr(exc, 'errno', None) in (errno.EACCES, errno.EAGAIN):
            return True
        return False
    return getattr(exc, 'errno', None) in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES)


@contextmanager
def admission_fence_lock(session_dir, *, timeout=0.0):
    """Cooperative exclusive session-scoped admission/revocation fence lock.
    Never touches legacy workspace locks; lives inside `session_dir`.
    """
    p = Path(session_dir) / ADMISSION_FENCE_FILE
    need(p.is_file() and not p.is_symlink() and p.resolve() == p.absolute(), 'ADMISSION_FENCE_MISSING')
    fh = p.open('r+b')
    locked = False
    try:
        st = os.fstat(fh.fileno())
        need(st.st_size >= 1 and os.path.samestat(st, p.stat()), 'ADMISSION_FENCE_INVALID')
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            try:
                if os.name == 'nt':
                    import msvcrt
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError as e:
                if not _is_fence_contention(e):
                    raise Invalid('ADMISSION_FENCE_IO_ERROR:' + type(e).__name__) from None
                if time.monotonic() >= deadline:
                    raise Invalid('ADMISSION_FENCE_BUSY') from None
                time.sleep(0.02)
        need(os.path.samestat(st, p.stat()), 'ADMISSION_FENCE_REPLACED')
        yield
    finally:
        if locked:
            try:
                if os.name == 'nt':
                    import msvcrt
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
        fh.close()


def get_current_process_identity():
    """Return canonical OS identity for the current process (PID, creation time, executable)."""
    pid = os.getpid()
    exe = str(Path(sys.executable).resolve())
    if os.name == 'nt':
        from ctypes import wintypes
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        k.GetProcessTimes.restype = wintypes.BOOL
        ct, et, kt, ut = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        ok = bool(k.GetProcessTimes(k.GetCurrentProcess(), ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)))
        need(ok, 'PROCESS_TIMES_UNAVAILABLE')
        creation_100ns = (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)
    else:
        st_text = Path(f'/proc/{pid}/stat').read_text(encoding='ascii')
        rparen = st_text.rfind(')')
        need(rparen > 0, 'PROC_STAT_INVALID')
        fields = st_text[rparen + 2:].split()
        creation_100ns = int(fields[19])
    return {
        'pid': pid,
        'creation_time_100ns': creation_100ns,
        'executable_path': exe,
    }


def _read_json_strict(path):
    p = Path(path)
    need(p.is_file() and not p.is_symlink(), 'FILE_MISSING:' + p.name)
    try:
        return json.loads(p.read_text(encoding='utf-8-sig'))
    except Exception:
        raise Invalid('JSON_INVALID:' + p.name) from None


def _validate_stop_file(stop_path, *, session_id, handshake_nonce, pid, lease_id):
    raw = stop_path.read_bytes()
    try:
        obj = json.loads(raw.decode('utf-8-sig'))
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    if (
        obj.get('action') == 'STOP_READY_HANDSHAKE'
        and obj.get('session_id') == session_id
        and obj.get('handshake_nonce') == handshake_nonce
        and obj.get('watcher_pid') == pid
        and obj.get('watcher_lease_id') == lease_id
    ):
        return hashlib.sha256(raw).hexdigest()
    return None


def _verify_live_admission_under_fence(
    *,
    sdir,
    store,
    manifest,
    contract,
    clock,
):
    """Fresh admission check executed ONLY while holding `admission_fence.lock`."""
    revoked_path = sdir / 'handoff.revoked.json'
    armed_path = sdir / 'handoff.armed.json'
    need(not os.path.lexists(revoked_path), 'HANDOFF_REVOKED_NO_LATE_LAUNCH')
    need(armed_path.is_file() and not armed_path.is_symlink(), 'HANDOFF_NOT_ARMED')
    armed = _read_json_strict(armed_path)
    handshake_nonce = contract['handshake_nonce']
    need(
        armed.get('session_id') == manifest['session_id']
        and armed.get('authority_db_uuid') == manifest['authority_db_uuid']
        and armed.get('watcher_role_id') == manifest['watcher_role_id']
        and armed.get('handshake_nonce') == handshake_nonce,
        'HANDOFF_ARMED_MISMATCH',
    )
    now_str = clock()
    need(timestamp(now_str) < timestamp(armed['deadline_utc']), 'HANDOFF_DEADLINE_EXPIRED')
    snap = store.check_restart_admission_gate(now_str)
    need(snap['status'] == 'READY_NO_DISPATCH', 'NOT_READY_NO_DISPATCH:' + snap['status'])
    need(snap['permit'] is None and snap['active_reservation'] is None, 'READY_INVARIANTS_VIOLATED')
    ctrl = snap.get('leases', {}).get('controller')
    need(
        isinstance(ctrl, dict)
        and ctrl.get('active') is True
        and ctrl.get('role_id') == manifest['controller_role_id']
        and ctrl.get('pid') == armed.get('controller_pid'),
        'CONTROLLER_LEASE_NOT_ACTIVE_UNDER_FENCE',
    )
    return armed


def external_watcher_main(argv=None, *, env=None, which=shutil.which, clock=utc_text):
    parser = argparse.ArgumentParser(description='AB84D External Watcher READY-only Adapter Entrypoint')
    parser.add_argument('--session-dir', required=True)
    parser.add_argument('--project-dir', required=True)
    parser.add_argument('--hold-seconds', type=float, default=10.0)
    args = parser.parse_args(argv)

    try:
        need(MIN_WATCHER_HOLD_SECONDS <= args.hold_seconds <= MAX_WATCHER_HOLD_SECONDS, 'HOLD_SECONDS_OUT_OF_RANGE')
        sdir = Path(args.session_dir).resolve()
        need(sdir.is_dir() and not sdir.is_symlink(), 'SESSION_DIR_MISSING')

        revoked_path = sdir / 'handoff.revoked.json'
        armed_path = sdir / 'handoff.armed.json'
        need(not os.path.lexists(revoked_path), 'HANDOFF_REVOKED_NO_LATE_LAUNCH')
        need(armed_path.is_file() and not armed_path.is_symlink(), 'HANDOFF_NOT_ARMED')

        contract = _read_json_strict(sdir / 'external_session_contract.json')
        manifest = load((sdir / 'manifest.json').read_bytes())
        plan = load((sdir / 'plan.json').read_bytes())
        ws, _ = validate_session_manifest(manifest, plan=plan)

        handshake_nonce = contract.get('handshake_nonce')
        need(isinstance(handshake_nonce, str) and len(handshake_nonce) == 32, 'HANDSHAKE_NONCE_INVALID')
        need(
            contract.get('session_id') == manifest['session_id']
            and contract.get('authority_db_uuid') == manifest['authority_db_uuid']
            and contract.get('watcher_role_id') == manifest['watcher_role_id'],
            'CONTRACT_IDENTITY_MISMATCH',
        )

        store = AuthorityStore(manifest, plan)
        # Preliminary check before context inspection (real gate is under admission_fence_lock below)
        with admission_fence_lock(sdir, timeout=2.0):
            _verify_live_admission_under_fence(
                sdir=sdir, store=store, manifest=manifest, contract=contract, clock=clock
            )

        # Verify Sidecar context & exact 3 grants OUTSIDE fence
        check_watcher_context(ws, args.project_dir, env=env, which=which)

        proc_id = get_current_process_identity()
        lock_path = canonical_role_lock_path(ws, 'watcher')
        ready_path = sdir / 'watcher.ready.json'
        stop_path = sdir / 'watcher.stop'
        exit_path = sdir / 'watcher.exit.json'

        exit_reason = 'HOLD_TIMEOUT_EXPIRED'
        stop_file_sha256 = None
        lease = LiveRoleLease(
            lock_path, 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store
        )
        lease_id = None
        effective_hold = args.hold_seconds

        try:
            # ADP-E01: Synchronized fence around lease acquisition AND READY publication
            with admission_fence_lock(sdir, timeout=2.0):
                armed = _verify_live_admission_under_fence(
                    sdir=sdir, store=store, manifest=manifest, contract=contract, clock=clock
                )
                bound_hold = armed.get('bound_hold_seconds', MAX_WATCHER_HOLD_SECONDS)
                need(
                    isinstance(bound_hold, (int, float))
                    and MIN_WATCHER_HOLD_SECONDS <= float(bound_hold) <= MAX_WATCHER_HOLD_SECONDS,
                    'BOUND_HOLD_INVALID',
                )
                effective_hold = min(float(args.hold_seconds), float(bound_hold))

                lease.acquire()
                lease.verify(expected_role='watcher', expected_store=store)
                lease_id = lease.lease_id

                # Fresh recheck right before publishing READY (still under admission_fence.lock)
                _verify_live_admission_under_fence(
                    sdir=sdir, store=store, manifest=manifest, contract=contract, clock=clock
                )
                ready_payload = {
                    'status': 'READY_NO_DISPATCH',
                    'persistent_ready': True,
                    'lease_held': True,
                    'role': 'watcher',
                    'role_id': manifest['watcher_role_id'],
                    'session_id': manifest['session_id'],
                    'authority_db_uuid': manifest['authority_db_uuid'],
                    'handshake_nonce': handshake_nonce,
                    'pid': proc_id['pid'],
                    'creation_time_100ns': proc_id['creation_time_100ns'],
                    'executable_path': proc_id['executable_path'],
                    'lease_id': lease_id,
                    'ready_at': clock(),
                    'effective_hold_seconds': effective_hold,
                    'real_adapter_enabled': False,
                    'live_authorization': 'DISABLED',
                    'github_requests': 0,
                    'ai_dispatch': 0,
                }
                try:
                    with ready_path.open('xb') as f:
                        f.write(canonical(ready_payload))
                except FileExistsError:
                    raise Invalid('DUPLICATE_WATCHER_READY_RECEIPT') from None

            # Hold loop outside admission_fence_lock while retaining watch.lock
            deadline = time.monotonic() + effective_hold
            while time.monotonic() < deadline:
                if stop_path.is_file() and not stop_path.is_symlink():
                    sha = _validate_stop_file(
                        stop_path,
                        session_id=manifest['session_id'],
                        handshake_nonce=handshake_nonce,
                        pid=proc_id['pid'],
                        lease_id=lease_id,
                    )
                    if sha is not None:
                        exit_reason = 'STOP_FILE_CONSUMED'
                        stop_file_sha256 = sha
                        break
                if os.path.lexists(revoked_path):
                    exit_reason = 'HANDOFF_REVOKED_DURING_HOLD'
                    break
                time.sleep(POLL_INTERVAL)

            lease.verify(expected_role='watcher', expected_store=store)
        finally:
            lease.release()

        # Lease is now released; write honest exit receipt
        exit_payload = {
            'status': 'EXTERNAL_WATCHER_EXITED',
            'role': 'watcher',
            'role_id': manifest['watcher_role_id'],
            'session_id': manifest['session_id'],
            'authority_db_uuid': manifest['authority_db_uuid'],
            'handshake_nonce': handshake_nonce,
            'pid': proc_id['pid'],
            'creation_time_100ns': proc_id['creation_time_100ns'],
            'executable_path': proc_id['executable_path'],
            'lease_id': lease_id,
            'exit_reason': exit_reason,
            'stop_file_sha256': stop_file_sha256,
            'lease_released': True,
            'exited_at': clock(),
            'real_adapter_enabled': False,
            'live_authorization': 'DISABLED',
            'github_requests': 0,
            'ai_dispatch': 0,
        }
        try:
            with exit_path.open('xb') as f:
                f.write(canonical(exit_payload))
        except FileExistsError:
            raise Invalid('DUPLICATE_WATCHER_EXIT_RECEIPT') from None
        return 0
    except Exception as e:
        print('EXTERNAL_WATCHER_BLOCKED: ' + redact_text(type(e).__name__ + ':' + str(e)), file=sys.stderr, flush=True)
        return 3


if __name__ == '__main__':
    sys.exit(external_watcher_main())
