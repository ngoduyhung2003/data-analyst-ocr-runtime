# TEST_MATRIX_V1_TO_R01.md

## 1. Ánh Xạ Test V1 → R01
| V1 Test | R01 Test | Expected Outcome | Ghi Chú Thay Đổi |
| :--- | :--- | :--- | :--- |
| `test_01_valid_json_stdin_stdout` | `test_v1_01_valid_json_stdin_stdout_cross_platform` | `allow` + CLI audit log | Dùng `pathlib` cross-platform + kiểm tra readback audit log |
| `test_02` .. `test_13` | `test_v1_02` .. `test_v1_13` | Giữ nguyên (`deny` / `allow`) | Tách Windows lexical path khỏi host OS |
| Nhóm 14 (symlink/junction) | `NOT_TESTED` | `NOT_TESTED` | Cần quyền/Developer Mode; không tuyên bố filesystem isolation |
| `test_15_unknown_tool` | `test_v1_15_unknown_tool` | `deny` | Không phản chiếu tên tool lạ |
| `test_16_disallowed_shell_command` | `test_v1_16_run_command_removed_least_privilege` | `deny` | Siết quyền (FIX-02): loại bỏ hoàn toàn `run_command` khỏi R01 |
| `test_17` .. `test_20` | `test_v1_17` .. `test_v1_20` | Giữ nguyên (`deny` / `force_ask`) | Giữ nguyên mục tiêu kiểm thử |

## 2. Bộ Test Bảo Mật Bổ Sung (SEC-01 .. SEC-16)
- `test_sec_01_missing_hook_event_name_denied` (FIX-04)
- `test_sec_02_duplicate_json_keys_denied` (FIX-04)
- `test_sec_03_oversized_payload_denied` (FIX-04)
- `test_sec_04_unexpected_extra_tool_args_denied` (FIX-04)
- `test_sec_05_missing_or_invalid_tool_call_id_denied` (FIX-04)
- `test_sec_06_least_privilege_unlisted_fixture_and_edit_file_denied` (FIX-02)
- `test_sec_07_relative_path_denied` (FIX-03)
- `test_sec_08_drive_relative_and_root_relative_denied` (FIX-03)
- `test_sec_09_device_namespace_denied` (FIX-03)
- `test_sec_10_reserved_device_names_denied` (FIX-03)
- `test_sec_11_trailing_dots_spaces_and_forward_slashes_denied` (FIX-03, FIX-05)
- `test_sec_12_unknown_tool_not_reflected_in_response_or_log` (FIX-06)
- `test_sec_13_secret_in_id_name_args_user_input_never_leaked` (FIX-06)
- `test_sec_14_audit_log_sink_confined_to_sandbox` (FIX-07)
- `test_sec_15_log_sink_failure_forces_fail_closed_deny` (FIX-07)
- `test_sec_16_post_tool_use_contract_and_correlation` (FIX-04, FIX-07)
