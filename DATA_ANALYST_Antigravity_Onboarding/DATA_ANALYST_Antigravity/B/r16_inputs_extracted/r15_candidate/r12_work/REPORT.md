# DATA ANALYST — REAL DOCUMENT DIAGNOSTIC R12 — 2026-12-21

Scope: local Linux diagnostic, NOT R05-attested Docker or full R03 integration acceptance. No production/CI/SSI/HNX requests, no code changes to R03/R08. Master Timeline V2.0 unchanged. All historical PASS preserved. No claim of financial verification.

## Recovered evidence and newly executed work
- GMD Q3 2026 separate, official issuer URL https://www.gemadept.com.vn/wp-content/uploads/2026/10/20261030-GMD-Bao-cao-tai-chinh-me-Q3.2026.pdf . PDF 8,199,759 bytes, SHA256 f8961bd4d8fcee2256af4c51e798ef389cee1dc033b408d53e4c552b4efae3ac. Existing nine TSVs, metadata and result recovered from r11_work; no GMD OCR rerun. Prior recorded 0/6 PENDING, 0 VERIFIED.
- KDC Q3 2026 consolidated, official issuer URL https://www.kdc.vn/files/documents/BCTC%20Hop%20Nhat%2030.09.2026_VN.pdf . One GET, 11,972,797 bytes, SHA256 40013ea1bf1e990e144a5e9e6a404197d792c810af5c13f1e5c14c4c05697352, identical to prior candidate provenance; PDF 57 pages. Selected source pages 1,3,6–12 from cover/TOC/contact sheet before reference values. Pages 1–9 originally planned would miss pages 10–12. 9 fresh whole-page OCR calls, 25.106 seconds including binder and diagnostics, 0 automatic region recoveries. 0/6 PENDING, 6 NEEDS_REVIEW, 0 VERIFIED. Frozen output before visual audit: final_six_indicators SHA256 ace75ba14c658b62f746106ae9eb7ff4abb2a46c00055dfe2e75883d4e94c33e; bound.json c8ed995f3ff26c87ef367af83af496691c35f681742db8465ba97f998eb88048. R03 exact ZIP SHA256 254b0310f0f1fecee4b4b4e26a26236667584920a88571b82ee4004bfc712bb4 manifest 47/47 CRC PASS. Diagnostic runner invokes exact raw-only worker, then unchanged R08 binder and recovery/CFO modules. Local Tesseract 5.5.0, pypdfium2 5.13.0, Pillow 13; traineddata hashes match R05. Exact pinned R05 container unavailable. R02 exact pypdf version unavailable. No R05/R03 PASS claim.

## New root cause
All seven primary KDC pages have HEADER_UNRESOLVED, no rows; document unit missing. Source uses VND alone, explicit multi-line calendar dates and quarterly/nine-month period headings rather than R08's recognized named period columns. OCR also misses/misreads row code and splits row labels and formula across lines; source has visible ruled columns that OCR mixes into tokens. This is not a transport or security failure. OCR confidence alone is insufficient. Examples: p7 assets source code 280 not recognized in its column; p9 revenue source code 10 OCR reads 40 at high confidence; p8 equity original token starts § instead of 5; p9 quarterly revenue OCR erroneously reads 2.670.616.121.682 vs source 2.570.516.121.582. Keep frozen machine output as-is.

## Evidence-only geometry experiment
Generic vertical-line detection, no issuer hardcodes, produced expected column counts on 5 of 7 primary pages (6,7,8,9,11; p10 no candidate, p12 incomplete). Then 2 bounded *manually selected* row-cell crop OCR diagnostics on existing pages, using geometry-derived x boundaries and source TSV y anchors. Both recovered the exact target relative to independent source image: asset code 280 (95.88), equity 5.810.316.325.342 (88.61). Two OCR calls ~0.38s combined subprocess time. Source images, crops, raw TSV, receipt preserved. Not automatic row/column binding, no status promotions, no classifier modifications. Geometry detector is a development prototype on KDC, not independently generalized. No new OCR for GMD.

## Independent visual reference, NOT machine outputs
KDC consolidated VND, as at 2026-09-30 for balance sheet; nine months ending 2026-09-30 for flow. PDF source visually compared after freezing original machine JSON. No values passed to binder/worker, no verification or persistence of facts. Crops in kdc_visual; physical PDF page indices 1-based.

|Indicator|Page|Code|Original displayed value|Role|
|---|---:|---:|---|---|
|Total assets|7|280|12.698.694.587.168|closing|
|Total liabilities|8|300|6.888.378.261.826|closing|
|Total equity|8|400|5.810.316.325.342|closing|
|Net revenue|9|10|6.915.657.906.747|nine months current|
|NPAT|9|60|317.257.779.624|nine months current|
|Operating cash flow|11|20|(173.718.055.306)|nine months current|

## Decision
No repeated full-document CI yet: would replay known header/row failures. Next candidate integrate grid-aware column/row recognition with date/period and VND context, preserve R08 fallback and exact value guards; crop only ambiguous cells using deterministic selection. KDC now development fixture; GMD independent original fixture to test recovery, not claim generalization on known fixtures. Keep separate unseen issuer for later acceptance. R03 exact LIVE OCR gate and end-to-end persistence remain unverified. No production changes, no quota/price claim beyond no paid service invoked.
