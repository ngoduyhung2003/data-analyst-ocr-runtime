# DATA ANALYST — R01b rotation contract repair (OFFLINE CANDIDATE)

Scope: a minimal proposed change in `r03_r16/bridge_runtime/collect_ocr.py`, **not applied to GitHub**. The PDFium preflight produces a `page_rect_pt` in the unrotated source-page coordinate contract expected by `r03_r16/src/ocr_evidence.py::validate_page`, while retaining `rotation` separately. The current R01 implementation passes rotated `PdfPage.get_size()` directly and the validator rotates the dimensions a second time.

Verified directly (2026-12-21): uploaded CI evidence ZIP 636489 bytes, SHA256 `af76c4883b1341baa758d4deb25509dd0dc94730ce75f2c1beeb5aeb8e988ef5`, CRC pass, EVIDENCE_SHA256SUMS.txt 37/37. R01 traceback PDFIUM_PREFLIGHT_PAGE_RECT_MISMATCH. GitHub branch `b-integrated-acceptance-r01` head `a5a61877838f7c66592ac68eee97c41be968caa3`, original collect_ocr.py SHA256 per repository manifest `ef372b9abe6e834b4809410da3a67faf4153fe3572887b1834bc742648deec6e`. No GitHub write, push, CI or production modification performed here.

Isolated contract tests: `python test_rotation_geometry_r01b.py` -> 2/2 PASS (simulated PDFium and existing validation logic). The tests do NOT execute the complete original module, a real PDF, the repository test suite, or the rebuilt container.

Apply only after verifying the exact original source and branch commit; update SHA256SUMS.txt for changed source and test, preserve existing allowlist and CI controls, then add repository-level tests for `/Rotate=90` and `270` (also 0,180) using actual PDFium page metadata. A fresh acceptance CI execution requires Owner approval and a quota/billing gate; do not re-run R01 or dispatch automatically.

Evidence warning: the GitHub workflow job is green even though `INTEGRATED_ACCEPTANCE_R01_RC=1`. Follow-up must distinguish the security/runtime job result from the integrated acceptance result. A green job alone cannot establish integrated PASS.
