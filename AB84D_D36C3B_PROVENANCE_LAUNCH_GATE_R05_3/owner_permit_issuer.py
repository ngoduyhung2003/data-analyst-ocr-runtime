"""AB84D D3.6c3b — Independent Owner Permit Issuance (OP-E01 & OP-E02 Corrected).

- OP-E01: Produces sealed consent issuance records bound to exact session,
  manifest, DB, plan, platform evidence, cutover evidence, and Owner consent.
  Rejects caller-supplied Booleans, synthetic consent, and imported receipts.
- OP-E02: Verifies Watcher lease from Controller via multi-process evidence
  (separate PID != os.getpid(), Authority DB record, live OS process identity,
  physical watch.lock BUSY state, and freshness <= 15s) without transferring or
  faking a live lock handle. Pins Owner account identity independently rather
  than treating GetUserNameW presence as same_account. Re-verifies console,
  expiry, and watcher lease immediately before activation.
"""

from __future__ import annotations

import ctypes
import datetime as dt
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from https_rehearsal import utc_text
from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    _OWNER_CONSOLE_CAPABILITY,
    record_owner_console_consent_issuance,
)
from plan_protocol import Invalid, digest, need, timestamp
from platform_host_attestation import IndependentPlatformPins, PlatformHostEvidence
from unified_live_candidate import (
    AuthorityStore,
    LIVE_BOUNDED_MODE,
    LiveRoleLease,
    build_live_bounded_challenge,
    canonical_role_lock_path,
    verify_live_bounded_consent,
)

FORBIDDEN_CONSENT_ENV_KEYS = (
    'AB84D_AUTO_APPROVE',
    'AB84D_LIVE_CONSENT',
    'AB84D_PERMIT_IMPORT',
    'AB84D_SYNTHETIC_CONSENT',
)
MAX_WATCHER_LEASE_EVIDENCE_AGE_SECONDS = 15.0


def _inspect_windows_process(pid: int) -> dict[str, Any]:
    """Read-only Win32 OS process inspection (alive, creation_time_100ns, executable_path)."""
    need(os.name == 'nt', 'WINDOWS_REQUIRED')
    need(type(pid) is int and pid > 0, 'INVALID_WATCHER_PID')
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259

    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.GetExitCodeProcess.restype = wintypes.BOOL
    k.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
        ctypes.POINTER(wintypes.FILETIME),
    ]
    k.GetProcessTimes.restype = wintypes.BOOL
    k.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    k.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL

    handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return {'inspection_verified': False, 'alive': False, 'creation_time_100ns': None, 'executable_path': None}
    try:
        code = wintypes.DWORD()
        if not k.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != STILL_ACTIVE:
            return {'inspection_verified': True, 'alive': False, 'creation_time_100ns': None, 'executable_path': None}
        c_ft, e_ft, k_ft, u_ft = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        if not k.GetProcessTimes(handle, ctypes.byref(c_ft), ctypes.byref(e_ft), ctypes.byref(k_ft), ctypes.byref(u_ft)):
            return {'inspection_verified': False, 'alive': True, 'creation_time_100ns': None, 'executable_path': None}
        ctime = (c_ft.dwHighDateTime << 32) | c_ft.dwLowDateTime
        sz = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if not k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(sz)):
            return {'inspection_verified': False, 'alive': True, 'creation_time_100ns': ctime, 'executable_path': None}
        return {
            'inspection_verified': True,
            'alive': True,
            'creation_time_100ns': int(ctime),
            'executable_path': str(buf.value),
        }
    finally:
        k.CloseHandle(handle)


