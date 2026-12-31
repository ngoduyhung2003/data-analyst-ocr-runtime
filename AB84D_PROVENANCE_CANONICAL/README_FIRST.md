# AB84D Authoritative Provenance Store V3 (R01)

- **Task ID**: `AB84D-PROVENANCE-STORE-V3-R01`
- **Checkpoint**: `D3.6c3b` | **Milestone**: `8 — Autonomous Supervisor`
- **Status**: **`PASS_ISOLATED`** *(Isolated offline development only — NO production `provenance.db` or `PROVENANCE_ANCHOR.json` created or activated)*

## 1. Architecture & Components
- `provenance_anchor.py`: Canonical path constants (`D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL\provenance.db`, `PROVENANCE_ANCHOR.json`), symlink/alias/traversal/NTFS-reparse-point (`FILE_ATTRIBUTE_REPARSE_POINT`) rejection, exclusive (`xb`) anchor creation, and SHA-256 pinned verification.
- `provenance_store_v3.py`: Single authoritative SQLite store (`Schema v3.0`) for `proposals → admissions → handoff_sessions` + `provenance_meta` + `provenance_journal`, WAL initialized exclusively by writer, and strict read-only `read_provenance_readonly()` (`mode=ro` + `PRAGMA query_only=ON` + single `BEGIN DEFERRED` snapshot + zero write PRAGMAs).
- `init_canonical_provenance.py`: One-shot Owner initializer requiring `--confirm-owner-init`.
- `test_provenance_store_v3.py`: 7 test methods covering all 17 required scenarios (`7/7 PASS`, `0.919s`, `ACTUAL_EXIT_CODE=0`) under verified `offline_test_guard`.

## 2. Trust Boundary & Limitations
- Cooperative local host boundary: protects against arbitrary caller DB paths, copied/substituted DBs, symlink/NTFS-junction redirection, WAL bypass, metadata/DDL tampering, duplicate `TASK_ID`/`SESSION_ID`/`PERMIT_ID`, and Permit mismatches.
- Does **not** defend against same-user OS compromise, Administrator compromise, or coordinated rollback of both `provenance.db` and `callback.db` without an off-host high-water mark.
