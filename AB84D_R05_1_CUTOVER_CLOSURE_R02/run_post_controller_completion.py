"""Isolated Post-Controller Completion Runner (`run_post_controller_completion.py`).

Executes the exact post-controller sequence using unmodified R05.1 modules:
1. Read-only `authority.db` verification (`status == 'COMPLETE'`, steps `A=RELEASED`, `B=RELEASED`).
2. Independently verified `TRUSTED_ANCHOR_PIN.json` + `PROVENANCE_ANCHOR.json`.
3. `ProvenanceStoreV3.reconcile_from_r04_authority()` (verifies all 4 archive files on disk).
4. `publish_r04_session_callback()` (Adapter R02.2.1 submit + readback + idempotent ACK + exclusive
   `<task_id>.callback.json` & LF `<task_id>.sha256` sidecar + independent SHA-256 verification).

Fails closed on any non-COMPLETE authority or reconciliation state before touching outbox files.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

DEFAULT_R05_1_CANDIDATE_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')

if str(DEFAULT_R05_1_CANDIDATE_DIR) not in sys.path:
    sys.path.insert(0, str(DEFAULT_R05_1_CANDIDATE_DIR))

from launch_operational_controller import (
    CANONICAL_TRUSTED_PIN_PATH,
    OWNER_APPROVED_TRUSTED_PIN_SHA256,
    load_and_verify_trusted_anchor_pin,
)
from plan_protocol import Invalid, need
from provenance_anchor import ProvenanceAnchorError, verify_canonical_path
from provenance_store_v3 import (
    ProvenanceDatabaseError,
    ProvenanceError,
    ProvenanceStoreV3,
    TrustedClock,
)
from publish_r04_session_callback import PublisherError, publish_r04_session_callback


def read_authority_completion_ro(authority_db_path: Path | str) -> dict[str, Any]:
    ap = verify_canonical_path(authority_db_path, must_exist=True, is_dir=False)
    uri = f'file:{ap.as_posix()}?mode=ro'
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
    auth = json.loads(raw)
    need(isinstance(auth, dict), 'AUTHORITY_RECORD_NOT_DICT')
    need(auth.get('status') == 'COMPLETE', f"AUTHORITY_NOT_COMPLETE:{auth.get('status')}")
    steps = auth.get('steps') or []
    need(
        len(steps) == 2 and [s.get('step') for s in steps] == ['A', 'B'] and [s.get('phase') for s in steps] == ['RELEASED', 'RELEASED'],
        'AUTHORITY_STEPS_NOT_RELEASED',
    )
    return auth


def run_post_controller_completion(
    *,
    session_dir: Path | str,
    proposal_task_id: str,
    callback_db_path: Path | str,
    outbox_dir: Path | str,
    trusted_pin_path: Path | str = CANONICAL_TRUSTED_PIN_PATH,
    expected_pin_sha256: str = OWNER_APPROVED_TRUSTED_PIN_SHA256,
    allow_onedrive_outbox: bool = False,
    trusted_clock: TrustedClock | None = None,
) -> dict[str, Any]:
    sdir = verify_canonical_path(session_dir, must_exist=True, is_dir=True)
    auth_db = verify_canonical_path(sdir / 'authority.db', must_exist=True, is_dir=False)

    # 1. Fail closed before any reconciliation or publication if authority.db is not COMPLETE
    auth = read_authority_completion_ro(auth_db)

    # 2. Verify independent Trusted Anchor Pin + PROVENANCE_ANCHOR.json
    pin = load_and_verify_trusted_anchor_pin(
        pin_path=Path(trusted_pin_path),
        expected_pin_sha256=expected_pin_sha256,
    )
    anchor_path = Path(pin['canonical_anchor_path'])
    expected_anchor_sha = str(pin['accepted_anchor_sha256'])
    canon_db_path = Path(pin['canonical_db_path'])

    # 3. Reconcile canonical Provenance Store V3 from R04 authority.db + 4 archive files
    v3_store = ProvenanceStoreV3(
        anchor_path,
        expected_anchor_sha256=expected_anchor_sha,
        trusted_clock=trusted_clock,
    )
    rec = v3_store.reconcile_from_r04_authority(proposal_task_id, auth_db)
    need(rec.get('state') == 'COMPLETE', f"PROVENANCE_RECONCILE_NOT_COMPLETE:{rec.get('state')}:{rec.get('reason')}")

    # 4. Publish callback envelope + LF .sha256 sidecar + independent verification
    pub = publish_r04_session_callback(
        authority_db_path=auth_db,
        anchor_path=anchor_path,
        expected_anchor_sha256=expected_anchor_sha,
        callback_db_path=callback_db_path,
        outbox_dir=outbox_dir,
        expected_canonical_db_path=canon_db_path,
        expected_task_id=proposal_task_id,
        trusted_clock=trusted_clock,
        offline_only=(not allow_onedrive_outbox),
    )

    return {
        'status': 'POST_CONTROLLER_COMPLETE_VERIFIED',
        'authority_status': auth['status'],
        'session_id': auth['session_id'],
        'task_id': proposal_task_id,
        'reconciliation': rec,
        'publication': pub,
    }


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description='Reconcile completed R05.1 session and publish verified callback pair.')
    p.add_argument('--session-dir', required=True)
    p.add_argument('--proposal-task-id', required=True)
    p.add_argument('--callback-db-path', required=True)
    p.add_argument('--outbox-dir', required=True)
    p.add_argument('--trusted-pin-path', default=str(CANONICAL_TRUSTED_PIN_PATH))
    p.add_argument('--expected-pin-sha256', default=OWNER_APPROVED_TRUSTED_PIN_SHA256)
    p.add_argument('--allow-onedrive-outbox', action='store_true', help='Explicitly allow OneDrive outbox path (default: offline-only).')
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        res = run_post_controller_completion(
            session_dir=args.session_dir,
            proposal_task_id=args.proposal_task_id,
            callback_db_path=args.callback_db_path,
            outbox_dir=args.outbox_dir,
            trusted_pin_path=args.trusted_pin_path,
            expected_pin_sha256=args.expected_pin_sha256,
            allow_onedrive_outbox=bool(args.allow_onedrive_outbox),
        )
    except (
        Invalid,
        ProvenanceAnchorError,
        ProvenanceDatabaseError,
        ProvenanceError,
        PublisherError,
    ) as exc:
        print(f'POST_CONTROLLER_BLOCKED:{exc}', file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
