# Báo Cáo Kiểm Thử & Nghiệm Thu — M3 Cleanup & Evidence Safety Candidate

## 1. Phân loại trạng thái kiểm thử (tuân thủ nghiêm ngặt quy tắc không giả lập PASS)

| Hạng mục kiểm thử | Trạng thái | Môi trường / Phạm vi thực tế | Chứng cứ ghi nhận |
| :--- | :--- | :--- | :--- |
| Kiểm chứng đầu vào `DATA_ANALYST_M3_NATIVE_INVENTORY_FIX.zip` | `PASS_ISOLATED` | Local Windows `Python 3.15.2` | `37.147` byte, SHA-256 `5fc4d373082f777ab443a4534ebea3bf05f73d0118323ea186c200b9f981356f`, `19/19` hash manifest khớp |
| Kiểm chứng đầu vào `DATA_ANALYST_M3_CLEANUP_ACCEPTANCE_BASELINE.zip` | `PASS_ISOLATED` | Local Windows `Python 3.15.2` | `4.675` byte, SHA-256 `f5a0830c8e8262efd691e707d2ff6b50b5e0814a2a00806d52179e7a4bf5bc19`, `3/3` hash manifest khớp |
| Chạy trực tiếp nguyên bản `check_cleanup.py` (11 ca Bash Linux) | `BLOCKED` | Local Windows thiếu `bash`/WSL/POSIX coreutils | `handoff_tests/logs/win_direct_check_cleanup_blocked.log` (`FileNotFoundError: [WinError 2]` khi gọi `bash`; không giả lập thành PASS) |
| Chạy trực tiếp `check_cleanup_extended.py` (22 ca Bash Linux mở rộng) | `BLOCKED` | Local Windows thiếu `bash`/WSL/POSIX coreutils | Đóng gói sẵn tại `handoff_tests/check_cleanup_extended.py` để Master Supervisor chạy trên Linux |
| Bộ kiểm thử cô lập động cơ nhúng Python (`PY_STRUCT_PRECHECK`, `PY_SCAN_RECEIPT`, `PY_PACKAGE_VERIFY`) | `PASS_ISOLATED` | Local Windows `Python 3.15.2` (20/20 kịch bản OS thực tế) | `handoff_tests/logs/isolated_engines_py315.log` (`20/20 PASS_ISOLATED`, `any_token_emitted=false`) |
| Kiểm tra tĩnh cú pháp Python AST, tương thích mock `check_cleanup.py`, LF check (`0` byte `\r`) | `PASS_ISOLATED` | Local Windows `Python 3.15.2` | `handoff_tests/logs/isolated_engines_py315.log` + `handoff_tests/logs/hash_and_safety_audit.log` |
| Kiểm chứng `ci/verify_source_integrity.sh` (staging sạch 20 tệp allowlist) | `PASS_ISOLATED` | Local Windows `Python 3.15.2` | `SOURCE_INTEGRITY: PASS (20 allowlisted files; 19 file hashes; manifest self excluded)` |
| Bảo toàn hash các tệp không sửa đổi (`17/20` tệp allowlist) | `PASS_ISOLATED` | Local Windows `Python 3.15.2` | `17/17` tệp giữ nguyên byte-identical SHA-256 so với baseline |
| GitHub Actions LIVE CI (`ocr-runtime-ci.yml`) trên bản vá này | `NOT_RUN` | Chưa push / chưa chạy CI theo giới hạn quyền | Chờ ChatGPT Master Supervisor nghiệm thu và quyết định |
| Trích xuất thực tế BCTC AAN (`42.856.038` byte) | `NOT_RUN` | `BLOCKED_FIXTURE`, `VERIFIED = 0` | Bảo toàn trạng thái checkpoint hiện hành |

---

## 2. Đối chiếu 11 kịch bản nghiệm thu gốc (`check_cleanup.py` / `baseline.log`)

Trên baseline gốc (`baseline.log` do ChatGPT bàn giao: `5/11 PASS`, `6/11 FAIL`), toàn bộ 6 ca `FAIL` đã được xác định nguyên nhân gốc trong mã nguồn và xử lý triệt để:

