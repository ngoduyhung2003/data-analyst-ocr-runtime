# ERROR_REGISTRY_DELTA.md — RES-014 R01

## Các Thay Đổi So Với V1
1. **Manifest Coverage & Relative Paths (FIX-01)**: Loại bỏ hoàn toàn `__pycache__` / `.pyc` khỏi manifest và dùng relative path chuẩn (`fixtures/sample_fixture.json`).
2. **Least Privilege Tightening (FIX-02)**: Loại bỏ `edit_file` và `run_command` khỏi allowlist R01; giới hạn `read_file` và `write_file` vào exact allowlist targets.
3. **Strict Windows Path Lexical Validation (FIX-03)**: Chặn relative, drive-relative, root-relative, device namespace (`\\?\`, `\\.\`), reserved device names (`CON`, `NUL`, `COM1`..`LPT9`), trailing dots/spaces, forward slashes, và ký tự không hợp lệ.
4. **Strict Payload & Secret-Safe Audit Logging (FIX-04, FIX-06, FIX-07)**: Bắt buộc `hookEventName`, từ chối duplicate JSON keys, giới hạn kích thước 65536 bytes, từ chối extra args, pseudonymize `toolCall.id` bằng SHA-256, không phản chiếu unknown tool name, và kết nối `make_file_log_sink` fail-closed trong `main()`.
5. **Giới Hạn Chưa Xác Minh (`NOT_TESTED`)**:
   - Symlink / junction / reparse points cấp OS giữ trạng thái `NOT_TESTED` do giới hạn quyền/Developer Mode trên Windows.
   - `PostToolUse` khi `log_sink` lỗi vẫn trả `{}` theo contract `docs/hooks.md` (không thể chặn tool đã chạy xong).
