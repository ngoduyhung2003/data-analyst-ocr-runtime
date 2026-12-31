# Danh Sách Tệp Thay Đổi & Đối Chiếu Hash — M3 Cleanup & Evidence Safety Candidate

- **Baseline đối chiếu:** `DATA_ANALYST_M3_NATIVE_INVENTORY_FIX.zip` (`37.147` byte, SHA-256 `5fc4d373082f777ab443a4534ebea3bf05f73d0118323ea186c200b9f981356f`, commit `1dde0e9559941b680f7885db50b4f969107d3ac8`).
- **Tệp trong `UPLOAD_ALLOWLIST.txt` thay đổi:** `3/20` (`ci/verify_container_runtime.sh`, `ci/package_evidence.sh`, `SHA256SUMS.txt`).
- **Tệp trong `UPLOAD_ALLOWLIST.txt` giữ nguyên byte-identical:** `17/20` (bao gồm `.github/workflows/ocr-runtime-ci.yml`, `deploy/Dockerfile`, `deploy/app.py`, `deploy/page_ocr.py`, `deploy/coordinate_binder.py`, `deploy/requirements-linux-x86_64-cp313.lock`, `tests/*`, `ci/audit_and_sbom.sh`, `ci/install_pinned_audit_tools.sh`, `ci/verify_source_integrity.sh`).

## 1. Các tệp mã nguồn thay đổi (3/20 tệp allowlist)

| Tệp | SHA-256 Baseline | SHA-256 Candidate | Lý do thay đổi |
| :--- | :--- | :--- | :--- |
| `SHA256SUMS.txt` | `df0c4c1f7361387ca4c8989a33173a6349ed58d6b13e6335c7be7bd1a44ac6ea` | `b33e1295ec44f84e2e31223895e876719ac8c009fab54c83fe4165ba5f90aab3` | Cập nhật đúng 2 dòng hash cho `ci/package_evidence.sh` và `ci/verify_container_runtime.sh`; giữ nguyên 17/19 dòng hash còn lại tương thích 100% `ci/verify_source_integrity.sh`. |
| `ci/verify_container_runtime.sh` | `cacc33a96cd040544451bac1c39ba14809848ed993985892549f1dac447a13ea` | `ed461268f7602cee09ad5691175cd2595ab0de08f974fc07a544177b984f7003` | Chạy helper `pip install --target /testdeps` với `--user "$(id -u):$(id -g)"` + `chmod -R u+rwX,go+rX` để triệt tiêu lỗi quyền sở hữu thư mục tạm; khởi tạo `EPHEMERAL_SECRET` ngay đầu phiên sau `trap cleanup EXIT`; đặt `set +e` trong `cleanup()` để lỗi `rm -rf` vẫn gán `exit_rc=1` nhưng không bỏ qua quét secret; kiểm tra cấu trúc `os.lstat` chống symlink/junction/FIFO trước khi quét; phân biệt 3 trạng thái `grep_rc` (`0` = lộ secret, `1` = sạch, khác `0/1` = lỗi công cụ quét fail-closed); quét byte nhị phân/văn bản/tên tệp và sinh biên nhận `SCANNED_FILES_SHA256SUMS.txt` + `SECRET_SCAN_RECEIPT.json` giữ lại chứng cứ chẩn đoán an toàn khi runtime test thất bại mà không biến runtime FAIL thành PASS. |
| `ci/package_evidence.sh` | `5cdbbb0a15a4defaa5540801052c75a9dca2a17f222cae1587111b10d04e78ac` | `3c5a505fa7d879a1a376da3fdbed74f947cf1d719904f7cd64f5285abe0e4b0a` | Chặn đóng gói fail-closed nếu thiếu biên nhận `SECRET_SCAN_RECEIPT.json` + `SCANNED_FILES_SHA256SUMS.txt` hợp lệ hoặc có `UPLOAD_BLOCKED`; ràng buộc biên nhận dùng một lần (`single-use`) với `IMAGE_TAG`, số tệp, tổng byte và SHA-256 từng tệp (chặn thêm/sửa/xóa sau quét); chặn symlink, junction, hardlink (`st_nlink > 1`), tệp không phải regular file, tệp ẩn và loại tệp cấm qua `os.lstat`; quét nhị phân `LC_ALL=C grep -raqE` (kiểm tra cả lỗi công cụ `>=2`) và byte regex trên cả metadata sinh ra (`EVIDENCE_SUMMARY.md`, `EVIDENCE_SHA256SUMS.txt`); redact chuỗi hex dài trong thông báo lỗi; giữ nguyên trần 10 MB. |

## 2. Các tệp mã nguồn không thay đổi — Xác nhận bảo toàn 17/20 SHA-256 gốc

