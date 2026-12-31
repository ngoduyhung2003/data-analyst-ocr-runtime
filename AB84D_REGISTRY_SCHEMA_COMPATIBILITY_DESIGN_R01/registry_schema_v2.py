"""Isolated Schema v1/v2 Compatibility Core for AB84D Persistent Registry R01.

Design & testing reference implementation only.
Strictly offline: zero network calls, zero credentials, zero GitHub SDK,
zero Runtime R05.3 / Original Ledger / Operational Queue imports or mutations.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

SCHEMA_VERSION_V1 = 1
SCHEMA_VERSION_V2 = 2
SUPPORTED_SCHEMA_VERSIONS = frozenset({SCHEMA_VERSION_V1, SCHEMA_VERSION_V2})
SCOPE = "AB84D_RECOVERY_METADATA_ONLY"
HASH_CONTRACT = "SHA256_UTF8_CANONICAL_JSON_V1"

RECORD_TYPE_SYNTHETIC = "SYNTHETIC_PERSISTENCE_RECORD"
RECORD_TYPE_RECOVERY = "RECOVERY_METADATA_RECORD"
VALID_RECORD_TYPES = frozenset({RECORD_TYPE_SYNTHETIC, RECORD_TYPE_RECOVERY})

SYNTHETIC_CLASSIFICATION = "SYNTHETIC_PERSISTENCE_TEST"

RECOVERY_CLASSIFICATIONS = frozenset({
    "POST_OUTCOME_UNRESOLVED",
    "COMMENT_PRESENT_REQUIRES_CONTENT_AND_AUTHOR_MATCH",
    "POST_OUTCOME_CONFIRMED_READBACK",
    "REMOTE_IDENTITY_MISMATCH",
})

RECOVERY_DECISIONS = frozenset({
    "HOLD_NO_POST",
    "RECONCILED_NO_RETRY",
    "QUARANTINE_IDENTITY_MISMATCH",
})

LEDGER_STATES = frozenset({
    "POST_RESERVED",
    "READBACK_VERIFIED",
})

V1_TOP_LEVEL_KEYS = frozenset({
    "hash_contract",
    "records",
    "revision",
    "schema_version",
    "scope",
})

V2_TOP_LEVEL_KEYS = frozenset({
    "hash_contract",
    "migration",
    "records",
    "revision",
    "schema_version",
    "scope",
})

MIGRATION_KEYS = frozenset({
    "from_schema_version",
    "from_revision",
    "from_commit_sha",
    "from_git_blob_sha1",
    "from_raw_sha256",
    "preserved_v1_record_count",
})

V1_HISTORICAL_SYNTHETIC_KEYS = frozenset({
    "classification",
    "dispatch_authorized",
    "live_authorized",
    "payload_sha256",
    "record_id",
    "synthetic",
})

V2_SYNTHETIC_KEYS = frozenset({
    "classification",
    "dispatch_authorized",
    "executable",
    "live_authorized",
    "observed_at",
    "payload_sha256",
    "record_id",
    "record_type",
    "synthetic",
    "synthetic_test_id",
})

V2_RECOVERY_KEYS = frozenset({
    "attempt_body_sha256",
    "classification",
    "comment_id",
    "dispatch_authorized",
    "evidence_refs",
    "executable",
    "issue_id",
    "issue_number",
    "ledger_state",
    "live_authorized",
    "observed_at",
    "payload_sha256",
    "record_id",
    "record_type",
    "recovery_decision",
    "source_repo",
    "source_repo_id",
    "supersedes_record_id",
    "synthetic",
    "task_id",
})

EVIDENCE_REF_KEYS = frozenset({
    "diagnostic_run_id",
    "github_snapshot_sha256",
    "inspector_report_sha256",
    "ledger_snapshot_sha256",
    "overlay_decision_id",
})

FORBIDDEN_KEY_SUBSTRINGS = (
    "token",
    "secret",
    "nonce",
    "permit",
    "authorization",
    "header",
    "password",
    "raw_response",
    "raw_comment",
    "raw_body",
    "comment_body",
)

FORBIDDEN_KEY_TOKENS = frozenset({"pat", "body"})

HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
HEX32_RE = re.compile(r"^[0-9a-f]{32}$")
ID_TOKEN_RE = re.compile(r"^[A-Za-z0-9._:-]{3,128}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
UTC_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class RegistryError(RuntimeError):
    """Deterministic validation or contract violation."""


class RegistryConflict(RegistryError):
    """Explicit optimistic CAS / stale-SHA conflict. Never auto-retried."""


class RegistryUncertain(RegistryError):
    """Uncertain transport outcome or incomplete write receipt. Never auto-retried."""


class GitHubFileTransport(Protocol):
    def fetch_file(self, *, repository: str, path: str, branch: str) -> dict[str, Any]: ...
    def update_file(
        self,
        *,
        repository: str,
        path: str,
        branch: str,
        content: str,
        sha: str,
        message: str,
    ) -> dict[str, Any]: ...


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def git_blob_sha1(data: bytes) -> str:
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def _is_strict_int(value: Any) -> bool:
    return type(value) is int


def _is_strict_bool(value: Any) -> bool:
    return type(value) is bool


def _is_hex64(value: Any) -> bool:
    return isinstance(value, str) and bool(HEX64_RE.fullmatch(value))


def _is_hex40(value: Any) -> bool:
    return isinstance(value, str) and bool(HEX40_RE.fullmatch(value))


def _is_hex32(value: Any) -> bool:
    return isinstance(value, str) and bool(HEX32_RE.fullmatch(value))


def _validate_utc_timestamp(value: Any) -> None:
    if not isinstance(value, str) or not UTC_TS_RE.fullmatch(value):
        raise RegistryError("OBSERVED_AT_INVALID")
    try:
        dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RegistryError("OBSERVED_AT_INVALID") from exc


def _reject_forbidden_keys(obj: Any) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = k.lower()
            if k != "attempt_body_sha256":
                tokens = set(re.split(r"[^a-z0-9]+", kl))
                if tokens & FORBIDDEN_KEY_TOKENS:
                    raise RegistryError(f"FORBIDDEN_KEY_PRESENT:{k}")
                for bad in FORBIDDEN_KEY_SUBSTRINGS:
                    if bad in kl:
                        raise RegistryError(f"FORBIDDEN_KEY_PRESENT:{k}")
            _reject_forbidden_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            _reject_forbidden_keys(item)


def compute_payload_sha256(record: dict[str, Any]) -> str:
    without_hash = {k: v for k, v in record.items() if k != "payload_sha256"}
    return sha256_text(canonical_json(without_hash))


def compute_v2_synthetic_record_id(synthetic_test_id: str) -> str:
    if not isinstance(synthetic_test_id, str) or not ID_TOKEN_RE.fullmatch(synthetic_test_id):
        raise RegistryError("SYNTHETIC_TEST_ID_INVALID")
    return sha256_text(
        canonical_json({
            "record_type": RECORD_TYPE_SYNTHETIC,
            "synthetic_test_id": synthetic_test_id,
        })
    )


def compute_v2_recovery_record_id(record: dict[str, Any]) -> str:
    required = (
        "source_repo_id",
        "issue_number",
        "issue_id",
        "task_id",
        "attempt_body_sha256",
        "comment_id",
        "classification",
    )
    for k in required:
        if k not in record:
            raise RegistryError(f"RECOVERY_IDENTITY_FIELD_MISSING:{k}")
    identity = {
        "record_type": RECORD_TYPE_RECOVERY,
        "source_repo_id": record["source_repo_id"],
        "issue_number": record["issue_number"],
        "issue_id": record["issue_id"],
        "task_id": record["task_id"],
        "attempt_body_sha256": record["attempt_body_sha256"],
        "comment_id": record["comment_id"],
        "classification": record["classification"],
    }
    return sha256_text(canonical_json(identity))


def make_v2_synthetic_record(*, synthetic_test_id: str, observed_at: str) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "record_type": RECORD_TYPE_SYNTHETIC,
        "record_id": compute_v2_synthetic_record_id(synthetic_test_id),
        "synthetic_test_id": synthetic_test_id,
        "classification": SYNTHETIC_CLASSIFICATION,
        "synthetic": True,
        "executable": False,
        "live_authorized": False,
        "dispatch_authorized": False,
        "observed_at": observed_at,
    }
    rec["payload_sha256"] = compute_payload_sha256(rec)
    validate_v2_synthetic_record(rec)
    return rec


def make_v2_recovery_record(
    *,
    source_repo: str,
    source_repo_id: int,
    issue_number: int,
    issue_id: int,
    task_id: str,
    attempt_body_sha256: str,
    comment_id: int | None,
    ledger_state: str,
    classification: str,
    recovery_decision: str,
    evidence_refs: dict[str, str | None],
    observed_at: str,
    supersedes_record_id: str | None = None,
) -> dict[str, Any]:
    normalized_refs = {k: evidence_refs.get(k) for k in sorted(EVIDENCE_REF_KEYS)}
    rec: dict[str, Any] = {
        "record_type": RECORD_TYPE_RECOVERY,
        "source_repo": source_repo,
        "source_repo_id": source_repo_id,
        "issue_number": issue_number,
        "issue_id": issue_id,
        "task_id": task_id,
        "attempt_body_sha256": attempt_body_sha256,
        "comment_id": comment_id,
        "ledger_state": ledger_state,
        "classification": classification,
        "recovery_decision": recovery_decision,
        "evidence_refs": normalized_refs,
        "supersedes_record_id": supersedes_record_id,
        "observed_at": observed_at,
        "synthetic": False,
        "executable": False,
        "live_authorized": False,
        "dispatch_authorized": False,
    }
    rec["record_id"] = compute_v2_recovery_record_id(rec)
    rec["payload_sha256"] = compute_payload_sha256(rec)
    validate_v2_recovery_record(rec)
    return rec


def validate_historical_v1_synthetic_record(record: Any) -> str:
    if not isinstance(record, dict):
        raise RegistryError("RECORD_NOT_OBJECT")
    _reject_forbidden_keys(record)
    if set(record.keys()) != V1_HISTORICAL_SYNTHETIC_KEYS:
        raise RegistryError("V1_SYNTHETIC_KEYSET_MISMATCH")
    rid = record["record_id"]
    if not isinstance(rid, str) or not ID_TOKEN_RE.fullmatch(rid):
        raise RegistryError("V1_RECORD_ID_INVALID")
    if record["classification"] != SYNTHETIC_CLASSIFICATION:
        raise RegistryError("V1_SYNTHETIC_CLASSIFICATION_INVALID")
    if not _is_strict_bool(record["synthetic"]) or record["synthetic"] is not True:
        raise RegistryError("V1_SYNTHETIC_FLAG_INVALID")
    if not _is_strict_bool(record["live_authorized"]) or record["live_authorized"] is not False:
        raise RegistryError("AUTHORIZATION_FLAG_INVALID:live_authorized")
    if not _is_strict_bool(record["dispatch_authorized"]) or record["dispatch_authorized"] is not False:
        raise RegistryError("AUTHORIZATION_FLAG_INVALID:dispatch_authorized")
    if not _is_hex64(record["payload_sha256"]):
        raise RegistryError("PAYLOAD_SHA256_FORMAT_INVALID")
    expected = compute_payload_sha256(record)
    if record["payload_sha256"] != expected:
        raise RegistryError("PAYLOAD_SHA256_MISMATCH")
    return rid


def validate_v2_synthetic_record(record: Any) -> str:
    if not isinstance(record, dict):
        raise RegistryError("RECORD_NOT_OBJECT")
    _reject_forbidden_keys(record)
    if record.get("record_type") != RECORD_TYPE_SYNTHETIC:
        raise RegistryError("RECORD_TYPE_INVALID")
    if set(record.keys()) != V2_SYNTHETIC_KEYS:
        raise RegistryError("V2_SYNTHETIC_KEYSET_MISMATCH")
    if not _is_strict_bool(record["synthetic"]) or record["synthetic"] is not True:
        raise RegistryError("SYNTHETIC_REAL_CONFUSION_FORBIDDEN")
    if record["classification"] != SYNTHETIC_CLASSIFICATION:
        raise RegistryError("CLASSIFICATION_NOT_ALLOWED_FOR_RECORD_TYPE")
    for flag in ("executable", "live_authorized", "dispatch_authorized"):
        if not _is_strict_bool(record[flag]) or record[flag] is not False:
            raise RegistryError(f"AUTHORIZATION_FLAG_INVALID:{flag}")
    _validate_utc_timestamp(record["observed_at"])
    expected_rid = compute_v2_synthetic_record_id(record["synthetic_test_id"])
    if record["record_id"] != expected_rid:
        raise RegistryError("RECORD_ID_MISMATCH")
    if not _is_hex64(record["payload_sha256"]):
        raise RegistryError("PAYLOAD_SHA256_FORMAT_INVALID")
    if record["payload_sha256"] != compute_payload_sha256(record):
        raise RegistryError("PAYLOAD_SHA256_MISMATCH")
    return expected_rid


def validate_v2_recovery_record(record: Any) -> str:
    if not isinstance(record, dict):
        raise RegistryError("RECORD_NOT_OBJECT")
    _reject_forbidden_keys(record)
    if record.get("record_type") != RECORD_TYPE_RECOVERY:
        raise RegistryError("RECORD_TYPE_INVALID")
    if set(record.keys()) != V2_RECOVERY_KEYS:
        raise RegistryError("V2_RECOVERY_KEYSET_MISMATCH")
    if not _is_strict_bool(record["synthetic"]) or record["synthetic"] is not False:
        raise RegistryError("SYNTHETIC_REAL_CONFUSION_FORBIDDEN")
    for flag in ("executable", "live_authorized", "dispatch_authorized"):
        if not _is_strict_bool(record[flag]) or record[flag] is not False:
            raise RegistryError(f"AUTHORIZATION_FLAG_INVALID:{flag}")
    if not isinstance(record["source_repo"], str) or not REPO_RE.fullmatch(record["source_repo"]):
        raise RegistryError("SOURCE_REPO_INVALID")
    for int_field in ("source_repo_id", "issue_number", "issue_id"):
        if not _is_strict_int(record[int_field]) or record[int_field] <= 0:
            raise RegistryError(f"FIELD_POSITIVE_INT_REQUIRED:{int_field}")
    if not isinstance(record["task_id"], str) or not ID_TOKEN_RE.fullmatch(record["task_id"]):
        raise RegistryError("TASK_ID_INVALID")
    if not _is_hex64(record["attempt_body_sha256"]):
        raise RegistryError("ATTEMPT_BODY_SHA256_INVALID")
    cid = record["comment_id"]
    if cid is not None and (not _is_strict_int(cid) or cid <= 0):
        raise RegistryError("COMMENT_ID_INVALID")
    if record["ledger_state"] not in LEDGER_STATES:
        raise RegistryError("LEDGER_STATE_INVALID")
    cls = record["classification"]
    if cls not in RECOVERY_CLASSIFICATIONS:
        raise RegistryError("CLASSIFICATION_NOT_ALLOWED_FOR_RECORD_TYPE")
    dec = record["recovery_decision"]
    if dec not in RECOVERY_DECISIONS:
        raise RegistryError("RECOVERY_DECISION_INVALID")

    # Cross-field state invariants (prevents null/non-null comment contradictions)
    if cls == "POST_OUTCOME_UNRESOLVED":
        if cid is not None or record["ledger_state"] != "POST_RESERVED" or dec != "HOLD_NO_POST":
            raise RegistryError("RECOVERY_INVARIANT_VIOLATION:POST_OUTCOME_UNRESOLVED")
    elif cls == "COMMENT_PRESENT_REQUIRES_CONTENT_AND_AUTHOR_MATCH":
        if cid is None or record["ledger_state"] != "POST_RESERVED" or dec != "HOLD_NO_POST":
            raise RegistryError("RECOVERY_INVARIANT_VIOLATION:COMMENT_PRESENT")
    elif cls == "POST_OUTCOME_CONFIRMED_READBACK":
        if cid is None or dec != "RECONCILED_NO_RETRY":
            raise RegistryError("RECOVERY_INVARIANT_VIOLATION:CONFIRMED_READBACK")
    elif cls == "REMOTE_IDENTITY_MISMATCH":
        if cid is not None or dec != "QUARANTINE_IDENTITY_MISMATCH":
            raise RegistryError("RECOVERY_INVARIANT_VIOLATION:REMOTE_IDENTITY_MISMATCH")

    refs = record["evidence_refs"]
    if not isinstance(refs, dict) or set(refs.keys()) != EVIDENCE_REF_KEYS:
        raise RegistryError("EVIDENCE_REFS_KEYSET_INVALID")
    digest_keys = (
        "ledger_snapshot_sha256",
        "github_snapshot_sha256",
        "overlay_decision_id",
        "inspector_report_sha256",
    )
    non_null_digests = 0
    for dk in digest_keys:
        val = refs[dk]
        if val is not None:
            if not _is_hex64(val):
                raise RegistryError(f"EVIDENCE_REF_DIGEST_INVALID:{dk}")
            non_null_digests += 1
    if refs["diagnostic_run_id"] is not None and not _is_hex32(refs["diagnostic_run_id"]):
        raise RegistryError("EVIDENCE_REF_DIGEST_INVALID:diagnostic_run_id")
    if non_null_digests == 0:
        raise RegistryError("EVIDENCE_REFS_EMPTY")

    sup = record["supersedes_record_id"]
    if sup is not None and not _is_hex64(sup):
        raise RegistryError("SUPERSEDES_RECORD_ID_INVALID")
    _validate_utc_timestamp(record["observed_at"])

    expected_rid = compute_v2_recovery_record_id(record)
    if record["record_id"] != expected_rid:
        raise RegistryError("RECORD_ID_MISMATCH")
    if sup is not None and sup == expected_rid:
        raise RegistryError("SUPERSEDES_SELF_FORBIDDEN")
    if not _is_hex64(record["payload_sha256"]):
        raise RegistryError("PAYLOAD_SHA256_FORMAT_INVALID")
    if record["payload_sha256"] != compute_payload_sha256(record):
        raise RegistryError("PAYLOAD_SHA256_MISMATCH")
    return expected_rid


def validate_v2_record(record: Any) -> str:
    if not isinstance(record, dict):
        raise RegistryError("RECORD_NOT_OBJECT")
    rtype = record.get("record_type")
    if rtype == RECORD_TYPE_SYNTHETIC:
        return validate_v2_synthetic_record(record)
    if rtype == RECORD_TYPE_RECOVERY:
        return validate_v2_recovery_record(record)
    raise RegistryError("RECORD_TYPE_UNKNOWN_OR_MISSING")


def _validate_migration_block(migration: Any, record_count: int, revision: int) -> int:
    if migration is None:
        return 0
    if not isinstance(migration, dict) or set(migration.keys()) != MIGRATION_KEYS:
        raise RegistryError("MIGRATION_METADATA_INVALID")
    if not _is_strict_int(migration["from_schema_version"]) or migration["from_schema_version"] != SCHEMA_VERSION_V1:
        raise RegistryError("MIGRATION_FROM_SCHEMA_INVALID")
    if not _is_strict_int(migration["from_revision"]) or migration["from_revision"] < 0:
        raise RegistryError("MIGRATION_FROM_REVISION_INVALID")
    if revision < migration["from_revision"]:
        raise RegistryError("MIGRATION_REVISION_REGRESSION")
    if not _is_hex40(migration["from_commit_sha"]):
        raise RegistryError("MIGRATION_COMMIT_SHA_INVALID")
    if not _is_hex40(migration["from_git_blob_sha1"]):
        raise RegistryError("MIGRATION_BLOB_SHA1_INVALID")
    if not _is_hex64(migration["from_raw_sha256"]):
        raise RegistryError("MIGRATION_RAW_SHA256_INVALID")
    pv = migration["preserved_v1_record_count"]
    if not _is_strict_int(pv) or pv < 0 or pv > record_count:
        raise RegistryError("MIGRATION_PRESERVED_V1_COUNT_INVALID")
    return pv


def _attempt_key(record: dict[str, Any]) -> tuple[Any, ...]:
    return (
        record["source_repo_id"],
        record["issue_number"],
        record["issue_id"],
        record["task_id"],
        record["attempt_body_sha256"],
    )


def validate_registry(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise RegistryError("REGISTRY_NOT_OBJECT")
    sv = doc.get("schema_version")
    if not _is_strict_int(sv) or sv not in SUPPORTED_SCHEMA_VERSIONS:
        raise RegistryError("SCHEMA_VERSION_UNSUPPORTED")
    if doc.get("scope") != SCOPE:
        raise RegistryError("REGISTRY_SCOPE_MISMATCH")
    if doc.get("hash_contract") != HASH_CONTRACT:
        raise RegistryError("HASH_CONTRACT_MISMATCH")
    rev = doc.get("revision")
    if not _is_strict_int(rev) or rev < 0:
        raise RegistryError("REVISION_INVALID")
    records = doc.get("records")
    if not isinstance(records, list):
        raise RegistryError("RECORDS_INVALID")

    if sv == SCHEMA_VERSION_V1:
        if set(doc.keys()) != V1_TOP_LEVEL_KEYS:
            raise RegistryError("V1_TOP_LEVEL_KEYSET_INVALID")
        seen: set[str] = set()
        for r in records:
            rid = validate_historical_v1_synthetic_record(r)
            if rid in seen:
                raise RegistryError("DUPLICATE_RECORD_ID")
            seen.add(rid)
        return {
            "schema_version": SCHEMA_VERSION_V1,
            "revision": rev,
            "v1_record_count": len(records),
            "v2_synthetic_count": 0,
            "v2_recovery_count": 0,
        }

    # Schema v2 validation
    if set(doc.keys()) != V2_TOP_LEVEL_KEYS:
        raise RegistryError("V2_TOP_LEVEL_KEYSET_INVALID")
    preserved_v1_count = _validate_migration_block(doc["migration"], len(records), rev)

    seen_ids: set[str] = set()
    recovery_by_id: dict[str, dict[str, Any]] = {}
    confirmed_comment_by_attempt: dict[tuple[Any, ...], int] = {}
    v2_syn = 0
    v2_rec = 0

    for idx, r in enumerate(records):
        if idx < preserved_v1_count:
            rid = validate_historical_v1_synthetic_record(r)
        else:
            rid = validate_v2_record(r)
            if r["record_type"] == RECORD_TYPE_SYNTHETIC:
                v2_syn += 1
            else:
                v2_rec += 1
                sup = r["supersedes_record_id"]
                if sup is not None:
                    if sup not in recovery_by_id:
                        raise RegistryError("SUPERSEDES_TARGET_NOT_FOUND")
                    if _attempt_key(recovery_by_id[sup]) != _attempt_key(r):
                        raise RegistryError("SUPERSEDES_ATTEMPT_MISMATCH")
                if r["classification"] == "POST_OUTCOME_CONFIRMED_READBACK":
                    akey = _attempt_key(r)
                    prev_cid = confirmed_comment_by_attempt.get(akey)
                    if prev_cid is not None and prev_cid != r["comment_id"]:
                        raise RegistryError("SEMANTIC_CONFLICT_MULTIPLE_COMMENTS")
                    confirmed_comment_by_attempt[akey] = r["comment_id"]
                recovery_by_id[rid] = r
        if rid in seen_ids:
            raise RegistryError("DUPLICATE_RECORD_ID")
        seen_ids.add(rid)

    return {
        "schema_version": SCHEMA_VERSION_V2,
        "revision": rev,
        "v1_record_count": preserved_v1_count,
        "v2_synthetic_count": v2_syn,
        "v2_recovery_count": v2_rec,
    }


def extract_raw_record_slices(raw_text: str) -> list[str]:
    """Extract exact verbatim JSON substrings for every element of top-level 'records'.

    Preserves historical key order (such as rev1's trailing 'payload_sha256') byte-for-byte.
    """
    dec = json.JSONDecoder()
    n = len(raw_text)
    pos = 0
    while pos < n and raw_text[pos].isspace():
        pos += 1
    if pos >= n or raw_text[pos] != "{":
        raise RegistryError("REGISTRY_JSON_INVALID")
    pos += 1
    slices: list[str] | None = None
    while pos < n:
        while pos < n and raw_text[pos].isspace():
            pos += 1
        if pos < n and raw_text[pos] == "}":
            break
        key, pos = dec.raw_decode(raw_text, pos)
        while pos < n and raw_text[pos].isspace():
            pos += 1
        if pos >= n or raw_text[pos] != ":":
            raise RegistryError("REGISTRY_JSON_INVALID")
        pos += 1
        while pos < n and raw_text[pos].isspace():
            pos += 1
        if key == "records":
            if pos >= n or raw_text[pos] != "[":
                raise RegistryError("RECORDS_INVALID")
            pos += 1
            slices = []
            while pos < n:
                while pos < n and raw_text[pos].isspace():
                    pos += 1
                if pos < n and raw_text[pos] == "]":
                    pos += 1
                    break
                start = pos
                _, end = dec.raw_decode(raw_text, pos)
                slices.append(raw_text[start:end])
                pos = end
                while pos < n and raw_text[pos].isspace():
                    pos += 1
                if pos < n and raw_text[pos] == ",":
                    pos += 1
                    continue
                if pos < n and raw_text[pos] == "]":
                    pos += 1
                    break
                raise RegistryError("RECORDS_INVALID")
        else:
            _, pos = dec.raw_decode(raw_text, pos)
        while pos < n and raw_text[pos].isspace():
            pos += 1
        if pos < n and raw_text[pos] == ",":
            pos += 1
            continue
        if pos < n and raw_text[pos] == "}":
            break
        raise RegistryError("REGISTRY_JSON_INVALID")
    if slices is None:
        raise RegistryError("RECORDS_INVALID")
    return slices


def serialize_registry_preserving_raw_records(
    doc: dict[str, Any],
    preserved_raw_slices: list[str],
) -> str:
    """Serialize registry with sorted top-level keys while preserving existing record slices verbatim."""
    validate_registry(doc)
    records = doc["records"]
    if len(preserved_raw_slices) > len(records):
        raise RegistryError("PRESERVED_SLICE_COUNT_EXCEEDS_RECORDS")
    for idx, raw_slice in enumerate(preserved_raw_slices):
        parsed = json.loads(raw_slice)
        if parsed != records[idx]:
            raise RegistryError(f"HISTORICAL_RECORD_MUTATION_DETECTED:{idx}")
    rendered_records = list(preserved_raw_slices)
    for idx in range(len(preserved_raw_slices), len(records)):
        rendered_records.append(canonical_json(records[idx]))
    parts: list[str] = []
    for k in sorted(doc.keys()):
        if k == "records":
            parts.append('"records":[' + ",".join(rendered_records) + "]")
        else:
            parts.append(f"{canonical_json(k)}:{canonical_json(doc[k])}")
    return "{" + ",".join(parts) + "}\n"


def empty_registry_v2() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION_V2,
        "scope": SCOPE,
        "hash_contract": HASH_CONTRACT,
        "revision": 0,
        "migration": None,
        "records": [],
    }


def append_v2_record(
    doc: dict[str, Any],
    record: dict[str, Any],
    *,
    v1_migration_pin: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """Pure append-only transition. Never mutates historical records.

    - If doc is schema v1 and incoming record matches an existing v1 record:
      returns (doc, 'DUPLICATE') or (doc, 'DUPLICATE_IDENTITY_CONFLICT') with 0 writes.
    - Otherwise incoming record MUST be a valid v2 discriminated record.
    - Migrating v1 -> v2 requires explicit v1_migration_pin.
    """
    validate_registry(doc)
    if not isinstance(record, dict):
        raise RegistryError("RECORD_NOT_OBJECT")

    # Check collision against historical v1 records first (even if caller submits v1 shape)
    if "record_type" not in record:
        # Only allowed to evaluate duplicate/conflict against an existing v1 record; never appended as new in v2.
        rid = record.get("record_id")
        if isinstance(rid, str):
            for existing in doc["records"]:
                if existing.get("record_id") == rid:
                    if existing == record:
                        return doc, "DUPLICATE"
                    return doc, "DUPLICATE_IDENTITY_CONFLICT"
        raise RegistryError("RECORD_TYPE_UNKNOWN_OR_MISSING")

    rid = validate_v2_record(record)
    for existing in doc["records"]:
        if existing.get("record_id") == rid:
            if existing == record:
                return doc, "DUPLICATE"
            return doc, "DUPLICATE_IDENTITY_CONFLICT"

    # Check semantic uniqueness across confirmed readback comments for same attempt
    if record["record_type"] == RECORD_TYPE_RECOVERY and record["classification"] == "POST_OUTCOME_CONFIRMED_READBACK":
        akey = _attempt_key(record)
        for existing in doc["records"]:
            if (
                existing.get("record_type") == RECORD_TYPE_RECOVERY
                and existing.get("classification") == "POST_OUTCOME_CONFIRMED_READBACK"
                and _attempt_key(existing) == akey
                and existing.get("comment_id") != record["comment_id"]
            ):
                return doc, "SEMANTIC_CONFLICT_MULTIPLE_COMMENTS"

    if doc["schema_version"] == SCHEMA_VERSION_V1:
        if v1_migration_pin is None:
            raise RegistryError("V1_TO_V2_MIGRATION_PIN_REQUIRED")
        migration = {
            "from_schema_version": SCHEMA_VERSION_V1,
            "from_revision": doc["revision"],
            "from_commit_sha": v1_migration_pin["from_commit_sha"],
            "from_git_blob_sha1": v1_migration_pin["from_git_blob_sha1"],
            "from_raw_sha256": v1_migration_pin["from_raw_sha256"],
            "preserved_v1_record_count": len(doc["records"]),
        }
        updated = {
            "schema_version": SCHEMA_VERSION_V2,
            "scope": doc["scope"],
            "hash_contract": doc["hash_contract"],
            "revision": doc["revision"] + 1,
            "migration": migration,
            "records": [*doc["records"], dict(record)],
        }
    else:
        updated = {
            **doc,
            "revision": doc["revision"] + 1,
            "records": [*doc["records"], dict(record)],
        }

    validate_registry(updated)
    return updated, "NEW"


def verify_append_only_transition(
    before_raw: str,
    after_raw: str,
) -> dict[str, Any]:
    """Independently verify that after_raw is a valid append-only successor of before_raw
    with exact byte-for-byte preservation of every historical record slice.
    """
    before_doc = json.loads(before_raw)
    after_doc = json.loads(after_raw)
    validate_registry(before_doc)
    validate_registry(after_doc)
    if after_doc["schema_version"] < before_doc["schema_version"]:
        raise RegistryError("SCHEMA_VERSION_DOWNGRADE_FORBIDDEN")
    if after_doc["revision"] != before_doc["revision"] + 1:
        raise RegistryError("REVISION_INCREMENT_MUST_BE_ONE")

    before_slices = extract_raw_record_slices(before_raw)
    after_slices = extract_raw_record_slices(after_raw)
    if len(after_slices) != len(before_slices) + 1:
        raise RegistryError("APPEND_ONLY_RECORD_COUNT_INVALID")
    for idx, old_slice in enumerate(before_slices):
        if after_slices[idx] != old_slice:
            raise RegistryError(f"HISTORICAL_RECORD_BYTES_CHANGED:{idx}")

    if before_doc["schema_version"] == SCHEMA_VERSION_V1 and after_doc["schema_version"] == SCHEMA_VERSION_V2:
        mig = after_doc["migration"]
        if mig is None:
            raise RegistryError("MIGRATION_METADATA_MISSING")
        b_bytes = before_raw.encode("utf-8")
        if mig["from_raw_sha256"] != sha256_bytes(b_bytes):
            raise RegistryError("MIGRATION_RAW_SHA256_MISMATCH")
        if mig["from_git_blob_sha1"] != git_blob_sha1(b_bytes):
            raise RegistryError("MIGRATION_BLOB_SHA1_MISMATCH")
        if mig["from_revision"] != before_doc["revision"]:
            raise RegistryError("MIGRATION_REVISION_MISMATCH")
        if mig["preserved_v1_record_count"] != len(before_slices):
            raise RegistryError("MIGRATION_PRESERVED_COUNT_MISMATCH")
    elif before_doc["schema_version"] == SCHEMA_VERSION_V2:
        if after_doc["migration"] != before_doc["migration"]:
            raise RegistryError("MIGRATION_METADATA_IMMUTABLE")

    return {
        "before_revision": before_doc["revision"],
        "after_revision": after_doc["revision"],
        "before_schema_version": before_doc["schema_version"],
        "after_schema_version": after_doc["schema_version"],
        "preserved_record_slices": len(before_slices),
        "new_record_id": after_doc["records"][-1]["record_id"],
    }


@dataclass(frozen=True)
class RegistryLocation:
    repository: str
    branch: str
    path: str


class PersistentRegistryV2:
    """One-shot compare-and-swap reader/writer with v1 read compatibility and byte preservation.

    - Never auto-retries on conflict (RegistryConflict) or uncertain write (RegistryUncertain).
    - Preserves exact raw bytes of every historical record across appends and v1 -> v2 migration.
    """

    def __init__(
        self,
        transport: GitHubFileTransport,
        location: RegistryLocation,
        *,
        verify_git_blob_sha1: bool = True,
    ):
        self.transport = transport
        self.location = location
        self.verify_git_blob_sha1 = verify_git_blob_sha1

    def read(self) -> tuple[dict[str, Any], str, str, list[str]]:
        raw = self.transport.fetch_file(
            repository=self.location.repository,
            path=self.location.path,
            branch=self.location.branch,
        )
        if not isinstance(raw, dict) or not isinstance(raw.get("content"), str) or not isinstance(raw.get("sha"), str) or not raw["sha"]:
            raise RegistryError("FETCH_RESPONSE_INVALID")
        content = raw["content"]
        blob_sha = raw["sha"]
        if self.verify_git_blob_sha1:
            expected_blob = git_blob_sha1(content.encode("utf-8"))
            if blob_sha != expected_blob:
                raise RegistryError("GIT_BLOB_SHA1_MISMATCH")
        try:
            doc = json.loads(content)
        except Exception as exc:
            raise RegistryError("REGISTRY_JSON_INVALID") from exc
        validate_registry(doc)
        slices = extract_raw_record_slices(content)
        if len(slices) != len(doc["records"]):
            raise RegistryError("RAW_RECORD_SLICE_COUNT_MISMATCH")
        return doc, blob_sha, content, slices

    def append_once(
        self,
        record: dict[str, Any],
        *,
        v1_source_commit_sha: str | None = None,
    ) -> dict[str, Any]:
        doc, blob_sha, raw_content, raw_slices = self.read()
        migration_pin = None
        if doc["schema_version"] == SCHEMA_VERSION_V1 and "record_type" in record:
            if not _is_hex40(v1_source_commit_sha):
                raise RegistryError("V1_TO_V2_MIGRATION_COMMIT_SHA_REQUIRED")
            raw_bytes = raw_content.encode("utf-8")
            migration_pin = {
                "from_commit_sha": v1_source_commit_sha,
                "from_git_blob_sha1": git_blob_sha1(raw_bytes),
                "from_raw_sha256": sha256_bytes(raw_bytes),
            }
        updated, outcome = append_v2_record(doc, record, v1_migration_pin=migration_pin)
        if outcome != "NEW":
            return {
                "outcome": outcome,
                "schema_version": doc["schema_version"],
                "revision": doc["revision"],
                "writes": 0,
            }
        payload = serialize_registry_preserving_raw_records(updated, raw_slices)
        verify_append_only_transition(raw_content, payload)
        new_rid = updated["records"][-1]["record_id"]
        try:
            result = self.transport.update_file(
                repository=self.location.repository,
                path=self.location.path,
                branch=self.location.branch,
                content=payload,
                sha=blob_sha,
                message=f"registry v2: append {new_rid[:12]}",
            )
        except RegistryConflict:
            raise
        except Exception as exc:
            raise RegistryUncertain("WRITE_OUTCOME_UNCERTAIN_NO_RETRY") from exc
        if not isinstance(result, dict) or not result.get("content_sha") or not result.get("commit_sha"):
            raise RegistryUncertain("WRITE_RESPONSE_INCOMPLETE_NO_RETRY")
        return {
            "outcome": "NEW",
            "schema_version": updated["schema_version"],
            "revision": updated["revision"],
            "record_id": new_rid,
            "commit_sha": result["commit_sha"],
            "content_sha": result["content_sha"],
            "raw_sha256": sha256_text(payload),
            "writes": 1,
        }
