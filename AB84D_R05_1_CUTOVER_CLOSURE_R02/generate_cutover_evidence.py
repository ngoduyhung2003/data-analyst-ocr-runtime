"""Isolated Fresh Cutover Evidence Producer & Validator (`generate_cutover_evidence.py`).

Derives `RuntimeCutoverEvidence` strictly from authoritative verified state:
- `session_id`: cross-checked between `session_bundle_meta.json` and `authority.db` (`mode=ro`, `READY_NO_DISPATCH`, `permit=None`).
- `candidate_sha256`: independently verified via R05.1 `verify_extracted_candidate_manifest()` (`SHA-256(SHA256SUMS.txt)`),
  cross-checked against `manifest['candidate_sha256']` and `authority.db`.
- `cutover_lock_gate_sha256`: computed directly from verified canonical `cutover_lock_gate.py` bytes in the R05.1 directory.
- `legacy_halt_disposition`: `'EXPLICIT_OWNER_CUTOVER_APPROVED'` only after explicit approval flag AND live workspace quiescence check.
- `verified_at`: fresh UTC timestamp bounded by `plan['created_at'] <= verified_at < plan['expires_at']`.

Zero R05.1 modifications, zero Permit issuance, zero network/AgentAPI/OneDrive operations.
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
PINNED_R05_1_MANIFEST_SHA256 = 'bf46c4342760d984e79b43eac2f560cce5d7074be1f2bbf095a64598724db3da'
REQUIRED_LEGACY_HALT_DISPOSITION = 'EXPLICIT_OWNER_CUTOVER_APPROVED'
DEFAULT_MAX_CUTOVER_AGE_SECONDS = 600.0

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


def _verify_workspace_quiescent(workspace_path: Path) -> None:
    ws = verify_canonical_path(workspace_path, must_exist=True, is_dir=True)
    for rel in ACTIVE_SLOT_RELATIVE_PATHS:
        need(not (ws / rel).exists(), f'WORKSPACE_ACTIVE_SLOT_FILE_PRESENT:{rel}')
    loop_state = ws / 'state' / 'AB84_loop_service'
    if loop_state.exists():
        need(not (loop_state / 'halt.json').exists(), 'WORKSPACE_LEGACY_HALT_PRESENT')
        need(not (loop_state / 'staging').exists(), 'WORKSPACE_LEGACY_STAGING_PRESENT')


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

    if verify_workspace_quiescence:
        _verify_workspace_quiescent(Path(manifest['workspace_path']))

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
    p = argparse.ArgumentParser(description='Generate fresh authoritative RuntimeCutoverEvidence JSON for an R05.1 session.')
    p.add_argument('--session-dir', required=True, help='Prepared R05.1 session directory inside trusted authority root.')
    p.add_argument('--expected-candidate-manifest-sha256', required=True, help='Independently pinned SHA-256 of R05.1 SHA256SUMS.txt.')
    p.add_argument('--confirm-owner-cutover-approved', action='store_true', help='Explicit Owner approval for legacy halt cutover disposition.')
    p.add_argument('--output-path', default=None, help='Optional explicit output path (default: <session_dir>/cutover_evidence.json).')
    p.add_argument('--candidate-dir', default=str(DEFAULT_R05_1_CANDIDATE_DIR))
    p.add_argument('--trusted-authority-root', default=str(CANONICAL_TRUSTED_AUTHORITY_ROOT))
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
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