| Tệp | SHA-256 (Baseline == Candidate) | Trạng thái |
| :--- | :--- | :--- |
| `.gitignore` | `88843a0367db0e6acb6edd7e837b91106d4de18b7eb0c35b29d9747e844353ba` | `UNCHANGED (BYTE_IDENTICAL)` |
| `.github/workflows/ocr-runtime-ci.yml` | `c0c32900d6ba39ab02d4f0dae06c2fea58b7752f298fa9f201c7b20757eebe82` | `UNCHANGED (BYTE_IDENTICAL)` |
| `README.md` | `034c73ff5b9e9b2d60667e7436e50881ba93d35abf14df271893574d0c6496c5` | `UNCHANGED (BYTE_IDENTICAL)` |
| `SOURCE_PROVENANCE.md` | `9a702a80036f0d7fc7e5b1f8a9203edc1e353f52958b941720c77e37523a7ba4` | `UNCHANGED (BYTE_IDENTICAL)` |
| `UPLOAD_ALLOWLIST.txt` | `ba7aec3db84c58850424e66632ef10e1faf52cbdfb835fa10103b7a5de552515` | `UNCHANGED (BYTE_IDENTICAL)` |
| `deploy/.dockerignore` | `801f45f5a45b1489c03be6b1c2e435a0bb2744c567c9e99739521d7c4adf2a2c` | `UNCHANGED (BYTE_IDENTICAL)` |
| `deploy/Dockerfile` | `a168f50c5705424cca3e64dc3619223cfc2a56d791b30198e2a5be016b3bf01e` | `UNCHANGED (BYTE_IDENTICAL)` |
| `deploy/app.py` | `b1306199b887e8741cb66693455a90055d7ade957b70191041899d3f12c14133` | `UNCHANGED (BYTE_IDENTICAL)` |
| `deploy/coordinate_binder.py` | `67b16bfb17225b1141a9985e96f5580f48f4706c8c1bba9f6ca6cec36a366f8f` | `UNCHANGED (BYTE_IDENTICAL)` |
| `deploy/page_ocr.py` | `139b1aac8464cc6adb19eab2877c4c964079c09105309416c96593f1686cf56d` | `UNCHANGED (BYTE_IDENTICAL)` |
| `deploy/requirements-linux-x86_64-cp313.lock` | `0ccd3c8953cb2d216b8515fa0213b7e0687ec91ff272d586a99b28d4ed743419` | `UNCHANGED (BYTE_IDENTICAL)` |
| `ci/verify_source_integrity.sh` | `456c1a4954b246be65a452ac6514bd070c1cc2ce1ab7a2e84270b78684349dc0` | `UNCHANGED (BYTE_IDENTICAL)` |
| `ci/install_pinned_audit_tools.sh` | `ec3bb6c52364cb2c2ce3e6e64e5a440070752bb9fbce9f0fa230e329eaf14807` | `UNCHANGED (BYTE_IDENTICAL)` |
| `ci/audit_and_sbom.sh` | `dadd10bd325ced25a403d817fafab7a9ef920d0cfae093d5fabb117a882aa57e` | `UNCHANGED (BYTE_IDENTICAL)` |
| `tests/requirements-test.lock` | `2ccbde481554cc119ecad42caa6a8476c7d7a94679e98253d558cb92c291596b` | `UNCHANGED (BYTE_IDENTICAL)` |
| `tests/test_security.py` | `cc4dbc1c0d0f411a5f75641d5d4f4223e636d66a7c94b24d1484e9d7a714bba5` | `UNCHANGED (BYTE_IDENTICAL)` |
| `tests/test_container_http_synthetic.py` | `6bf3d44e7b661bd63f411b4b21b9566919c674510afe7a8edda37263553eb9a3` | `UNCHANGED (BYTE_IDENTICAL)` |

## 3. Các tệp bàn giao & kiểm thử ngoại tuyến đính kèm ngoài `UPLOAD_ALLOWLIST.txt`
- `DIFF_FROM_M3_NATIVE_INVENTORY_FIX.patch`: Unified diff đầy đủ so với baseline.
- `CHANGED_FILES.md`: Tài liệu danh mục tệp thay đổi và đối chiếu hash.
- `ACCEPTANCE_AND_TEST_REPORT.md`: Báo cáo chi tiết các ca `PASS_ISOLATED` / `BLOCKED` / `NOT_RUN`.
- `ROLLBACK_GUIDE.md`: Hướng dẫn khôi phục về baseline `1dde0e9559941b680f7885db50b4f969107d3ac8`.
- `LIMITATIONS.md`: Các giới hạn môi trường và các cổng chưa chạy.
- `handoff_tests/check_cleanup.py`, `handoff_tests/baseline.log`, `handoff_tests/README_ACCEPTANCE_BASELINE.md`: Bộ kiểm thử độc lập nguyên trạng của ChatGPT.
- `handoff_tests/check_cleanup_extended.py`: Bộ kiểm thử Bash Linux mở rộng 22 kịch bản.
- `handoff_tests/test_isolated_engines_win_py315.py` & `handoff_tests/logs/*`: Bộ kiểm thử cô lập thực thi trên Python `3.15.2` và log đã kiểm tra an toàn.
- `HANDOFF_ALL_SHA256SUMS.txt`: Manifest SHA-256 tổng thể cho mọi tệp trong `DATA_ANALYST_M3_CLEANUP_SAFETY_CANDIDATE.zip`.
