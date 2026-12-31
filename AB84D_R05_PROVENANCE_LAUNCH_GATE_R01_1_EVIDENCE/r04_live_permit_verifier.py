"""Thin R04 LIVE_BOUNDED Permit Verifier R01.1 (`r04_live_permit_verifier.py`).

Closes:
- PERMIT-V3-01: Authoritative cross-proposal binding via the exact R04 plan contract
  (`plan_id = AB84D-LIVE-<TAG16>`, `steps[0/1].task_id = AB7-AB84D-LIVE-<TAG16>-A/B`,
  where `<TAG16> = SHA-256(f'{proposal_task_id}:{proposal_canonical_digest}')[:16].upper()`,
  and `digest(plan_obj) == authority.db.plan_sha256 == permit.plan_sha256`).
  Zero invented R04 Permit fields; zero R04 source modifications; zero V3 schema migrations.
- PERMIT-V3-03: Complete temporal contract:
  `issued_at <= confirmed_at <= now_utc < expires_at` (rejects future-issued, future-confirmed,
  exact expiry boundary `now_utc == expires_at`, and out-of-order timestamps).
- Additional R04 contract checks: repository name & ID (`1476547815`), distinct role UUIDs,
  operational ceilings, `ACTIVE` / `LIVE_PERMIT_ACTIVE` pre-dispatch lifecycle (`steps == NEW`),
  and optional trusted `authority.db` root containment.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from proposal_registry import ProposalError, parse_utc
from provenance_anchor import HEX64_RE, ProvenanceAnchorError, verify_canonical_path
from supervisor_callback_adapter import R04_LIVE_AUTH_ORIGIN

OPERATIONAL_REPO = 'ngoduyhung2003/ai-agent-bridge-queue'
OPERATIONAL_REPO_ID = 1476547815
PERMIT_ID_RE = re.compile(r'^PRM-[A-Z0-9]{12,32}$')
VALID_PRE_DISPATCH_STATUSES = frozenset({'ACTIVE', 'LIVE_PERMIT_ACTIVE'})

# Exact 16 fields from Runtime R04 `unified_live_candidate.py:166-170` (no invented fields)
R04_PERMIT_REQUIRED_FIELDS = frozenset({
    'mode', 'permit_id', 'plan_sha256', 'candidate_sha256', 'repository', 'repository_id',
    'authority_db_uuid', 'session_id', 'controller_role_id', 'watcher_role_id',
    'issued_at', 'confirmed_at', 'expires_at', 'ceilings', 'consent_proof_sha256', 'live_authorized',
})

# Exact Runtime R04 `unified_live_candidate.PROPOSED_CEILINGS`
R04_REAL_CEILINGS = {
    'max_echo': 2,
    'max_dispatch': 2,
    'max_get': 32,
    'max_issue_post': 2,
    'max_comment_post': 2,
    'max_uncertain_retry': 0,
    'max_duration_seconds': 7200,
}

MAX_OPERATIONAL_CEILINGS = {
    'github_get': 32,
    'issue_post': 2,
    'comment_post': 2,
    'agentapi_dispatch': 2,
}


class R04PermitVerificationError(ValueError):
    """Fail-closed error for R04 LIVE_BOUNDED Permit contract validation."""


def _canonical_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('utf-8')


def compute_proposal_plan_tag(proposal_task_id: str, proposal_canonical_digest: str) -> str:
    """Deterministic 16-char uppercase hex tag matching R04 `AB84D-LIVE-[A-Z0-9]{12,24}`
    (`live_plan_proposal.py:26,44`), cryptographically binding an R04 Plan to one exact
    registered Proposal `(task_id, canonical_digest)` without inventing unsupported fields.
    """
    if not isinstance(proposal_task_id, str) or not proposal_task_id.strip():
        raise R04PermitVerificationError('PROPOSAL_TASK_ID_INVALID')
    if not isinstance(proposal_canonical_digest, str) or not HEX64_RE.fullmatch(proposal_canonical_digest):
        raise R04PermitVerificationError('PROPOSAL_CANONICAL_DIGEST_INVALID')
    return hashlib.sha256(f'{proposal_task_id}:{proposal_canonical_digest}'.encode('utf-8')).hexdigest()[:16].upper()


def compute_r04_plan_sha256(plan_obj: dict[str, Any]) -> str:
    if not isinstance(plan_obj, dict):
        raise R04PermitVerificationError('R04_PLAN_NOT_DICT')
    return hashlib.sha256(_canonical_bytes(plan_obj)).hexdigest()


def compute_proposal_plan_binding_256(
    proposal_task_id: str,
    proposal_canonical_digest: str,
    proposal_payload_sha256: str,
) -> str:
    """Full 256-bit (64 lowercase hex) cryptographic binding for R05 Plans:
    - `steps[0]['nonce'] == binding_256[0:32]` (128 bits, matches R04 `[a-f0-9]{32}`)
    - `steps[1]['nonce'] == binding_256[32:64]` (128 bits, matches R04 `[a-f0-9]{32}`)
    - `plan_id == f'AB84D-LIVE-{binding_256[:16].upper()}'`
    - `steps[0/1]['task_id'] == f'AB7-AB84D-LIVE-{binding_256[:16].upper()}-A/B'`
    Zero invented fields; 100% compatible with unmodified `live_plan_proposal.validate_proposal()`.
    """
    if not isinstance(proposal_task_id, str) or not proposal_task_id.strip():
        raise R04PermitVerificationError('PROPOSAL_TASK_ID_INVALID')
    if not isinstance(proposal_canonical_digest, str) or not HEX64_RE.fullmatch(proposal_canonical_digest):
        raise R04PermitVerificationError('PROPOSAL_CANONICAL_DIGEST_INVALID')
    if not isinstance(proposal_payload_sha256, str) or not HEX64_RE.fullmatch(proposal_payload_sha256):
        raise R04PermitVerificationError('PROPOSAL_PAYLOAD_SHA256_INVALID')
    return hashlib.sha256(
        f'{proposal_task_id}:{proposal_canonical_digest}:{proposal_payload_sha256}'.encode('utf-8')
    ).hexdigest()


def verify_plan_binds_proposal(
    plan_obj: Any,
    *,
    proposal_task_id: str,
    proposal_canonical_digest: str,
    expected_plan_sha256: str,
    proposal_payload_sha256: str | None = None,
    require_full_256_binding: bool = False,
) -> str:
    """PERMIT-V3-01 / R05: Verify that the Owner-approved R04 Plan cryptographically binds
    registered Proposal -> `plan_sha256` -> activated R04 Permit.
    When `require_full_256_binding=True` (mandatory in R05 operational launch gate), enforces
    full 256-bit binding across `steps[0]['nonce'] + steps[1]['nonce']` + `plan_id` + `steps[*]['task_id']`.
    """
    if not isinstance(plan_obj, dict):
        raise R04PermitVerificationError('R04_PLAN_MISSING_OR_INVALID')
    actual_plan_sha = compute_r04_plan_sha256(plan_obj)
    if not hmac.compare_digest(actual_plan_sha, expected_plan_sha256):
        raise R04PermitVerificationError('R04_PLAN_DIGEST_MISMATCH')
    if plan_obj.get('repository') != OPERATIONAL_REPO or plan_obj.get('repository_id') != OPERATIONAL_REPO_ID:
        raise R04PermitVerificationError('R04_PLAN_REPOSITORY_MISMATCH')

    steps = plan_obj.get('steps')
    if not isinstance(steps, list) or len(steps) != 2:
        raise R04PermitVerificationError('R04_PLAN_STEPS_INVALID')

    if require_full_256_binding:
        if proposal_payload_sha256 is None:
            raise R04PermitVerificationError('PROPOSAL_PAYLOAD_SHA256_REQUIRED_FOR_256BIT_BINDING')
        b256 = compute_proposal_plan_binding_256(
            proposal_task_id, proposal_canonical_digest, proposal_payload_sha256
        )
        expected_tag = b256[:16].upper()
        n0 = steps[0].get('nonce') if isinstance(steps[0], dict) else None
        n1 = steps[1].get('nonce') if isinstance(steps[1], dict) else None
        if not isinstance(n0, str) or not isinstance(n1, str) or len(n0) != 32 or len(n1) != 32:
            raise R04PermitVerificationError('R05_PLAN_NONCE_FORMAT_INVALID')
        if n0 == n1:
            raise R04PermitVerificationError('R05_PLAN_NONCES_COLLIDE')
        if not hmac.compare_digest(n0 + n1, b256):
            raise R04PermitVerificationError('R05_PLAN_256BIT_PROPOSAL_BINDING_MISMATCH')
    else:
        expected_tag = compute_proposal_plan_tag(proposal_task_id, proposal_canonical_digest)

    expected_plan_id = f'AB84D-LIVE-{expected_tag}'
    if plan_obj.get('plan_id') != expected_plan_id:
        raise R04PermitVerificationError('R04_PLAN_PROPOSAL_BINDING_MISMATCH')

    for idx, letter in enumerate(('A', 'B')):
        s = steps[idx]
        if not isinstance(s, dict) or s.get('step') != letter:
            raise R04PermitVerificationError('R04_PLAN_STEPS_INVALID')
        if s.get('task_id') != f'AB7-AB84D-LIVE-{expected_tag}-{letter}':
            raise R04PermitVerificationError('R04_PLAN_STEP_PROPOSAL_BINDING_MISMATCH')
    return actual_plan_sha


def _validate_uuid(val: Any, err_code: str) -> str:
    if not isinstance(val, str) or not val.strip():
        raise R04PermitVerificationError(err_code)
    try:
        uuid.UUID(val)
    except Exception:
        raise R04PermitVerificationError(err_code) from None
    return val


def _validate_ceilings(ceilings: Any) -> None:
    if not isinstance(ceilings, dict):
        raise R04PermitVerificationError('R04_PERMIT_CEILINGS_INVALID')
    if 'max_get' in ceilings:
        for k, max_v in R04_REAL_CEILINGS.items():
            if k not in ceilings:
                raise R04PermitVerificationError(f'R04_PERMIT_CEILING_MISSING:{k}')
            v = ceilings[k]
            if k == 'max_uncertain_retry':
                if type(v) is not int or v != 0:
                    raise R04PermitVerificationError(f'R04_PERMIT_CEILING_EXCEEDED:{k}')
            elif type(v) is not int or v <= 0 or v > max_v:
                raise R04PermitVerificationError(f'R04_PERMIT_CEILING_EXCEEDED:{k}')
        return
    for k, max_v in MAX_OPERATIONAL_CEILINGS.items():
        if k not in ceilings:
            raise R04PermitVerificationError(f'R04_PERMIT_CEILING_MISSING:{k}')
        v = ceilings[k]
        if type(v) is not int or v <= 0 or v > max_v:
            raise R04PermitVerificationError(f'R04_PERMIT_CEILING_EXCEEDED:{k}')


class R04LivePermitVerifier:
    """Read-only verifier of an activated Runtime R04 LIVE_BOUNDED Permit + Plan binding."""

    def verify_activated_permit(
        self,
        *,
        authority_db_path: Path | str,
        permit_evidence: Any,
        plan_obj: Any,
        proposal_task_id: str,
        proposal_canonical_digest: str,
        proposal_payload_sha256: str | None = None,
        require_full_256_binding: bool = False,
        expected_session_id: str | None = None,
        expected_authority_db_uuid: str | None = None,
        expected_plan_sha256: str | None = None,
        expected_candidate_sha256: str | None = None,
        expected_permit_id: str | None = None,
        trusted_authority_db_root: Path | str | None = None,
        now_utc: str,
    ) -> dict[str, Any]:
        if not isinstance(permit_evidence, dict):
            raise R04PermitVerificationError('R04_PERMIT_MISSING')

        # Explicitly reject Owner Verification R01.2 verification-only receipts
        if (
            permit_evidence.get('consent_type') == 'OWNER_FOREGROUND_VERIFICATION_ONLY'
            or permit_evidence.get('verification_source') == 'WINDOWS_FOREGROUND_CONSOLE'
            or (isinstance(permit_evidence.get('scope'), dict) and permit_evidence['scope'].get('executable') is False)
        ):
            raise R04PermitVerificationError('VERIFICATION_ONLY_RECEIPT_FORBIDDEN')

        if permit_evidence.get('mode') != 'LIVE_BOUNDED':
            raise R04PermitVerificationError('LIVE_PERMIT_MODE_REQUIRED')
        if type(permit_evidence.get('live_authorized')) is not bool or permit_evidence.get('live_authorized') is not True:
            raise R04PermitVerificationError('LIVE_AUTHORIZED_FLAG_REQUIRED')

        try:
            auth_p = verify_canonical_path(authority_db_path, must_exist=True, is_dir=False)
            if trusted_authority_db_root is not None:
                root_p = verify_canonical_path(trusted_authority_db_root, must_exist=True, is_dir=True)
                if not auth_p.is_relative_to(root_p):
                    raise R04PermitVerificationError('R04_AUTHORITY_DB_OUTSIDE_TRUSTED_ROOT')
        except ProvenanceAnchorError as exc:
            raise R04PermitVerificationError(f'R04_AUTHORITY_DB_PATH_INVALID:{exc}') from None

        uri = f'file:{auth_p.as_posix()}?mode=ro'
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=5.0)
            try:
                conn.execute('PRAGMA query_only = ON;')
                row = conn.execute('SELECT record FROM meta WHERE id = 1;').fetchone()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise R04PermitVerificationError(f'R04_AUTHORITY_DB_READ_FAILED:{type(exc).__name__}') from None

        if row is None or not row[0]:
            raise R04PermitVerificationError('R04_AUTHORITY_RECORD_MISSING')
        raw = row[0].decode('utf-8') if isinstance(row[0], (bytes, bytearray)) else str(row[0])
        try:
            rec = json.loads(raw)
        except ValueError:
            raise R04PermitVerificationError('R04_AUTHORITY_RECORD_INVALID_JSON') from None
        if not isinstance(rec, dict):
            raise R04PermitVerificationError('R04_AUTHORITY_RECORD_NOT_DICT')

        # Pre-execution lifecycle state check: ACTIVE / LIVE_PERMIT_ACTIVE with zero dispatch/consumption
        status = rec.get('status')
        if status not in VALID_PRE_DISPATCH_STATUSES:
            raise R04PermitVerificationError(f'R04_AUTHORITY_STATUS_NOT_ACTIVE:{status}')
        if rec.get('active_reservation') is not None:
            raise R04PermitVerificationError('R04_ACTIVE_RESERVATION_PRESENT')

        steps = rec.get('steps') or []
        if len(steps) != 2 or [s.get('step') for s in steps] != ['A', 'B']:
            raise R04PermitVerificationError('R04_STEPS_STRUCTURE_INVALID')
        if [s.get('phase') for s in steps] != ['NEW', 'NEW']:
            raise R04PermitVerificationError('R04_PERMIT_ALREADY_CONSUMED_OR_DISPATCHED')

        auth_permit = rec.get('permit')
        if not isinstance(auth_permit, dict):
            raise R04PermitVerificationError('R04_AUTHORITY_PERMIT_MISSING')
        missing_fields = R04_PERMIT_REQUIRED_FIELDS - set(auth_permit.keys())
        if missing_fields:
            raise R04PermitVerificationError(f'R04_PERMIT_FIELDS_MISSING:{sorted(missing_fields)[0]}')

        # Caller-supplied permit_evidence MUST match authoritative authority.db permit byte-for-byte
        if not hmac.compare_digest(_canonical_bytes(permit_evidence), _canonical_bytes(auth_permit)):
            raise R04PermitVerificationError('R04_PERMIT_FORGED_OR_MISMATCHED')

        # Validate authoritative permit fields
        if auth_permit.get('mode') != 'LIVE_BOUNDED' or auth_permit.get('live_authorized') is not True:
            raise R04PermitVerificationError('R04_PERMIT_SCOPE_INVALID')
        permit_id = auth_permit.get('permit_id')
        if not isinstance(permit_id, str) or not PERMIT_ID_RE.fullmatch(permit_id):
            raise R04PermitVerificationError('R04_PERMIT_ID_INVALID')
        if auth_permit.get('repository') != OPERATIONAL_REPO or auth_permit.get('repository_id') != OPERATIONAL_REPO_ID:
            raise R04PermitVerificationError('R04_PERMIT_REPOSITORY_INVALID')
        ctrl_role = _validate_uuid(auth_permit.get('controller_role_id'), 'R04_PERMIT_ROLE_ID_INVALID')
        watch_role = _validate_uuid(auth_permit.get('watcher_role_id'), 'R04_PERMIT_ROLE_ID_INVALID')
        if ctrl_role == watch_role:
            raise R04PermitVerificationError('R04_PERMIT_ROLE_IDS_COLLIDE')
        _validate_ceilings(auth_permit.get('ceilings'))

        for k in ('plan_sha256', 'candidate_sha256', 'consent_proof_sha256'):
            val = auth_permit.get(k)
            if not isinstance(val, str) or not HEX64_RE.fullmatch(val):
                raise R04PermitVerificationError(f'R04_PERMIT_HASH_INVALID:{k}')

        # PERMIT-V3-03: Complete temporal contract: issued_at <= confirmed_at <= now_utc < expires_at
        try:
            now_dt = parse_utc(now_utc)
            iss_dt = parse_utc(str(auth_permit['issued_at']))
            conf_dt = parse_utc(str(auth_permit['confirmed_at']))
            exp_dt = parse_utc(str(auth_permit['expires_at']))
        except ProposalError:
            raise R04PermitVerificationError('R04_PERMIT_TIMESTAMP_INVALID') from None
        if iss_dt > conf_dt:
            raise R04PermitVerificationError('R04_PERMIT_ISSUED_AFTER_CONFIRMED')
        if iss_dt > now_dt:
            raise R04PermitVerificationError('R04_PERMIT_FUTURE_ISSUED')
        if conf_dt > now_dt:
            raise R04PermitVerificationError('R04_PERMIT_FUTURE_CONFIRMED')
        if conf_dt >= exp_dt:
            raise R04PermitVerificationError('R04_PERMIT_LIFECYCLE_ORDER_INVALID')
        if now_dt >= exp_dt:
            raise R04PermitVerificationError('R04_PERMIT_EXPIRED')

        # Self-consistency with authority.db top-level record
        if auth_permit['session_id'] != rec.get('session_id'):
            raise R04PermitVerificationError('R04_PERMIT_SESSION_SELF_MISMATCH')
        if auth_permit['authority_db_uuid'] != rec.get('db_uuid'):
            raise R04PermitVerificationError('R04_PERMIT_DB_UUID_SELF_MISMATCH')
        if auth_permit['plan_sha256'] != rec.get('plan_sha256'):
            raise R04PermitVerificationError('R04_PERMIT_PLAN_SELF_MISMATCH')
        if auth_permit['candidate_sha256'] != rec.get('candidate_sha256'):
            raise R04PermitVerificationError('R04_PERMIT_CANDIDATE_SELF_MISMATCH')

        # PERMIT-V3-01 / R05: Authoritative binding from Proposal -> R04 Plan -> Permit
        verify_plan_binds_proposal(
            plan_obj,
            proposal_task_id=proposal_task_id,
            proposal_canonical_digest=proposal_canonical_digest,
            expected_plan_sha256=auth_permit['plan_sha256'],
            proposal_payload_sha256=proposal_payload_sha256,
            require_full_256_binding=require_full_256_binding,
        )

        # Optional caller/recovery binding cross-checks (fail closed on any substitution)
        if expected_permit_id is not None and not hmac.compare_digest(permit_id, expected_permit_id):
            raise R04PermitVerificationError('R04_PERMIT_ID_BINDING_MISMATCH')
        if expected_session_id is not None and auth_permit['session_id'] != expected_session_id:
            raise R04PermitVerificationError('R04_PERMIT_SESSION_BINDING_MISMATCH')
        if expected_authority_db_uuid is not None and auth_permit['authority_db_uuid'] != expected_authority_db_uuid:
            raise R04PermitVerificationError('R04_PERMIT_DB_UUID_BINDING_MISMATCH')
        if expected_plan_sha256 is not None and not hmac.compare_digest(auth_permit['plan_sha256'], expected_plan_sha256):
            raise R04PermitVerificationError('R04_PERMIT_PLAN_BINDING_MISMATCH')
        if expected_candidate_sha256 is not None and not hmac.compare_digest(auth_permit['candidate_sha256'], expected_candidate_sha256):
            raise R04PermitVerificationError('R04_PERMIT_CANDIDATE_BINDING_MISMATCH')

        return {
            'permit_id': permit_id,
            'authorization_origin': R04_LIVE_AUTH_ORIGIN,
            'session_id': auth_permit['session_id'],
            'authority_db_uuid': auth_permit['authority_db_uuid'],
            'plan_sha256': auth_permit['plan_sha256'],
            'candidate_sha256': auth_permit['candidate_sha256'],
            'consent_proof_sha256': auth_permit['consent_proof_sha256'],
            'expires_at': auth_permit['expires_at'],
            'live_authorized': True,
        }
