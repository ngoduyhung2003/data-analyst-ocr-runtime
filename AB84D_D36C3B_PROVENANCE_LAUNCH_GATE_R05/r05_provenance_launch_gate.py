"""AB84D R05 Mandatory Pre-Execution Provenance Launch Gate (`r05_provenance_launch_gate.py`).

Enforces durable canonical Provenance Store V3 admission + handoff reservation + readback
inside `final_runtime_entrypoints.py:run_operational_controller()` right after
`issue_independent_live_permit()` and BEFORE `UnifiedController.begin_step('A')`.

Hard guarantees:
- Mandatory `trusted_authority_db_root` (cannot be None).
- Independently pinned `expected_anchor_sha256` (never derived from adjacent Anchor file).
- Distinct R05 candidate SHA-256 (explicitly rejects R04 candidate SHA-256).
- Full 256-bit proposal-to-plan binding (`steps[0].nonce + steps[1].nonce == SHA-256(...)`).
- No operational bypass flag, no legacy fallback, no verification-only receipt, no synthetic verifier.
- Re-checks `AuthorityStore.check_in_session_gate(now)` right before returning `R05LaunchGateProof`
  so Permit expiry or authority state change during gate processing fails closed.
"""
from __future__ import annotations

import hmac
import secrets
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plan_protocol import Invalid, need
from provenance_anchor import HEX64_RE, ProvenanceAnchorError, verify_canonical_path
from provenance_store_v3 import (
    MODE_R04_LIVE_BOUNDED,
    ProvenanceDatabaseError,
    ProvenanceError,
    ProvenanceStoreV3,
    read_provenance_readonly,
)
from r04_live_permit_verifier import (
    R04LivePermitVerifier,
    R04PermitVerificationError,
    verify_plan_binds_proposal,
)

# Historical immutable R04 candidate archive SHA-256 (explicitly rejected for R05 execution)
FORBIDDEN_R04_CANDIDATE_SHA256 = 'a146d401c1c580e1efb8cadaa2512375b6b18cb73bfc7cd412c84eac29f06151'
_SEAL_KEY = secrets.token_bytes(32)


@dataclass(frozen=True)
class R05ProvenanceLaunchGateConfig:
    proposal_task_id: str
    provenance_anchor_path: Path
    expected_anchor_sha256: str
    expected_canonical_db_path: Path
    trusted_authority_db_root: Path
    expected_r05_candidate_sha256: str


@dataclass(frozen=True)
class R05LaunchGateProof:
    task_id: str
    session_id: str
    authority_db_uuid: str
    plan_sha256: str
    candidate_sha256: str
    permit_id: str
    provenance_db_uuid: str
    anchor_sha256: str
    handoff_seq: int
    seal_token: str


def _seal_proof(task_id: str, session_id: str, db_uuid: str, plan_sha: str, permit_id: str) -> str:
    msg = f'{task_id}|{session_id}|{db_uuid}|{plan_sha}|{permit_id}'.encode('utf-8')
    return hmac.new(_SEAL_KEY, msg, 'sha256').hexdigest()


def verify_launch_gate_proof(proof: Any, *, snap: dict[str, Any]) -> None:
    """Called inside `UnifiedController.begin_step()` for every LIVE_BOUNDED dispatch
    to ensure no operational entrypoint can bypass `enforce_r05_provenance_launch_gate()`.
    """
    need(isinstance(proof, R05LaunchGateProof), 'R05_PROVENANCE_GATE_REQUIRED_FOR_LIVE_DISPATCH')
    permit = snap.get('permit') or {}
    need(proof.session_id == snap.get('session_id'), 'R05_GATE_PROOF_SESSION_MISMATCH')
    need(proof.authority_db_uuid == snap.get('db_uuid'), 'R05_GATE_PROOF_DB_UUID_MISMATCH')
    need(proof.plan_sha256 == snap.get('plan_sha256'), 'R05_GATE_PROOF_PLAN_MISMATCH')
    need(proof.candidate_sha256 == snap.get('candidate_sha256'), 'R05_GATE_PROOF_CANDIDATE_MISMATCH')
    need(proof.permit_id == permit.get('permit_id'), 'R05_GATE_PROOF_PERMIT_MISMATCH')
    expected = _seal_proof(
        proof.task_id, proof.session_id, proof.authority_db_uuid, proof.plan_sha256, proof.permit_id
    )
    need(hmac.compare_digest(proof.seal_token, expected), 'R05_GATE_PROOF_SEAL_INVALID')


