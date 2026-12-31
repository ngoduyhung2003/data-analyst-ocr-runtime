# ERROR_REGISTRY_DISPOSITION — READY LIFECYCLE HARDENING R01

- **P02-E01 (Receipt identity mismatch):** `RESOLVED_PASS_ISOLATED` — READY/STOP/EXIT bind `session_id`, `authority_db_uuid`, `attempt_id`, `nonce`, `pid`, `lease_id`, `stop_file_sha256` against durable `ready_admissions`.
- **P02-E02 (Stale active Authority lease):** `RESOLVED_PASS_ISOLATED` — Controller detects physical `watch.lock == FREE` while DB `leases['watcher']['active'] is True`, persists `HALT_RECONCILE_REQUIRED`, and raises `STALE_AUTHORITY_LEASE_RECONCILE_REQUIRED`.
- **P02-E03 (Single-use admission violation):** `RESOLVED_PASS_ISOLATED` — Serialized durable `ready_admissions(role PRIMARY KEY)` in `authority.db` (`BEGIN IMMEDIATE` + `PRAGMA synchronous=FULL`).
- **P02-E04 (Incomplete closure evidence):** `RESOLVED_PASS_ISOLATED` — Full candidate evidence package with raw logs, diff, manifest, and safety readback.
- **P02-E05 (Admission race):** `RESOLVED_PASS_ISOLATED` — Verified by `T04` concurrent 2-Watcher race (exactly 1 wins, 1 fails closed).
- **P02-E06 (Receipt crash inconsistency / overwrite):** `RESOLVED_PASS_ISOLATED` — `_publish_receipt_once()` uses unique `.tmp` + `flush()` + `os.fsync()` + atomic `os.link(tmp, path)` (never overwrites via `os.replace`); partial/malformed JSON fails closed (`RECEIPT_MALFORMED_OR_PARTIAL`).
