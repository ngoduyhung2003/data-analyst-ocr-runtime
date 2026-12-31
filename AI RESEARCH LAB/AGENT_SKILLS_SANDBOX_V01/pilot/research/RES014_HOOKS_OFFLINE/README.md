# RES-014: Native Hooks Offline Policy Engine Candidate

Ứng viên Policy Engine ngoại tuyến bằng Python standard library mô phỏng contract `PreToolUse` / `PostToolUse` của Antigravity Native Hooks (`agy-customizations/docs/hooks.md`).

## Thành Phần Chính
- `policy_engine.py`: Bộ xử lý JSON qua `stdin`/`stdout`, mặc định `deny` (fail-closed), không thực thi tool/command, không dùng `permissionOverrides` hay `overwrite`.
- `policy_contract.json`: Đặc tả contract và allowlist của Policy Engine.
- `test_policy_engine.py`: Bộ kiểm thử bảo mật gồm 19 test cases tự động (nhóm 14 symlink/junction ghi nhận `NOT_TESTED`).
- `RUNTIME_TEST_PLAN.md`: Kế hoạch kiểm thử tương lai trên Antigravity Native Runtime (chưa thực thi).
- `ERROR_REGISTRY_DELTA.md`: Ghi nhận delta về vị trí tài liệu và giới hạn kiểm thử.
- `TEST_RESULTS.txt`: Kết quả chạy `unittest` thực tế.
- `SHA256SUMS.txt`: Bảng kiểm toàn vẹn SHA-256 cho các tệp trong thư mục.

## Lưu Ý Quan Trọng
- Logic kiểm tra đường dẫn là **lexical path checking** trên Windows, không thay thế cho cơ chế cách ly filesystem thực tế của hệ điều hành.
- Không kích hoạt `hooks.json` trong phạm vi nhiệm vụ này.
