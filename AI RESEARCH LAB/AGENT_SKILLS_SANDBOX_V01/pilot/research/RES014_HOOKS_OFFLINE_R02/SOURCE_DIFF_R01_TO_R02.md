# SOURCE_DIFF_R01_TO_R02.md

Tóm tắt khác biệt có mục tiêu giữa R01 (`RES014_HOOKS_OFFLINE_R01`) và R02 (`RES014_HOOKS_OFFLINE_R02`):

1. **`policy_engine.py`**:
   - Cập nhật `POLICY_VERSION` → `1.2.0-r02-offline-candidate` và `DEFAULT_WIN_BASE_DIR` → `...\RES014_HOOKS_OFFLINE_R02`.
   - Thêm `evaluate_raw_bytes()` và chuyển `main()` sang đọc bounded binary `sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)` với `decode("utf-8", errors="strict")` trong khối xử lý lỗi (FIX-R02-01).
   - Bổ sung `hookEventName` vào audit log entry và kiểm tra optional `stepIdx` (`int >= 0`, không phải `bool`) (FIX-R02-04).
   - Phân loại `PostToolUse` thành `POST_TOOL_USE_TOOL_ERROR_OBSERVED`, `POST_TOOL_USE_NO_ERROR_OBSERVED`, và `POST_TOOL_USE_INVALID_PAYLOAD` thay vì `POST_TOOL_USE_CORRELATED` (FIX-R02-03, FIX-R02-04).
2. **`correlate_audit_log.py`** (mới):
   - Bộ kiểm tra đối chiếu ngoại tuyến `PreToolUse`/`PostToolUse` theo `toolCallIdHash`, phát hiện `matched`, `unmatchedPre`, `unmatchedPost`, `duplicateEvents`, `toolMismatches`.
3. **`test_policy_engine.py`**:
   - Bảo toàn 35 test R01 (cập nhật expected reasonCode của `test_sec_16` từ `POST_TOOL_USE_CORRELATED` sang `POST_TOOL_USE_NO_ERROR_OBSERVED`).
   - Bổ sung 8 test R02 (`test_r02_01`..`test_r02_08`), tổng 43 tests.
4. **`RUNTIME_TEST_PLAN.md`**:
   - Căn chỉnh marker targets theo exact allowlist (`out.txt` cho allow/PostToolUse, `owner_approval_required.txt` cho `force_ask`, `marker_deny.txt` cho `deny`).
