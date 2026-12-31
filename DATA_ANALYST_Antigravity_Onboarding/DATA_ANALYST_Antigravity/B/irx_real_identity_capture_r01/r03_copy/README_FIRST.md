# DATA ANALYST — IR SOURCE ROUTING R03 — persistent evidence increment
23/12/2026 (Vietnam). RES-DA-IRX-SOURCE-ROUTING-R03.
Checkpoint: R02 PASS_ISOLATED accepted by Supervisor. R03 OFFLINE BACKEND + FACADE CANDIDATE. Overall PARTIAL — B3 BLOCKED. Master Timeline V2.0 untouched.
 
## What changed
R03 implements a durable local SQLite proof snapshot, read-only reopen, required externally supplied content-manifest pin, exact object set and role/byte check, no overwrite or automatic recovery. 9 real archived objects, 3 real issuer profiles imported from the already accepted R02 ZIP, all QUARANTINE. Python sqlite3 independently read all objects and compared bytes with the pinned original archive; no new HNX pipeline execution, source fetch, PDF or OCR. Snapshot pin is a content integrity anchor, not an independent authority attestation.
R03 Node facade reuses R02 registry verification through a four-site reader callback patch, actual cloned R02 adapter and core. Synthetic proof records only can obtain readiness and FOUND; registryVersion binds pinned snapshot and R02 registry version. Readback on every readiness/resolve/checkRow rehashes all objects and validates membership. Actual clone proof-bound admission, lease fence, immutable receipt, and PENDING evidence retained. A real historical provider always returns unavailable. Latest actual production producer and adapter not available in the inspected transfer.
 
## Scope
No live activation, no real authority ingestion implementation: independent issuer legal ID and current directory missing. No DNS/IP/redirect/timeout/cancellation or production transport. No shared cloud backend or GAS binding. Local SQLite is not a plan for a new production database. Atomic exclusive creation, transaction, read-only reopen and external pin checked. A crash may leave an unusable partial file; no retry or auto-repair. External pin must be held by reviewer; receipt in this package is research-derived, not independently signed. Filesystem owner can modify data and code; this is a scoped integrity reference, not an adversarial OS security boundary.
A single Node SQLite connection reads one transaction per proof read; repeated rehash is correct but not a benchmark of scale. Node built-in sqlite was used; Node 24.24.0 tested; Node 22 compatibility not verified this turn. Python 3.12.16 performed separate cross-read.
 
## Reproduce
In isolated scratch: Python 3.12, Node 24, no dependency install:
1. python src/prepare_r02.py (verify exact accepted R02, unpack locally and replay limited reader patch)
2. python src/independent_sqlite_readback.py (reopens bundled DB and compares 9 objects and 3 bindings against R02 ZIP)
3. node test/r03.js (24 targeted cases, no network)
Optional rebuild: python src/import_history.py new_import; node src/build_snapshot.js new_import new_proof.sqlite. New database may differ in physical bytes/version of SQLite; logical snapshot digest must match. No overwrite existing.
 
## Evidence
- evidence/R02_ACCEPTED.zip: original externally accepted hash 48f0a3aaeabd22bb415ee702d06ba0a39dd6d23f72b04bce5291c8f747f65cc1.
- evidence/HISTORICAL_PROOF_STORE.sqlite: actual populated database; results/history_create.json holds logical snapshot pin and file SHA. Not production storage.
- results/independent_sqlite_readback.json and results/r03_tests.log/exit, docs/reader.patch.
- results/source_scope.json records inspection of pinned available historical transfer, not current HEAD. No full producer source acquired.
- Prior five test groups count 48+31+130+10+3=222, not 269. Additional 47 tests not substantiated by pasted Supervisor summary; 12 R01 gap-reproduction checks excluded. R03 does not repeat accepted historical regressions without new evidence; 24 targeted cases include adapter clone integration.
 
## Stop and next
No R04 for additional synthetic tests. The next real blocker is current independent directory with authoritative issuer legal ID and a source profile tying the same exact symbol/board/name/ID; current source/producer/adapter revision needed. Absence of evidence is not evidence of absence. Only Supervisor can authorize scoped actual issuer proof collection and eventual B3 gate.
