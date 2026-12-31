# DA-B3-TRUSTED-CAPTURE-RUNTIME-R01 — Runtime verification

Date: 2026-12-29 ICT (direct UI observation around 19h). Authorization: READ_ONLY SANDBOX.
Overall: **BLOCKED — TRUSTED_CAPTURE_AUTHORITY**, read-only verification completed with partial coverage.
Master Timeline V2.0, MASTER HANDOVER V1.3, R17 Integration 63/63 and Exchange Document Authority R01 46/46 historical PASS_ISOLATED retained. Issuer Authority / AT-07 unchanged. REAL_ROOT remains null; production HOLD.

## Duplicate-execution gate

Direct Apps Script Executions UI inspected at start and end with real-time refresh enabled: four visible completed Editor/HEAD runs (A2_Preflight, A2_Persist, A2_Resume, A2_Rollback) on 28 December, no active or duplicate runtime-verification execution. Trigger UI: 0 visible. This is a scoped observation of the current account/project, not a worldwide mutual-exclusion attestation or proof against invisible offline work.

## TC01 — PARTIAL

| Gate | Status | Evidence |
|---|---|---|
| Script ID | PASS_SCOPED | Project overview: 1kX633dtTQOEwzwTE1nvrCFZD49u1x0N14sXjyDFBdBgoYy4dCHmrH4PP |
| Binding | PASS_SCOPED | Overview link identifies DATA ANALYST — B INTEGRATION SANDBOX, workbook 1awaIB8ksA-qCaTaMO3zOoFFoSlmSLnl23peRPLsdZ24 |
| Separation | PASS_SCOPED | Both IDs differ from the production historical handover pins; production not accessed |
| Operator | PASS_SCOPED | UI project role = Owner; same signed-in account in workbook ownership and sample evidence ACL |
| Effective execution principal | UNVERIFIED | Historical Editor/HEAD runs not proof of independently authenticated effective principal during capture; no execution permitted/performed |
| Deployment | VERIFIED_ABSENT_SCOPED | Deployment management UI shows project not deployed; no active/archived version visible |
| Manifest/scope | PASS_SCOPED | V8, Stackdriver, Asia/Ho_Chi_Minh; Advanced Drive v3; external_request, spreadsheets.currentonly, drive.file; 20/20 source inventory match |

Current editor source is mutable HEAD, not an authenticated versioned deployment identity. The scopes are static manifest declarations and UI-visible grants, not proof of an effective token or secret access. No OAuth/credentials/token was read.

## TC02 — PARTIAL

Direct editor inventory contains 20 source files. Clipboard UTF-8 digests match the pre-R02_C01 source backup. The backup ZIP, HNX R02 historical candidate ZIP and Exchange Authority R01 ZIP hashes and CRC were rechecked; transcribed source hashes compared with actual extracted backup bytes. See LIVE_SOURCE_COMPARISON.csv and ARTIFACT_PROVENANCE.csv. No new candidate or source write.

- No RunHnxIntegratedR02.gs, ApprovedInput.gs, HnxProfileReader.gs, HnxDisclosureChain.gs, or HnxChainR02.gs in current runtime inventory. No installed library supplying those modules was visible. The historical R02 run report records both temporary files removed and 20/20 rollback. Therefore historical capture is not evidence of a currently deployed HNX capture path.
- Current ColdFinanceSandbox.gs: lines 1–12 historical issuer/discovery logic, 33–80 historical Drive metadata/bytes/hash validation, 132–141 Drive fetch/save, 657–667 link/hash handling. BIntegrationSandbox.gs: historical B4 and isolated fixture integration (around lines 98 and 248). Neither establishes the new R01 trusted receipt path.
- R02 candidate src/RunHnxIntegratedR02.gs (around 1410–1441): explicit SANDBOX Script/Spreadsheet binding, owner-approved input gate, UrlFetchApp.getRequest and fetch; getResponseCode, getAllHeaders (unique Content-Type and Location), getContent; Utilities SHA-256, Date.now, private Drive Advanced Service ZIP creation with size/hash metadata and log. Raw bytes are bytes exposed by HTTPResponse.getContent, not TLS packets or independent wire-level attestation.
- R02 candidate src/HnxIntegratedR02.gs (around lines 38–100): bounded request and per-body hash, observedAt and elapsedMs, TLS verification requested, redirect auto-follow off, explicit permitted 302 target/body validation, official chain proof and PDF link/hash binding. Only eligible response bytes are retained; rejected/invalid PDF is not guaranteed to be in archive. No independent signature or attestation of observation time; document scope remains unverified. Candidate can capture limited, accepted metadata/bytes; current live capability not exercised.
- Historical source proof: deps/run/REPORT.md and execution records show TIG then CEO, validated discovery/redirect and PDF attempt. PDF HTTP 200 body was truncated/invalid and did not produce document. Later historical deps/range/checkpoint.json shows ASSEMBLED_ENVELOPE_PASS, 16 HTTP Range records, strong ETag "6ae46102-78111d", 7,868,701 bytes, assembly SHA-256 d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601; structure NOT_TESTED. This is historical checkpoint evidence, not new acquisition or authorization. Documents and financial data remain unverified.
- Four reusable modules (IRRegistryProvider, HnxProfileReader, HnxDisclosureChain, HnxChainR02) match byte-for-byte between verified R02 candidate and Exchange Authority's legacy copy (MODULE_COMPARISON.csv). No new copy installed. Reuse source as-is is feasible at source level; runtime integration not demonstrated.

