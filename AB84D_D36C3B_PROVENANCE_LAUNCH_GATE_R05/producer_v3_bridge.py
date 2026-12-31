"""AB84D Producer-to-Provenance-V3 Thin Integration Adapter (`producer_v3_bridge.py`).

Closes the Producer-to-V3 Binding Gap without creating a second authoritative writer:
- Reuses existing verified validation contracts from `proposal_registry.py` and `admission_gate.py`.
- Writes authoritatively to `ProvenanceStoreV3` (`provenance.db`) via:
    1. `register_proposal()`
    2. `record_admission()`
    3. `reserve_handoff()`
- Enforces that durable provenance ALWAYS exists BEFORE synthetic execution begins;
  never fabricates or reconstructs missing provenance retroactively.
- Provides fail-closed crash/restart recovery at every transaction boundary with zero Worker re-execution.
- Preserves strict separation between synthetic test authorization (`OFFLINE_SYNTHETIC_MOCK_NOT_REAL_OWNER`)
  and real Owner verification / LIVE_BOUNDED Permit.
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any, Callable

from admission_gate import (
    MOCK_AUTH_ORIGIN,
    AdmissionError,
    OwnerAuthorityVerifier,
    SystemUtcClock,
    TrustedClock,
)
from proposal_registry import (
    ALLOWED_PROPOSAL_FIELDS,
    ORCH07_ISSUE_ID,
    ORCH07_ISSUE_NUMBER,
    ORCH07_TASK_ID,
    PROPOSAL_REPO_ID,
    ProposalError,
    canonical_digest,
    parse_utc,
    strict_json_loads,
)
from provenance_store_v3 import (
    MODE_R04_LIVE_BOUNDED,
    ProvenanceDatabaseError,
    ProvenanceError,
    ProvenanceStoreV3,
    read_provenance_readonly,
)
from r04_live_permit_verifier import R04LivePermitVerifier, R04PermitVerificationError


class ProducerBridgeError(ValueError):
    """Fail-closed validation, authorization, pre-execution provenance, or recovery error."""


def validate_proposal_payload(
    *,
    repository_id: int,
    issue_id: int,
    issue_number: int,
    body_bytes: bytes,
    now_utc: str,
) -> dict[str, Any]:
    """Reuse ProposalRegistry R02 strict JSON, schema, expiration, and ORCH07 identity checks."""
    if type(repository_id) is not int or repository_id != PROPOSAL_REPO_ID:
        raise ProducerBridgeError('REPOSITORY_ID_MISMATCH')
    if type(issue_id) is not int or issue_id <= 0 or type(issue_number) is not int or issue_number <= 0:
        raise ProducerBridgeError('ISSUE_IDENTITY_INVALID')

    try:
        obj = strict_json_loads(body_bytes)
    except ProposalError as exc:
        raise ProducerBridgeError(f'PROPOSAL_JSON_INVALID:{exc}') from None

    if not isinstance(obj, dict):
        raise ProducerBridgeError('PROPOSAL_NOT_DICT')
    if set(obj.keys()) != ALLOWED_PROPOSAL_FIELDS:
        raise ProducerBridgeError('PROPOSAL_FIELDS_INVALID')

    task_id = obj.get('task_id')
    if not isinstance(task_id, str) or not task_id.strip():
        raise ProducerBridgeError('PROPOSAL_TASK_ID_INVALID')
    if issue_id == ORCH07_ISSUE_ID or issue_number == ORCH07_ISSUE_NUMBER or task_id == ORCH07_TASK_ID:
        raise ProducerBridgeError('RESERVED_HISTORICAL_IDENTITY_CONFLICT')
    if obj.get('operation') != 'echo_ping':
        raise ProducerBridgeError('PROPOSAL_OPERATION_NOT_ALLOWED')
    if obj.get('synthetic') is not True:
        raise ProducerBridgeError('PROPOSAL_MUST_BE_SYNTHETIC')
    if obj.get('live_authorized') is not False or obj.get('dispatch_authorized') is not False:
        raise ProducerBridgeError('PROPOSAL_UNAUTHORIZED_FLAGS')

    try:
        now_dt = parse_utc(now_utc)
        exp_dt = parse_utc(obj['expires_at'])
    except ProposalError as exc:
        raise ProducerBridgeError(f'PROPOSAL_TIMESTAMP_INVALID:{exc}') from None
    if exp_dt <= now_dt:
        raise ProducerBridgeError('PROPOSAL_EXPIRED')

    return {
        'task_id': task_id,
        'repository_id': repository_id,
        'issue_id': issue_id,
        'issue_number': issue_number,
        'payload_sha256': hashlib.sha256(body_bytes).hexdigest(),
        'canonical_digest': canonical_digest(obj),
        'expires_at': obj['expires_at'],
    }


class ProducerV3Bridge:
    """Thin single-writer integration adapter binding Proposal -> Admission -> V3 Handoff
    directly to authoritative `ProvenanceStoreV3`.
    """

    def __init__(
        self,
        *,
        store: ProvenanceStoreV3,
        anchor_path: Path | str,
        expected_anchor_sha256: str,
        authority_verifier: OwnerAuthorityVerifier,
        trusted_clock: TrustedClock | None = None,
    ):
        self.store = store
        self.anchor_path = Path(anchor_path)
        self.expected_anchor_sha256 = expected_anchor_sha256
        self._verifier = authority_verifier
        self._clock: TrustedClock = trusted_clock if trusted_clock is not None else SystemUtcClock()

    def _read_table_row_ro(self, table: str, task_id: str) -> dict[str, Any] | None:
        uri = f'file:{self.store.db_path.as_posix()}?mode=ro'
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA query_only = ON;')
            row = conn.execute(f'SELECT * FROM {table} WHERE task_id = ?;', (task_id,)).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    # Stage 1: Proposal registration -> ProvenanceStoreV3.register_proposal()
    def register_proposal(
        self,
        *,
        repository_id: int,
        issue_id: int,
        issue_number: int,
        body_bytes: bytes,
    ) -> dict[str, Any]:
        now = self._clock.now_utc()
        validated = validate_proposal_payload(
            repository_id=repository_id,
            issue_id=issue_id,
            issue_number=issue_number,
            body_bytes=body_bytes,
            now_utc=now,
        )
        try:
            res = self.store.register_proposal(
                task_id=validated['task_id'],
                repository_id=validated['repository_id'],
                issue_id=validated['issue_id'],
                issue_number=validated['issue_number'],
                payload_sha256=validated['payload_sha256'],
                canonical_digest=validated['canonical_digest'],
                expires_at=validated['expires_at'],
            )
        except (ProvenanceError, ProvenanceDatabaseError) as exc:
            raise ProducerBridgeError(f'V3_REGISTER_PROPOSAL_FAILED:{exc}') from None
        return {**validated, **res}

    # Stage 2: Admission verification -> ProvenanceStoreV3.record_admission()
    def admit_proposal(
        self,
        *,
        task_id: str,
        permit_evidence: Any,
        _fault: str | None = None,
    ) -> dict[str, Any]:
        if permit_evidence is None:
            raise ProducerBridgeError('PERMIT_EVIDENCE_MISSING')
        prop = self._read_table_row_ro('proposals', task_id)
        if prop is None:
            raise ProducerBridgeError('PROPOSAL_NOT_FOUND_IN_V3')
        if prop['state'] != 'RESERVED':
            raise ProducerBridgeError(f"PROPOSAL_NOT_RESERVED:{prop['state']}")

        now = self._clock.now_utc()
        if parse_utc(prop['expires_at']) <= parse_utc(now):
            raise ProducerBridgeError('PROPOSAL_EXPIRED_AT_ADMISSION')

        # Reuse AdmissionGate R03 OwnerAuthorityVerifier contract
        try:
            verified = self._verifier.verify(
                permit_evidence,
                expected_repository_id=prop['repository_id'],
                expected_issue_id=prop['issue_id'],
                expected_task_id=prop['task_id'],
                expected_payload_sha256=prop['payload_sha256'],
                expected_canonical_digest=prop['canonical_digest'],
                now_utc=now,
            )
        except (AdmissionError, Exception) as exc:
            raise ProducerBridgeError(f'UNAUTHORIZED_ADMISSION_REJECTED:{exc}') from None

        auth_origin = str(getattr(verified, 'authorization_origin', '') or '')
        permit_id = str(getattr(verified, 'permit_id', '') or '')
        if not auth_origin or not permit_id:
            raise ProducerBridgeError('AUTHORIZATION_VERIFICATION_INCOMPLETE')
        # Never represent a synthetic receipt as real Owner verification or LIVE permission
        is_synthetic_auth = auth_origin == MOCK_AUTH_ORIGIN
        if is_synthetic_auth and (
            getattr(permit_evidence, 'live_authorized', False)
            or getattr(permit_evidence, 'dispatch_authorized', False)
        ):
            raise ProducerBridgeError('SYNTHETIC_AUTH_CANNOT_GRANT_LIVE_PERMISSION')

        try:
            adm = self.store.record_admission(
                proposal_id=int(prop['id']),
                task_id=task_id,
                permit_id=permit_id,
                authorization_origin=auth_origin,
                payload_sha256=prop['payload_sha256'],
                canonical_digest=prop['canonical_digest'],
                _fault=_fault,
            )
        except (ProvenanceError, ProvenanceDatabaseError) as exc:
            raise ProducerBridgeError(f'V3_RECORD_ADMISSION_FAILED:{exc}') from None
        return {
            **adm,
            'authorization_origin': auth_origin,
            'is_synthetic_authorization': is_synthetic_auth,
        }

    # Stage 2B (Real R04 LIVE_BOUNDED Permit contract): verify activated R04 authority.db
    # permit + plan-to-proposal binding (mode=ro) and persist admission + handoff BEFORE execution.
    def admit_and_reserve_with_r04_live_permit(
        self,
        *,
        task_id: str,
        authority_db_path: Path | str,
        permit_evidence: Any,
        plan_obj: Any,
        expected_session_id: str | None = None,
        expected_authority_db_uuid: str | None = None,
        expected_plan_sha256: str | None = None,
        expected_candidate_sha256: str | None = None,
        trusted_authority_db_root: Path | str | None = None,
        _fault_after_admission: bool = False,
    ) -> dict[str, Any]:
        """Bind an already-activated Runtime R04 LIVE_BOUNDED Permit + Proposal-bound R04 Plan
        to a registered V3 proposal and reserve its handoff in ProvenanceStoreV3 BEFORE execution.
        """
        prop = self._read_table_row_ro('proposals', task_id)
        if prop is None:
            raise ProducerBridgeError('PROPOSAL_NOT_FOUND_IN_V3')
        if prop['state'] != 'RESERVED':
            raise ProducerBridgeError(f"PROPOSAL_NOT_RESERVED:{prop['state']}")

        now = self._clock.now_utc()
        if parse_utc(prop['expires_at']) <= parse_utc(now):
            raise ProducerBridgeError('PROPOSAL_EXPIRED_AT_ADMISSION')

        verifier = R04LivePermitVerifier()
        try:
            verified = verifier.verify_activated_permit(
                authority_db_path=authority_db_path,
                permit_evidence=permit_evidence,
                plan_obj=plan_obj,
                proposal_task_id=prop['task_id'],
                proposal_canonical_digest=prop['canonical_digest'],
                expected_session_id=expected_session_id,
                expected_authority_db_uuid=expected_authority_db_uuid,
                expected_plan_sha256=expected_plan_sha256,
                expected_candidate_sha256=expected_candidate_sha256,
                trusted_authority_db_root=trusted_authority_db_root,
                now_utc=now,
            )
        except R04PermitVerificationError as exc:
            raise ProducerBridgeError(f'R04_LIVE_PERMIT_REJECTED:{exc}') from None

        try:
            adm = self.store.record_admission(
                proposal_id=int(prop['id']),
                task_id=task_id,
                permit_id=verified['permit_id'],
                authorization_origin=verified['authorization_origin'],
                payload_sha256=prop['payload_sha256'],
                canonical_digest=prop['canonical_digest'],
            )
        except (ProvenanceError, ProvenanceDatabaseError) as exc:
            raise ProducerBridgeError(f'V3_RECORD_ADMISSION_FAILED:{exc}') from None

        if _fault_after_admission:
            raise RuntimeError('INJECTED_CRASH_AFTER_R04_PERMIT_ADMISSION')

        handoff = self._reserve_handoff_verified(
            admission_id=int(adm['admission_id']),
            task_id=task_id,
            session_id=verified['session_id'],
            permit_id=verified['permit_id'],
            execution_mode=MODE_R04_LIVE_BOUNDED,
            plan_sha256=verified['plan_sha256'],
            candidate_sha256=verified['candidate_sha256'],
            authority_db_uuid=verified['authority_db_uuid'],
        )
        return {
            'task_id': task_id,
            'admission': adm,
            'handoff': handoff,
            'verified_permit': verified,
        }

    # PERMIT-V3-02: Revalidated handoff recovery after crash post-admission (zero binding substitution)
    def recover_handoff_from_r04_authority(
        self,
        *,
        task_id: str,
        authority_db_path: Path | str,
        permit_evidence: Any,
        plan_obj: Any,
        expected_session_id: str | None = None,
        expected_authority_db_uuid: str | None = None,
        expected_plan_sha256: str | None = None,
        expected_candidate_sha256: str | None = None,
        trusted_authority_db_root: Path | str | None = None,
    ) -> dict[str, Any]:
        """PERMIT-V3-02: Recover handoff reservation after crash post-admission by independently
        revalidating R04 authority.db + permit_evidence + plan_obj against persisted
        `admissions.permit_id` and `proposals.(task_id, canonical_digest)`.
        Rejects any caller-supplied substitution of session_id, plan_sha256, candidate_sha256,
        or authority_db_uuid.
        """
        prop = self._read_table_row_ro('proposals', task_id)
        adm = self._read_table_row_ro('admissions', task_id)
        if prop is None or adm is None:
            raise ProducerBridgeError('RECOVERY_ADMISSION_NOT_FOUND_IN_V3')
        if adm['state'] != 'ADMITTED':
            raise ProducerBridgeError(f"RECOVERY_ADMISSION_NOT_ADMITTED:{adm['state']}")

        now = self._clock.now_utc()
        verifier = R04LivePermitVerifier()
        try:
            verified = verifier.verify_activated_permit(
                authority_db_path=authority_db_path,
                permit_evidence=permit_evidence,
                plan_obj=plan_obj,
                proposal_task_id=prop['task_id'],
                proposal_canonical_digest=prop['canonical_digest'],
                expected_permit_id=adm['permit_id'],
                expected_session_id=expected_session_id,
                expected_authority_db_uuid=expected_authority_db_uuid,
                expected_plan_sha256=expected_plan_sha256,
                expected_candidate_sha256=expected_candidate_sha256,
                trusted_authority_db_root=trusted_authority_db_root,
                now_utc=now,
            )
        except R04PermitVerificationError as exc:
            raise ProducerBridgeError(f'R04_RECOVERY_BINDING_SUBSTITUTION_REJECTED:{exc}') from None

        return self._reserve_handoff_verified(
            admission_id=int(adm['id']),
            task_id=task_id,
            session_id=verified['session_id'],
            permit_id=adm['permit_id'],
            execution_mode=MODE_R04_LIVE_BOUNDED,
            plan_sha256=verified['plan_sha256'],
            candidate_sha256=verified['candidate_sha256'],
            authority_db_uuid=verified['authority_db_uuid'],
        )

    def _reserve_handoff_verified(
        self,
        *,
        admission_id: int,
        task_id: str,
        session_id: str,
        permit_id: str,
        execution_mode: str,
        plan_sha256: str,
        candidate_sha256: str,
        authority_db_uuid: str,
    ) -> dict[str, Any]:
        try:
            return self.store.reserve_handoff(
                admission_id=admission_id,
                task_id=task_id,
                session_id=session_id,
                permit_id=permit_id,
                execution_mode=execution_mode,
                plan_sha256=plan_sha256,
                candidate_sha256=candidate_sha256,
                authority_db_uuid=authority_db_uuid,
            )
        except (ProvenanceError, ProvenanceDatabaseError) as exc:
            raise ProducerBridgeError(f'V3_RESERVE_HANDOFF_FAILED:{exc}') from None

    # Stage 3: Raw reserve_handoff is forbidden for R04_AUTHORITY_DB_LIVE_BOUNDED admissions
    # (enforces PERMIT-V3-02: recovery MUST go through recover_handoff_from_r04_authority).
    def reserve_handoff(
        self,
        *,
        task_id: str,
        session_id: str,
        permit_id: str,
        execution_mode: str,
        plan_sha256: str,
        candidate_sha256: str,
        authority_db_uuid: str,
    ) -> dict[str, Any]:
        adm = self._read_table_row_ro('admissions', task_id)
        if adm is None:
            raise ProducerBridgeError('ADMISSION_NOT_FOUND_IN_V3')
        if adm['authorization_origin'] == 'R04_AUTHORITY_DB_LIVE_BOUNDED':
            raise ProducerBridgeError('RAW_RESERVE_HANDOFF_FORBIDDEN_FOR_R04_LIVE_USE_RECOVER_FROM_AUTHORITY')
        if adm['state'] != 'ADMITTED':
            raise ProducerBridgeError(f"ADMISSION_NOT_ADMITTED:{adm['state']}")
        if adm['permit_id'] != permit_id:
            raise ProducerBridgeError('HANDOFF_PERMIT_MISMATCH')
        return self._reserve_handoff_verified(
            admission_id=int(adm['id']),
            task_id=task_id,
            session_id=session_id,
            permit_id=permit_id,
            execution_mode=execution_mode,
            plan_sha256=plan_sha256,
            candidate_sha256=candidate_sha256,
            authority_db_uuid=authority_db_uuid,
        )

    # Stage 4: Pre-execution Provenance Gate + Synthetic Execution + V3 Reconciliation
    def execute_and_reconcile_synthetic(
        self,
        *,
        task_id: str,
        expected_session_id: str,
        synthetic_runner_fn: Callable[[dict[str, Any]], Path],
        _fault: str | None = None,
    ) -> dict[str, Any]:
        """Enforce that durable V3 provenance exists BEFORE synthetic execution begins.
        Never reconstructs or fabricates provenance after execution; never re-executes on recovery.
        """
        try:
            pre_prov = read_provenance_readonly(
                self.anchor_path,
                expected_anchor_sha256=self.expected_anchor_sha256,
                task_id=task_id,
                expected_canonical_db_path=self.store.db_path,
            )
        except Exception as exc:
            raise ProducerBridgeError(f'PRE_EXECUTION_PROVENANCE_MISSING_OR_INVALID:{exc}') from None

        h = pre_prov['handoff']
        if h['state'] != 'HANDOFF_RESERVED':
            raise ProducerBridgeError(f"PRE_EXECUTION_HANDOFF_NOT_RESERVED:{h['state']}")
        if h['session_id'] != expected_session_id:
            raise ProducerBridgeError('PRE_EXECUTION_SESSION_MISMATCH')

        # Transition HANDOFF_RESERVED -> EXECUTING before invoking synthetic fixture
        self.store.mark_executing(task_id, expected_session_id)
        if _fault == 'CRASH_AFTER_MARK_EXECUTING_BEFORE_RUNNER':
            raise RuntimeError('INJECTED_CRASH_AFTER_MARK_EXECUTING_BEFORE_RUNNER')

        authority_db_path = synthetic_runner_fn(h)

        if _fault == 'CRASH_AFTER_RUNNER_BEFORE_RECONCILE':
            raise RuntimeError('INJECTED_CRASH_AFTER_RUNNER_BEFORE_RECONCILE')

        rec = self.store.reconcile_from_r04_authority(task_id, authority_db_path)
        return {
            'task_id': task_id,
            'session_id': expected_session_id,
            'authority_db_path': str(authority_db_path),
            'reconciliation': rec,
            'pre_execution_provenance_verified': True,
        }

    # Stage 5: Crash/Restart Recovery (ZERO Worker re-execution)
    def recover_without_reexecution(
        self,
        *,
        task_id: str,
        authority_db_path: Path | str | None,
    ) -> dict[str, Any]:
        """Fail-closed recovery for a handoff interrupted after HANDOFF_RESERVED or EXECUTING.
        NEVER invokes any Worker or Controller; only reconciles from authoritative `authority.db`
        if present, or transitions to `UNCERTAIN` fail-closed.
        """
        h = self._read_table_row_ro('handoff_sessions', task_id)
        if h is None:
            raise ProducerBridgeError('RECOVERY_HANDOFF_NOT_FOUND')
        if h['state'] == 'COMPLETE':
            return {'task_id': task_id, 'state': 'COMPLETE', 'worker_reexecuted': False, 'idempotent': True}
        if h['state'] in ('HALTED', 'UNCERTAIN'):
            return {'task_id': task_id, 'state': h['state'], 'worker_reexecuted': False, 'idempotent': True}

        if authority_db_path is None or not Path(authority_db_path).is_file():
            self.store.mark_terminal(task_id, 'UNCERTAIN', 'RECOVERY_AUTHORITY_DB_MISSING_NO_RETRY')
            return {'task_id': task_id, 'state': 'UNCERTAIN', 'worker_reexecuted': False, 'idempotent': False}

        rec = self.store.reconcile_from_r04_authority(task_id, authority_db_path)
        return {
            'task_id': task_id,
            'state': rec['state'],
            'reason': rec.get('reason'),
            'worker_reexecuted': False,
            'idempotent': rec.get('idempotent_replay', False),
        }
