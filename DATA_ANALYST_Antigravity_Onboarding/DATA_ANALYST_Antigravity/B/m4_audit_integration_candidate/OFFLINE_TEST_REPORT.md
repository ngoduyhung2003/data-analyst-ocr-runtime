# OFFLINE TEST REPORT — M4 AUDIT INTEGRATION CANDIDATE

- **Ngày kiểm thử:** 2026-12-04
- **Baseline nguồn:** `DATA_ANALYST_M4_HEAD_5044649_SOURCE_BASELINE.zip` (`SHA-256: 8f03c7a4451d4cd67db78d54baff187c3502955536681e1e22c16bb83b8d1b37`), xác minh 20/20 SHA-256 khớp `checked_source_hashes.txt` của CI `46654109002`.
- **Trạng thái ngoại tuyến:** `PASS_ISOLATED` (`19/19 PASS` trên Python `3.15.2` Windows đối với toàn bộ phần trích xuất/kiểm thử logic độc lập).
- **Trạng thái thực thi Linux Bash / Docker / CI:** `NOT_RUN` (`BLOCKED` do host Windows local không có `bash`, WSL distro, `docker` hoặc `git`, và nhiệm vụ ngoại tuyến cấm chạy CI/push).

## 1. Phạm vi thay đổi (tối thiểu hóa diff)

Trong 21 tệp thuộc `UPLOAD_ALLOWLIST.txt`:
- **18/20 tệp nội dung giữ nguyên byte-for-byte** so với `HEAD 504464987a087540f9de506cae5ce3fe588015e0` (bao gồm `.github/workflows/ocr-runtime-ci.yml`, `UPLOAD_ALLOWLIST.txt`, `ci/verify_source_integrity.sh`, `ci/package_evidence.sh`, `ci/verify_container_runtime.sh`, `deploy/*`).
- **Chỉ 3 tệp thay đổi:**
  1. `ci/audit_and_sbom.sh` — giữ nguyên Syft, `trivy image`, `trivy sbom sbom.cdx.json` (`LOWER_BOUND`), `trivy secret`; bổ sung `trivy image --format cyclonedx`, `trivy sbom --format json` không VEX (`VEX_APPLIED=0`), `PY_TRIVY_META`, fail-closed `PY_SBOM_PARITY`, và `docker create` + `docker export` -> `PY_MERGED_ROOTFS_INVENTORY`.
  2. `tests/m4_runtime_probe.py` — bổ sung `nnp_child_exec_probe()`, positive mapping control cho `sqlite_compile_probe()` kèm assertion fail-closed, và `pdfium_dist_provenance()` kiểm tra SHA-256 trong wheel `RECORD` (giữ nguyên open note `version.json hash=null`).
  3. `SHA256SUMS.txt` — cập nhật 20 hash khớp đúng 20 tệp nội dung sau chỉnh sửa.

## 2. Kết quả 19 phép kiểm thử ngoại tuyến (`handoff_tests/offline_verification_results.json`)

| Nhóm | Số test | Kết quả | Chi tiết |
|---|---:|---|---|
| LF & phạm vi diff tối thiểu | 2 | **2/2 PASS** | `0` tệp CRLF trong 21 tệp allowlist; đúng 3 tệp thay đổi, 18 tệp giữ nguyên |
| Source integrity (`PYVERIFY` trích từ `ci/verify_source_integrity.sh`) | 1 | **1/1 PASS** | `SOURCE_INTEGRITY: PASS` trên thư mục staging 21 tệp sạch |
| Kiểm tra tĩnh AST & zero `--vex` | 2 | **2/2 PASS** | 4/4 khối Python hợp lệ AST; `0` cờ `--vex` trong `ci/audit_and_sbom.sh` |
| `PY_SBOM_PARITY` positive controls (dữ liệu thật Trivy `0.76.2`) | 2 | **2/2 PASS** | `55/55` exact set PASS; tập con `2/2` PASS (chứng minh không hardcode số `55`) |
| `PY_SBOM_PARITY` negative controls (fail-closed) | 6 | **6/6 PASS** | Đều `rc=1 FAIL`: thiếu báo cáo SBOM, sai `ArtifactType`, sai `ImageID`, sai `DiffIDs` trong CDX, rớt 1 finding, lệch PURL cùng số lượng `55` |
| `PY_MERGED_ROOTFS_INVENTORY` positive + negative controls | 5 | **5/5 PASS** | Positive (dotfile `.dockerenv`, hardlink, symlink, fifo) `PASS`; Negative (`.wh.*` whiteout leak, unresolved hardlink, setuid `04755`, export rỗng) đều `rc=1 FAIL` |
| Helper thuần túy `tests/m4_runtime_probe.py` | 1 | **1/1 PASS** | `status_fields`, `sqlite_maps` (+/-), `fstab_review`, `pdfium_dist_provenance` (match/mismatch mock wheel `RECORD`) |

## 3. Ranh giới chưa chạy được ở local (chờ 1 lượt CI đề xuất)

- Thực thi thực tế `bash ci/audit_and_sbom.sh` với Docker daemon và Trivy `0.76.2` trên runner `ubuntu-24.04`.
- Chạy `docker create` + `docker export` trên image OCR thật và kiểm tra kích thước tổng `ci_evidence/` vẫn nằm trong ngưỡng `<= 10 MB` của `ci/package_evidence.sh` (ước tính ~6.5–6.8 MB từ mức baseline `4.34 MB` của CI `46654109002`).
- Thực thi thực tế `tests/m4_runtime_probe.py` bên trong container Linux để thu `nnp_child_exec`, `positive_control_sqlite_mapped`, và `pdfium_dist_provenance`.
