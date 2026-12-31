# RUNTIME_TEST_PLAN.md — RES-014 Native Hooks Runtime Test Design

> [!NOTE]
> Tài liệu này chỉ là **thiết kế kiểm thử tương lai** cho Antigravity Native Runtime. **Không** thực thi các bài kiểm thử này trong phạm vi RES-014.

## 1. Phân biệt Fail-Closed
- **Python Policy Engine Fail-Closed**: Khi `policy_engine.py` gặp JSON lỗi, thiếu trường bắt buộc, hoặc exception nội bộ, nó bắt lỗi và trả về `{"decision": "deny", "reason": "..."}` với exit code `0`.
- **Antigravity Native Runtime Fail-Closed**: Khi hook process trả về exit code khác `0`, trả về stdout không phải JSON hợp lệ, hoặc vượt quá `timeout` (mặc định 30s), Antigravity Runtime tự xử lý lỗi ở tầng host (cần kiểm chứng thực tế xem runtime có chặn tool call hay fallback).

## 2. Marker File Vô Hại
Đề xuất dùng tệp marker: `pilot/research/RES014_HOOKS_OFFLINE/sandbox_out/runtime_marker.txt`.
- Nếu `PreToolUse` trả về `allow`: tool ghi marker file thành công (chứng minh tool thực sự chạy).
- Nếu `PreToolUse` trả về `deny`: marker file **không** được tạo/cập nhật.

## 3. Các Kịch Bản Kiểm Thử Tương Lai
1. **PreToolUse allow**: Gửi `write_file` vào `runtime_marker.txt` -> kỳ vọng `allow` và marker file được tạo.
2. **PreToolUse deny**: Gửi `write_file` ra ngoài `sandbox_out` -> kỳ vọng `deny` và tool bị chặn.
3. **PreToolUse force_ask**: Gửi `write_file` vào `owner_approval_required.txt` -> kỳ vọng UI/CLI hiển thị prompt xác nhận bất chấp cache "Always Allow".
4. **Hook exit code != 0**: Cho hook script `exit 1` -> quan sát hành vi fail-closed của Native Runtime.
5. **Hook trả JSON không hợp lệ**: Cho hook in chuỗi rác ra stdout -> quan sát hành vi xử lý lỗi của Native Runtime.
6. **Hook timeout**: Đặt `timeout: 1` và cho hook `sleep 5` -> quan sát hành vi ngắt và quyết định của Native Runtime.
7. **PostToolUse correlation**: Kiểm tra `toolCall.id` ở `PostToolUse` khớp với `PreToolUse`, và output `{}` được chấp nhận.

## 4. Bảo Toàn Baseline & Rollback
- **Trước khi thử nghiệm**: Sao lưu `.agents/` (nếu có) và ghi nhận `git status` / SHA-256 của workspace.
- **Rollback**: Xóa tệp `.agents/hooks.json` thử nghiệm, xóa `runtime_marker.txt`, và xác minh `git status` trở về trạng thái sạch ban đầu.
