# DATA ANALYST — B GRID EXTRACTION R15 (2026-12-21)

Status: PARTIAL. Local offline candidate for ruled financial tables, not a production or attested R05 run. Master Timeline V2.0 unchanged. All historical PASS preserved.

## Result
- KDC Q3/2026 consolidated: R12–R14 0/6 -> R15 5/6 PENDING, 1 NEEDS_REVIEW, 0 VERIFIED. The five accepted numbers match previously recorded R12 visual reference AFTER machine output was frozen. This is a development document, not a blind evaluation. Asset 280 raw 12.698.694.587.168 observed but not promoted: ASSET_FORM_CODE_UNRESOLVED.
- CEO Q3/2026 separate: independently replayed pinned R03 OCR manifest and Region OCR receipt through unchanged R08, actual 5/6 and CFO source qualifier NEEDS_REVIEW. Merge seam leaves baseline facts unchanged. No new OCR.
- GMD Q3/2026 separate: original stored TSV and metadata with existing local PDF identity; new fallback attempted, eligible pages 3–9 GRID_UNSUPPORTED. 0/6, no new OCR. Known independent document, not unseen acceptance.
- No CI, GET, production mutations or paid services. Local Tesseract 5.5.0, PDFium 153.0.7999.0 / pypdfium2 5.13.0; traineddata checks match prior pins. Not equivalent to R05 runtime 5.5.5. Quota not observable.

## Method
Preserve R14 binder exactly (standalone VND patch over R08). Generic vertical-rule segmentation, source title/scope, exact semantic labels and row codes, explicit date/duration, requested cumulative period, VND declaration, high confidence >=70, strict numeric syntax and no arithmetic-based repair. Whole table OCR not rerun. R13 five cropped source images reproduced exactly at pixel level, TSV hashes checked and replayed. R15 exactly five new targeted OCR calls on first run; final successful replay used four cached R15 crops. First run retained all five crops and intermediate 4/6; corrected semantic punctuation handling and hardened unit, duplicate and merge guards before final replay. Two KDC continuation pages unsupported; plausible duplicate row on unsupported page blocks candidate. This cannot guarantee detection of OCR-silent or unseen duplicate rows.

candidate/merge_grid.py is an offline integration seam, not an installed Unified R02 or LIVE bridge revision. Accepts fallback only when baseline reason exactly INDICATOR_NOT_FOUND, source identity/period/scope/unit match, original page HEADER_UNRESOLVED; never replaces existing PENDING or protected review reasons. Cannot attest arbitrary caller-supplied artifacts; caller must pin artifacts. New output column-role mapping and whole-pipeline adapter validation needed before LIVE integration. No financial verification or persistence.

## Tests
75 passed / 76 collected (1 skipped optional R07 adapter sibling fixture absent), 17/17 R06 script, 15/15 new tests. Actual replay/merge KDC, CEO and GMD separately recorded. No blanket PASS. Inputs/outputs pinned in INPUTS_SHA256.json and manifest. R13/R14 originals CRC and manifest verified (13/13, 6/6). No PDFs repackaged.

## Reproduce in existing project workspace
Unpack relative to project root. Scripts use existing relative workspace paths (no automatic download). Candidate requires source PDF and prior TSV/metadata pinned by caller. CEO replay requires original r12_work/r03 (exact R03 archive identity in input index) and CEO PDF. KDC and GMD use existing PDFs in index. Original R08 tests use pinned R01 evidence and CEO PDF. KDC command: REPLAY_KDC.sh (fresh directory, same cached OCR input). CEO: python r15_work/ceo_replay.py; GMD: python r15_work/gmd_replay.py (fresh output path); merge: python r15_work/integration_check.py. New suite: PYTHONPATH=r15_work/candidate python -m unittest discover -s r15_work/candidate -p test_grid.py. No LIVE or production authority conveyed.

## Next decision
Stop KDC-specific tuning. GMD borderless layout is next blocker. Reuse stored GMD TSV and PDF: infer numeric-column alignment from right edges/spacing and printed header anchors, with source-bound row windows, compare on GMD original evidence and preserve CEO/KDC. Only run new independent cold sample after layout capability confirmed. Do not lower asset form, scope, period, confidence or cash-flow semantic gates. Independent cold acceptance and runtime R05/production integration remain unestablished.
