"""Isolated Proposal-Bound Session Preparation Adapter for R05.1 (`prepare_proposal_bound_r05_session.py`).

Closes the session preparation blocker identified in AB84D-R05-1-FINAL-LIVE-PREFLIGHT-R01:
- `prepare_operational_session.py` inside R05.1 uses `owner_review.make_plan()` random nonces/tags.
- This adapter reuses unmodified R05.1 modules directly to build a 256-bit proposal-bound R05.1
  session bundle (`authority.db`, `anchor.db`, `journal.db`, `session_bundle_meta.json`) BEFORE
  foreground Owner Permit issuance.
- Strictly read-only against canonical Provenance Store V3 (`mode=ro`, `PRAGMA query_only=ON`).
- Zero R05.1 modifications, zero Permit issuance, zero network/AgentAPI operations.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import uuid
from pathlib import Path
from typing import Any

DEFAULT_R05_1_CANDIDATE_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')
DEFAULT_WORKSPACE_DIR = Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A')
PINNED_R05_1_MANIFEST_SHA256 = 'bf46c4342760d984e79b43eac2f560cce5d7074be1f2bbf095a64598724db3da'

if str(DEFAULT_R05_1_CANDIDATE_DIR) not in sys.path:
    sys.path.insert(0, str(DEFAULT_R05_1_CANDIDATE_DIR))

from https_rehearsal import utc_text
from launch_operational_controller import (
    CANONICAL_TRUSTED_AUTHORITY_ROOT,
    CANONICAL_TRUSTED_PIN_PATH,
    OWNER_APPROVED_TRUSTED_PIN_SHA256,
    load_and_verify_trusted_anchor_pin,
    verify_extracted_candidate_manifest,
)
from live_plan_proposal import validate_proposal
from owner_review import make_plan
from plan_protocol import Invalid, need
from proposal_registry import ProposalError, parse_utc
from provenance_anchor import ProvenanceAnchorError, verify_canonical_path
from provenance_store_v3 import ProvenanceDatabaseError, _verify_schema_and_meta
from r04_live_permit_verifier import (
    R04PermitVerificationError,
    compute_proposal_plan_binding_256,
    verify_plan_binds_proposal,
)
import unified_live_candidate as ulc


def _read_reserved_proposal_ro(
    canon_db_path: Path,
    expected_db_uuid: str,
    proposal_task_id: str,
) -> dict[str, Any]:
    """Open canonical `provenance.db` strictly read-only (`mode=ro`, `PRAGMA query_only=ON`,
    single `BEGIN DEFERRED` snapshot), verify WAL + v3.0 schema + UUID, and return the
    exact `RESERVED` proposal row with zero prior admissions or handoffs.
    """
    uri = f'file:{canon_db_path.as_posix()}?mode=ro'
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
    except sqlite3.Error as exc:
        raise ProvenanceDatabaseError(f'PROVENANCE_DB_OPEN_FAILED:{type(exc).__name__}') from None
    try:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only = ON;')
        conn.execute('BEGIN DEFERRED;')
        jm_row = conn.execute('PRAGMA journal_mode;').fetchone()
        need(jm_row is not None and str(jm_row[0]).lower() == 'wal', 'PROVENANCE_DB_NOT_WAL')
        _verify_schema_and_meta(conn, expected_db_uuid, str(canon_db_path))

        row = conn.execute(
            'SELECT * FROM proposals WHERE task_id = ?;',
            (proposal_task_id,),
        ).fetchone()
        need(row is not None, 'PROPOSAL_NOT_FOUND_IN_PROVENANCE')
        prop = dict(row)
        need(prop.get('state') == 'RESERVED', 'PROPOSAL_NOT_RESERVED')

        adm_row = conn.execute(
            'SELECT id FROM admissions WHERE task_id = ? LIMIT 1;',
            (proposal_task_id,),
        ).fetchone()
        handoff_row = conn.execute(
            'SELECT id FROM handoff_sessions WHERE task_id = ? LIMIT 1;',
            (proposal_task_id,),
        ).fetchone()
        need(adm_row is None and handoff_row is None, 'PROPOSAL_ALREADY_ADMITTED_OR_HANDED_OFF')
        return prop
    except sqlite3.Error as exc:
        raise ProvenanceDatabaseError(f'PROVENANCE_DB_READ_FAILED:{type(exc).__name__}') from None
    finally:
        try:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
        except sqlite3.Error:
            pass
        conn.close()


def prepare_proposal_bound_session(
    *,
    session_dir: Path | str,
    proposal_task_id: str,
    expected_candidate_manifest_sha256: str,
    workspace_dir: Path | str = DEFAULT_WORKSPACE_DIR,
    candidate_dir: Path | str = DEFAULT_R05_1_CANDIDATE_DIR,
    trusted_authority_root: Path | str = CANONICAL_TRUSTED_AUTHORITY_ROOT,
    trusted_pin_path: Path | str = CANONICAL_TRUSTED_PIN_PATH,
    expected_pin_sha256: str = OWNER_APPROVED_TRUSTED_PIN_SHA256,
    now_fn=utc_text,
) -> dict[str, Any]:
    """Validate all trust anchors, candidate manifest, session path containment, and
    canonical `RESERVED` proposal read-only BEFORE exclusively creating a fresh R05.1
    session bundle bound to the proposal's full 256-bit cryptographic digest.
    """
    need(
        isinstance(proposal_task_id, str) and bool(proposal_task_id.strip()),
        'PROPOSAL_TASK_ID_INVALID',
    )
    proposal_task_id = proposal_task_id.strip()

    # 1. Verify extracted R05.1 candidate manifest against independently supplied SHA-256
    verified_cand_sha = verify_extracted_candidate_manifest(
        Path(candidate_dir),
        expected_candidate_manifest_sha256,
    )

    # 2. Verify trusted authority root exists and is canonical
    root_p = verify_canonical_path(trusted_authority_root, must_exist=True, is_dir=True)

    # 3. Validate target session_dir (must be new, absolute, no symlinks, no traversal, inside root)
    sdir_raw = Path(session_dir)
    need(sdir_raw.is_absolute(), 'SESSION_DIR_NOT_ABSOLUTE')
    need('..' not in sdir_raw.parts, 'SESSION_DIR_TRAVERSAL_FORBIDDEN')
    need(sdir_raw.name not in ('', '.', '..'), 'SESSION_DIR_NAME_INVALID')
    need(not sdir_raw.is_symlink(), 'SESSION_DIR_SYMLINK_FORBIDDEN')
    if sdir_raw.exists() or sdir_raw.is_symlink():
        raise Invalid('SESSION_ALREADY_EXISTS_NO_RETRY')

    parent_p = verify_canonical_path(sdir_raw.parent, must_exist=True, is_dir=True)
    need(parent_p.is_relative_to(root_p), 'SESSION_DIR_OUTSIDE_TRUSTED_ROOT')
    sdir = parent_p / sdir_raw.name
    if sdir.exists() or sdir.is_symlink():
        raise Invalid('SESSION_ALREADY_EXISTS_NO_RETRY')

    # 4. Verify workspace directory exists and is canonical
    ws = verify_canonical_path(workspace_dir, must_exist=True, is_dir=True)

    # 5. Verify trusted anchor pin + anchor file against Owner-approved SHA-256
    pin = load_and_verify_trusted_anchor_pin(
        pin_path=Path(trusted_pin_path),
        expected_pin_sha256=expected_pin_sha256,
    )
    canon_db_p = verify_canonical_path(pin['canonical_db_path'], must_exist=True, is_dir=False)

    # 6. Read registered RESERVED proposal strictly read-only
    prop = _read_reserved_proposal_ro(
        canon_db_p,
        str(pin['accepted_database_uuid']),
        proposal_task_id,
    )

    # 7. Validate proposal expiry
    now = now_fn()
    need(parse_utc(now) < parse_utc(str(prop['expires_at'])), 'PROPOSAL_EXPIRED')

    # 8. Build 256-bit proposal-bound R05.1 plan
    b256 = compute_proposal_plan_binding_256(
        str(prop['task_id']),
        str(prop['canonical_digest']),
        str(prop['payload_sha256']),
    )
    tag = b256[:16].upper()
    plan = make_plan(now, verified_cand_sha)
    plan['plan_id'] = f'AB84D-LIVE-{tag}'
    plan['steps'][0]['task_id'] = f'AB7-AB84D-LIVE-{tag}-A'
    plan['steps'][0]['nonce'] = b256[0:32]
    plan['steps'][1]['task_id'] = f'AB7-AB84D-LIVE-{tag}-B'
    plan['steps'][1]['nonce'] = b256[32:64]

    # 9. Validate with unmodified R05.1 live_plan_proposal & full 256-bit binding verifier
    val = validate_proposal(
        plan,
        now,
        reviewed_candidate_hash=verified_cand_sha,
        historical_identities=[],
    )
    verify_plan_binds_proposal(
        plan,
        proposal_task_id=str(prop['task_id']),
        proposal_canonical_digest=str(prop['canonical_digest']),
        expected_plan_sha256=val['plan_sha256'],
        proposal_payload_sha256=str(prop['payload_sha256']),
        require_full_256_binding=True,
    )

    # 10. Exclusively create session directory and initialize R05.1 session bundle
    sdir.mkdir(parents=False, exist_ok=False)
    db_path = sdir / 'authority.db'
    anchor_path = sdir / 'anchor.db'
    journal_path = sdir / 'journal.db'
    manifest = ulc.build_session_manifest(
        session_id=str(uuid.uuid4()),
        workspace_path=ws,
        authority_db_path=db_path,
        authority_db_uuid=str(uuid.uuid4()),
        plan=plan,
        candidate_sha256=verified_cand_sha,
        controller_role_id=str(uuid.uuid4()),
        watcher_role_id=str(uuid.uuid4()),
    )
    ulc.IndependentAnchor.create(anchor_path)
    ulc.AuthorityStore.initialize(manifest, plan, now, anchor=ulc.IndependentAnchor(anchor_path))
    ulc.AttemptJournal(journal_path, manifest['plan_sha256'], plan['expires_at'], create=True)
    (sdir / 'session_bundle_meta.json').write_text(
        json.dumps({'manifest': manifest, 'plan': plan}, indent=2, sort_keys=True),
        encoding='utf-8',
    )

    return {
        'status': 'READY_NO_DISPATCH',
        'permit': None,
        'live_authorized': False,
        'session_dir': str(sdir),
        'session_id': manifest['session_id'],
        'authority_db_uuid': manifest['authority_db_uuid'],
        'plan_id': plan['plan_id'],
        'plan_sha256': manifest['plan_sha256'],
        'proposal_task_id': str(prop['task_id']),
        'proposal_canonical_digest': str(prop['canonical_digest']),
        'proposal_payload_sha256': str(prop['payload_sha256']),
        'binding_256': b256,
        'candidate_sha256': verified_cand_sha,
        'created_at': plan['created_at'],
        'expires_at': plan['expires_at'],
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='Prepare a fresh, proposal-bound R05.1 session bundle (no Permit issuance).'
    )
    parser.add_argument('--session-dir', required=True, help='Absolute path for fresh session dir inside trusted root.')
    parser.add_argument('--proposal-task-id', required=True, help='Registered RESERVED proposal task_id in provenance.db.')
    parser.add_argument(
        '--expected-candidate-manifest-sha256',
        required=True,
        help='Independently pinned SHA-256 of extracted R05.1 SHA256SUMS.txt.',
    )
    parser.add_argument(
        '--workspace-dir',
        default=str(DEFAULT_WORKSPACE_DIR),
        help='Operational workspace directory path.',
    )
    parser.add_argument(
        '--candidate-dir',
        default=str(DEFAULT_R05_1_CANDIDATE_DIR),
        help='Extracted R05.1 candidate directory path.',
    )
    parser.add_argument(
        '--trusted-authority-root',
        default=str(CANONICAL_TRUSTED_AUTHORITY_ROOT),
        help='Independently trusted parent directory for operational session directories.',
    )
    parser.add_argument(
        '--trusted-pin-path',
        default=str(CANONICAL_TRUSTED_PIN_PATH),
        help='Path to TRUSTED_ANCHOR_PIN.json.',
    )
    parser.add_argument(
        '--expected-pin-sha256',
        default=OWNER_APPROVED_TRUSTED_PIN_SHA256,
        help='Owner-approved SHA-256 of TRUSTED_ANCHOR_PIN.json.',
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    try:
        result = prepare_proposal_bound_session(
            session_dir=args.session_dir,
            proposal_task_id=args.proposal_task_id,
            expected_candidate_manifest_sha256=args.expected_candidate_manifest_sha256,
            workspace_dir=args.workspace_dir,
            candidate_dir=args.candidate_dir,
            trusted_authority_root=args.trusted_authority_root,
            trusted_pin_path=args.trusted_pin_path,
            expected_pin_sha256=args.expected_pin_sha256,
        )
    except (
        Invalid,
        ProvenanceAnchorError,
        ProvenanceDatabaseError,
        R04PermitVerificationError,
        ProposalError,
    ) as exc:
        print(f'SESSION_PREP_BLOCKED:{exc}', file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
