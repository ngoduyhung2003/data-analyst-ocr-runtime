"""Sealed Permit Binding & Durable SQLite Atomic Admission Journal for AB84D-CAS-R01-TRUSTED-LAUNCHER.

Reuses AB84D durable SQLite BEGIN IMMEDIATE + PRAGMA synchronous=FULL single-use admission
pattern while preserving frozen Runtime R05.3 and process_gate.py untouched.

Security properties:
- Permits are cryptographically sealed (canonical SHA-256 + HMAC-SHA256 using launcher mock key)
  and bound to permit_id, repository, branch, path, expected_blob_sha, payload_sha256,
  operation_type, issued_at, expires_at, and one-shot write budget (max_writes=1).
- Journal DB MUST be pre-provisioned; missing journal fails closed (never auto-recreated).
- Hash-chained journal_events detect tampering; optional independent monotonic anchor detects
  SQLite rollback attacks. Without an independent trusted anchor, rollback protection is
  explicitly reported as UNVERIFIED / ROLLBACK_UNPROTECTED_NO_INDEPENDENT_ANCHOR.
- Lost ACK or mid-flight crash leaves journal in HOLD_UNCERTAIN / RESERVED_IN_FLIGHT (no retry).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

from registry_schema_v2 import canonical_json, sha256_bytes, sha256_text
from windows_security_gate import assert_not_reparse_point, inspect_windows_path_acl

JOURNAL_SCHEMA_VERSION = "AB84D_CAS_PERMIT_JOURNAL_V1"
ALLOWED_OPERATION_TYPE = "REGISTRY_CAS_APPEND_V2"
PERMIT_BODY_KEYS = frozenset({
    "permit_id",
    "repository",
    "branch",
    "path",
    "expected_blob_sha",
    "payload_sha256",
    "operation_type",
    "issued_at",
    "expires_at",
    "max_writes",
    "live_authorized",
    "dispatch_authorized",
})
SEALED_PERMIT_KEYS = PERMIT_BODY_KEYS | frozenset({"permit_digest_sha256", "permit_mac_sha256"})

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
UTC_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
ID_RE = re.compile(r"^[A-Za-z0-9._:-]{3,128}$")


class PermitBindingError(RuntimeError):
    """Fail-closed permit validation, expiration, signature, or target/payload binding error."""


class JournalError(RuntimeError):
    """Base fail-closed durable journal error."""


class JournalMissingError(JournalError):
    """Pre-provisioned journal is missing or symlinked. Never auto-recreated."""


class JournalTamperError(JournalError):
    """Journal integrity, hash chain, or schema tampering detected."""


class JournalRollbackError(JournalError):
    """Journal rollback detected against independent monotonic state anchor."""


class PermitConsumedError(JournalError):
    """Permit already consumed, reserved in-flight, or in HOLD_UNCERTAIN state."""


def parse_utc(ts: str) -> dt.datetime:
    if not isinstance(ts, str) or not UTC_TS_RE.fullmatch(ts):
        raise PermitBindingError(f"TIMESTAMP_INVALID:{ts}")
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PermitBindingError(f"TIMESTAMP_INVALID:{ts}") from exc


def compute_permit_digest(permit_body: dict[str, Any]) -> str:
    body = {k: permit_body[k] for k in sorted(PERMIT_BODY_KEYS) if k in permit_body}
    if set(body.keys()) != PERMIT_BODY_KEYS:
        raise PermitBindingError("PERMIT_BODY_KEYS_INCOMPLETE")
    return sha256_text(canonical_json(body))


def compute_permit_mac(permit_digest: str, signing_key: bytes) -> str:
    if not isinstance(signing_key, (bytes, bytearray)) or len(signing_key) < 16:
        raise PermitBindingError("SIGNING_KEY_INVALID")
    return hmac.new(bytes(signing_key), permit_digest.encode("ascii"), hashlib.sha256).hexdigest()


def issue_sealed_permit(
    *,
    permit_id: str,
    repository: str,
    branch: str,
    path: str,
    expected_blob_sha: str,
    payload_sha256: str,
    issued_at: str,
    expires_at: str,
    signing_key: bytes,
    operation_type: str = ALLOWED_OPERATION_TYPE,
    max_writes: int = 1,
) -> dict[str, Any]:
    """Create and HMAC-seal a one-shot Registry CAS write permit."""
    body: dict[str, Any] = {
        "permit_id": permit_id,
        "repository": repository,
        "branch": branch,
        "path": path,
        "expected_blob_sha": expected_blob_sha,
        "payload_sha256": payload_sha256,
        "operation_type": operation_type,
        "issued_at": issued_at,
        "expires_at": expires_at,
        "max_writes": max_writes,
        "live_authorized": False,
        "dispatch_authorized": False,
    }
    digest = compute_permit_digest(body)
    sealed = {
        **body,
        "permit_digest_sha256": digest,
        "permit_mac_sha256": compute_permit_mac(digest, signing_key),
    }
    verify_sealed_permit(
        sealed,
        signing_key=signing_key,
        now_utc=issued_at,
        expected_repository=repository,
        expected_branch=branch,
        expected_path=path,
        expected_blob_sha=expected_blob_sha,
        expected_payload_sha256=payload_sha256,
    )
    return sealed


def verify_sealed_permit(
    permit: Any,
    *,
    signing_key: bytes,
    now_utc: str,
    expected_repository: str,
    expected_branch: str,
    expected_path: str,
    expected_blob_sha: str,
    expected_payload_sha256: str,
) -> str:
    """Strictly verify permit schema, HMAC seal, expiration, budget, and target/payload bindings."""
    if not isinstance(permit, dict) or set(permit.keys()) != SEALED_PERMIT_KEYS:
        raise PermitBindingError("PERMIT_SCHEMA_INVALID")
    if not isinstance(permit["permit_id"], str) or not ID_RE.fullmatch(permit["permit_id"]):
        raise PermitBindingError("PERMIT_ID_INVALID")
    if permit["operation_type"] != ALLOWED_OPERATION_TYPE:
        raise PermitBindingError(f"OPERATION_TYPE_DENIED:{permit['operation_type']}")
    if type(permit["max_writes"]) is not int or permit["max_writes"] != 1:
        raise PermitBindingError("WRITE_BUDGET_MUST_BE_ONE")
    if permit["live_authorized"] is not False or permit["dispatch_authorized"] is not False:
        raise PermitBindingError("AUTHORIZATION_FLAGS_MUST_BE_FALSE")
    if not isinstance(permit["expected_blob_sha"], str) or not HEX40_RE.fullmatch(permit["expected_blob_sha"]):
        raise PermitBindingError("EXPECTED_BLOB_SHA_INVALID")
    if not isinstance(permit["payload_sha256"], str) or not HEX64_RE.fullmatch(permit["payload_sha256"]):
        raise PermitBindingError("PAYLOAD_SHA256_INVALID")

    # Verify cryptographic digest and HMAC-SHA256 BEFORE trusting any field
    expected_digest = compute_permit_digest(permit)
    if not isinstance(permit["permit_digest_sha256"], str) or not hmac.compare_digest(
        permit["permit_digest_sha256"], expected_digest
    ):
        raise PermitBindingError("PERMIT_DIGEST_TAMPERED")
    expected_mac = compute_permit_mac(expected_digest, signing_key)
    if not isinstance(permit["permit_mac_sha256"], str) or not hmac.compare_digest(
        permit["permit_mac_sha256"], expected_mac
    ):
        raise PermitBindingError("PERMIT_MAC_TAMPERED")

    # Verify expiration window
    t_issued = parse_utc(permit["issued_at"])
    t_expires = parse_utc(permit["expires_at"])
    t_now = parse_utc(now_utc)
    if t_expires <= t_issued:
        raise PermitBindingError("PERMIT_TTL_INVALID")
    if t_now < t_issued:
        raise PermitBindingError("PERMIT_NOT_YET_VALID")
    if t_now > t_expires:
        raise PermitBindingError("PERMIT_EXPIRED")

    # Verify exact target & payload bindings
    if permit["repository"] != expected_repository:
        raise PermitBindingError("PERMIT_REPOSITORY_MISMATCH")
    if permit["branch"] != expected_branch:
        raise PermitBindingError("PERMIT_BRANCH_MISMATCH")
    if permit["path"] != expected_path:
        raise PermitBindingError("PERMIT_PATH_MISMATCH")
    if permit["expected_blob_sha"] != expected_blob_sha:
        raise PermitBindingError("PERMIT_BLOB_SHA_MISMATCH")
    if permit["payload_sha256"] != expected_payload_sha256:
        raise PermitBindingError("PERMIT_PAYLOAD_SHA256_MISMATCH")

    return expected_digest


def _event_hash(seq: int, prev_hash: str, permit_id: str, event_type: str, details_json: str) -> str:
    return sha256_text(f"{seq}|{prev_hash}|{permit_id}|{event_type}|{details_json}")


def _connect_existing_rw(journal_path: Path) -> sqlite3.Connection:
    if not journal_path.exists() or not journal_path.is_file():
        raise JournalMissingError("JOURNAL_MISSING_NO_RECREATE")
    assert_not_reparse_point(journal_path)
    resolved = journal_path.resolve(strict=True)
    uri = "file:" + quote(resolved.as_posix(), safe="/:") + "?mode=rw"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
    except sqlite3.Error as exc:
        raise JournalTamperError(f"JOURNAL_OPEN_FAILED:{type(exc).__name__}") from None
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA synchronous = FULL;")
    con.execute("PRAGMA foreign_keys = ON;")
    return con


def _write_anchor(anchor_path: Path, journal_uuid: str, max_seq: int, tip_hash: str, consumed_ids: list[str]) -> None:
    payload = {
        "journal_uuid": journal_uuid,
        "max_event_seq": max_seq,
        "tip_event_hash": tip_hash,
        "consumed_permits_sha256": sha256_text(canonical_json(sorted(consumed_ids))),
    }
    raw = (canonical_json(payload) + "\n").encode("utf-8")
    tmp = anchor_path.with_suffix(anchor_path.suffix + ".tmp")
    tmp.write_bytes(raw)
    tmp.replace(anchor_path)


def provision_durable_journal(
    journal_path: Path,
    *,
    repository: str,
    branch: str,
    path: str,
    anchor_path: Path | None = None,
) -> dict[str, Any]:
    """Explicit offline provisioning of a fresh durable permit journal (never called on recovery)."""
    jp = Path(journal_path)
    if jp.exists():
        raise JournalError("JOURNAL_ALREADY_EXISTS")
    journal_uuid = str(uuid.uuid4())
    con = sqlite3.connect(str(jp), timeout=5.0, isolation_level=None)
    try:
        con.execute("PRAGMA synchronous = FULL;")
        con.execute("PRAGMA foreign_keys = ON;")
        con.execute("BEGIN IMMEDIATE;")
        con.execute(
            """
            CREATE TABLE journal_meta (
                id INTEGER PRIMARY KEY CHECK(id = 1),
                schema_version TEXT NOT NULL,
                journal_uuid TEXT NOT NULL,
                repository TEXT NOT NULL,
                branch TEXT NOT NULL,
                path TEXT NOT NULL
            )
            """
        )
        con.execute(
            """
            CREATE TABLE permits (
                permit_id TEXT PRIMARY KEY,
                permit_json TEXT NOT NULL,
                permit_digest_sha256 TEXT NOT NULL,
                permit_mac_sha256 TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('ISSUED','RESERVED_IN_FLIGHT','COMPLETED_VERIFIED','HOLD_UNCERTAIN')),
                writes_used INTEGER NOT NULL CHECK(writes_used IN (0, 1)),
                max_writes INTEGER NOT NULL CHECK(max_writes = 1)
            )
            """
        )
        con.execute(
            """
            CREATE TABLE journal_events (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                prev_event_hash TEXT NOT NULL,
                permit_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                details_json TEXT NOT NULL,
                event_hash TEXT NOT NULL
            )
            """
        )
        con.execute(
            "INSERT INTO journal_meta(id, schema_version, journal_uuid, repository, branch, path) "
            "VALUES (1, ?, ?, ?, ?, ?)",
            (JOURNAL_SCHEMA_VERSION, journal_uuid, repository, branch, path),
        )
        genesis_prev = "0" * 64
        details = canonical_json({"journal_uuid": journal_uuid, "repository": repository, "branch": branch, "path": path})
        eh = _event_hash(1, genesis_prev, "__GENESIS__", "JOURNAL_PROVISIONED", details)
        con.execute(
            "INSERT INTO journal_events(seq, prev_event_hash, permit_id, event_type, details_json, event_hash) "
            "VALUES (1, ?, '__GENESIS__', 'JOURNAL_PROVISIONED', ?, ?)",
            (genesis_prev, details, eh),
        )
        con.execute("COMMIT;")
    except Exception:
        if con.in_transaction:
            con.execute("ROLLBACK;")
        raise
    finally:
        con.close()

    if anchor_path is not None:
        _write_anchor(Path(anchor_path), journal_uuid, 1, eh, [])
    return {"journal_path": str(jp.resolve()), "journal_uuid": journal_uuid, "tip_event_hash": eh}


def register_permit_in_journal(
    journal_path: Path,
    permit: dict[str, Any],
    *,
    signing_key: bytes,
    anchor_path: Path | None = None,
) -> None:
    """Pre-register a sealed permit in the durable journal before execution."""
    verify_journal_integrity(journal_path, signing_key=signing_key, anchor_path=anchor_path)
    con = _connect_existing_rw(journal_path)
    try:
        con.execute("BEGIN IMMEDIATE;")
        meta = con.execute("SELECT journal_uuid, repository, branch, path FROM journal_meta WHERE id=1").fetchone()
        if (permit["repository"], permit["branch"], permit["path"]) != (
            meta["repository"], meta["branch"], meta["path"]
        ):
            raise PermitBindingError("PERMIT_JOURNAL_LOCATION_MISMATCH")
        last = con.execute("SELECT seq, event_hash FROM journal_events ORDER BY seq DESC LIMIT 1").fetchone()
        next_seq = int(last["seq"]) + 1
        prev_hash = str(last["event_hash"])
        p_json = canonical_json(permit)
        con.execute(
            "INSERT INTO permits(permit_id, permit_json, permit_digest_sha256, permit_mac_sha256, state, writes_used, max_writes) "
            "VALUES (?, ?, ?, ?, 'ISSUED', 0, 1)",
            (permit["permit_id"], p_json, permit["permit_digest_sha256"], permit["permit_mac_sha256"]),
        )
        details = canonical_json({"permit_digest_sha256": permit["permit_digest_sha256"]})
        eh = _event_hash(next_seq, prev_hash, permit["permit_id"], "PERMIT_ISSUED", details)
        con.execute(
            "INSERT INTO journal_events(seq, prev_event_hash, permit_id, event_type, details_json, event_hash) "
            "VALUES (?, ?, ?, 'PERMIT_ISSUED', ?, ?)",
            (next_seq, prev_hash, permit["permit_id"], details, eh),
        )
        consumed_ids = [
            r["permit_id"] for r in con.execute("SELECT permit_id FROM permits WHERE writes_used > 0")
        ]
        con.execute("COMMIT;")
        if anchor_path is not None:
            _write_anchor(Path(anchor_path), meta["journal_uuid"], next_seq, eh, consumed_ids)
    except Exception:
        if con.in_transaction:
            con.execute("ROLLBACK;")
        raise
    finally:
        con.close()


def verify_journal_integrity(
    journal_path: Path,
    *,
    signing_key: bytes,
    anchor_path: Path | None = None,
    expected_owner_sid: str | None = None,
) -> dict[str, Any]:
    """Verify journal existence, NTFS ACLs, SQLite integrity, permit MACs, hash chain, and anchor."""
    jp = Path(journal_path)
    if not jp.exists() or not jp.is_file():
        raise JournalMissingError("JOURNAL_MISSING_NO_RECREATE")
    acl_info = inspect_windows_path_acl(jp, expected_owner_sid=expected_owner_sid, forbid_broad_write=True)

    con = _connect_existing_rw(jp)
    try:
        ic = con.execute("PRAGMA integrity_check;").fetchone()
        if not ic or str(ic[0]).lower() != "ok":
            raise JournalTamperError("SQLITE_INTEGRITY_CHECK_FAILED")
        tables = {
            r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        }
        if not {"journal_meta", "permits", "journal_events"}.issubset(tables):
            raise JournalTamperError("JOURNAL_SCHEMA_MISSING_TABLES")
        meta = con.execute("SELECT * FROM journal_meta WHERE id=1").fetchone()
        if meta is None or meta["schema_version"] != JOURNAL_SCHEMA_VERSION:
            raise JournalTamperError("JOURNAL_META_INVALID")

        # Verify entire hash chain and replay state transitions to detect direct SQLite permit tampering
        events = list(con.execute("SELECT * FROM journal_events ORDER BY seq ASC"))
        if not events:
            raise JournalTamperError("JOURNAL_EVENTS_EMPTY")
        prev = "0" * 64
        replayed_state: dict[str, tuple[str, int]] = {}
        for idx, ev in enumerate(events, 1):
            if int(ev["seq"]) != idx:
                raise JournalTamperError(f"JOURNAL_SEQ_GAP:{ev['seq']}")
            if ev["prev_event_hash"] != prev:
                raise JournalTamperError(f"JOURNAL_CHAIN_BROKEN:{idx}")
            expected_eh = _event_hash(idx, prev, ev["permit_id"], ev["event_type"], ev["details_json"])
            if not hmac.compare_digest(ev["event_hash"], expected_eh):
                raise JournalTamperError(f"JOURNAL_EVENT_HASH_TAMPERED:{idx}")
            prev = ev["event_hash"]
            pid = ev["permit_id"]
            et = ev["event_type"]
            if et == "PERMIT_ISSUED":
                replayed_state[pid] = ("ISSUED", 0)
            elif et == "PERMIT_CONSUMED_BEFORE_PUT":
                replayed_state[pid] = ("RESERVED_IN_FLIGHT", 1)
            elif et == "PERMIT_COMPLETED_VERIFIED":
                replayed_state[pid] = ("COMPLETED_VERIFIED", 1)
            elif et == "WRITE_UNCERTAIN_HOLD":
                replayed_state[pid] = ("HOLD_UNCERTAIN", 1)

        # Verify every permit row matches its cryptographic digest, MAC, and replayed event state!
        permits = list(con.execute("SELECT * FROM permits"))
        consumed_ids: list[str] = []
        for row in permits:
            try:
                pdoc = json.loads(row["permit_json"])
            except Exception:
                raise JournalTamperError(f"PERMIT_JSON_CORRUPT:{row['permit_id']}") from None
            dig = compute_permit_digest(pdoc)
            mac = compute_permit_mac(dig, signing_key)
            if not hmac.compare_digest(dig, row["permit_digest_sha256"]) or not hmac.compare_digest(
                mac, row["permit_mac_sha256"]
            ):
                raise JournalTamperError(f"PERMIT_ROW_TAMPERED:{row['permit_id']}")
            exp_state = replayed_state.get(row["permit_id"])
            if exp_state != (row["state"], int(row["writes_used"])):
                raise JournalTamperError(f"PERMIT_STATE_TAMPERED_VS_EVENT_CHAIN:{row['permit_id']}")
            if int(row["writes_used"]) > 0:
                consumed_ids.append(row["permit_id"])

        max_seq = int(events[-1]["seq"])
        tip_hash = str(events[-1]["event_hash"])
        journal_uuid = str(meta["journal_uuid"])
    finally:
        con.close()

    # Rollback detection against optional independent monotonic anchor
    rollback_status = "ROLLBACK_UNPROTECTED_NO_INDEPENDENT_ANCHOR"
    if anchor_path is not None:
        ap = Path(anchor_path)
        if not ap.is_file():
            raise JournalRollbackError("INDEPENDENT_ANCHOR_MISSING")
        assert_not_reparse_point(ap)
        try:
            anc = json.loads(ap.read_text(encoding="utf-8"))
        except Exception:
            raise JournalRollbackError("INDEPENDENT_ANCHOR_CORRUPT") from None
        if anc.get("journal_uuid") != journal_uuid:
            raise JournalRollbackError("JOURNAL_ROLLBACK_UUID_MISMATCH")
        if max_seq < int(anc.get("max_event_seq", -1)):
            raise JournalRollbackError(
                f"JOURNAL_ROLLBACK_DETECTED:journal_seq={max_seq},anchor_seq={anc['max_event_seq']}"
            )
        if max_seq == int(anc.get("max_event_seq", -1)):
            if tip_hash != anc.get("tip_event_hash"):
                raise JournalRollbackError("JOURNAL_ROLLBACK_TIP_HASH_MISMATCH")
            consumed_digest = sha256_text(canonical_json(sorted(consumed_ids)))
            if consumed_digest != anc.get("consumed_permits_sha256"):
                raise JournalRollbackError("JOURNAL_ROLLBACK_CONSUMED_SET_MISMATCH")
        rollback_status = "ROLLBACK_CHECKED_AGAINST_INDEPENDENT_ANCHOR"

    return {
        "journal_uuid": journal_uuid,
        "max_event_seq": max_seq,
        "tip_event_hash": tip_hash,
        "consumed_permits": sorted(consumed_ids),
        "rollback_protection_status": rollback_status,
        "acl": acl_info,
    }


def consume_permit_atomic(
    journal_path: Path,
    *,
    permit: dict[str, Any],
    signing_key: bytes,
    now_utc: str,
    expected_repository: str,
    expected_branch: str,
    expected_path: str,
    expected_blob_sha: str,
    expected_payload_sha256: str,
    anchor_path: Path | None = None,
    expected_owner_sid: str | None = None,
) -> dict[str, Any]:
    """Verify journal + sealed permit, then atomically consume one-shot write budget BEFORE PUT."""
    verify_journal_integrity(
        journal_path,
        signing_key=signing_key,
        anchor_path=anchor_path,
        expected_owner_sid=expected_owner_sid,
    )
    verify_sealed_permit(
        permit,
        signing_key=signing_key,
        now_utc=now_utc,
        expected_repository=expected_repository,
        expected_branch=expected_branch,
        expected_path=expected_path,
        expected_blob_sha=expected_blob_sha,
        expected_payload_sha256=expected_payload_sha256,
    )

    con = _connect_existing_rw(journal_path)
    try:
        con.execute("BEGIN IMMEDIATE;")
        meta = con.execute("SELECT journal_uuid FROM journal_meta WHERE id=1").fetchone()
        row = con.execute("SELECT * FROM permits WHERE permit_id=?", (permit["permit_id"],)).fetchone()
        if row is None:
            raise PermitBindingError("PERMIT_NOT_REGISTERED_IN_JOURNAL")
        if not hmac.compare_digest(row["permit_digest_sha256"], permit["permit_digest_sha256"]) or not hmac.compare_digest(
            row["permit_mac_sha256"], permit["permit_mac_sha256"]
        ):
            raise PermitBindingError("PERMIT_MISMATCH_WITH_JOURNAL")
        if row["state"] != "ISSUED" or int(row["writes_used"]) != 0:
            raise PermitConsumedError(f"PERMIT_ALREADY_CONSUMED_OR_HELD:state={row['state']}")

        cur = con.execute(
            "UPDATE permits SET state='RESERVED_IN_FLIGHT', writes_used=1 "
            "WHERE permit_id=? AND state='ISSUED' AND writes_used=0",
            (permit["permit_id"],),
        )
        if cur.rowcount != 1:
            raise PermitConsumedError("PERMIT_ATOMIC_CONSUME_LOST_RACE")

        last = con.execute("SELECT seq, event_hash FROM journal_events ORDER BY seq DESC LIMIT 1").fetchone()
        next_seq = int(last["seq"]) + 1
        prev_hash = str(last["event_hash"])
        details = canonical_json({
            "expected_blob_sha": expected_blob_sha,
            "payload_sha256": expected_payload_sha256,
            "now_utc": now_utc,
        })
        eh = _event_hash(next_seq, prev_hash, permit["permit_id"], "PERMIT_CONSUMED_BEFORE_PUT", details)
        con.execute(
            "INSERT INTO journal_events(seq, prev_event_hash, permit_id, event_type, details_json, event_hash) "
            "VALUES (?, ?, ?, 'PERMIT_CONSUMED_BEFORE_PUT', ?, ?)",
            (next_seq, prev_hash, permit["permit_id"], details, eh),
        )
        consumed_ids = [
            r["permit_id"] for r in con.execute("SELECT permit_id FROM permits WHERE writes_used > 0")
        ]
        con.execute("COMMIT;")
        if anchor_path is not None:
            _write_anchor(Path(anchor_path), meta["journal_uuid"], next_seq, eh, consumed_ids)
        return {"permit_id": permit["permit_id"], "state": "RESERVED_IN_FLIGHT", "event_seq": next_seq, "event_hash": eh}
    except Exception:
        if con.in_transaction:
            con.execute("ROLLBACK;")
        raise
    finally:
        con.close()


def finalize_permit_outcome(
    journal_path: Path,
    *,
    permit_id: str,
    final_state: str,
    details: dict[str, Any],
    anchor_path: Path | None = None,
) -> dict[str, Any]:
    """Transition RESERVED_IN_FLIGHT -> COMPLETED_VERIFIED or HOLD_UNCERTAIN (never back to ISSUED)."""
    if final_state not in ("COMPLETED_VERIFIED", "HOLD_UNCERTAIN"):
        raise JournalError(f"INVALID_FINAL_STATE:{final_state}")
    event_type = "PERMIT_COMPLETED_VERIFIED" if final_state == "COMPLETED_VERIFIED" else "WRITE_UNCERTAIN_HOLD"

    con = _connect_existing_rw(journal_path)
    try:
        con.execute("BEGIN IMMEDIATE;")
        meta = con.execute("SELECT journal_uuid FROM journal_meta WHERE id=1").fetchone()
        cur = con.execute(
            "UPDATE permits SET state=? WHERE permit_id=? AND state='RESERVED_IN_FLIGHT' AND writes_used=1",
            (final_state, permit_id),
        )
        if cur.rowcount != 1:
            raise JournalTamperError("PERMIT_FINALIZE_STATE_INVALID")
        last = con.execute("SELECT seq, event_hash FROM journal_events ORDER BY seq DESC LIMIT 1").fetchone()
        next_seq = int(last["seq"]) + 1
        prev_hash = str(last["event_hash"])
        d_json = canonical_json(details)
        eh = _event_hash(next_seq, prev_hash, permit_id, event_type, d_json)
        con.execute(
            "INSERT INTO journal_events(seq, prev_event_hash, permit_id, event_type, details_json, event_hash) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (next_seq, prev_hash, permit_id, event_type, d_json, eh),
        )
        consumed_ids = [
            r["permit_id"] for r in con.execute("SELECT permit_id FROM permits WHERE writes_used > 0")
        ]
        con.execute("COMMIT;")
        if anchor_path is not None:
            _write_anchor(Path(anchor_path), meta["journal_uuid"], next_seq, eh, consumed_ids)
        return {"permit_id": permit_id, "state": final_state, "event_seq": next_seq, "event_hash": eh}
    except Exception:
        if con.in_transaction:
            con.execute("ROLLBACK;")
        raise
    finally:
        con.close()