| # | Kịch bản (`check_cleanup.py`) | Baseline (`baseline.log`) | Nguyên nhân gốc trên Baseline | Cơ chế xử lý trong Candidate | Trạng thái trên Windows Local |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `clean` | `PASS` | Luồng sạch cơ bản | Sinh `EPHEMERAL_SECRET` sớm, quét `grep -raFq` + sinh `SCANNED_FILES_SHA256SUMS.txt` & `SECRET_SCAN_RECEIPT.json`, đóng gói khớp 100% | Engine: `PASS_ISOLATED` (`01_clean_end_to_end`) / Bash E2E: `BLOCKED` |
| 2 | `leak` | `PASS` | Rò rỉ văn bản khi `rm -rf` thành công | Giữ quét `grep -raFq` + byte scan Python, tạo `UPLOAD_BLOCKED`, hủy biên nhận | Engine: `PASS_ISOLATED` (`02_text_leak`) / Bash E2E: `BLOCKED` |
| 3 | `binary_leak` | `PASS` | Rò rỉ nhị phân có byte NUL | `LC_ALL=C grep -raFq` (ép chế độ byte nhị phân) + quét byte ASCII/HEX-UPPER/UTF-16LE/BE | Engine: `PASS_ISOLATED` (`03_binary_nul_leak`, `04_utf16le_binary_leak`) / Bash E2E: `BLOCKED` |
| 4 | `cleanup_leak` | **`FAIL`** (`package_rc=0`, `exact_scan=false`) | `set -e` còn hiệu lực trong `cleanup()` khiến `rm -rf "${WORK_TMP}"` lỗi thoát ngay trước dòng `grep`; đồng thời `pip install` chạy dưới quyền `root` tạo tệp root-owned | Thêm `--user "$(id -u):$(id -g)"` + `chmod -R u+rwX,go+rX` cho helper `pip install`; bật `set +e` trong `cleanup()`, ghi nhận `rm_rc != 0` (`exit_rc=1`) nhưng vẫn bắt buộc chạy quét secret | Bash static & Engine: `PASS_ISOLATED` / Bash E2E: `BLOCKED` |
| 5 | `scan_error_leak` | **`FAIL`** (`runtime_rc=0`, `package_rc=0`) | `if ... && grep ...` gộp chung mã thoát `2` (lỗi công cụ quét) với `1` (sạch) | Tách rõ 3 nhánh `grep_rc`: `0` (phát hiện secret), `1` (không khớp), khác `0/1` (lỗi scanner -> `block_upload=1`, `UPLOAD_BLOCKED`, `exit_rc=1`) | Bash static & Engine: `PASS_ISOLATED` / Bash E2E: `BLOCKED` |
| 6 | `scan_error_clean` | **`FAIL`** (`runtime_rc=0`, `package_rc=0`) | Tương tự #5: `grep` trả mã `2` nhưng script coi là sạch | Tách nhánh `grep_rc != 0 && grep_rc != 1` chặn fail-closed ngay cả khi dữ liệu không chứa secret | Bash static & Engine: `PASS_ISOLATED` / Bash E2E: `BLOCKED` |
| 7 | `post_scan_leak` | **`FAIL`** (`package_rc=0`) | Không có manifest/receipt ràng buộc nội dung từ lúc quét đến lúc đóng gói | Ràng buộc `SECRET_SCAN_RECEIPT.json` + `SCANNED_FILES_SHA256SUMS.txt`; `package_evidence.sh` đối chiếu tập tệp và SHA-256 từng byte | Engine: `PASS_ISOLATED` (`07_post_scan_added_file`, `08_post_scan_modified_file`, `09_post_scan_deleted_file`) / Bash E2E: `BLOCKED` |
| 8 | `no_runtime` | **`FAIL`** (`package_rc=0`) | `package_evidence.sh` chỉ kiểm tra sự vắng mặt của `UPLOAD_BLOCKED` thay vì bằng chứng khẳng định đã quét | Bắt buộc có `SECRET_SCAN_RECEIPT.json` + `SCANNED_FILES_SHA256SUMS.txt` hợp lệ, dùng một lần (`single-use`), khớp `IMAGE_TAG` | Engine: `PASS_ISOLATED` (`10_no_runtime_receipt`) / Bash E2E: `BLOCKED` |
| 9 | `forbidden_type` | `PASS` | Chặn `.pdf`, `.tar`, `.env`, `.key`, `.pem` | Mở rộng kiểm tra qua `os.lstat` trên mọi entry (kể cả symlink/tệp ẩn, thêm `.tgz`, `.zip`, `.env.*`) | Engine: `PASS_ISOLATED` (`14_forbidden_pdf_type`, `15_forbidden_key_env_tar_pem`) / Bash E2E: `BLOCKED` |
| 10 | `named_secret` | `PASS` | Chặn `OCR_SANDBOX_SECRET=...` (nhưng baseline dùng `grep -RIlE` bỏ qua tệp nhị phân!) | Thay `-I` bằng quét nhị phân `LC_ALL=C grep -raqE` (kiểm tra cả lỗi `grep >= 2`) + quét byte regex cho `OCR_SANDBOX_SECRET`, khóa PEM, GitHub PAT | Engine: `PASS_ISOLATED` (`16_named_secret_text_and_binary`) / Bash E2E: `BLOCKED` |
| 11 | `symlink` | **`FAIL`** (`package_rc=0`) | `find -type f` bỏ qua symlink (`-type l`), để lọt `link.log -> outside` vào bước upload artifact | `os.lstat` + `is_symlink()` + `is_junction()` + `st_nlink > 1` chặn tuyệt đối mọi symlink, junction, hardlink, FIFO/device trước khi đọc dữ liệu | Engine: `PASS_ISOLATED` (`18_post_scan_link_or_junction`, `19_hardlink_nlink_gt_1`) / Bash E2E: `BLOCKED` |