def _read_v3_row_ro(db_path: Path, table: str, task_id: str) -> dict[str, Any] | None:
    conn = sqlite3.connect(f'file:{db_path.as_posix()}?mode=ro', uri=True, timeout=5.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only = ON;')
        row = conn.execute(f'SELECT * FROM {table} WHERE task_id = ?;', (task_id,)).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def enforce_r05_provenance_launch_gate(
    *,
    config: Any,
    authority_store: Any,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    permit: dict[str, Any],
    now_fn,
    _fault: str | None = None,
) -> R05LaunchGateProof:
    """Mandatory pre-execution gate between `issue_independent_live_permit()` and
    `controller.begin_step('A')`. Fails closed on any mismatch, missing provenance,
    expired/future/consumed Permit, invalid Anchor pin, untrusted authority DB root,
    or authority state change during gate processing.
    """
    need(isinstance(config, R05ProvenanceLaunchGateConfig), 'R05_PROVENANCE_GATE_CONFIG_REQUIRED')
    need(isinstance(config.proposal_task_id, str) and bool(config.proposal_task_id.strip()), 'R05_PROPOSAL_TASK_ID_REQUIRED')
    need(isinstance(config.expected_anchor_sha256, str) and bool(HEX64_RE.fullmatch(config.expected_anchor_sha256)), 'R05_PINNED_ANCHOR_SHA256_REQUIRED')
    need(isinstance(config.expected_r05_candidate_sha256, str) and bool(HEX64_RE.fullmatch(config.expected_r05_candidate_sha256)), 'R05_CANDIDATE_SHA256_REQUIRED')
    need(config.trusted_authority_db_root is not None, 'R05_TRUSTED_AUTHORITY_DB_ROOT_REQUIRED')

    # Never authorize R05 with R04 candidate hash or mismatched candidate hash
    need(config.expected_r05_candidate_sha256 != FORBIDDEN_R04_CANDIDATE_SHA256, 'R04_CANDIDATE_HASH_FORBIDDEN_FOR_R05')
    need(manifest.get('candidate_sha256') == config.expected_r05_candidate_sha256, 'R05_MANIFEST_CANDIDATE_SHA256_MISMATCH')
    need(plan.get('candidate_sha256') == config.expected_r05_candidate_sha256, 'R05_PLAN_CANDIDATE_SHA256_MISMATCH')

    try:
        trusted_root = verify_canonical_path(config.trusted_authority_db_root, must_exist=True, is_dir=True)
        anchor_p = verify_canonical_path(config.provenance_anchor_path, must_exist=True, is_dir=False)
        canon_db_p = verify_canonical_path(config.expected_canonical_db_path, must_exist=True, is_dir=False)
    except ProvenanceAnchorError as exc:
        raise Invalid(f'R05_GATE_CANONICAL_PATH_INVALID:{exc}') from None

    # Open authoritative ProvenanceStoreV3 using independently pinned Anchor SHA-256
    try:
        v3_store = ProvenanceStoreV3(anchor_p, expected_anchor_sha256=config.expected_anchor_sha256)
    except (ProvenanceAnchorError, ProvenanceDatabaseError, ProvenanceError) as exc:
        raise Invalid(f'R05_GATE_PROVENANCE_STORE_INVALID:{exc}') from None

    if str(v3_store.db_path).lower() != str(canon_db_p).lower():
        raise Invalid('R05_GATE_CANONICAL_DB_PATH_MISMATCH')

    task_id = config.proposal_task_id
    prop = _read_v3_row_ro(canon_db_p, 'proposals', task_id)
    need(prop is not None, 'R05_GATE_PROPOSAL_NOT_REGISTERED')
    adm_existing = _read_v3_row_ro(canon_db_p, 'admissions', task_id)
    h_existing = _read_v3_row_ro(canon_db_p, 'handoff_sessions', task_id)

    # Reject any already-executing, completed, halted, or uncertain handoff (zero duplicate dispatch)
    if h_existing is not None:
        if h_existing['state'] != 'HANDOFF_RESERVED':
            raise Invalid(f"R05_GATE_HANDOFF_NOT_ELIGIBLE:{h_existing['state']}")

    # Verify activated R04 Permit + full 256-bit proposal-to-plan binding + trusted_authority_db_root
    now = now_fn()
    verifier = R04LivePermitVerifier()
    try:
        verified = verifier.verify_activated_permit(
            authority_db_path=manifest['authority_db_path'],
            permit_evidence=permit,
            plan_obj=plan,
            proposal_task_id=prop['task_id'],
            proposal_canonical_digest=prop['canonical_digest'],
            proposal_payload_sha256=prop['payload_sha256'],
            require_full_256_binding=True,
            expected_session_id=manifest['session_id'],
            expected_authority_db_uuid=manifest['authority_db_uuid'],
            expected_plan_sha256=manifest['plan_sha256'],
            expected_candidate_sha256=config.expected_r05_candidate_sha256,
            expected_permit_id=adm_existing['permit_id'] if adm_existing is not None else None,
            trusted_authority_db_root=trusted_root,
            now_utc=now,
        )
    except R04PermitVerificationError as exc:
        raise Invalid(f'R05_GATE_PERMIT_VERIFICATION_FAILED:{exc}') from None

    if _fault == 'CRASH_AFTER_PERMIT_BEFORE_ADMISSION':
        raise RuntimeError('INJECTED_CRASH_AFTER_PERMIT_BEFORE_ADMISSION')

    # Stage 1: Persist canonical V3 admission (or verify existing ADMITTED row on recovery)
    if adm_existing is None:
        need(prop['state'] == 'RESERVED', f"R05_GATE_PROPOSAL_NOT_RESERVED:{prop['state']}")
        try:
            adm = v3_store.record_admission(
                proposal_id=int(prop['id']),
                task_id=task_id,
                permit_id=verified['permit_id'],
                authorization_origin=verified['authorization_origin'],
                payload_sha256=prop['payload_sha256'],
                canonical_digest=prop['canonical_digest'],
            )
            adm_id = int(adm['admission_id'])
        except (ProvenanceError, ProvenanceDatabaseError) as exc:
            raise Invalid(f'R05_GATE_ADMISSION_PERSIST_FAILED:{exc}') from None
    else:
        need(adm_existing['state'] in ('ADMITTED', 'HANDOFF_RESERVED'), f"R05_GATE_ADMISSION_STATE_INVALID:{adm_existing['state']}")
        need(adm_existing['permit_id'] == verified['permit_id'], 'R05_GATE_RECOVERY_PERMIT_MISMATCH')
        adm_id = int(adm_existing['id'])

    if _fault == 'CRASH_AFTER_ADMISSION_BEFORE_HANDOFF':
        raise RuntimeError('INJECTED_CRASH_AFTER_ADMISSION_BEFORE_HANDOFF')

    # Stage 2: Persist canonical V3 handoff reservation (or verify existing HANDOFF_RESERVED row on recovery)
    if h_existing is None:
        try:
            v3_store.reserve_handoff(
                admission_id=adm_id,
                task_id=task_id,
                session_id=verified['session_id'],
                permit_id=verified['permit_id'],
                execution_mode=MODE_R04_LIVE_BOUNDED,
                plan_sha256=verified['plan_sha256'],
                candidate_sha256=verified['candidate_sha256'],
                authority_db_uuid=verified['authority_db_uuid'],
            )
        except (ProvenanceError, ProvenanceDatabaseError) as exc:
            raise Invalid(f'R05_GATE_HANDOFF_RESERVE_FAILED:{exc}') from None

    if _fault == 'CRASH_AFTER_HANDOFF_BEFORE_DISPATCH':
        raise RuntimeError('INJECTED_CRASH_AFTER_HANDOFF_BEFORE_DISPATCH')

    # Stage 3: Independent durable readback from ProvenanceStoreV3 (mode=ro, PRAGMA query_only=ON)
    try:
        rb = read_provenance_readonly(
            anchor_p,
            expected_anchor_sha256=config.expected_anchor_sha256,
            task_id=task_id,
            expected_canonical_db_path=canon_db_p,
        )
    except (ProvenanceAnchorError, ProvenanceDatabaseError, ProvenanceError) as exc:
        raise Invalid(f'R05_GATE_READBACK_FAILED:{exc}') from None

    need(rb['proposal']['state'] == 'ADMITTED', 'R05_GATE_READBACK_PROPOSAL_STATE')
    need(rb['admission']['state'] == 'HANDOFF_RESERVED', 'R05_GATE_READBACK_ADMISSION_STATE')
    need(rb['handoff']['state'] == 'HANDOFF_RESERVED', 'R05_GATE_READBACK_HANDOFF_STATE')
    need(rb['admission']['permit_id'] == rb['handoff']['permit_id'] == verified['permit_id'], 'R05_GATE_READBACK_PERMIT_MISMATCH')
    need(rb['handoff']['session_id'] == verified['session_id'], 'R05_GATE_READBACK_SESSION_MISMATCH')
    need(rb['handoff']['plan_sha256'] == verified['plan_sha256'], 'R05_GATE_READBACK_PLAN_MISMATCH')
    need(rb['handoff']['candidate_sha256'] == verified['candidate_sha256'], 'R05_GATE_READBACK_CANDIDATE_MISMATCH')
    need(rb['handoff']['authority_db_uuid'] == verified['authority_db_uuid'], 'R05_GATE_READBACK_DB_UUID_MISMATCH')

    # Stage 4: Final pre-dispatch authority & expiry re-check (catches expiry/halt during gate processing)
    now_final = now_fn()
    snap_final = authority_store.check_in_session_gate(now_final)
    need(snap_final.get('status') == 'ACTIVE', f"R05_GATE_AUTHORITY_STATE_CHANGED:{snap_final.get('status')}")
    need(snap_final.get('active_reservation') is None, 'R05_GATE_ACTIVE_RESERVATION_CHANGED')
    need([s.get('phase') for s in (snap_final.get('steps') or [])] == ['NEW', 'NEW'], 'R05_GATE_STEPS_CHANGED')

    # Transition V3 handoff to EXECUTING right before returning the sealed proof
    try:
        v3_store.mark_executing(task_id, verified['session_id'])
    except (ProvenanceError, ProvenanceDatabaseError) as exc:
        raise Invalid(f'R05_GATE_MARK_EXECUTING_FAILED:{exc}') from None

    return R05LaunchGateProof(
        task_id=task_id,
        session_id=verified['session_id'],
        authority_db_uuid=verified['authority_db_uuid'],
        plan_sha256=verified['plan_sha256'],
        candidate_sha256=verified['candidate_sha256'],
        permit_id=verified['permit_id'],
        provenance_db_uuid=str(rb['provenance_db_uuid']),
        anchor_sha256=str(rb['anchor_sha256']),
        handoff_seq=int(rb['handoff']['id']),
        seal_token=_seal_proof(
            task_id,
            verified['session_id'],
            verified['authority_db_uuid'],
            verified['plan_sha256'],
            verified['permit_id'],
        ),
    )
