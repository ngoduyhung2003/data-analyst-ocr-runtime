# ROLLBACK GUIDE — M4 AUDIT INTEGRATION CANDIDATE

## 1. Điểm khôi phục (Baseline đã xác minh)

- **Repository:** `ngoduyhung2003/data-analyst-ocr-runtime`
- **Commit baseline:** `504464987a087540f9de506cae5ce3fe588015e0`
- **CI baseline:** `46654109002`
- **Gói nguồn dự phòng:** `DATA_ANALYST_M4_HEAD_5044649_SOURCE_BASELINE.zip` (`SHA-256: 8f03c7a4451d4cd67db78d54baff187c3502955536681e1e22c16bb83b8d1b37`, 20/20 SHA-256 khớp `checked_source_hashes.txt`)

## 2. Các tệp chịu tác động (chỉ 3 tệp)

- `ci/audit_and_sbom.sh`
- `tests/m4_runtime_probe.py`
- `SHA256SUMS.txt`

Không có thay đổi trên `.github/workflows/ocr-runtime-ci.yml`, `UPLOAD_ALLOWLIST.txt`, `ci/verify_source_integrity.sh`, `ci/package_evidence.sh`, `ci/verify_container_runtime.sh`, `deploy/*`, Luồng A, hay Render production.

## 3. Quy trình rollback nhanh

### Cách A — Rollback trên nhánh Git (khi bản vá đã được đưa lên nhánh thử nghiệm)
```bash
git checkout 504464987a087540f9de506cae5ce3fe588015e0 -- ci/audit_and_sbom.sh tests/m4_runtime_probe.py SHA256SUMS.txt
bash ci/verify_source_integrity.sh
```
Hoặc dùng `git revert <candidate_commit_sha>` nếu muốn giữ lịch sử tuyến tính.

### Cách B — Rollback từ gói baseline ngoại tuyến
1. Xác minh SHA-256 của `DATA_ANALYST_M4_HEAD_5044649_SOURCE_BASELINE.zip` khớp `8f03c7a4451d4cd67db78d54baff187c3502955536681e1e22c16bb83b8d1b37`.
2. Khôi phục 3 tệp `ci/audit_and_sbom.sh`, `tests/m4_runtime_probe.py`, `SHA256SUMS.txt` từ gói baseline.
3. Xác nhận `ci/verify_source_integrity.sh` báo `SOURCE_INTEGRITY: PASS` và 20/20 SHA-256 khớp `checked_source_hashes.txt` của CI `46654109002`.

## 4. Điều kiện kích hoạt rollback bắt buộc

- `ci/verify_source_integrity.sh` thất bại.
- `ci/package_evidence.sh` vượt ngưỡng `10 MB` hoặc thất bại quét secret / đóng gói.
- Mất bất kỳ kết quả PASS hiện hành nào (`BUILD`, `NATIVE_INVENTORY`, `SECURITY 46/46`, `SYNTHETIC HTTP 29/29`, `Cleanup R2`, `M4 PASS_PROBE_SCOPE_ONLY`).
- `SBOM_PARITY` báo `FAIL` do lỗi script/binding (cần dừng, tải `ci_evidence.zip` phân tích ngoại tuyến thay vì chạy lại CI liên tiếp).
