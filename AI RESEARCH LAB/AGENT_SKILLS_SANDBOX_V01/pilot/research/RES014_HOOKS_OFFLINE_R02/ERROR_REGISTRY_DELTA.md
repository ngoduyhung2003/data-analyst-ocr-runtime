# ERROR_REGISTRY_DELTA.md — RES-014 R02

## Các Vấn Đề Đã Khắc Phục (R01 → R02)
1. **FIX-R02-01 (Bounded CLI Input)**: Thay `sys.stdin.read()` bằng `sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)` trong `try/except` và `decode("utf-8", errors="strict")`. Invalid UTF-8 và oversized input trả về JSON `deny` hợp lệ với exit code `0` thay vì crash `UnicodeDecodeError` (exit code `1`, stdout rỗng).
2. **FIX-R02-02 (Runtime Test Plan Alignment)**: Căn chỉnh `RUNTIME_TEST_PLAN.md` khớp 100% với exact allowlist (`out.txt`, `owner_approval_required.txt`), cập nhật `DEFAULT_WIN_BASE_DIR` sang `RES014_HOOKS_OFFLINE_R02`.
3. **FIX-R02-03 (PostToolUse Outcome Logging)**: Phân biệt 3 trạng thái trong audit log (`POST_TOOL_USE_TOOL_ERROR_OBSERVED`, `POST_TOOL_USE_NO_ERROR_OBSERVED`, `POST_TOOL_USE_INVALID_PAYLOAD`), không ghi raw `error`, không gọi no-error là `PASS`.
4. **FIX-R02-04 (Event Contract & Offline Correlation)**: Thay `CORRELATED` bằng `OBSERVED`, bổ sung kiểm tra `stepIdx` (nếu có phải là `int >= 0`, không phải `bool`), và tạo `correlate_audit_log.py` đối chiếu ngoại tuyến theo `toolCallIdHash`.

## Giới Hạn Tiếp Tục Giữ `UNVERIFIED`
- OS filesystem isolation, symlink/junction/reparse points (`NOT_TESTED`).
- Tamper resistance của audit log trên đĩa.
- Hành vi fail-open/fail-closed thực tế của Antigravity Native Runtime khi process bị OS kill hoặc timeout.
- Nếu log sink lỗi sau khi `PostToolUse` đã xảy ra, engine không thể hoàn tác hay chặn hành động đã thực hiện.
