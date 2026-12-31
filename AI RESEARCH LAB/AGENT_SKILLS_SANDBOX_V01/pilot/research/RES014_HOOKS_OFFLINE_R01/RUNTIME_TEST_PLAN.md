# RUNTIME_TEST_PLAN.md — RES-014 R01 Native Hooks Runtime Test & Rollback Design

> [!NOTE]
> Thiết kế kiểm thử tương lai cho Antigravity Native Runtime. **Không** thực thi trong phạm vi RES-014-R01.

## 1. Phân Biệt Fail-Closed
- **Python Policy Engine Fail-Closed**: `policy_engine.py` bắt mọi lỗi JSON, schema, đường dẫn, log sink, hoặc exception nội bộ và trả về `{"decision": "deny", "reason": "..."}` với exit code `0`.
- **Antigravity Native Runtime Fail-Closed**: Khi hook process thoát với exit code != 0, xuất stdout không phải JSON hợp lệ, hoặc vượt `timeout`, hành vi chặn hay bỏ qua phụ thuộc vào host runtime và phải được kiểm chứng thực tế riêng.

## 2. Marker Files Riêng Cho Từng Kịch Bản
- `sandbox_out/marker_allow.txt`: Dùng cho test `PreToolUse allow`.
- `sandbox_out/marker_deny.txt`: Dùng cho test `PreToolUse deny` (kỳ vọng không được tạo).
- `sandbox_out/owner_approval_required.txt`: Dùng cho test `PreToolUse force_ask`.
- `sandbox_out/marker_post.txt`: Dùng cho test `PostToolUse correlation`.

## 3. Quy Trình Bảo Toàn Baseline & Rollback (FIX-09)
1. **Kiểm tra trước thử nghiệm**:
   - Kiểm tra `.agents/hooks.json` có tồn tại sẵn hay không.
   - Ghi nhận trạng thái workspace hiện tại (kể cả dirty state nếu có) — **không** dùng `git reset --hard` hay `git clean` làm mất dirty state của workspace.
2. **Sao lưu có điều kiện**:
   - Nếu `.agents/hooks.json` **đã tồn tại**: sao lưu nguyên vẹn (kèm SHA-256) trước khi sửa.
   - Nếu `.agents/hooks.json` **chưa tồn tại**: ghi nhận cờ `CREATED_BY_TEST=true`.
3. **Rollback sau thử nghiệm**:
   - Nếu đã tồn tại ban đầu: khôi phục bản sao lưu `.agents/hooks.json` và đối chiếu lại SHA-256.
   - Chỉ xóa `.agents/hooks.json` nếu xác nhận ban đầu chưa tồn tại (`CREATED_BY_TEST=true`).
   - Chỉ xóa các synthetic marker files tạo ra trong `sandbox_out/`.
   - Giữ nguyên mọi thay đổi/dirty state khác của workspace.