def _probe_physical_lock_busy(lock_path: Path) -> str:
    """Non-blocking physical lock state check returning 'BUSY' or 'FREE'."""
    need(lock_path.is_file() and not lock_path.is_symlink(), 'WATCHER_LOCK_FILE_MISSING')
    with lock_path.open('r+b') as fh:
        if os.name == 'nt':
            import msvcrt
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return 'BUSY'
            try:
                return 'FREE'
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return 'BUSY'
            try:
                return 'FREE'
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def verify_multiprocess_watcher_lease(
    *,
    store: AuthorityStore,
    manifest: dict[str, Any],
    watcher_lease_evidence: dict[str, Any],
    now: str,
    process_inspector=None,
    lock_prober=None,
) -> dict[str, Any]:
    """OP-E02: Verify Watcher lease from Controller process using multi-process
    evidence. Never requires or fakes a Watcher LiveRoleLease handle in the
    Controller process, and never treats DB active=True alone as sufficient.
    """
    need(isinstance(watcher_lease_evidence, dict), 'WATCHER_LEASE_EVIDENCE_REQUIRED')
    required = (
        'session_id', 'authority_db_uuid', 'role', 'role_id', 'lease_id',
        'pid', 'creation_time_100ns', 'executable_path', 'observed_at',
    )
    for k in required:
        need(k in watcher_lease_evidence, f'WATCHER_EVIDENCE_MISSING:{k}')

    need(watcher_lease_evidence['role'] == 'watcher', 'WATCHER_EVIDENCE_ROLE_MISMATCH')
    need(watcher_lease_evidence['session_id'] == manifest['session_id'], 'WATCHER_EVIDENCE_SESSION_MISMATCH')
    need(watcher_lease_evidence['authority_db_uuid'] == manifest['authority_db_uuid'], 'WATCHER_EVIDENCE_DB_MISMATCH')
    need(watcher_lease_evidence['role_id'] == manifest['watcher_role_id'], 'WATCHER_EVIDENCE_ROLE_ID_MISMATCH')

    w_pid = watcher_lease_evidence['pid']
    need(type(w_pid) is int and w_pid > 0, 'WATCHER_EVIDENCE_PID_INVALID')
    need(w_pid != os.getpid(), 'WATCHER_MUST_BE_SEPARATE_PROCESS')

    # Freshness check
    t_now = timestamp(now)
    t_obs = timestamp(watcher_lease_evidence['observed_at'])
    age = (t_now - t_obs).total_seconds()
    need(0.0 <= age <= MAX_WATCHER_LEASE_EVIDENCE_AGE_SECONDS, 'WATCHER_LEASE_EVIDENCE_STALE')

    # 1. Authority DB lease record check
    db_lease = store.get_lease('watcher')
    need(
        isinstance(db_lease, dict)
        and db_lease.get('active') is True
        and db_lease.get('pid') == w_pid
        and db_lease.get('role_id') == manifest['watcher_role_id']
        and db_lease.get('lease_id') == watcher_lease_evidence['lease_id'],
        'WATCHER_DB_LEASE_MISMATCH',
    )

    # 2. Live OS process identity check (PID, creation time, executable path)
    inspector = _inspect_windows_process if process_inspector is None else process_inspector
    proc_info = inspector(w_pid)
    need(
        isinstance(proc_info, dict)
        and proc_info.get('inspection_verified') is True
        and proc_info.get('alive') is True
        and proc_info.get('creation_time_100ns') == watcher_lease_evidence['creation_time_100ns']
        and isinstance(proc_info.get('executable_path'), str)
        and os.path.normcase(os.path.realpath(proc_info['executable_path']))
        == os.path.normcase(os.path.realpath(watcher_lease_evidence['executable_path'])),
        'WATCHER_OS_PROCESS_IDENTITY_MISMATCH',
    )

    # 3. Physical OS watch.lock MUST be BUSY (DB active=True alone is NOT sufficient)
    watch_lock_path = canonical_role_lock_path(store.workspace, 'watcher')
    prober = _probe_physical_lock_busy if lock_prober is None else lock_prober
    need(prober(watch_lock_path) == 'BUSY', 'WATCHER_PHYSICAL_LOCK_NOT_BUSY')

    return {
        'watcher_lease_verified': True,
        'pid': w_pid,
        'lease_id': watcher_lease_evidence['lease_id'],
        'evidence_sha256': digest(watcher_lease_evidence),
    }


