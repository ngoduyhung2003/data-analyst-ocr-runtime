"""AB84D Real Owner Foreground Verification Runner R01 (VERIFICATION-ONLY, NON-EXECUTABLE).

Executes AT MOST ONE foreground Owner verification attempt against ONE fresh synthetic proposal
and ONE isolated prepared R04 Controller session (status=READY_NO_DISPATCH, permit=None).

Hard guarantees:
- NEVER issues a LIVE_BOUNDED permit.
- NEVER calls issue_independent_live_permit() or AuthorityStore.activate_permit().
- NEVER launches Controller, Watcher, or AgentAPI Worker.
- NEVER performs GitHub or network requests (imports offline_test_guard/sitecustomize).
- NEVER requests PAT, password, or administrator privileges.
- NEVER retries on rejection, expiration, mismatch, or error.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
for _p in (str(BASE_DIR / 'offline_test_guard'), str(BASE_DIR), str(BASE_DIR / 'r04_runtime')):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(BASE_DIR)

import owner_verification_adapter as ova
import proposal_registry as pr
import unified_live_candidate as ulc
from owner_review import make_plan
from plan_protocol import Invalid

DEFAULT_GLOBAL_REGISTRY_DB = BASE_DIR / 'global_state' / 'owner_verification_global_attempts.db'


def _fmt_utc(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _prepare_isolated_artifacts(run_dir: Path, task_id: str, now_dt: dt.datetime) -> dict:
    """Create ONE isolated synthetic proposal in a dedicated Registry DB and ONE isolated R04
    READY_NO_DISPATCH session (AuthorityStore + manifest + plan) inside run_dir.
    Never touches original R04 or operational IndependentAnchor.
    """
    run_dir.mkdir(parents=True, exist_ok=False)
    reg_db = run_dir / 'proposal_registry.db'
    verify_db = run_dir / 'owner_verification.db'
    sess_dir = run_dir / 'isolated_r04_session'
    ws_dir = run_dir / 'isolated_slot_ws'
    sess_dir.mkdir()
    for sub in ('inbox', 'outbox', 'state'):
        (ws_dir / sub).mkdir(parents=True)

    now_str = _fmt_utc(now_dt)
    prop_exp = _fmt_utc(now_dt + dt.timedelta(minutes=30))
    plan_exp = _fmt_utc(now_dt + dt.timedelta(minutes=20))

    # 1. Fresh synthetic proposal (never ORCH07)
    body_bytes = json.dumps({
        'task_id': task_id,
        'operation': 'echo_ping',
        'synthetic': True,
        'live_authorized': False,
        'dispatch_authorized': False,
        'expires_at': prop_exp,
    }, separators=(',', ':')).encode('utf-8')
    reg = pr.ProposalRegistry(reg_db)
    reg.register(
        repository_id=pr.PROPOSAL_REPO_ID,
        issue_id=990001,
        issue_number=901,
        body_bytes=body_bytes,
        now_utc=now_str,
    )

    # 2. Isolated prepared R04 Controller session (READY_NO_DISPATCH, permit=None, no execution)
    candidate_sha = hashlib.sha256((BASE_DIR / 'owner_verification_adapter.py').read_bytes()).hexdigest()
    plan = make_plan(now_str, candidate_sha)
    auth_db = sess_dir / 'authority.db'
    manifest = ulc.build_session_manifest(
        session_id=str(uuid.uuid4()),
        workspace_path=ws_dir,
        authority_db_path=auth_db,
        authority_db_uuid=str(uuid.uuid4()),
        plan=plan,
        candidate_sha256=candidate_sha,
        controller_role_id=str(uuid.uuid4()),
        watcher_role_id=str(uuid.uuid4()),
    )
    # Initialize isolated AuthorityStore with anchor=None (never touches operational IndependentAnchor)
    ulc.AuthorityStore.initialize(manifest, plan, now_str, anchor=None)
    (sess_dir / 'manifest.json').write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding='utf-8')
    (sess_dir / 'plan_sha256.txt').write_text(manifest['plan_sha256'] + '\n', encoding='utf-8')

    return {
        'run_dir': run_dir,
        'registry_db': reg_db,
        'verify_db': verify_db,
        'authority_db': auth_db,
        'session_id': manifest['session_id'],
        'plan_sha256': manifest['plan_sha256'],
        'candidate_sha256': candidate_sha,
        'authority_db_uuid': manifest['authority_db_uuid'],
        'task_id': task_id,
    }



def normalize_consent_response(response_text: str) -> str:
    """Remove only permitted terminal/leading ASCII whitespace; preserve all other characters."""
    return response_text.strip(' \t\r\n')


def consent_input_diagnostics(raw_text: str, expected_phrase: str) -> dict:
    """Return non-sensitive input metadata only; never return or persist raw input."""
    normalized = normalize_consent_response(raw_text)
    content = raw_text.rstrip('\r\n')
    return {
        'expected_len': len(expected_phrase.encode('utf-8')),
        'received_len': len(content.encode('utf-8', 'replace')),
        'has_leading_or_trailing_whitespace': content != content.strip(' \t'),
        'is_ascii': content.isascii(),
        'trimmed_match_would_succeed': normalized == expected_phrase,
    }


def main(argv: list[str] | None = None) -> int:
    # FINDING 02: Independently re-verify offline guard identity and active blocking before any action
    verify_and_activate_offline_guard(BASE_DIR)

    parser = argparse.ArgumentParser(
        description='AB84D Real Owner Foreground Verification R01.1 (VERIFICATION-ONLY, NON-EXECUTABLE)'
    )
    parser.add_argument('--expected-owner-account', required=True,
                        help='Pinned Windows account name (must match Win32 GetUserNameW).')
    parser.add_argument('--run-dir', required=True,
                        help='Fresh non-existent directory for this single verification attempt.')
    parser.add_argument('--global-registry-db', default=str(DEFAULT_GLOBAL_REGISTRY_DB),
                        help='Host-local global single-use TASK_ID reservation DB (must live outside --run-dir).')
    parser.add_argument('--task-id', default='SYNTH-OWNER-VERIFY-R01-001',
                        help='Fresh synthetic task ID (never ORCH07).')
    parser.add_argument('--challenge-ttl-seconds', type=int, default=120,
                        help='Challenge TTL in seconds (1..300, default 120).')
    args = parser.parse_args(argv)

    run_dir = Path(args.run_dir).resolve()
    global_db = Path(args.global_registry_db).resolve()
    try:
        global_db.relative_to(run_dir)
        print('BLOCKED: --global-registry-db must NOT reside inside --run-dir.', file=sys.stderr)
        return 2
    except ValueError:
        pass

    if run_dir.exists():
        print('BLOCKED: --run-dir already exists; single-attempt boundary forbids reusing a run directory.',
              file=sys.stderr)
        return 2

    # FINDING 01: Initialize global single-use registry and reject already-reserved TASK_ID before creating run_dir
    global_reg = ova.GlobalAttemptRegistry(global_db, mode=ova.MODE_PRODUCTION)
    if global_reg.readback(args.task_id) is not None:
        print('BLOCKED: GLOBAL_ATTEMPT_ALREADY_RESERVED_OR_CONSUMED', file=sys.stderr)
        return 2

    # Pre-attempt foreground console check (fails BEFORE creating run_dir or consuming the attempt)
    fg_deadline = time.monotonic() + 15.0
    while True:
        try:
            console_before = ova.foreground_precheck(args.expected_owner_account)
            break
        except Invalid as exc:
            if str(exc) == 'WINDOWS_FOREGROUND_CONSOLE_REQUIRED' and time.monotonic() < fg_deadline:
                sys.stdout.write('\r[OWNER ACTION] Focus this Windows console window for foreground verification...')
                sys.stdout.flush()
                time.sleep(0.25)
                continue
            print(f'PRECHECK_FAILED:{exc}', file=sys.stderr)
            return 3

    now_dt = dt.datetime.now(dt.timezone.utc)
    artifacts = _prepare_isolated_artifacts(run_dir, args.task_id, now_dt)
    source = ova.AuthoritativeBindingSource(artifacts['registry_db'], artifacts['authority_db'], args.task_id)
    store = ova.VerificationStore(
        artifacts['verify_db'],
        mode=ova.MODE_PRODUCTION,
        expected_owner_account=args.expected_owner_account,
        global_registry=global_reg,
    )

    # Attempt-consumption boundary: once issue_challenge() commits, the single attempt is consumed.
    ch = store.issue_challenge(source, ttl_seconds=args.challenge_ttl_seconds)
    b = ch['binding']
    sys.stdout.write(
        '\n=== AB84D REAL OWNER FOREGROUND VERIFICATION (NON-EXECUTABLE ONLY) ===\n'
        f"Consent Type      : {ch['consent_type']}\n"
        f"Scope             : executable=False, live_authorized=False, dispatch_authorized=False\n"
        f"Task ID           : {b['task_id']}\n"
        f"Proposal Repo/Iss : repo_id={b['proposal_repository_id']} issue_id={b['issue_id']} (#{b['issue_number']})\n"
        f"Payload SHA-256   : {b['payload_sha256']}\n"
        f"Canonical Digest  : {b['canonical_digest']}\n"
        f"Proposal Expires  : {b['proposal_expires_at']}\n"
        f"Session ID        : {b['session_id']}\n"
        f"Plan SHA-256      : {b['plan_sha256']}\n"
        f"Candidate SHA-256 : {b['candidate_sha256']}\n"
        f"Binding SHA-256   : {ch['binding_sha256']}\n"
        f"Challenge ID      : {ch['challenge_id']}\n"
        f"Challenge Expires : {ch['challenge_expires_at']}\n"
        f"\nType exact phrase to confirm VERIFICATION ONLY (no execution will occur):\n"
        f"{ch['phrase']}\n> "
    )
    sys.stdout.flush()
    raw_response_text = sys.stdin.readline()
    response_text = normalize_consent_response(raw_response_text)
    input_diagnostics = consent_input_diagnostics(raw_response_text, ch['phrase'])

    try:
        receipt = store.consume(
            ch['challenge_id'], response_text, source,
            input_diagnostics=input_diagnostics,
        )
    except Exception as exc:
        err_report = {
            'status': 'VERIFICATION_REJECTED_OR_FAILED',
            'error': str(exc),
            'challenge_id': ch['challenge_id'],
            'attempt_consumed': True,
            'retry_allowed': False,
        }
        if str(exc) == 'CONSENT_RESPONSE_MISMATCH':
            err_report['input_diagnostics'] = input_diagnostics
        (run_dir / 'VERIFICATION_RESULT.json').write_text(json.dumps(err_report, indent=2), encoding='utf-8')
        print(json.dumps(err_report, indent=2))
        return 1

    if receipt['console_session_id'] != console_before['session_id']:
        print('CONSOLE_SESSION_CHANGED_AFTER_CONSENT', file=sys.stderr)
        return 4

    # Independent read-only readback against authoritative Registry + AuthorityStore
    rb = ova.independent_readback(
        artifacts['verify_db'],
        ch['challenge_id'],
        source,
        mode=ova.MODE_PRODUCTION,
        require_real_foreground=True,
    )
    # Confirm isolated R04 AuthorityStore remains READY_NO_DISPATCH with permit=None
    auth_after = source._authority()
    assert auth_after['status'] == 'READY_NO_DISPATCH' and auth_after['permit'] is None, 'AUTHORITY_MUTATED'

    result = {
        'status': 'VERIFICATION_ONLY_CONFIRMED',
        'attempt_consumed': True,
        'retry_allowed': False,
        'receipt': receipt,
        'independent_readback': rb,
        'authority_store_post_check': {
            'status': auth_after['status'],
            'permit': auth_after['permit'],
            'active_reservation': auth_after['active_reservation'],
        },
    }
    out_path = run_dir / 'VERIFICATION_RESULT.json'
    out_path.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    print('\n=== VERIFICATION-ONLY RESULT ===')
    print(json.dumps({
        'status': result['status'],
        'consent_id': receipt['consent_id'],
        'challenge_id': receipt['challenge_id'],
        'binding_sha256': receipt['binding_sha256'],
        'receipt_sha256': receipt['receipt_sha256'],
        'verification_source': receipt['verification_source'],
        'scope': receipt['scope'],
        'independent_readback_ok': rb['readback_ok'],
        'authority_status': auth_after['status'],
        'authority_permit': auth_after['permit'],
        'result_file': str(out_path),
    }, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
