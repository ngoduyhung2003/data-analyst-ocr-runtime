# Proposed disposition — IRX R02
No change to central Error Registry. Do not close live issues just because a synthetic test passes.
| Error ID | R02 disposition | Direct evidence / remaining gate |
|---|---|---|
| IRX-01 HOSE dynamic routing | OPEN | Historical web observations only. No current official discovery capture or provider enablement. |
| IRX-02 actual IR absence | OPEN; SAFE_ISOLATED | G05 fixture: NOT_LISTED_IN_CAPTURE vs UNKNOWN; never NOT_FOUND. Real absence not tested. |
| IRX-03 cross-boundary identity | MITIGATED_ISOLATED | G09/G10/G11/G12 actual cloned adapter with fake sheets: wrong exchange/name/ID/proof/version no claim/write/read. Mid-invocation change refused. Real producer binding and shared lock unverified. |
| IRX-04 evidence/version/persistence | PARTIAL | G01–G04/G11 SHA-256, canonical snapshot, TTL/ref metadata, raw readback. HNX history re-derived local. Independent real issuer proof, durable backend, refresh policy remain open. |
| IRX-05 transport safety | PARTIAL | G07 canonical cap, refuse real URLs, redirect, non-200, body oversize, unbound cached link, budget. No live DNS/IP/redirect/cancellation/timeout controls or permission proof. |
| IRX-06 Provider/current contract | MITIGATED_ISOLATED; LATEST_SOURCE_UNVERIFIED | Actual R02_C01 core and adapter exact; legacy Provider readiness/resolve and one cloned adapter execution; source pin as 17/12 and HNX integrated candidate. R17.3B is binder, not latest routing. Not a GAS drop-in replacement. |
| IRX-07 contradictory/global duplicates | MITIGATED_ISOLATED | G05/G06 reject contradictory fields, global symbol/legal ID ambiguity, duplicate URL. Real registry source still absent. |
| IRX-08 UPCoM dynamic routing | OPEN | No inferred mapping by shared HNX URL. UPCOM row quarantined. |
| IRX-R02-L01 | OPEN | Recovery deliberately refused for preexisting COMMIT_PENDING; real writer attestation/transactional reconciliation needed. |
| IRX-R02-L02 | OPEN | Trust pins supplied by fixture authority; current real independent issuer directory, real transport and persistent proof backend not implemented. |