def verify_windows_foreground_owner_console(
    *,
    expected_owner_account: str,
    stdin=None,
    stdout=None,
) -> dict[str, Any]:
    """Native Windows foreground interactive console check with independent
    Owner account pinning. GetUserNameW alone does NOT prove same_account
    unless it matches the independently pinned `expected_owner_account`.
    """
    need(isinstance(expected_owner_account, str) and bool(expected_owner_account.strip()), 'PINNED_OWNER_ACCOUNT_REQUIRED')
    for env_key in FORBIDDEN_CONSENT_ENV_KEYS:
        need(not os.environ.get(env_key), 'LIVE_CONSENT_ENV_FORBIDDEN')

    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    need(os.name == 'nt', 'WINDOWS_INTERACTIVE_REQUIRED')
    need(
        hasattr(stdin, 'isatty') and stdin.isatty()
        and hasattr(stdout, 'isatty') and stdout.isatty(),
        'NON_TTY_CONSENT_FORBIDDEN',
    )

    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    u32 = ctypes.WinDLL('user32', use_last_error=True)
    adv32 = ctypes.WinDLL('advapi32', use_last_error=True)

    k32.GetStdHandle.argtypes = [wintypes.DWORD]
    k32.GetStdHandle.restype = wintypes.HANDLE
    k32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetConsoleMode.restype = wintypes.BOOL
    for h_id in (-10, -11):
        mode = wintypes.DWORD()
        need(bool(k32.GetConsoleMode(k32.GetStdHandle(h_id & 0xFFFFFFFF), ctypes.byref(mode))), 'WINDOWS_CONSOLE_REQUIRED')

    sess = wintypes.DWORD()
    k32.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    k32.ProcessIdToSessionId.restype = wintypes.BOOL
    need(bool(k32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sess))) and sess.value > 0, 'INTERACTIVE_SESSION_REQUIRED')

    k32.GetConsoleWindow.argtypes = []
    k32.GetConsoleWindow.restype = wintypes.HWND
    u32.GetForegroundWindow.argtypes = []
    u32.GetForegroundWindow.restype = wintypes.HWND
    console_hwnd = k32.GetConsoleWindow()
    fg_hwnd = u32.GetForegroundWindow()
    need(bool(console_hwnd) and console_hwnd == fg_hwnd, 'WINDOWS_FOREGROUND_CONSOLE_REQUIRED')

    buf_len = wintypes.DWORD(256)
    buf = ctypes.create_unicode_buffer(256)
    adv32.GetUserNameW.argtypes = [wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    adv32.GetUserNameW.restype = wintypes.BOOL
    need(bool(adv32.GetUserNameW(buf, ctypes.byref(buf_len))) and bool(buf.value.strip()), 'WINDOWS_ACCOUNT_UNVERIFIED')

    observed_user = buf.value.strip()
    need(observed_user.casefold() == expected_owner_account.strip().casefold(), 'OWNER_ACCOUNT_MISMATCH')

    return {
        'session_id': int(sess.value),
        'owner_account_id': observed_user,
        'console_hwnd_verified': True,
        'foreground_verified': True,
        'same_account': True,
        'interactive': True,
    }


def issue_independent_live_permit(
    *,
    store: AuthorityStore,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    controller_lease: LiveRoleLease,
    watcher_lease_evidence: dict[str, Any],
    expected_owner_account: str,
    platform_evidence: PlatformHostEvidence,
    platform_pins: IndependentPlatformPins,
    cutover_evidence: RuntimeCutoverEvidence,
    permit_id: str,
    challenge_ttl_seconds: int = 240,
    now_fn=utc_text,
    # Guard parameters: fail closed if caller tries synthetic/injected bypasses.
    account_checker=None,
    source_kind: str = 'WINDOWS_FOREGROUND_CONSOLE',
    rehearsal_receipt=None,
    auto_approve: bool = False,
) -> tuple[dict[str, Any], OperationalAuthorityBundle]:
    """Independent multi-process Owner LIVE permit issuance flow.
    Re-verifies console identity, expiry, and multi-process watcher lease
    immediately before activation.
    """
    need(auto_approve is False, 'AUTO_APPROVE_FORBIDDEN_FOR_LIVE')
    need(account_checker is None, 'INJECTED_VERIFIER_FORBIDDEN_FOR_LIVE')
    need(rehearsal_receipt is None, 'REHEARSAL_RECEIPT_FORBIDDEN_FOR_LIVE')
    need(source_kind == 'WINDOWS_FOREGROUND_CONSOLE', 'LIVE_CONSENT_SOURCE_FORBIDDEN')
    for env_key in FORBIDDEN_CONSENT_ENV_KEYS:
        need(not os.environ.get(env_key), 'LIVE_CONSENT_ENV_FORBIDDEN')

    need(isinstance(store, AuthorityStore), 'STORE_REQUIRED')
    need(store.anchor is not None, 'LIVE_ANCHOR_REQUIRED')
    need(isinstance(controller_lease, LiveRoleLease), 'CONTROLLER_LEASE_REQUIRED')
    controller_lease.verify(expected_role='controller', expected_store=store)

    verify_multiprocess_watcher_lease(
        store=store,
        manifest=manifest,
        watcher_lease_evidence=watcher_lease_evidence,
        now=now_fn(),
    )

    # OC-R01-E04: Allow bounded window for Owner to switch focus from Dashboard to Controller console
    # without weakening WINDOWS_FOREGROUND_CONSOLE_REQUIRED or OWNER_ACCOUNT_MISMATCH.
    fg_deadline = time.monotonic() + 15.0
    console_before = None
    while True:
        try:
            console_before = verify_windows_foreground_owner_console(expected_owner_account=expected_owner_account)
            break
        except Invalid as exc:
            if str(exc) == 'WINDOWS_FOREGROUND_CONSOLE_REQUIRED' and time.monotonic() < fg_deadline:
                sys.stdout.write('\r[OWNER ACTION] Click/focus this Controller console window for foreground consent...')
                sys.stdout.flush()
                time.sleep(0.25)
                continue
            raise

    issued_at = now_fn()
    t_issued = timestamp(issued_at)
    t_plan_exp = timestamp(plan['expires_at'])
    need(t_issued + dt.timedelta(seconds=30) < t_plan_exp, 'PERMIT_EXPIRED')

    challenge = build_live_bounded_challenge(
        permit_id=permit_id,
        manifest=manifest,
        plan=plan,
        issued_at=issued_at,
        challenge_ttl_seconds=challenge_ttl_seconds,
    )
    t_ch_exp = timestamp(challenge['challenge_expires_at'])
    t_plan_cutoff = t_plan_exp - dt.timedelta(seconds=31)
    t_effective = min(t_ch_exp, t_plan_cutoff)
    effective_cutoff = t_effective.strftime('%Y-%m-%dT%H:%M:%SZ')
    effective_secs = max(0, int((t_effective - t_issued).total_seconds()))

    sys.stdout.write(
        '\n=== AB84D INDEPENDENT OWNER LIVE PERMIT ISSUANCE ===\n'
        f"Permit ID        : {challenge['permit_id']}\n"
        f"Repository       : {challenge['repository']} (id={challenge['repository_id']})\n"
        f"Session ID       : {challenge['session_id']}\n"
        f"Authority DB     : {challenge['authority_db_uuid']}\n"
        f"Plan SHA256      : {challenge['plan_sha256']}\n"
        f"Plan Expires     : {challenge['expires_at']}\n"
        f"Challenge Exp    : {challenge['challenge_expires_at']} ({challenge_ttl_seconds}s)\n"
        f"Effective Cutoff : {effective_cutoff} ({effective_secs}s max; requires now+30s < Plan Expires)\n"
        f"Type exact phrase to approve:\n{challenge['phrase']}\n> "
    )
    sys.stdout.flush()
    response_text = sys.stdin.readline().rstrip('\r\n')

    confirmed_at = now_fn()
    # OP-E02 & OC-R01-E04: Re-verify console identity, expiry, and LIVE OS/lock/DB watcher lease
    # AFTER Owner completes foreground consent (so consent latency within challenge_ttl_seconds
    # refreshes evidence from REAL OS observation without weakening the 15s freshness limit).
    console_after = verify_windows_foreground_owner_console(expected_owner_account=expected_owner_account)
    need(console_after['session_id'] == console_before['session_id'], 'CONSOLE_SESSION_CHANGED')
    from platform_host_attestation import refresh_cooperative_os_evidence
    watch_lock_path = canonical_role_lock_path(store.workspace, 'watcher')
    fresh_platform_evidence = refresh_cooperative_os_evidence(
        platform_evidence,
        store=store,
        manifest=manifest,
        now=confirmed_at,
        process_inspector=_inspect_windows_process,
        lock_prober=_probe_physical_lock_busy,
        watch_lock_path=watch_lock_path,
    )
    fresh_watcher_ev = {**watcher_lease_evidence, 'observed_at': confirmed_at}
    watcher_recheck = verify_multiprocess_watcher_lease(
        store=store,
        manifest=manifest,
        watcher_lease_evidence=fresh_watcher_ev,
        now=confirmed_at,
    )
    controller_lease.verify(expected_role='controller', expected_store=store)

    permit = verify_live_bounded_consent(
        challenge_obj=challenge,
        response_text=response_text,
        manifest=manifest,
        plan=plan,
        now=confirmed_at,
        source_kind='WINDOWS_FOREGROUND_CONSOLE',
        account_checker=lambda: console_after,
        allow_live_issuance=True,
    )
    need(permit['mode'] == LIVE_BOUNDED_MODE and permit['live_authorized'] is True, 'LIVE_PERMIT_MODE_REQUIRED')

    seal = record_owner_console_consent_issuance(
        _capability=_OWNER_CONSOLE_CAPABILITY,
        anchor=store.anchor,
        permit=permit,
        owner_account_id=console_after['owner_account_id'],
        console_session_id=console_after['session_id'],
        platform_evidence=fresh_platform_evidence,
        cutover_evidence=cutover_evidence,
        watcher_lease_evidence_sha256=watcher_recheck['evidence_sha256'],
    )
    bundle = OperationalAuthorityBundle(
        session_id=manifest['session_id'],
        authority_db_uuid=manifest['authority_db_uuid'],
        plan_sha256=manifest['plan_sha256'],
        candidate_sha256=manifest['candidate_sha256'],
        platform_evidence=fresh_platform_evidence,
        platform_pins=platform_pins,
        cutover_evidence=cutover_evidence,
        consent_issuance_seal=seal,
    )

    store.activate_permit(permit, confirmed_at, allow_rehearsal=False, authority_bundle=bundle)
    return permit, bundle
