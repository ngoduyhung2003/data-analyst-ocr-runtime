# BASELINE VERIFICATION — FINANCIAL TABLE BINDER R06

## 1. Baseline R05 được bảo toàn
- **Repository:** `ngoduyhung2003/data-analyst-ocr-runtime`
- **Nhánh & Commit baseline:** `r05-wolfi-recovery-candidate` @ `f143dbfdab83692f151e6505945af4ae7e79700d`
- **CI baseline:** Run `50585772913` (`PASS_SANDBOX`, `0 HIGH / 0 CRITICAL`, `46/46` Security Tests, `30/30` Synthetic HTTP, `M4 PASS_PROBE_SCOPE_ONLY`, `VEX_APPLIED=0`, Cleanup R2 `CLEAN`).
- **Tình trạng nhánh & triển khai:** Chưa merge `main` (`main` vẫn tại R04 `e088397597e6f316a4142fa8e84483b9429c065c`), chưa deploy Render, chưa chạy OCR BCTC thật.
- **Giới hạn PDFium giữ nguyên:** `pypdfium2==5.15.2` (`159.0.8149.0@sourcebuild-toolchained`) vẫn giữ nguyên open note `version.json hash=null` (wheel `RECORD` khớp đĩa nhưng không chứng minh nguồn-sang-nhị-phân Chromium).

## 2. Phạm vi thay đổi tối thiểu so với R05 (`DIFF_FROM_R05_f143dbfd.patch`)
Trong toàn bộ 21 tệp thuộc `UPLOAD_ALLOWLIST.txt`:
- **19/21 tệp giữ nguyên 100% byte-for-byte so với R05 `f143dbfd`**, bao gồm:
  - `deploy/Dockerfile`, `deploy/app.py`, `deploy/page_ocr.py`, `deploy/requirements-linux-x86_64-cp313.lock`, `deploy/.dockerignore`
  - `.github/workflows/ocr-runtime-ci.yml`, `ci/audit_and_sbom.sh`, `ci/install_pinned_audit_tools.sh`, `ci/package_evidence.sh`, `ci/verify_container_runtime.sh`, `ci/verify_source_integrity.sh`
  - `tests/m4_runtime_probe.py`, `tests/requirements-test.lock`, `tests/test_container_http_synthetic.py`, `tests/test_security.py`
  - `.gitignore`, `README.md`, `SOURCE_PROVENANCE.md`, `UPLOAD_ALLOWLIST.txt`
- **Chỉ 2 tệp thay đổi:**
  1. `deploy/coordinate_binder.py` — nâng cấp Financial Table Binder R06 (giữ nguyên tương thích ngược `bind(words, min_conf=70)`, `header(words)`, `parse(s)`, `load(path)`, `fold(s)`, không thêm bất kỳ dependency ngoài Python stdlib nào).
  2. `SHA256SUMS.txt` — cập nhật hash tương ứng của `deploy/coordinate_binder.py`.
- **Kiểm tra toàn vẹn nguồn:** `bash ci/verify_source_integrity.sh` trên bản staging 21 tệp -> **`SOURCE_INTEGRITY: PASS` (`20/20` SHA-256, `0` CRLF)**.
