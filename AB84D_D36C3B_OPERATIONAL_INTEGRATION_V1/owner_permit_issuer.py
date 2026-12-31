"""AB84D D3.6c3b — Independent Owner Permit Issuance (Windows Foreground Console).

Issues LIVE_BOUNDED permits exclusively through a verified Windows foreground
interactive console, bound to:
- Approved Plan
- Candidate manifest
- Authority DB identity
- Session identity
- Active Controller and Watcher leases
- Pinned Repository identity
- Expiry and budget ceilings
- Independent Anchor
- Fresh Owner consent typed interactively

Rejects synthetic consent, rehearsal receipts, injected account verifiers,
and auto-approve environment variables.
Keeps production activation DISABLED until ProductionActivationGate prerequisites
(Platform Host Attestation, Runtime Cutover, Owner LIVE Approval) are satisfied.
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

from https_rehearsal import utc_text
from operational_https_transport import ProductionActivationGate
from plan_protocol import Invalid, need
from unified_live_candidate import (
    AuthorityStore,
    LIVE_BOUNDED_MODE,
    LiveRoleLease,
    build_live_bounded_challenge,
    verify_live_bounded_consent,
)

FORBIDDEN_CONSENT_ENV_KEYS = (
    'AB84D_AUTO_APPROVE',
    'AB84D_LIVE_CONSENT',
    'AB84D_PERMIT_IMPORT',
    'AB84D_SYNTHETIC_CONSENT',
)


def verify_windows_foreground_owner_console(*, stdin=None, stdout=None) -> dict:
    """Native Windows foreground interactive console check.
    Does NOT accept an injected account_checker callback.
    Verifies:
    1. Windows OS (nt)
    2. Real TTY stdin/stdout and Win32 GetConsoleMode on STD_INPUT/STD_OUTPUT
    3. Interactive session ID > 0 (not Session 0 service)
    4. Active foreground console window (GetForegroundWindow == GetConsoleWindow)
    5. Native Windows interactive username via GetUserNameW
    """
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

    return {
        'session_id': int(sess.value),
        'console_hwnd_verified': True,
        'foreground_verified': True,
        'same_account': True,
        'interactive': True,
    }


def _reject_injected_or_synthetic(*, account_checker=None, source_kind='WINDOWS_FOREGROUND_CONSOLE', rehearsal_receipt=None):
    need(account_checker is None, 'INJECTED_VERIFIER_FORBIDDEN_FOR_LIVE')
    need(rehearsal_receipt is None, 'REHEARSAL_RECEIPT_FORBIDDEN_FOR_LIVE')
    need(source_kind == 'WINDOWS_FOREGROUND_CONSOLE', 'LIVE_CONSENT_SOURCE_FORBIDDEN')


def issue_independent_live_permit(
    *,
    store: AuthorityStore,
    manifest: dict,
    plan: dict,
    controller_lease: LiveRoleLease,
    watcher_lease: LiveRoleLease,
    permit_id: str,
    activation_gate: ProductionActivationGate | None = None,
    challenge_ttl_seconds: int = 120,
    now_fn=utc_text,
    # Guard parameters: if caller passes synthetic/injected overrides, fail closed.
    account_checker=None,
    source_kind: str = 'WINDOWS_FOREGROUND_CONSOLE',
    rehearsal_receipt=None,
    auto_approve: bool = False,
) -> dict:
    """Independent Owner Permit Issuance flow.

    Requires:
    - ProductionActivationGate with all 3 prerequisites satisfied
    - Active AuthorityStore with Independent Anchor
    - Verified active Controller and Watcher leases
    - Native Windows foreground interactive console (no injected verifier)
    - Fresh typed Owner consent matching the generated LIVE_BOUNDED challenge
    """
    need(auto_approve is False, 'AUTO_APPROVE_FORBIDDEN_FOR_LIVE')
    _reject_injected_or_synthetic(
        account_checker=account_checker,
        source_kind=source_kind,
        rehearsal_receipt=rehearsal_receipt,
    )
    for env_key in FORBIDDEN_CONSENT_ENV_KEYS:
        need(not os.environ.get(env_key), 'LIVE_CONSENT_ENV_FORBIDDEN')

    need(isinstance(store, AuthorityStore), 'STORE_REQUIRED')
    need(store.anchor is not None, 'LIVE_ANCHOR_REQUIRED')
    need(isinstance(controller_lease, LiveRoleLease), 'CONTROLLER_LEASE_REQUIRED')
    need(isinstance(watcher_lease, LiveRoleLease), 'WATCHER_LEASE_REQUIRED')

    # Verify both leases are active and bound to this AuthorityStore.
    controller_lease.verify(expected_role='controller', expected_store=store)
    watcher_lease.verify(expected_role='watcher', expected_store=store)

    # Production activation gate MUST be satisfied before any LIVE permit can be issued.
    gate = activation_gate or ProductionActivationGate()
    need(isinstance(gate, ProductionActivationGate), 'ACTIVATION_GATE_INVALID')
    gate.verify_all_satisfied()

    # Verify real Windows foreground interactive console without injected callbacks.
    console_info = verify_windows_foreground_owner_console()

    issued_at = now_fn()
    challenge = build_live_bounded_challenge(
        permit_id=permit_id,
        manifest=manifest,
        plan=plan,
        issued_at=issued_at,
        challenge_ttl_seconds=challenge_ttl_seconds,
    )

    sys.stdout.write(
        '\n=== AB84D INDEPENDENT OWNER LIVE PERMIT ISSUANCE ===\n'
        f"Permit ID    : {challenge['permit_id']}\n"
        f"Repository   : {challenge['repository']} (id={challenge['repository_id']})\n"
        f"Session ID   : {challenge['session_id']}\n"
        f"Authority DB : {challenge['authority_db_uuid']}\n"
        f"Plan SHA256  : {challenge['plan_sha256']}\n"
        f"Expires At   : {challenge['expires_at']}\n"
        f"Type exact phrase to approve:\n{challenge['phrase']}\n> "
    )
    sys.stdout.flush()
    response_text = sys.stdin.readline().rstrip('\r\n')

    confirmed_at = now_fn()
    permit = verify_live_bounded_consent(
        challenge_obj=challenge,
        response_text=response_text,
        manifest=manifest,
        plan=plan,
        now=confirmed_at,
        source_kind='WINDOWS_FOREGROUND_CONSOLE',
        account_checker=lambda: console_info,
        allow_live_issuance=True,
    )
    need(permit['mode'] == LIVE_BOUNDED_MODE and permit['live_authorized'] is True, 'LIVE_PERMIT_MODE_REQUIRED')

    store.activate_permit(permit, confirmed_at, allow_rehearsal=False, live_activation_gate=gate)
    return permit
