# SOURCE_DIFF_V1_TO_R01.md

Tóm tắt khác biệt kỹ thuật giữa ứng viên V1 (`RES014_HOOKS_OFFLINE`) và R01 (`RES014_HOOKS_OFFLINE_R01`):

1. **`policy_engine.py`**:
   - **Least Privilege**: Xóa `edit_file` và `run_command` khỏi `ALLOWED_TOOLS`; thay kiểm tra thư mục bằng exact allowlist targets (`fixtures\sample_fixture.json`, `sandbox_out\out.txt`, `sandbox_out\owner_approval_required.txt`).
   - **Strict Windows Path**: Tách `DEFAULT_WIN_BASE_DIR` khỏi host OS path (`HOST_BASE_DIR`); thêm `_validate_strict_windows_path` chặn relative, drive-relative, root-relative, forward slash, UNC, device namespace, ADS, traversal, reserved device names, trailing dot/space, control chars.
   - **Strict Payload**: Thêm `MAX_INPUT_BYTES = 65536`, `_no_duplicate_keys_hook`, bắt buộc `hookEventName`, bắt buộc `toolCall.id`, chặn unexpected keys trong `toolCall.args`.
   - **Secret-Safe Logging & CLI Sink**: Pseudonymize `toolCall.id` thành `sha256:<16hex>`, không phản chiếu unknown tool name vào response, kết nối `make_file_log_sink` vào `main()` (giới hạn trong `sandbox_out/`), fail-closed `deny` nếu log sink lỗi trên `PreToolUse`.
2. **`policy_contract.json`**:
   - Cập nhật `policyVersion` lên `1.1.0-r01-offline-candidate`, ghi rõ `removedToolsFromV1`, `maxInputBytes`, `requireExplicitHookEventName`, `rejectDuplicateJsonKeys`, `allowedTargets`, và `toolCallIdHash`.
3. **`test_policy_engine.py`**:
   - Chuyển sang cross-platform `pathlib.Path(__file__).resolve().parent` để chạy subprocess trên cả Windows và Linux.
   - Giữ ánh xạ 19 test V1 và bổ sung 16 test bảo mật `SEC-01`..`SEC-16` (tổng 35 tests).
4. **`RUNTIME_TEST_PLAN.md`**:
   - Bổ sung quy trình backup/restore có điều kiện cho `.agents/hooks.json`, giữ nguyên workspace dirty state, và marker files riêng từng kịch bản.
