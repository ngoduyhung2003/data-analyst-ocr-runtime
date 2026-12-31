"""Isolated Fresh Cutover Evidence Producer & Pre-Registration Gate R02.1 (`generate_cutover_evidence.py`).

Remediation R02.1 (closes WORKSPACE_LEGACY_HALT_PRESENT without weakening safety):
- Distinguishes the authoritative protective legacy fixture HALT
  (`{"fixture_marker": "DISPOSABLE_SYNTHETIC_FIXTURE", "reason": "REVIEW_REQUIRED_NO_RETRY"}`)
  from active operational HALTs or unknown/altered HALT files (which ALWAYS fail closed).
- Reuses unmodified R05.1 `cutover_lock_gate.dual_lease()` to verify both canonical physical locks
  (`state/AB7_slot_recycle.lock` and `state/AB74_runtime_service/watch.lock`) exist, are non-symlink
  regular files with >=1 byte, and are FREE (non-busy) without mutating them.
- Provides `verify_pre_registration_cutover_prerequisites()` (`--pre-registration-check`) so all
  session-independent cutover prerequisites are enforced BEFORE canonical `RESERVED` registration.

Zero R04/R05.1 modifications, zero HALT/lock mutation, zero Permit issuance, zero network operations.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

DEFAULT_R05_1_CANDIDATE_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')
DEFAULT_WORKSPACE_DIR = Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A')
PINNED_R05_1_MANIFEST_SHA256 = 'bf46c4342760d984e79b43eac2f560cce5d7074be1f2bbf095a64598724db3da'
REQUIRED_LEGACY_HALT_DISPOSITION = 'EXPLICIT_OWNER_CUTOVER_APPROVED'
DEFAULT_MAX_CUTOVER_AGE_SECONDS = 600.0

PROTECTIVE_LEGACY_FIXTURE_HALT_CONTRACT = {
    'fixture_marker': 'DISPOSABLE_SYNTHETIC_FIXTURE',
    'reason': 'REVIEW_REQUIRED_NO_RETRY',
}

ACTIVE_SLOT_RELATIVE_PATHS = (
    'inbox/AB7-SLOT.task.json',
    'outbox/AB7-SLOT.result.json',
    'state/AB7_SLOT_TRANSPORT.started',
    'state/AB7_SLOT_DISPATCH.started',
    'state/AB7_SLOT_POST.started',
    'state/AB74V32_dispatch.json',
    'state/AB74V32_conversation.json',
    'state/AB74V32_stop.json',
)

if str(DEFAULT_R05_1_CANDIDATE_DIR) not in sys.path:
    sys.path.insert(0, str(DEFAULT_R05_1_CANDIDATE_DIR))

from cutover_lock_gate import dual_lease
from https_rehearsal import utc_text
from launch_operational_controller import (
    CANONICAL_TRUSTED_AUTHORITY_ROOT,
    verify_extracted_candidate_manifest,
)
from operational_authority import RuntimeCutoverEvidence
from plan_protocol import Invalid, match, need, timestamp
from provenance_anchor import ProvenanceAnchorError, verify_canonical_path


def _read_authority_record_ro(authority_db_path: Path) -> dict[str, Any]:
    uri = f'file:{authority_db_path.as_posix()}?mode=ro'
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        raise Invalid(f'AUTHORITY_DB_OPEN_FAILED:{type(exc).__name__}') from None
    try:
        conn.execute('PRAGMA query_only = ON;')
        row = conn.execute('SELECT record FROM meta WHERE id = 1;').fetchone()
    except sqlite3.Error as exc:
        raise Invalid(f'AUTHORITY_DB_READ_FAILED:{type(exc).__name__}') from None
    finally:
        conn.close()
    need(row is not None and bool(row[0]), 'AUTHORITY_RECORD_MISSING')
    raw = row[0].decode('utf-8') if isinstance(row[0], (bytes, bytearray)) else str(row[0])
    try:
        rec = json.loads(raw)
    except ValueError:
        raise Invalid('AUTHORITY_RECORD_INVALID_JSON') from None
    need(isinstance(rec, dict), 'AUTHORITY_RECORD_NOT_DICT')
    return rec


def _verify_workspace_quiescent_and_locks(
    workspace_path: Path,
    *,
    owner_cutover_approved: bool,
) -> dict[str, Any]:
    """Verify workspace quiescence, dual physical lock availability via `cutover_lock_gate.dual_lease()`,
    and protective legacy HALT contract (fail-closed on active operational, unknown, or altered HALTs).
    """
    ws = verify_canonical_path(workspace_path, must_exist=True, is_dir=True)

    # 1. Reject any active slot file or staging directory
    for rel in ACTIVE_SLOT_RELATIVE_PATHS:
        need(not (ws / rel).exists(), f'WORKSPACE_ACTIVE_SLOT_FILE_PRESENT:{rel}')
    loop_state = ws / 'state' / 'AB84_loop_service'
    if loop_state.exists():
        need(not (loop_state / 'staging').exists(), 'WORKSPACE_LEGACY_STAGING_PRESENT')

    # 2. Probe BOTH canonical physical locks via unmodified R05.1 `cutover_lock_gate.dual_lease`
    with dual_lease(ws, lambda: None) as recheck:
        recheck()

    # 3. Inspect legacy halt.json strictly (never whitelist blindly, never remove/mutate)
    halt_path = loop_state / 'halt.json'
    halt_status = 'ABSENT'
    halt_sha256: str | None = None
    if halt_path.exists() or halt_path.is_symlink():
        hp = verify_canonical_path(halt_path, must_exist=True, is_dir=False)
        raw_bytes = hp.read_bytes()
        halt_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        try:
            halt_obj = json.loads(raw_bytes.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            raise Invalid('WORKSPACE_HALT_INVALID_JSON') from None
        need(isinstance(halt_obj, dict), 'WORKSPACE_HALT_NOT_DICT')
        need(
            halt_obj == PROTECTIVE_LEGACY_FIXTURE_HALT_CONTRACT,
            'WORKSPACE_UNEXPECTED_OR_OPERATIONAL_HALT',
        )
        need(owner_cutover_approved is True, 'PROTECTIVE_HALT_REQUIRES_OWNER_CUTOVER_APPROVAL')
        halt_status = 'PROTECTIVE_LEGACY_FIXTURE_HALT_VERIFIED'

    return {
        'workspace_path': str(ws),
        'active_slots_empty': True,
        'staging_absent': True,
        'dual_locks_verified_free': True,
        'halt_status': halt_status,
        'halt_sha256': halt_sha256,
    }


def verify_pre_registration_cutover_prerequisites(
    *,
    expected_candidate_manifest_sha256: str,
    workspace_dir: Path | str = DEFAULT_WORKSPACE_DIR,
    candidate_dir: Path | str = DEFAULT_R05_1_CANDIDATE_DIR,
    owner_cutover_approved: bool = False,
) -> dict[str, Any]:
    """Verify all session-independent cutover prerequisites BEFORE canonical RESERVED registration
    so known prerequisite failures never consume a proposal or operational session.
    """
    need(owner_cutover_approved is True, 'OWNER_CUTOVER_APPROVAL_REQUIRED')
    cand_dir = verify_canonical_path(candidate_dir, must_exist=True, is_dir=True)
    verified_cand_sha = verify_extracted_candidate_manifest(cand_dir, expected_candidate_manifest_sha256)
    clg_path = verify_canonical_path(cand_dir / 'cutover_lock_gate.py', must_exist=True, is_dir=False)
    clg_sha = hashlib.sha256(clg_path.read_bytes()).hexdigest()
    ws_summary = _verify_workspace_quiescent_and_locks(
        Path(workspace_dir),
        owner_cutover_approved=owner_cutover_approved,
    )
    return {
        'status': 'PRE_REGISTRATION_CUTOVER_PREREQUISITES_PASS',
        'candidate_sha256': verified_cand_sha,
        'cutover_lock_gate_sha256': clg_sha,
        'workspace': ws_summary,
    }


def _load_and_cross_check_session(
    *,
    session_dir: Path | str,
    trusted_authority_root: Path | str,
    verified_cand_sha: str,
) -> tuple[Path, dict[str, Any], dict[str, Any], dict[str, Any]]:
    root_p = verify_canonical_path(trusted_authority_root, must_exist=True, is_dir=True)
    sdir = verify_canonical_path(session_dir, must_exist=True, is_dir=True)
    need(sdir.is_relative_to(root_p) and sdir != root_p, 'SESSION_DIR_OUTSIDE_TRUSTED_ROOT')

    meta_path = verify_canonical_path(sdir / 'session_bundle_meta.json', must_exist=True, is_dir=False)
    auth_db = verify_canonical_path(sdir / 'authority.db', must_exist=True, is_dir=False)
    try:
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
    except ValueError:
        raise Invalid('SESSION_BUNDLE_META_INVALID_JSON') from None
    need(isinstance(meta, dict) and isinstance(meta.get('manifest'), dict) and isinstance(meta.get('plan'), dict), 'SESSION_BUNDLE_META_SHAPE_INVALID')
    manifest = meta['manifest']
    plan = meta['plan']
    auth = _read_authority_record_ro(auth_db)

    need(manifest.get('session_id') == auth.get('session_id'), 'CUTOVER_SESSION_ID_MISMATCH')
    need(
        manifest.get('candidate_sha256') == auth.get('candidate_sha256') == plan.get('candidate_sha256') == verified_cand_sha,
        'CUTOVER_CANDIDATE_SHA256_MISMATCH',
    )
    need(manifest.get('plan_sha256') == auth.get('plan_sha256'), 'CUTOVER_PLAN_SHA256_MISMATCH')
    need(auth.get('status') == 'READY_NO_DISPATCH', f"CUTOVER_SESSION_NOT_READY_NO_DISPATCH:{auth.get('status')}")
    need(auth.get('permit') is None, 'CUTOVER_PERMIT_ALREADY_PRESENT')
    return sdir, manifest, plan, auth


def generate_cutover_evidence(
    *,
    session_dir: Path | str,
    expected_candidate_manifest_sha256: str,
    output_path: Path | str | None = None,
    candidate_dir: Path | str = DEFAULT_R05_1_CANDIDATE_DIR,
    trusted_authority_root: Path | str = CANONICAL_TRUSTED_AUTHORITY_ROOT,
    owner_cutover_approved: bool = False,
    verify_workspace_quiescence: bool = True,
    now_fn=utc_text,
) -> dict[str, Any]:
    need(owner_cutover_approved is True, 'OWNER_CUTOVER_APPROVAL_REQUIRED')

    cand_dir = verify_canonical_path(candidate_dir, must_exist=True, is_dir=True)
    verified_cand_sha = verify_extracted_candidate_manifest(cand_dir, expected_candidate_manifest_sha256)
    clg_path = verify_canonical_path(cand_dir / 'cutover_lock_gate.py', must_exist=True, is_dir=False)
    clg_sha = hashlib.sha256(clg_path.read_bytes()).hexdigest()

    sdir, manifest, plan, auth = _load_and_cross_check_session(
        session_dir=session_dir,
        trusted_authority_root=trusted_authority_root,
        verified_cand_sha=verified_cand_sha,
    )

    ws_summary = None
    if verify_workspace_quiescence:
        ws_summary = _verify_workspace_quiescent_and_locks(
            Path(manifest['workspace_path']),
            owner_cutover_approved=owner_cutover_approved,
        )

    now = now_fn()
    t_now = timestamp(now)
    t_created = timestamp(plan['created_at'])
    t_exp = timestamp(plan['expires_at'])
    need(t_created <= t_now and t_now < t_exp, 'CUTOVER_PLAN_EXPIRED_OR_CLOCK_INVALID')

    out_p = (sdir / 'cutover_evidence.json') if output_path is None else Path(output_path)
    need(out_p.is_absolute(), 'CUTOVER_OUTPUT_PATH_NOT_ABSOLUTE')
    need('..' not in out_p.parts and not out_p.is_symlink(), 'CUTOVER_OUTPUT_PATH_INVALID')
    if out_p.exists():
        raise Invalid('CUTOVER_EVIDENCE_ALREADY_EXISTS')
    parent_p = verify_canonical_path(out_p.parent, must_exist=True, is_dir=True)
    out_canonical = parent_p / out_p.name

    ce = RuntimeCutoverEvidence(
        session_id=str(auth['session_id']),
        candidate_sha256=verified_cand_sha,
        legacy_halt_disposition=REQUIRED_LEGACY_HALT_DISPOSITION,
        cutover_lock_gate_sha256=clg_sha,
        verified_at=now,
    )
    payload_bytes = (json.dumps(ce.__dict__, indent=2, sort_keys=True) + '\n').encode('utf-8')
    with out_canonical.open('xb') as fh:
        fh.write(payload_bytes)
        fh.flush()

    return {
        'status': 'CUTOVER_EVIDENCE_GENERATED',
        'output_path': str(out_canonical),
        'output_sha256': hashlib.sha256(payload_bytes).hexdigest(),
        'cutover_evidence': ce.__dict__,
        'workspace_check': ws_summary,
    }


def validate_cutover_evidence_file(
    cutover_path: Path | str,
    *,
    session_dir: Path | str,
    expected_candidate_manifest_sha256: str,
    candidate_dir: Path | str = DEFAULT_R05_1_CANDIDATE_DIR,
    trusted_authority_root: Path | str = CANONICAL_TRUSTED_AUTHORITY_ROOT,
    now_fn=utc_text,
    max_age_seconds: float = DEFAULT_MAX_CUTOVER_AGE_SECONDS,
) -> RuntimeCutoverEvidence:
    cand_dir = verify_canonical_path(candidate_dir, must_exist=True, is_dir=True)
    verified_cand_sha = verify_extracted_candidate_manifest(cand_dir, expected_candidate_manifest_sha256)
    clg_path = verify_canonical_path(cand_dir / 'cutover_lock_gate.py', must_exist=True, is_dir=False)
    expected_clg_sha = hashlib.sha256(clg_path.read_bytes()).hexdigest()

    _, manifest, plan, auth = _load_and_cross_check_session(
        session_dir=session_dir,
        trusted_authority_root=trusted_authority_root,
        verified_cand_sha=verified_cand_sha,
    )

    cp = verify_canonical_path(cutover_path, must_exist=True, is_dir=False)
    try:
        raw = json.loads(cp.read_text(encoding='utf-8'))
    except ValueError:
        raise Invalid('CUTOVER_EVIDENCE_INVALID_JSON') from None
    need(isinstance(raw, dict), 'CUTOVER_EVIDENCE_NOT_DICT')
    expected_keys = {'session_id', 'candidate_sha256', 'legacy_halt_disposition', 'cutover_lock_gate_sha256', 'verified_at'}
    need(set(raw.keys()) == expected_keys, 'CUTOVER_EVIDENCE_FIELDS_INVALID')

    ce = RuntimeCutoverEvidence(**raw)
    need(ce.session_id == auth['session_id'] == manifest['session_id'], 'CUTOVER_EVIDENCE_SESSION_MISMATCH')
    need(ce.candidate_sha256 == verified_cand_sha, 'CUTOVER_EVIDENCE_CANDIDATE_MISMATCH')
    need(ce.legacy_halt_disposition == REQUIRED_LEGACY_HALT_DISPOSITION, 'CUTOVER_LEGACY_HALT_DISPOSITION_INVALID')
    need(match(ce.cutover_lock_gate_sha256, r'[a-f0-9]{64}') and hmac.compare_digest(ce.cutover_lock_gate_sha256, expected_clg_sha), 'CUTOVER_LOCK_GATE_HASH_MISMATCH')

    now = now_fn()
    t_ver = timestamp(ce.verified_at)
    t_now = timestamp(now)
    t_created = timestamp(plan['created_at'])
    t_exp = timestamp(plan['expires_at'])
    need(t_ver <= t_now, 'CUTOVER_EVIDENCE_FUTURE_CLOCK')
    need(t_ver >= t_created, 'CUTOVER_EVIDENCE_BEFORE_PLAN_CREATED')
    need(t_now < t_exp and t_ver < t_exp, 'CUTOVER_EVIDENCE_PLAN_EXPIRED')
    need((t_now - t_ver).total_seconds() <= max_age_seconds, 'CUTOVER_EVIDENCE_STALE')
    return ce


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description='R02.1 Cutover Prerequisite Gate & Fresh RuntimeCutoverEvidence Producer.')
    p.add_argument('--pre-registration-check', action='store_true', help='Verify session-independent cutover prerequisites BEFORE canonical registration.')
    p.add_argument('--session-dir', default=None, help='Prepared R05.1 session directory (required unless --pre-registration-check).')
    p.add_argument('--expected-candidate-manifest-sha256', required=True, help='Independently pinned SHA-256 of R05.1 SHA256SUMS.txt.')
    p.add_argument('--confirm-owner-cutover-approved', action='store_true', help='Explicit Owner approval for legacy halt cutover disposition.')
    p.add_argument('--workspace-dir', default=str(DEFAULT_WORKSPACE_DIR))
    p.add_argument('--output-path', default=None)
    p.add_argument('--candidate-dir', default=str(DEFAULT_R05_1_CANDIDATE_DIR))
    p.add_argument('--trusted-authority-root', default=str(CANONICAL_TRUSTED_AUTHORITY_ROOT))
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.pre_registration_check:
            res = verify_pre_registration_cutover_prerequisites(
                expected_candidate_manifest_sha256=args.expected_candidate_manifest_sha256,
                workspace_dir=args.workspace_dir,
                candidate_dir=args.candidate_dir,
                owner_cutover_approved=bool(args.confirm_owner_cutover_approved),
            )
        else:
            need(bool(args.session_dir), 'SESSION_DIR_REQUIRED')
            res = generate_cutover_evidence(
                session_dir=args.session_dir,
                expected_candidate_manifest_sha256=args.expected_candidate_manifest_sha256,
                output_path=args.output_path,
                candidate_dir=args.candidate_dir,
                trusted_authority_root=args.trusted_authority_root,
                owner_cutover_approved=bool(args.confirm_owner_cutover_approved),
            )
    except (Invalid, ProvenanceAnchorError) as exc:
        print(f'CUTOVER_GEN_BLOCKED:{exc}', file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
