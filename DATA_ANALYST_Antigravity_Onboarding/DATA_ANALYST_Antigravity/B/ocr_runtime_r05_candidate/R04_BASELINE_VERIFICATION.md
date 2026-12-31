# CHỨNG CỨ KHÔI PHỤC BASELINE R04

- **Repository:** `ngoduyhung2003/data-analyst-ocr-runtime` (private, truy xuất qua GitHub CLI đã đăng nhập tài khoản `ngoduyhung2003`, scope `repo`)
- **Commit bắt buộc:** `e088397597e6f316a4142fa8e84483b9429c065c`
  - **Commit date:** `2026-12-05T08:13:53Z`
  - **Commit message:** `Fix M4 R04 OpenSSL runtime version guard`
  - **Git history verified:** `e088397 <- c8c9cda <- 10f257f <- 5044649 <- 36f9e18`
- **CI run lịch sử:** `47498076183` (`OCR Runtime Candidate Verification`, `head_sha: e088397597e6f316a4142fa8e84483b9429c065c`, `created_at: 2026-12-05T08:14:39Z`, `status: completed`, `conclusion: failure`)
  - **Xác nhận từ log CI `47498076183`:**
    - `OPENSSL_RUNTIME OpenSSL 3.5.10 1 Dec 2026 (3, 5, 0, 10, 0) 0x305000a0`
    - `TRIVY_TABLE_RC=0`, `TRIVY_CDX_GEN_RC=0`, `TRIVY_META_RC=0`, `SBOM_PARITY_RC=0`, `ROOTFS_INVENTORY_RC=0`, `TRIVY_SECRET_GATE_RC=0`
    - `TRIVY_IMAGE_GATE_RC=1`, `TRIVY_SBOM_GATE_RC=1`, `TRIVY_NATIVE_SBOM_RC=1` (checkpoint lịch sử `48 HIGH / 12 CVE / 0 CRITICAL` thuộc OS Debian 13 Trixie)
    - `m4_probe=success`, `runtime_verify=success` (`SUMMARY 46 PASS`, `SUMMARY 29 PASS`), `package_evidence=success` (`EVIDENCE_TOTAL_BYTES=5610157`, `SEALED_ARCHIVE_READBACK=PASS`)
    - Artifact 1-day retention đã hết hạn theo chính sách lưu trữ 1 ngày của workflow.
- **Thư mục baseline cô lập:** `B/ocr_runtime_r04_baseline/` (`core.autocrlf=false`, `git checkout --detach e088397597e6f316a4142fa8e84483b9429c065c`)
- **Kiểm tra toàn vẹn nguồn trên baseline R04:**
  - Lệnh thực thi: `bash ci/verify_source_integrity.sh`
  - Kết quả: **`SOURCE_INTEGRITY: PASS (21 allowlisted files; 20 file hashes; manifest self excluded)`**
- **Không ghi đè baseline cũ:** Toàn bộ `WORKSPACE_SHA256SUMS.txt` và các gói M2/M3/M4 trước đó được giữ nguyên vẹn.
