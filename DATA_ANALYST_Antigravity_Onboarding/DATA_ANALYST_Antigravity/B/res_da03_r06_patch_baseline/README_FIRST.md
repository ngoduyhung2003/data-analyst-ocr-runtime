# RES-DA03 — R06 validation patch R01
Date: 2026-12-20 (Owner local date).
Status: PASS_ISOLATED_SCOPED / CANDIDATE_ONLY. Not deployment approval.
Project: DATA ANALYST, Master Timeline V2.0 unchanged. Research Lab capability upgrade round 2.
Baseline: DATA_ANALYST_B_FINANCIAL_TABLE_BINDER_R06_CANDIDATE.zip pinned in BASELINE_PIN.json. Latest project-manager checkpoint beyond R06 is not independently known; reconcile before applying.

## What changed
Only one execution source file: deploy/coordinate_binder.py. Exact delta in DIFF_FROM_R06.patch. Schema identifier changed to b-financial-table-binder-r06-da03-r01-v1; downstream compatibility MUST be checked. No modifications to the original ZIP, OCR runtime, app, Drive, Sheets, GAS, SSI, production, or permissions.

| Finding | Scoped disposition |
|---|---|
| DA03-F01 total assets 280 not supported | PATCHED_ISOLATED. Require observed form/regime pair in title region (B01a-DN + 99/2025/TT-BTC → 280; supported legacy B01-DN + 200/2014/TT-BTC → 270), exact total-assets label + matching optional arithmetic suffix. Unknown/ambiguous pairs or conflicting code → NEEDS_REVIEW. These are narrow observed schema profiles, not a universal/legal form registry. |
| DA03-F02 period date missing still PENDING | PATCHED_ISOLATED. Require explicit valid date/period range and bound column evidence; reject missing/conflicting/low-confidence evidence. Inherit only through accepted contiguous continuation. Report period_date/start/basis and evidence. Quarter title alone does not establish duration; no calendar/fiscal year assumption. |
| DA03-F03 qualified operating cash flow label accepted | PATCHED_ISOLATED. Exact canonical label, plus conservative nearby uncoded label fragment guard; qualification → NEEDS_REVIEW. Keep raw value, do not normalize/repair. Wider or missed OCR label fragments remain possible. |
| DA03-F04 cumulative parent misidentified as balance leaf | NEW_FINDING, PATCHED_ISOLATED. Initial targeted test found R06 leaf recognition incorrectly selected “đầu năm / cuối quý” in cumulative parent. Skip such parent-only hits; explicit statement-family mismatch fails closed. Require explicit YTD parent evidence. |

No auto VERIFIED. Raw source values remain available for review. Document-level PENDING is still candidate page binding, NOT global indicator verification. Labels and profile matching intentionally favor abstention over false positive. Scope/unit logic and whole document transport remain the existing R06 design.

## Tests and integrity
- NEW: 30/30 targeted synthetic coordinate fixture tests through bind_document(), including positive modern/legacy profile, source date/range, continuation, conflicting evidence, qualified/wrapped label, low confidence, YTD, quarter, all-six positive control, family mismatch. exit 0.
- Ported R06 pure binder regression: 17/17 against untouched R06, 17/17 against patch (one intentionally changed expectation: legacy POS5 without exact period evidence must now abstain). Excludes two original Windows/R05 packaging integrity checks, not represented as rerun. exit 0 both.
- Initial 23/25 pass, 2 failures documented (F04); original failure log preserved. Final suite includes additional tests.
- Coordinate replay uses manually transcribed CEO PDF labels and values with manufactured coordinates/context, NOT actual OCR. Source PDF SHA-256 d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601. On controlled fixture 280 passes as PENDING, missing date and qualified CF20 abstain. Does NOT verify CEO financial data; actual PDF OCR calls = 0.
- Diff replay against original source byte-for-byte equals patched source, exit 0.
- Package SHA256SUMS.txt covers all files besides itself. Baseline identity is separate from correctness.

## Reproduce offline
From extracted patch root (Python stdlib only):
  PYTHONPATH=deploy python -B tests/test_da03_patch.py
  PYTHONPATH=deploy python -B tests/regression_r06_port.py
On PowerShell: set $env:PYTHONPATH=(Resolve-Path .\deploy).Path then run python -B tests\test_da03_patch.py and python -B tests\regression_r06_port.py. No installation required.
The original baseline can run the ported regression by pointing PYTHONPATH to original deploy. Test fixtures not meant for production. Evidence logs are raw stdout/stderr and process exit codes, not runtime attestation.

## Integration decision / remaining limits
1. DATA ANALYST Project Manager compares CURRENT source and schema against pin. If different, review/rebase scoped delta only. Do not replace newer code. No R07 production candidate implied.
2. Run pinned real BCTC in existing authorized isolated OCR/Binder workflow when environment permits. R06 page_ocr.py currently invokes single-page bind(), not bind_document(); integration must prove document-level extraction actually called, plus passage of scope, period, form, token evidence and schema consumption. No second Worker.
3. CEO income statement quarter/year title may still lack explicit date range on its own page; cover scope context may be missing. Both should be reviewed using real source evidence, not invented metadata. CF20 qualification remains semantic review (no AI call required or approved). Full source profile registry, issuer/year/scope cross-statement validation, OCR security, runtime, end-to-end and schema consumer compatibility remain unverified. Reconcile with existing registry rather than duplicating production.
4. No additional research of native Agent Skill; Python first; semantic AI only for genuinely unresolved evidence if authorized. Keep historical PASS and Master Timeline V2.0 unchanged.
5. No production deployment, remote request, OCR container, Apps Script, data write, or billing authorized by this candidate.
