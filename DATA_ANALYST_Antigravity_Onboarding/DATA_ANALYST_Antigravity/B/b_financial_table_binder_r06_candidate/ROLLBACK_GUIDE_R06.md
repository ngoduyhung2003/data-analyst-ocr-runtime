# HƯỚNG DẪN ROLLBACK — FINANCIAL TABLE BINDER R06

## 1. Điểm khôi phục
- **Baseline R05:** nhánh `r05-wolfi-recovery-candidate`, commit `f143dbfdab83692f151e6505945af4ae7e79700d` (CI `50585772913`, `PASS_SANDBOX`, `0 HIGH / 0 CRITICAL`).
- **Baseline R04 (`main`):** commit `e088397597e6f316a4142fa8e84483b9429c065c` (chưa bị chỉnh sửa).

## 2. Phạm vi tác động (chỉ 2 tệp trong allowlist)
- `deploy/coordinate_binder.py`
- `SHA256SUMS.txt`

Không có bất kỳ thay đổi nào tới `deploy/Dockerfile`, `deploy/app.py`, `deploy/page_ocr.py`, `deploy/requirements-linux-x86_64-cp313.lock`, `.github/workflows/ocr-runtime-ci.yml`, `ci/*`, `tests/*`, Luồng A hay Render production.

## 3. Lệnh rollback nhanh về R05 (`f143dbfd`)
```bash
git checkout f143dbfdab83692f151e6505945af4ae7e79700d -- deploy/coordinate_binder.py SHA256SUMS.txt
bash ci/verify_source_integrity.sh
```
Hoặc khôi phục trực tiếp từ `DATA_ANALYST_OCR_RUNTIME_RECOVERY_R05_CANDIDATE.zip` (`SHA-256: cd7d127347ae392d70d4936401e53b3e2ce8a850d715ee1bd843c2e531106e28`).
