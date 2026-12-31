"""AB84D D3.6c3b — Final Operational & READY-Only Entrypoints (R02).

Fixes RA-E01, RA-E02, and RA-E03:
- RA-E01: Acquires ACTUAL observed OS/process/metadata/file-hash evidence via
  `acquire_observed_platform_evidence(...)`; NEVER copies expected pins into
  observed `PlatformHostEvidence`.
- RA-E02: Propagates verified refreshed `OperationalAuthorityBundle` via
  `refresh_authority_bundle(...)` to BOTH `OperationalHTTPSWire` and
  `OperationalDispatchAdapter` (via atomic `authority_bundle.json` reload),
  preserving the strict 15-second validity limit and immutable identity fields.
- RA-E03: Dedicated, structurally isolated READY-only entrypoints
  (`run_ready_only_watcher` and `run_ready_only_controller`) with ZERO Owner
  Permit Issuance, ZERO HTTP transport, ZERO dispatch reservation, and ZERO
  AgentAPI invocation.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import secrets
import sqlite3
import sys
import time
import uuid
from ctypes import wintypes
from pathlib import Path
from typing import Any

from https_rehearsal import utc_text
from live_boundary_contract import AttemptJournal, ScriptedWire
from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    refresh_authority_bundle,
    verify_operational_authority_bundle,
)
from operational_dispatch import AgentAPIDispatchAdapter, FixtureBoundedDispatchAdapter
from operational_https_transport import OperationalHTTPSWire
from r05_provenance_launch_gate import (
    R05ProvenanceLaunchGateConfig,
    enforce_r05_provenance_launch_gate,
)
from owner_permit_issuer import (
    _inspect_windows_process,
    _probe_physical_lock_busy,
    issue_independent_live_permit,
    verify_multiprocess_watcher_lease,
)
from plan_protocol import Invalid, need
from platform_host_attestation import (
    IndependentPlatformPins,
    PlatformHostEvidence,
    acquire_observed_platform_evidence,
    refresh_cooperative_os_evidence,
    verify_platform_host_evidence,
)
from unified_live_candidate import (
    AuthorityStore,
    IndependentAnchor,
    LiveRoleLease,
    TERMINAL_SESSION_STATES,
    UnifiedController,
    UnifiedMeteredTransport,
    UnifiedWatcher,
    canonical_role_lock_path,
)

READY_FILE = 'watcher.ready.json'
BUNDLE_FILE = 'authority_bundle.json'
STOP_FILE = 'watcher.stop'
EXIT_FILE = 'watcher.exit.json'


def _current_process_creation_time_100ns() -> int:
    if os.name == 'nt':
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.GetCurrentProcess.argtypes = []
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        k.GetProcessTimes.restype = wintypes.BOOL
        c_ft, e_ft, k_ft, u_ft = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        ok = k.GetProcessTimes(
            k.GetCurrentProcess(),
            ctypes.byref(c_ft), ctypes.byref(e_ft), ctypes.byref(k_ft), ctypes.byref(u_ft),
        )
        need(bool(ok), 'PROCESS_CREATION_TIME_UNAVAILABLE')
        return int((c_ft.dwHighDateTime << 32) | c_ft.dwLowDateTime)
    return int(time.time() * 10_000_000)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + '.tmp')
    data = json.dumps(payload, indent=2, sort_keys=True)
    with tmp.open('w', encoding='utf-8', newline='\n') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.01)


def _persist_halt_with_readback(store: AuthorityStore, reason: str, now: str) -> None:
    store.halt(reason, now)
    snap = store.snapshot()
    need(
        isinstance(snap, dict) and snap.get('status') == 'HALT_RECONCILE_REQUIRED',
        'HALT_PERSISTENCE_READBACK_FAILED',
    )


def _serialize_bundle(bundle: OperationalAuthorityBundle) -> dict[str, Any]:
    return {
        'session_id': bundle.session_id,
        'authority_db_uuid': bundle.authority_db_uuid,
        'plan_sha256': bundle.plan_sha256,
        'candidate_sha256': bundle.candidate_sha256,
        'platform_evidence': {
            **bundle.platform_evidence.__dict__,
            'exact_grants': list(bundle.platform_evidence.exact_grants),
        },
        'platform_pins': {
            **bundle.platform_pins.__dict__,
            'expected_grants': list(bundle.platform_pins.expected_grants),
        },
        'cutover_evidence': dict(bundle.cutover_evidence.__dict__),
        'consent_issuance_seal': bundle.consent_issuance_seal,
    }


def _deserialize_bundle(data: dict[str, Any]) -> OperationalAuthorityBundle:
    ev_d = dict(data['platform_evidence'])
    ev_d['exact_grants'] = tuple(ev_d['exact_grants'])
    p_d = dict(data['platform_pins'])
    p_d['expected_grants'] = tuple(p_d['expected_grants'])
    return OperationalAuthorityBundle(
        session_id=data['session_id'],
        authority_db_uuid=data['authority_db_uuid'],
        plan_sha256=data['plan_sha256'],
        candidate_sha256=data['candidate_sha256'],
        platform_evidence=PlatformHostEvidence(**ev_d),
        platform_pins=IndependentPlatformPins(**p_d),
        cutover_evidence=RuntimeCutoverEvidence(**data['cutover_evidence']),
        consent_issuance_seal=data['consent_issuance_seal'],
    )


READY_ADMISSIONS_SQL = """
CREATE TABLE IF NOT EXISTS ready_admissions (
    role TEXT PRIMARY KEY,
    attempt_id TEXT NOT NULL,
    pid INTEGER NOT NULL,
    lease_id TEXT NOT NULL,
    nonce TEXT NOT NULL,
    admitted_at TEXT NOT NULL
)
"""


def _admit_ready_role_once(
    store: AuthorityStore,
    *,
    role: str,
    attempt_id: str,
    pid: int,
    lease_id: str,
    nonce: str,
    now: str,
) -> None:
    """B1: Durable, SQLite-serialized single-use admission per role.
    Uses BEGIN IMMEDIATE + PRAGMA synchronous=FULL via store.tx().
    Prevents concurrent or sequential duplicate attempts BEFORE any lease
    or receipt mutation. Consumed sessions can NEVER revert to fresh.
    """
    need(role in ('watcher', 'controller'), 'ADMISSION_ROLE_INVALID')
    with store.tx() as c:
        snap = store._read(c)
        need(snap.get('status') == 'READY_NO_DISPATCH', 'SESSION_NOT_FRESH_FOR_READY_ADMISSION')
        c.execute(READY_ADMISSIONS_SQL)
        try:
            c.execute(
                'INSERT INTO ready_admissions(role, attempt_id, pid, lease_id, nonce, admitted_at) VALUES (?,?,?,?,?,?)',
                (role, attempt_id, int(pid), lease_id, nonce, now),
            )
        except sqlite3.IntegrityError:
            raise Invalid('READY_SESSION_ALREADY_CONSUMED') from None


def _get_ready_admission(store: AuthorityStore, role: str) -> dict[str, Any] | None:
    with store.tx() as c:
        c.execute(READY_ADMISSIONS_SQL)
        row = c.execute(
            'SELECT role, attempt_id, pid, lease_id, nonce, admitted_at FROM ready_admissions WHERE role=?',
            (role,),
        ).fetchone()
    if row is None:
        return None
    return {
        'role': row[0],
        'attempt_id': row[1],
        'pid': int(row[2]),
        'lease_id': row[3],
        'nonce': row[4],
        'admitted_at': row[5],
    }


def _publish_receipt_once(path: Path, payload: dict[str, Any]) -> None:
    """B2: Crash-consistent, no-overwrite receipt publication on Windows NTFS.
    Writes full JSON to a unique temp file, flushes + fsyncs, then atomically
    links via `os.link(tmp, path)` (never overwrites an existing receipt via
    os.replace, and never exposes a partial file).
    """
    need(not path.exists(), 'RECEIPT_ALREADY_EXISTS_NO_OVERWRITE')
    tmp = path.parent / f'.{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp'
    data = json.dumps(payload, indent=2, sort_keys=True)
    try:
        with tmp.open('x', encoding='utf-8', newline='\n') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            raise Invalid('RECEIPT_ALREADY_EXISTS_NO_OVERWRITE') from None
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _read_receipt_strict(path: Path) -> dict[str, Any]:
    """Fail-closed JSON receipt reader (rejects partial/malformed/non-dict files)."""
    try:
        raw = path.read_text(encoding='utf-8')
        obj = json.loads(raw)
    except Exception:
        raise Invalid('RECEIPT_MALFORMED_OR_PARTIAL') from None
    need(isinstance(obj, dict), 'RECEIPT_MALFORMED_OR_PARTIAL')
    return obj


# ---------------------------------------------------------------------------
# RA-E03 / B1-B5: Dedicated, Structurally Isolated READY-Only Entrypoints
# (NO permit issuance, NO HTTP transport, NO dispatch reservation, NO AgentAPI)
# ---------------------------------------------------------------------------
def _verify_controller_ready_for_watcher_admission(
    store: AuthorityStore,
    manifest: dict[str, Any],
    *,
    process_inspector=None,
    lock_prober=None,
) -> dict[str, Any]:
    """LH-E03: Native launch sequencing gate.
    Watcher MUST NOT be admitted before Controller is genuinely admitted in
    Authority DB, holds an active Controller DB lease, holds the physical
    controller lock (BUSY), and is alive at the OS process level.
    """
    ctrl_adm = _get_ready_admission(store, 'controller')
    need(isinstance(ctrl_adm, dict), 'CONTROLLER_NOT_READY_FOR_WATCHER_ADMISSION')

    ctrl_db = store.get_lease('controller')
    need(
        isinstance(ctrl_db, dict)
        and ctrl_db.get('active') is True
        and ctrl_db.get('pid') == ctrl_adm['pid']
        and ctrl_db.get('lease_id') == ctrl_adm['lease_id']
        and ctrl_db.get('role_id') == manifest['controller_role_id'],
        'CONTROLLER_NOT_READY_FOR_WATCHER_ADMISSION',
    )

    ctrl_lock_path = canonical_role_lock_path(store.workspace, 'controller')
    l_prob = _probe_physical_lock_busy if lock_prober is None else lock_prober
    need(l_prob(ctrl_lock_path) == 'BUSY', 'CONTROLLER_NOT_READY_FOR_WATCHER_ADMISSION')

    p_insp = _inspect_windows_process if process_inspector is None else process_inspector
    proc_info = p_insp(ctrl_adm['pid'])
    need(
        isinstance(proc_info, dict)
        and proc_info.get('inspection_verified') is True
        and proc_info.get('alive') is True,
        'CONTROLLER_NOT_READY_FOR_WATCHER_ADMISSION',
    )
    return ctrl_adm


def run_ready_only_watcher(
    *,
    session_dir: Path,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    project_dir: Path,
    anchor_path: Path,
    hold_seconds: float = 15.0,
    poll_interval: float = 0.05,
    env: dict[str, str] | None = None,
    which=None,
    now_fn=utc_text,
    expected_sidecar_id: str | None = None,
    require_controller_ready: bool = True,
    process_inspector=None,
    lock_prober=None,
) -> dict[str, Any]:
    """Hardened READY-only Watcher entrypoint (B1-B3 + LH-E02/LH-E03)."""
    need(type(hold_seconds) in (int, float) and 1.0 <= hold_seconds <= 15.0, 'READY_HOLD_BOUNDS_INVALID')
    sdir = Path(session_dir)
    need(sdir.is_dir(), 'SESSION_DIR_MISSING')
    anchor = IndependentAnchor(anchor_path)
    store = AuthorityStore(manifest, plan, anchor=anchor)

    # LH-E03: Verify Controller is genuinely ready BEFORE consuming Watcher admission
    ctrl_adm = None
    if require_controller_ready:
        ctrl_adm = _verify_controller_ready_for_watcher_admission(
            store, manifest, process_inspector=process_inspector, lock_prober=lock_prober,
        )

    watch_lease = LiveRoleLease(
        canonical_role_lock_path(store.workspace, 'watcher'),
        'watcher',
        manifest['session_id'],
        manifest['authority_db_uuid'],
        store,
    )
    attempt_id = str(uuid.uuid4())
    ready_nonce = secrets.token_hex(16)

    # B1: Serialized durable single-use admission BEFORE lease/receipt mutation
    _admit_ready_role_once(
        store,
        role='watcher',
        attempt_id=attempt_id,
        pid=os.getpid(),
        lease_id=watch_lease.lease_id,
        nonce=ready_nonce,
        now=now_fn(),
    )
    need(not (sdir / READY_FILE).exists() and not (sdir / EXIT_FILE).exists(), 'RECEIPT_ALREADY_EXISTS_NO_OVERWRITE')

    watch_lease.acquire()
    stop_sha = None
    exit_reason = 'HOLD_TIMEOUT_EXPIRED'
    try:
        watcher_kwargs = {
            'store': store, 'lease': watch_lease, 'clock': now_fn,
            'expected_sidecar_id': expected_sidecar_id,
        }
        if env is not None:
            watcher_kwargs['env'] = env
        if which is not None:
            watcher_kwargs['which'] = which
        UnifiedWatcher(manifest, plan, project_dir, **watcher_kwargs)

        active_env = os.environ if env is None else env
        ready_payload = {
            'status': 'READY_NO_DISPATCH',
            'mode': 'READY_ONLY_NO_DISPATCH',
            'session_id': manifest['session_id'],
            'authority_db_uuid': manifest['authority_db_uuid'],
            'attempt_id': attempt_id,
            'nonce': ready_nonce,
            'role': 'watcher',
            'role_id': manifest['watcher_role_id'],
            'lease_id': watch_lease.lease_id,
            'pid': os.getpid(),
            'creation_time_100ns': _current_process_creation_time_100ns(),
            'executable_path': sys.executable,
            'entrypoint_path': str(Path(__file__).resolve()),
            'session_dir': str(sdir.resolve()),
            'project_uuid': active_env.get('ANTIGRAVITY_PROJECT_ID', ''),
            'observed_at': now_fn(),
        }
        _publish_receipt_once(sdir / READY_FILE, ready_payload)

        deadline = time.monotonic() + float(hold_seconds)
        stop_path = sdir / STOP_FILE
        while time.monotonic() < deadline:
            watch_lease.verify(expected_role='watcher', expected_store=store)
            if stop_path.is_file():
                raw_stop = stop_path.read_bytes()
                stop_obj = _read_receipt_strict(stop_path)
                # LH-E02: Verify STOP is bound to BOTH Watcher attempt AND admitted Controller attempt
                cur_ctrl = ctrl_adm if ctrl_adm is not None else _get_ready_admission(store, 'controller')
                ctrl_match = (
                    isinstance(cur_ctrl, dict)
                    and stop_obj.get('controller_attempt_id') == cur_ctrl['attempt_id']
                    and stop_obj.get('controller_pid') == cur_ctrl['pid']
                    and stop_obj.get('controller_lease_id') == cur_ctrl['lease_id']
                    and stop_obj.get('controller_nonce') == cur_ctrl['nonce']
                )
                if (
                    ctrl_match
                    and stop_obj.get('action') == 'STOP_READY_HANDSHAKE'
                    and stop_obj.get('session_id') == manifest['session_id']
                    and stop_obj.get('authority_db_uuid') == manifest['authority_db_uuid']
                    and stop_obj.get('attempt_id') == attempt_id
                    and stop_obj.get('nonce') == ready_nonce
                    and stop_obj.get('watcher_pid') == os.getpid()
                    and stop_obj.get('watcher_lease_id') == watch_lease.lease_id
                ):
                    stop_sha = hashlib.sha256(raw_stop).hexdigest()
                    exit_reason = 'STOP_FILE_CONSUMED'
                    break
            time.sleep(poll_interval)
    except BaseException:
        _persist_halt_with_readback(store, 'READY_ONLY_WATCHER_FAIL_CLOSED', now_fn())
        raise
    finally:
        watch_lease.release()

    exit_payload = {
        'status': 'READY_ONLY_WATCHER_EXITED',
        'session_id': manifest['session_id'],
        'authority_db_uuid': manifest['authority_db_uuid'],
        'attempt_id': attempt_id,
        'nonce': ready_nonce,
        'pid': os.getpid(),
        'lease_id': watch_lease.lease_id,
        'lease_released': True,
        'exit_reason': exit_reason,
        'stop_file_sha256': stop_sha,
        'github_requests': 0,
        'ai_dispatch': 0,
        'live_authorization': 'DISABLED',
        'exited_at': now_fn(),
    }
    _publish_receipt_once(sdir / EXIT_FILE, exit_payload)
    return exit_payload


def run_ready_only_controller(
    *,
    session_dir: Path,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    anchor_path: Path,
    project_dir: Path,
    platform_pins: IndependentPlatformPins,
    ready_timeout_seconds: float = 15.0,
    stop_timeout_seconds: float = 15.0,
    poll_interval: float = 0.05,
    now_fn=utc_text,
    process_inspector=None,
    parent_inspector=None,
    lock_prober=None,
) -> dict[str, Any]:
    """Hardened READY-only Controller entrypoint (B1-B5).
    1. Durable single-use Controller admission BEFORE acquiring physical lease.
    2. Acquires physical `controller` lease, THEN emits `CONTROLLER_WAITING_FOR_READY_15S`.
    3. Validates Watcher READY receipt against durable `ready_admissions` + OS + physical lock.
    4. Detects stale Authority logical lease (`STALE_AUTHORITY_LEASE_RECONCILE_REQUIRED`).
    5. Publishes no-overwrite `watcher.stop` bound to attempt_id + nonce, validates
       `watcher.exit.json` + STOP SHA-256 + physical lock FREE + DB logical lease inactive.
    6. Closes AuthorityStore as `ABANDONED` and verifies both physical locks FREE.
    """
    sdir = Path(session_dir)
    need(sdir.is_dir(), 'SESSION_DIR_MISSING')
    need(isinstance(platform_pins, IndependentPlatformPins), 'INDEPENDENT_PLATFORM_PINS_REQUIRED')

    anchor = IndependentAnchor(anchor_path)
    store = AuthorityStore(manifest, plan, anchor=anchor)
    ctrl_lock_path = canonical_role_lock_path(store.workspace, 'controller')
    watch_lock_path = canonical_role_lock_path(store.workspace, 'watcher')
    ctrl_lease = LiveRoleLease(
        ctrl_lock_path, 'controller', manifest['session_id'], manifest['authority_db_uuid'], store,
    )
    ctrl_attempt_id = str(uuid.uuid4())
    ctrl_nonce = secrets.token_hex(16)

    # B1: Serialized durable single-use Controller admission BEFORE lease/signal
    _admit_ready_role_once(
        store,
        role='controller',
        attempt_id=ctrl_attempt_id,
        pid=os.getpid(),
        lease_id=ctrl_lease.lease_id,
        nonce=ctrl_nonce,
        now=now_fn(),
    )

    ctrl_lease.acquire()
    p_insp = _inspect_windows_process if process_inspector is None else process_inspector
    l_prob = _probe_physical_lock_busy if lock_prober is None else lock_prober
    try:
        # B5: Emit readiness signal ONLY AFTER successful admission and controller lease hold
        print('CONTROLLER_WAITING_FOR_READY_15S', flush=True)

        # 1. Await Watcher READY receipt
        ready_deadline = time.monotonic() + float(ready_timeout_seconds)
        ready_path = sdir / READY_FILE
        while not ready_path.is_file():
            # B3: Detect stale logical lease even if READY was never published (crash before READY)
            w_db = store.get_lease('watcher')
            if isinstance(w_db, dict) and w_db.get('active') is True and l_prob(watch_lock_path) == 'FREE':
                raise Invalid('STALE_AUTHORITY_LEASE_RECONCILE_REQUIRED')
            need(time.monotonic() < ready_deadline, 'WATCHER_READY_TIMEOUT')
            time.sleep(poll_interval)
        watcher_ready = _read_receipt_strict(ready_path)

        # B4: Bind READY receipt to durable Watcher admission record
        w_adm = _get_ready_admission(store, 'watcher')
        need(isinstance(w_adm, dict), 'WATCHER_ADMISSION_RECORD_MISSING')
        need(
            watcher_ready.get('session_id') == manifest['session_id']
            and watcher_ready.get('authority_db_uuid') == manifest['authority_db_uuid']
            and watcher_ready.get('attempt_id') == w_adm['attempt_id']
            and watcher_ready.get('nonce') == w_adm['nonce']
            and watcher_ready.get('pid') == w_adm['pid']
            and watcher_ready.get('lease_id') == w_adm['lease_id'],
            'WATCHER_READY_IDENTITY_MISMATCH',
        )

        # 2. Verify multi-process Watcher lease (detect stale lease if lock FREE while DB active)
        w_db = store.get_lease('watcher')
        if isinstance(w_db, dict) and w_db.get('active') is True and l_prob(watch_lock_path) == 'FREE':
            raise Invalid('STALE_AUTHORITY_LEASE_RECONCILE_REQUIRED')
        verify_multiprocess_watcher_lease(
            store=store, manifest=manifest, watcher_lease_evidence=watcher_ready,
            now=now_fn(), process_inspector=p_insp, lock_prober=l_prob,
        )

        # 3. RA-E01: Acquire ACTUAL observed platform evidence and compare against independent pins
        observed_ev = acquire_observed_platform_evidence(
            watcher_ready=watcher_ready,
            manifest=manifest,
            project_dir=project_dir,
            watch_lock_path=watch_lock_path,
            now=now_fn(),
            lock_prober=l_prob,
            parent_inspector=parent_inspector,
        )
        platform_summary = verify_platform_host_evidence(
            observed_ev, manifest=manifest, pins=platform_pins, now=now_fn(),
        )

        # 4. Publish no-overwrite session/attempt/nonce-bound STOP and await EXIT
        stop_payload = {
            'action': 'STOP_READY_HANDSHAKE',
            'session_id': manifest['session_id'],
            'authority_db_uuid': manifest['authority_db_uuid'],
            'attempt_id': w_adm['attempt_id'],
            'nonce': w_adm['nonce'],
            'watcher_pid': watcher_ready['pid'],
            'watcher_lease_id': watcher_ready['lease_id'],
            'controller_attempt_id': ctrl_attempt_id,
            'controller_pid': os.getpid(),
            'controller_lease_id': ctrl_lease.lease_id,
            'controller_nonce': ctrl_nonce,
            'issued_at': now_fn(),
        }
        stop_path = sdir / STOP_FILE
        _publish_receipt_once(stop_path, stop_payload)
        expected_stop_sha = hashlib.sha256(stop_path.read_bytes()).hexdigest()

        exit_deadline = time.monotonic() + float(stop_timeout_seconds)
        exit_path = sdir / EXIT_FILE
        while not exit_path.is_file():
            # B3: Detect abnormal termination after READY before EXIT
            w_db_now = store.get_lease('watcher')
            if isinstance(w_db_now, dict) and w_db_now.get('active') is True and l_prob(watch_lock_path) == 'FREE':
                raise Invalid('STALE_AUTHORITY_LEASE_RECONCILE_REQUIRED')
            need(time.monotonic() < exit_deadline, 'WATCHER_EXIT_TIMEOUT')
            time.sleep(poll_interval)
        exit_obj = _read_receipt_strict(exit_path)
        need(
            exit_obj.get('session_id') == manifest['session_id']
            and exit_obj.get('authority_db_uuid') == manifest['authority_db_uuid']
            and exit_obj.get('attempt_id') == w_adm['attempt_id']
            and exit_obj.get('nonce') == w_adm['nonce']
            and exit_obj.get('pid') == w_adm['pid']
            and exit_obj.get('lease_id') == w_adm['lease_id']
            and exit_obj.get('exit_reason') == 'STOP_FILE_CONSUMED'
            and exit_obj.get('stop_file_sha256') == expected_stop_sha
            and exit_obj.get('lease_released') is True
            and exit_obj.get('github_requests') == 0
            and exit_obj.get('ai_dispatch') == 0
            and exit_obj.get('live_authorization') == 'DISABLED',
            'READY_ONLY_EXIT_RECEIPT_MISMATCH',
        )

        # 5. Verify Watcher physical lock FREE AND Authority DB logical lease inactive (B3)
        lock_free_deadline = time.monotonic() + 5.0
        while l_prob(watch_lock_path) != 'FREE':
            need(time.monotonic() < lock_free_deadline, 'WATCHER_LOCK_NOT_RELEASED')
            time.sleep(poll_interval)
        w_db_after = store.get_lease('watcher')
        need(
            w_db_after is None or w_db_after.get('active') is False,
            'STALE_AUTHORITY_LEASE_RECONCILE_REQUIRED',
        )

        # 6. Terminal DB close (ABANDONED) + readback verification
        store.close_on_exit(now_fn(), abandoned=True)
        term_snap = store.snapshot()
        need(
            term_snap.get('status') == 'ABANDONED'
            and term_snap.get('permit') is None
            and term_snap.get('active_reservation') is None
            and [s['phase'] for s in term_snap['steps']] == ['NEW', 'NEW'],
            'READY_ONLY_TERMINAL_READBACK_MISMATCH',
        )
    except BaseException:
        _persist_halt_with_readback(store, 'READY_ONLY_CONTROLLER_FAIL_CLOSED', now_fn())
        raise
    finally:
        ctrl_lease.release()

    # 7. Verify BOTH physical locks are FREE after controlled exit
    need(l_prob(ctrl_lock_path) == 'FREE' and l_prob(watch_lock_path) == 'FREE', 'PHYSICAL_LOCKS_NOT_FREE_AFTER_EXIT')

    return {
        'status': 'READY_ONLY_COMPLETE_CLOSED',
        'session_id': manifest['session_id'],
        'attempt_id': w_adm['attempt_id'],
        'authority_terminal_status': 'ABANDONED',
        'permit_issued': False,
        'stop_file_sha256': expected_stop_sha,
        'platform_evidence': platform_summary,
        'both_locks_free': True,
        'github_requests': 0,
        'ai_dispatch': 0,
        'live_authorization': 'DISABLED',
    }


# ---------------------------------------------------------------------------
# Full Operational LIVE_BOUNDED Entrypoints (with RA-E01 & RA-E02 fixes)
# ---------------------------------------------------------------------------
def run_operational_watcher(
    *,
    session_dir: Path,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    project_dir: Path,
    anchor_path: Path,
    allow_live_dispatch: bool = False,
    timeout_seconds: float = 60.0,
    poll_interval: float = 0.05,
    env: dict[str, str] | None = None,
    which=None,
    now_fn=utc_text,
    fixture_dispatch_handler=None,
    expected_sidecar_id: str | None = None,
    require_controller_ready: bool = False,
    process_inspector=None,
    lock_prober=None,
) -> dict[str, Any]:
    sdir = Path(session_dir)
    need(sdir.is_dir(), 'SESSION_DIR_MISSING')
    anchor = IndependentAnchor(anchor_path)
    store = AuthorityStore(manifest, plan, anchor=anchor)
    if require_controller_ready:
        _verify_controller_ready_for_watcher_admission(
            store, manifest, process_inspector=process_inspector, lock_prober=lock_prober,
        )
    watch_lease = LiveRoleLease(
        canonical_role_lock_path(store.workspace, 'watcher'),
        'watcher', manifest['session_id'], manifest['authority_db_uuid'], store,
    )
    attempt_id = str(uuid.uuid4())
    ready_nonce = secrets.token_hex(16)
    _admit_ready_role_once(
        store,
        role='watcher',
        attempt_id=attempt_id,
        pid=os.getpid(),
        lease_id=watch_lease.lease_id,
        nonce=ready_nonce,
        now=now_fn(),
    )
    need(not (sdir / READY_FILE).exists(), 'RECEIPT_ALREADY_EXISTS_NO_OVERWRITE')
    watch_lease.acquire()
    dispatched_steps: list[str] = []
    try:
        watcher_kwargs = {'store': store, 'lease': watch_lease, 'clock': now_fn}
        if env is not None:
            watcher_kwargs['env'] = env
        if which is not None:
            watcher_kwargs['which'] = which
        if expected_sidecar_id is not None:
            watcher_kwargs['expected_sidecar_id'] = expected_sidecar_id
        watcher = UnifiedWatcher(manifest, plan, project_dir, **watcher_kwargs)

        active_env = os.environ if env is None else env
        ready_payload = {
            'status': 'READY_NO_DISPATCH',
            'session_id': manifest['session_id'],
            'authority_db_uuid': manifest['authority_db_uuid'],
            'attempt_id': attempt_id,
            'nonce': ready_nonce,
            'role': 'watcher',
            'role_id': manifest['watcher_role_id'],
            'lease_id': watch_lease.lease_id,
            'pid': os.getpid(),
            'creation_time_100ns': _current_process_creation_time_100ns(),
            'executable_path': sys.executable,
            'entrypoint_path': str(Path(__file__).resolve()),
            'session_dir': str(sdir.resolve()),
            'project_uuid': active_env.get('ANTIGRAVITY_PROJECT_ID', ''),
            'observed_at': now_fn(),
        }
        _publish_receipt_once(sdir / READY_FILE, ready_payload)

        deadline = time.monotonic() + float(timeout_seconds)
        bundle: OperationalAuthorityBundle | None = None
        last_bundle_mtime: float = -1.0
        adapter = None

        while time.monotonic() < deadline:
            watch_lease.verify(expected_role='watcher', expected_store=store)
            if (sdir / STOP_FILE).exists():
                break
            snap = store.snapshot()
            status = snap.get('status')
            if status in TERMINAL_SESSION_STATES:
                break

            if status == 'ACTIVE':
                bpath = sdir / BUNDLE_FILE
                if bpath.is_file():
                    mtime = bpath.stat().st_mtime
                    if bundle is None or mtime > last_bundle_mtime:
                        new_bundle = _deserialize_bundle(json.loads(bpath.read_text(encoding='utf-8')))
                        permit = snap.get('permit')
                        is_fixture = fixture_dispatch_handler is not None
                        verify_operational_authority_bundle(
                            new_bundle, anchor=anchor, manifest=manifest, plan=plan,
                            permit=permit, now=now_fn(), allow_fixture_origin=is_fixture,
                        )
                        bundle = new_bundle
                        last_bundle_mtime = mtime
                        if adapter is None:
                            if is_fixture:
                                adapter = FixtureBoundedDispatchAdapter(
                                    store=store, manifest=manifest, plan=plan,
                                    authority_bundle=bundle, fixture_handler=fixture_dispatch_handler,
                                )
                            else:
                                adapter = AgentAPIDispatchAdapter(
                                    store=store, manifest=manifest, plan=plan,
                                    authority_bundle=bundle, allow_live_dispatch=allow_live_dispatch,
                                )
                        else:
                            # RA-E02: Propagate refreshed bundle into dispatch adapter
                            adapter.update_refreshed_bundle(bundle, now=now_fn())

                if adapter is not None:
                    for step in ('A', 'B'):
                        idx = 'AB'.index(step)
                        if snap['steps'][idx]['phase'] == 'DISPATCH_ARMED':
                            watcher.dispatch_step(step, dispatch_adapter=adapter, operational_mode=True)
                            dispatched_steps.append(step)
                            break

            time.sleep(poll_interval)
        else:
            raise Invalid('WATCHER_SESSION_TIMEOUT_EXCEEDED')

        final_snap = store.snapshot()
        return {
            'status': 'WATCHER_CLOSED',
            'session_id': manifest['session_id'],
            'authority_terminal_status': final_snap.get('status'),
            'dispatched_steps': dispatched_steps,
        }
    except BaseException:
        _persist_halt_with_readback(store, 'WATCHER_OPERATIONAL_FAIL_CLOSED', now_fn())
        raise
    finally:
        watch_lease.release()


def run_operational_controller(
    *,
    session_dir: Path,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    anchor_path: Path,
    journal_path: Path,
    project_dir: Path,
    token: str,
    expected_owner_account: str,
    platform_pins: IndependentPlatformPins,
    cutover_evidence: RuntimeCutoverEvidence,
    permit_id: str,
    provenance_gate_config: R05ProvenanceLaunchGateConfig,
    ready_timeout_seconds: float = 15.0,
    session_timeout_seconds: float = 60.0,
    poll_interval: float = 0.05,
    now_fn=utc_text,
    wire_override=None,
    fixture_issuance_fn=None,
    process_inspector=None,
    parent_inspector=None,
    lock_prober=None,
    _gate_fault: str | None = None,
) -> dict[str, Any]:
    sdir = Path(session_dir)
    need(sdir.is_dir(), 'SESSION_DIR_MISSING')
    need(isinstance(platform_pins, IndependentPlatformPins), 'INDEPENDENT_PLATFORM_PINS_REQUIRED')
    need(isinstance(cutover_evidence, RuntimeCutoverEvidence), 'CUTOVER_EVIDENCE_REQUIRED')

    anchor = IndependentAnchor(anchor_path)
    store = AuthorityStore(manifest, plan, anchor=anchor)
    ctrl_lease = LiveRoleLease(
        canonical_role_lock_path(store.workspace, 'controller'),
        'controller', manifest['session_id'], manifest['authority_db_uuid'], store,
    )
    ctrl_attempt_id = str(uuid.uuid4())
    ctrl_nonce = secrets.token_hex(16)
    _admit_ready_role_once(
        store,
        role='controller',
        attempt_id=ctrl_attempt_id,
        pid=os.getpid(),
        lease_id=ctrl_lease.lease_id,
        nonce=ctrl_nonce,
        now=now_fn(),
    )
    ctrl_lease.acquire()
    print('CONTROLLER_WAITING_FOR_READY_15S', flush=True)
    session_deadline = time.monotonic() + float(session_timeout_seconds)
    try:
        ready_deadline = min(session_deadline, time.monotonic() + float(ready_timeout_seconds))
        ready_path = sdir / READY_FILE
        while not ready_path.is_file():
            need(time.monotonic() < ready_deadline, 'WATCHER_READY_TIMEOUT')
            time.sleep(poll_interval)
        watcher_ready = json.loads(ready_path.read_text(encoding='utf-8'))

        p_insp = _inspect_windows_process if process_inspector is None else process_inspector
        l_prob = _probe_physical_lock_busy if lock_prober is None else lock_prober
        verify_multiprocess_watcher_lease(
            store=store, manifest=manifest, watcher_lease_evidence=watcher_ready,
            now=now_fn(), process_inspector=p_insp, lock_prober=l_prob,
        )

        # RA-E01: Acquire ACTUAL observed OS/process/metadata/file-hash evidence
        watch_lock_path = canonical_role_lock_path(store.workspace, 'watcher')
        platform_evidence = acquire_observed_platform_evidence(
            watcher_ready=watcher_ready,
            manifest=manifest,
            project_dir=project_dir,
            watch_lock_path=watch_lock_path,
            now=now_fn(),
            lock_prober=l_prob,
            parent_inspector=parent_inspector,
        )

        if fixture_issuance_fn is not None:
            need(type(wire_override) is ScriptedWire, 'FIXTURE_ISSUANCE_ONLY_WITH_SCRIPTED_WIRE')
            permit, bundle = fixture_issuance_fn(store, manifest, plan, platform_evidence, platform_pins, cutover_evidence)
        else:
            permit, bundle = issue_independent_live_permit(
                store=store, manifest=manifest, plan=plan,
                controller_lease=ctrl_lease, watcher_lease_evidence=watcher_ready,
                expected_owner_account=expected_owner_account,
                platform_evidence=platform_evidence, platform_pins=platform_pins,
                cutover_evidence=cutover_evidence, permit_id=permit_id, now_fn=now_fn,
            )

        _atomic_write_json(sdir / BUNDLE_FILE, _serialize_bundle(bundle))

        # R05 MANDATORY PRE-EXECUTION PROVENANCE LAUNCH GATE (no bypass flag, no legacy fallback)
        try:
            gate_proof = enforce_r05_provenance_launch_gate(
                config=provenance_gate_config,
                authority_store=store,
                manifest=manifest,
                plan=plan,
                permit=permit,
                now_fn=now_fn,
                _fault=_gate_fault,
            )
        except BaseException as gate_exc:
            _persist_halt_with_readback(store, f'R05_PROVENANCE_GATE_BLOCKED:{gate_exc}', now_fn())
            raise

        journal = AttemptJournal(journal_path, manifest['plan_sha256'], plan['expires_at'], create=False)
        wire = wire_override if wire_override is not None else OperationalHTTPSWire(authority_bundle=bundle)
        transport = UnifiedMeteredTransport(store, journal, wire, token, ctrl_lease, clock=now_fn)
        controller = UnifiedController(
            manifest, plan, store=store, transport=transport, lease=ctrl_lease, clock=now_fn,
            provenance_gate_proof=gate_proof,
        )

        step_results: dict[str, Any] = {}
        for step in ('A', 'B'):
            ctrl_lease.verify(expected_role='controller', expected_store=store)
            need(time.monotonic() < session_deadline, 'CONTROLLER_SESSION_TIMEOUT_EXCEEDED')

            # RA-E02: Fresh OS/lease readback propagated to BOTH HTTPS wire and Watcher dispatch
            now_step = now_fn()
            platform_evidence = refresh_cooperative_os_evidence(
                platform_evidence, store=store, manifest=manifest, now=now_step,
                process_inspector=p_insp, lock_prober=l_prob, watch_lock_path=watch_lock_path,
            )
            bundle = refresh_authority_bundle(bundle, platform_evidence, now=now_step)
            if isinstance(wire, OperationalHTTPSWire):
                wire.update_refreshed_bundle(bundle, store=store, now=now_step)
            _atomic_write_json(sdir / BUNDLE_FILE, _serialize_bundle(bundle))

            controller.begin_step(step)
            idx = 'AB'.index(step)
            while True:
                need(time.monotonic() < session_deadline, 'WATCHER_DISPATCH_TIMEOUT_EXCEEDED')
                snap = store.snapshot()
                need(snap['status'] == 'ACTIVE', 'SESSION_HALTED_DURING_STEP:' + str(snap['status']))
                if snap['steps'][idx]['phase'] == 'STOP_VERIFIED':
                    break
                time.sleep(poll_interval)

            # OC-R01-E03: Fresh OS/lease readback AFTER Worker completion BEFORE finish_step result publication
            now_finish = now_fn()
            platform_evidence = refresh_cooperative_os_evidence(
                platform_evidence, store=store, manifest=manifest, now=now_finish,
                process_inspector=p_insp, lock_prober=l_prob, watch_lock_path=watch_lock_path,
            )
            bundle = refresh_authority_bundle(bundle, platform_evidence, now=now_finish)
            if isinstance(wire, OperationalHTTPSWire):
                wire.update_refreshed_bundle(bundle, store=store, now=now_finish)
            _atomic_write_json(sdir / BUNDLE_FILE, _serialize_bundle(bundle))

            step_results[step] = controller.finish_step(step)

        final_snap = store.snapshot()
        need(
            final_snap.get('status') == 'COMPLETE'
            and [s['phase'] for s in final_snap['steps']] == ['RELEASED', 'RELEASED'],
            'TERMINAL_COMPLETE_READBACK_MISMATCH',
        )
        return {
            'status': 'CONTROLLER_COMPLETE_CLOSED',
            'session_id': manifest['session_id'],
            'permit_id': permit['permit_id'],
            'authority_terminal_status': final_snap['status'],
            'steps': step_results,
        }
    except BaseException:
        _persist_halt_with_readback(store, 'CONTROLLER_OPERATIONAL_FAIL_CLOSED', now_fn())
        raise
    finally:
        ctrl_lease.release()
