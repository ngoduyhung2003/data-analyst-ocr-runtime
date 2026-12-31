"""Thin R04 LIVE_BOUNDED Permit Verifier (`r04_live_permit_verifier.py`).

Reuses the exact Runtime R04 `PERMIT_REQUIRED_FIELDS` and `AuthorityStore` lifecycle contract
(`unified_live_candidate.py:166-170`, `owner_permit_issuer.py:383-417`) without modifying Runtime R04
or creating a new authorization framework.

Resolves the pre-execution provenance ordering cleanly:
  1. Register proposal in ProvenanceStoreV3 (`proposals.state = 'RESERVED'`).
  2. Prepare isolated R04 session (`READY_NO_DISPATCH`, zero execution).
  3. Activate foreground Owner LIVE_BOUNDED Permit in R04 `authority.db` (`LIVE_PERMIT_ACTIVE`,
     steps A/B still `NEW`, `active_reservation = None`, zero execution).
  4. Verify activated R04 Permit via `R04LivePermitVerifier` (`mode=ro`, `PRAGMA query_only=ON`)
     and persist `admissions` + `handoff_sessions` in ProvenanceStoreV3 BEFORE Controller dispatch.
  5. Execute Controller / synthetic fixture -> reconcile V3 -> publish -> ingress -> ACK.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from proposal_registry import ProposalError, parse_utc
from provenance_anchor import HEX64_RE, ProvenanceAnchorError, verify_canonical_path
from supervisor_callback_adapter import R04_LIVE_AUTH_ORIGIN

OPERATIONAL_REPO_ID = 1476547815
PERMIT_ID_RE = re.compile(r'^PRM-[A-Z0-9]{12,32}$')

# Exact 16 fields from Runtime R04 `unified_live_candidate.py:166-170` (no invented fields)
R04_PERMIT_REQUIRED_FIELDS = frozenset({
    'mode', 'permit_id', 'plan_sha256', 'candidate_sha256', 'repository', 'repository_id',
    'authority_db_uuid', 'session_id', 'controller_role_id', 'watcher_role_id',
    'issued_at', 'confirmed_at', 'expires_at', 'ceilings', 'consent_proof_sha256', 'live_authorized',
})


class R04PermitVerificationError(ValueError):
    """Fail-closed error for R04 LIVE_BOUNDED Permit contract validation."""


def _canonical_bytes(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('utf-8')


class R04LivePermitVerifier:
    """Read-only verifier of an activated Runtime R04 LIVE_BOUNDED Permit."""

    def verify_activated_permit(
        self,
        *,
        authority_db_path: Path | str,
        permit_evidence: Any,
        expected_session_id: str,
        expected_authority_db_uuid: str,
        expected_plan_sha256: str,
        expected_candidate_sha256: str,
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

        # Pre-execution lifecycle state check: must be LIVE_PERMIT_ACTIVE with zero dispatch/consumption
        status = rec.get('status')
        if status != 'LIVE_PERMIT_ACTIVE':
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

        # Caller-supplied permit_evidence MUST match authoritative authority.db permit exactly
        if not hmac.compare_digest(_canonical_bytes(permit_evidence), _canonical_bytes(auth_permit)):
            raise R04PermitVerificationError('R04_PERMIT_FORGED_OR_MISMATCHED')

        # Validate authoritative permit fields
        if auth_permit.get('mode') != 'LIVE_BOUNDED' or auth_permit.get('live_authorized') is not True:
            raise R04PermitVerificationError('R04_PERMIT_SCOPE_INVALID')
        permit_id = auth_permit.get('permit_id')
        if not isinstance(permit_id, str) or not PERMIT_ID_RE.fullmatch(permit_id):
            raise R04PermitVerificationError('R04_PERMIT_ID_INVALID')
        if auth_permit.get('repository_id') != OPERATIONAL_REPO_ID:
            raise R04PermitVerificationError('R04_PERMIT_REPOSITORY_ID_INVALID')
        for k in ('plan_sha256', 'candidate_sha256', 'consent_proof_sha256'):
            val = auth_permit.get(k)
            if not isinstance(val, str) or not HEX64_RE.fullmatch(val):
                raise R04PermitVerificationError(f'R04_PERMIT_HASH_INVALID:{k}')

        # Temporal / expiry validation
        try:
            now_dt = parse_utc(now_utc)
            iss_dt = parse_utc(str(auth_permit['issued_at']))
            conf_dt = parse_utc(str(auth_permit['confirmed_at']))
            exp_dt = parse_utc(str(auth_permit['expires_at']))
        except ProposalError:
            raise R04PermitVerificationError('R04_PERMIT_TIMESTAMP_INVALID') from None
        if not (iss_dt <= conf_dt < exp_dt):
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

        # External binding checks against prepared session / handoff parameters
        if auth_permit['session_id'] != expected_session_id:
            raise R04PermitVerificationError('R04_PERMIT_SESSION_BINDING_MISMATCH')
        if auth_permit['authority_db_uuid'] != expected_authority_db_uuid:
            raise R04PermitVerificationError('R04_PERMIT_DB_UUID_BINDING_MISMATCH')
        if auth_permit['plan_sha256'] != expected_plan_sha256:
            raise R04PermitVerificationError('R04_PERMIT_PLAN_BINDING_MISMATCH')
        if auth_permit['candidate_sha256'] != expected_candidate_sha256:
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
