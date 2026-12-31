# DA-B3 — Exchange Document Authority R01
2026-12-29 ICT | Master Timeline V2.0 / B3
**PASS_ISOLATED — synthetic signed evidence verification only; real Provider BLOCKED.**

## What changed
New sibling `src/exchange_document_authority.js` plus a small Python bridge to the
existing R01 HNX/VSDC labelled identity comparator. The actual R01 Provider,
real authority gate, proof store, archive reader, R02 registry readers,
HNX chain readers and queue seam are byte-identical to their source packages.
R17 is not modified or included as a replacement. See evidence/baseline_pins.json.

The new verifier authenticates canonical receipt bytes (Ed25519, external
trust root), binds the exact queue-row fingerprint, snapshot pin, issuer
identity, official HNX/VSDC directory detail routes, exchange profile,
article, optional bounded redirect and exact linked PDF bytes. Each raw
role is read back from the pinned historical quarantine store. Duplicate
roles, conflicts, invalid transport, stale/future evidence and nonmatching
attachment are refused. The maximum evidence lifetime is 24 hours,
a conservative *proposed isolated-scope* technical limit, not a production policy.
PDF envelope checks do not prove semantic completeness, period/scope, extraction,
or financial validity. HNX listed route only; other exchanges/route shapes
fail closed. Non-financial sector eligibility and actual financial period
remain unverified.

Output includes only an exact document and provenance. Even in positive
synthetic tests: provider_ready=false, issuer_authority=UNVERIFIED,
queue_admission=BLOCKED, financial_verification=PENDING, valuationAllowed=false.
No queue row write, new lease, worker execution, trigger, external request,
or production change. The proof is not a single-use claim token; replay
prevention at actual admission is the existing Worker/lease responsibility,
and no admission code is enabled here.

## Run
Requires Node.js 24 (node:sqlite), Python 3 (standard library only).
From extracted folder:
    sha256sum -c SHA256SUMS.txt
    node test/exchange.test.js
The test generates temporary synthetic keys, HTML, PDF envelopes and SQLite
stores, then deletes all temporary state. No actual private key is included.
The synthetic lane is explicit and cannot bootstrap real authority.

## Critical blocker / next gate
REAL_ROOT is deliberately null. No independently authenticated trusted
capture runtime/public key was available in the supplied candidates. TLS,
status and time are signed assertions by an external capture service, not
independently proved by the receipt alone. Do not set REAL_ROOT from a queue
row, receipt, self-generated test key or historical archive. No live claims.
Next decision: establish an independently trusted SANDBOX capture/runtime
identity and public trust anchor; verify live official HNX/VSDC transport,
with bounded request budget and source binding; then implement a separate
reviewed scoped admission seam preserving lease, row identity and existing
R17 binding. Existing generic Provider readiness MUST NOT be used to bypass
the Authority Gate. One real BCTC cold run after those gates, no production.
No outstanding parser enhancement is justified by this evidence.

## Rollback
This ZIP is additive isolated-only; remove the new sibling branch and keep
the original pinned Gate/Provider. All legacy source files remain unchanged.
No live rollback required; no live writes occurred.

# Range-aware extension — TC-E04 (2026-12-29 ICT)
This is a versioned isolated copy of the existing R01 verifier, not a new
parser or replacement Worker. The original HTTP 200 receipt schema and behavior
are preserved. The explicit signed schema `DA_EXCHANGE_DOCUMENT_AUTHORITY_R01_RANGE_206`
uses the same entry points, root, lane, source set, row/snapshot binding,
issuer and disclosure-chain verification, clock and fail-closed result.

For Range 206, `sources.pdf` has precisely:
- `transport: "HTTP_206_RANGE"`, `url`, `size`, `sha256`, `etag`, `chunkSize: 524288`, `parts`.
- Each ordered part has `ref` (immutable archive ref), `capture` (actual recorded
  `url,status,headers,invalidHeaders,requestRange,requestIfMatch,size,sha256,elapsedMs,observedAt`)
  and `transport` (explicit trusted capture assertions:
  `tlsVerified:true,followRedirects:false,location:null,requestAcceptEncoding:"identity"`).
- Each part archive receipt must be exactly the canonical merge of capture,
  transport, `bytes: capture.size` and ISO `captured_at` from observedAt. The
  full signed receipt authenticates all of these fields, including the assembly
  pin and ordered refs. Missing observations cannot be synthesized.
- Existing Acquisition/Range core code is byte-identical to the historical
  package. The new adapter reuses daRangeHeaders_, daRangeCheck_, daRangeStrong_,
  and daAcqEnvelope_. It accepts only exactly normalized selected headers from
  that capture contract, rejects invalid/ambiguous/unexpected headers, and keeps
  all accepted metadata. This is NOT full raw-wire header capture or TLS packet
  attestation. No relaxed application/octet-stream MIME allowance: keep
  application/pdf required by the original Authority.
- Bounded scope: 8,000,000-byte maximum, 524,288-byte chunks, at most 16; first
  probe requests 0–524287 and has no If-Match; every subsequent request binds the
  same strong ETag via If-Match; exact expected ranges and contiguous coverage,
  no gap, overlap, duplicated refs, off-host or changed URL, encoded or multipart
  representation, or mismatched length/hash. Require chronological non-overlapping
  request times and every request start within the original strict 24h evidence
  horizon; first request at/after article capture. Verify full byte SHA and
  PDF header/startxref/EOF via legacy envelope check, then original R01 gate.
- No aggregate HTTP 200 is created. Range result has transport.mode and
  partStatus=206, part count, ETag, assembly hash/size, and captured time bounds.
  The result remains scoped document readback, never a claim or generic ready bit.

## Evidence
Run both targeted suites in the extracted bundle:
    node test/range_authority.test.js
    node test/exchange.test.js
The latter is an affected regression because the existing shared verifier changed,
not a repeat of unrelated R17 or legacy suites. 54/54 new, 46/46 affected R01 PASS.
The 16-part signed synthetic case uses 7,868,701 bytes and validates the full
isolated authority path. Synthetic keys are temporary and not saved.

For historical real transport replay only, provide the exact authorized
archive identified in evidence/source_delta_pins.json:
    node test/historical_range_replay.js /path/to/exact-historical-range.zip
The reader requires exact historical archive hash/size, CRC and 18/18 entries;
no PDF or historical archive redistributed here. It reassembled all 16
actual HTTP 206 responses to 7,868,701 bytes and matched the existing document
SHA-256. The actual acquisition span is 112,003,148 ms (>24h); the historical
capture also lacks the new independent signed receipt and explicit per-part
trust assertions. The replay cannot qualify for fresh authority. No old data
or timestamp was relabeled; no trusted receipt was manufactured. Envelope
checks are not full PDF structural or accounting validity checks.

## Open gate
REAL_ROOT remains null; real Provider, queue, worker, financial verification
and valuation remain blocked/unverified. TC-E04 transport mismatch is mitigated
in isolated code only. TC-E01/E02/E03/E05 remain open as documented Work B3.
No production, source deployment, receipt signing by a real identity, network
request, live retrieval, R17 modification, or permission mutation occurred.

Rollback: retain the original R01 ZIP untouched. Remove the Range copy (or
restore the original R01 verifier and remove the new transport adapter);
the preexisting legacy modules remain byte-identical.