## TC03 — BLOCKED

Direct observations: owner account can edit project HEAD, is visible owner of bound workbook and sampled restricted evidence file; project has no independent deployed version; Drive v3 and drive.file permit app-scoped evidence creation. The sample ACL is not a survey of every archive. No independent custodian, protected key store or verifier root was evidenced. Script Properties not opened because values may contain secrets. Secret contents/existence and any external key custody remain unverified. Static permitted access is not proof of an attacker having access; it establishes that the visible ownership plane does not supply independence.

Authority artifact src/exchange_document_authority.js:
- lines 3, 33–39: Node crypto/fs/vm and isolated Python comparator; not directly runnable unchanged as GAS.
- lines 41–56: REAL_ROOT = null, Ed25519 public key, 64-byte detached signature on canonical exact receipt; input may not supply its own trusted real key.
- lines 57–83: bind snapshot pin, queue-row hash, issuer symbol/exchange/name/issuerId/ISIN, independent HNX and VSDC directory captures, profile/article/optional redirect/PDF, receipt content type/status/URL/Location/time/TLS/follow-redirects, bytes from proof-store readback. Source age strictly under 24h. Receipt fields do not by themselves prove measurement or key custody.
- lines 89–106: independent directory comparison, disclosure-chain reconstruction, no future publication, PDF hash/binding and header/EOF; verify age again at completion. No financial promotion.
- lines 109–114: real root unset, separate synthetic lane only.

Gaps:
1. No independent authenticated capture runtime identity and immutable/reviewed version pin.
2. No independently controlled Ed25519 signing/verification receipt path evidenced; existing GAS source and Drive receipts contain SHA-256 but are not independent signatures. A key in the same mutable project or workbook, or a service blindly signing caller-supplied hashes, cannot establish this boundary.
3. R02 discovery did not acquire the two independent directory roles HNX/VSDC required by this exact verifier. Metadata schema requires explicit nulls and TLS/follow-redirects evidence, which must be faithfully measured/normalized rather than guessed. Receipt source freshness means historical evidence cannot be promoted to a fresh trusted capture.
4. R01 verifier requires one PDF response status 200 and application/pdf. Historical PDF actually completed via 206 range assembly, which is not a 200 response. Do not relabel or synthesize transport metadata. Either actual complete 200 capture, or separately reviewed range-aware contract preserving each 206 record, ETag, byte counts, content ranges and assembly hash; no weakening existing authority.

## Smallest next step (not performed)

Supervisor should first identify an already authorized, independent runtime/custodian, distinct from queue/editor/evidence mutability and authenticated independently of job input. Confirm reviewed runtime/version fingerprint, identity/access control and public verification key provisioning separately from queue/receipt. Verify it can observe actual transport and bytes, enforce approved source roles and policy, create authentic signed canonical receipts and provide immutable or independently verified readback. No self-signed root, synthetic substitution, blind hash signing or new paid KMS. Use existing Node/Python verifier unchanged where compatible. Prove the boundary using one explicitly authorized bounded runtime action later; if the available environment cannot supply independence, stay BLOCKED, keep REAL_ROOT null. If a live probe is required for GAS identity or new source capture, require narrow separate approval, specify the observation and stop conditions; this task does not authorize it. No code changes proposed to existing historical gates or R17 extraction.

## Audit boundary / handoff

0 GAS executions, 0 HNX/SSI/IR source GET, 0 source/sheet/queue/ACL/production mutations. 0 key creation or secret reads. No Billing/KMS/Worker/trigger/spreadsheet, no Provider, no OCR/CI or Gemini, no A2 modification. No historical 46 or 63 test suite reruns. Work quota not observable. Existing archive metadata and source are historical evidence, not direct new capture. Direct UI observations in this packet are a manually transcribed record with no embedded screenshots and no raw source or private personal account email; the SHA-256 bundle manifest authenticates file integrity only, not runtime identity. No claim of independently signed receipt or new trusted authority PASS.
