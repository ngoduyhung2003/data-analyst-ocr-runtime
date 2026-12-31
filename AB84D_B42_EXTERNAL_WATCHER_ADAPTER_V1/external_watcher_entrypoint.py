"""AB84D B4.2b — External Watcher Entrypoint (Adapter Layer, R02/R03 Unmodified).

Thin external-watcher entrypoint intended to be launched by an external
launcher (e.g., Antigravity Sidecar in future approved B4.2c) without the
Controller using subprocess.Popen.

Reuses R03 primitives (`validate_session_manifest`, `AuthorityStore`,
`LiveRoleLease`, `check_watcher_context`, `canonical_role_lock_path`) without
modifying R02 or R03 core:
- Refuses to acquire watch.lock unless `handoff.armed.json` exists and matches
  session_id, authority_db_uuid, watcher_role_id, handshake_nonce, and no
  `handoff.revoked.json` exists.
- Refuses late launch or replay if AuthorityStore is terminal or expired.
- Binds PID, OS process creation time, canonical executable path, session ID,
  role ID, handshake nonce, and lease ID in exclusive `watcher.ready.json`.
- Distinguishes real STOP file consumption (`STOP_FILE_CONSUMED` + exact
  `stop_file_sha256`) from natural hold timeout (`HOLD_TIMEOUT_EXPIRED`) in
  exclusive `watcher.exit.json`.
- Zero network, zero permit issuance, zero AI dispatch, zero secret printing.
"""
import argparse
import ctypes
import hashlib
import json
import os
import shutil
import sys
import time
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

MAX_WATCHER_HOLD_SECONDS = 15.0
MIN_WATCHER_HOLD_SECONDS = 0.05
POLL_INTERVAL = 0.05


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
        # Field 22 (0-based index 19 after ') ') is starttime in clock ticks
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

        # Refuse late launch / replay if handoff was revoked or never armed
        revoked_path = sdir / 'handoff.revoked.json'
        armed_path = sdir / 'handoff.armed.json'
        need(not os.path.lexists(revoked_path), 'HANDOFF_REVOKED_NO_LATE_LAUNCH')
        need(armed_path.is_file() and not armed_path.is_symlink(), 'HANDOFF_NOT_ARMED')

        contract = _read_json_strict(sdir / 'external_session_contract.json')
        armed = _read_json_strict(armed_path)
        manifest = load((sdir / 'manifest.json').read_bytes())
        plan = load((sdir / 'plan.json').read_bytes())
        ws, _ = validate_session_manifest(manifest, plan=plan)

        # Verify contract & handoff.armed binding before touching AuthorityStore or lock
        handshake_nonce = contract.get('handshake_nonce')
        need(isinstance(handshake_nonce, str) and len(handshake_nonce) == 32, 'HANDSHAKE_NONCE_INVALID')
        need(
            contract.get('session_id') == manifest['session_id']
            and contract.get('authority_db_uuid') == manifest['authority_db_uuid']
            and contract.get('watcher_role_id') == manifest['watcher_role_id'],
            'CONTRACT_IDENTITY_MISMATCH',
        )
        need(
            armed.get('session_id') == manifest['session_id']
            and armed.get('authority_db_uuid') == manifest['authority_db_uuid']
            and armed.get('watcher_role_id') == manifest['watcher_role_id']
            and armed.get('handshake_nonce') == handshake_nonce,
            'HANDOFF_ARMED_MISMATCH',
        )
        now_str = clock()
        need(timestamp(now_str) < timestamp(armed['deadline_utc']), 'HANDOFF_DEADLINE_EXPIRED')

        # Open AuthorityStore and enforce READY_NO_DISPATCH (rejects terminal/replay)
        store = AuthorityStore(manifest, plan)
        snap = store.check_restart_admission_gate(now_str)
        need(snap['status'] == 'READY_NO_DISPATCH', 'NOT_READY_NO_DISPATCH:' + snap['status'])
        need(snap['permit'] is None and snap['active_reservation'] is None, 'READY_INVARIANTS_VIOLATED')

        # Verify Sidecar context & exact 3 grants without printing tokens
        check_watcher_context(ws, args.project_dir, env=env, which=which)

        proc_id = get_current_process_identity()
        lock_path = canonical_role_lock_path(ws, 'watcher')
        ready_path = sdir / 'watcher.ready.json'
        stop_path = sdir / 'watcher.stop'
        exit_path = sdir / 'watcher.exit.json'

        exit_reason = 'HOLD_TIMEOUT_EXPIRED'
        stop_file_sha256 = None
        lease_id = None

        with LiveRoleLease(
            lock_path, 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store
        ) as lease:
            lease.verify(expected_role='watcher', expected_store=store)
            lease_id = lease.lease_id

            # Exclusive create prevents duplicate Watcher from overwriting ready receipt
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

            deadline = time.monotonic() + args.hold_seconds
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
                time.sleep(POLL_INTERVAL)

            lease.verify(expected_role='watcher', expected_store=store)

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