---

## 3. Kết quả thực thi thực tế 20 kịch bản cô lập trên Python `3.15.2` (`PASS_ISOLATED`)

Log chi tiết: `handoff_tests/logs/isolated_engines_py315.log`.

1. `01_clean_end_to_end`: `PASS_ISOLATED` (`scan=0, pkg=0`)
2. `02_text_leak`: `PASS_ISOLATED` (`scan=1, pkg=1`)
3. `03_binary_nul_leak`: `PASS_ISOLATED` (`scan=1, pkg=1`)
4. `04_utf16le_binary_leak`: `PASS_ISOLATED` (`scan=1, pkg=1`)
5. `05_uppercase_hex_leak`: `PASS_ISOLATED` (`scan=1, pkg=1`)
6. `06_filename_channel_leak`: `PASS_ISOLATED` (`scan=1, pkg=1`, tên tệp chứa hex dài được redact `<REDACTED_HEX>`, không lộ ra stderr)
7. `07_post_scan_added_file`: `PASS_ISOLATED` (`scan=0, pkg=1`)
8. `08_post_scan_modified_file`: `PASS_ISOLATED` (`scan=0, pkg=1`)
9. `09_post_scan_deleted_file`: `PASS_ISOLATED` (`scan=0, pkg=1`)
10. `10_no_runtime_receipt`: `PASS_ISOLATED` (`pkg=1`)
11. `11_forged_receipt`: `PASS_ISOLATED` (`scan=0, pkg=1`)
12. `12_wrong_image_tag_binding`: `PASS_ISOLATED` (`scan=0, pkg=1`)
13. `13_replay_double_package_blocked`: `PASS_ISOLATED` (`pkg1=0, pkg2=1` — chống tái sử dụng biên nhận cũ)
14. `14_forbidden_pdf_type`: `PASS_ISOLATED` (`pkg=1`)
15. `15_forbidden_key_env_tar_pem`: `PASS_ISOLATED` (`all_rejected=True`)
16. `16_named_secret_text_and_binary`: `PASS_ISOLATED` (`all_rejected=True`)
17. `17_hidden_dotfile_and_empty_subdir`: `PASS_ISOLATED` (`dot=(1,1), empty=(0,1)`)
18. `18_post_scan_link_or_junction`: `PASS_ISOLATED` (`scan=0, pkg=1`)
19. `19_hardlink_nlink_gt_1`: `PASS_ISOLATED` (`scan=0, pkg=1`)
20. `20_oversize_10mb_ceiling`: `PASS_ISOLATED` (`scan=1, pkg=1`)

---

## 4. Lệnh nghiệm thu đầu-cuối trên Linux dành cho ChatGPT Master Supervisor

Sau khi giải nén `DATA_ANALYST_M3_CLEANUP_SAFETY_CANDIDATE.zip` vào thư mục tạm `<DIR>` trên Linux:

```bash
# 1. Chạy bộ kiểm thử độc lập nguyên bản 11 kịch bản (giữ nguyên 100% SHA-256 gốc):
python3 "<DIR>/handoff_tests/check_cleanup.py" "<DIR>"

# 2. Chạy bộ kiểm thử mở rộng 22 kịch bản (bao gồm cleanup_clean, runtime_fail_clean_diagnostics, replay, filename_leak, package_grep_error, oversize...):
python3 "<DIR>/handoff_tests/check_cleanup_extended.py" "<DIR>"

# 3. Kiểm chứng staging sạch đúng 20 tệp UPLOAD_ALLOWLIST.txt bằng verify_source_integrity.sh:
STAGE_DIR="$(mktemp -d)"
while IFS= read -r rel; do
  mkdir -p "${STAGE_DIR}/$(dirname "${rel}")"
  cp -p "<DIR>/${rel}" "${STAGE_DIR}/${rel}"
done < "<DIR>/UPLOAD_ALLOWLIST.txt"
(cd "${STAGE_DIR}" && bash ci/verify_source_integrity.sh)
rm -rf "${STAGE_DIR}"
```
