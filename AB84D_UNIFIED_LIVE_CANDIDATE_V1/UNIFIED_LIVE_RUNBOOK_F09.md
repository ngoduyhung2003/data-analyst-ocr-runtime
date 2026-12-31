# F09 — CUTOVER & ROLLBACK RUNBOOK (READY-ONLY, NOT EXECUTED)

> **Trạng thái**: Chỉ là quy trình chuẩn bị (`READY_ONLY`). Không thực hiện cutover, không sửa `sidecar.json` hoặc Task Scheduler trong nhiệm vụ này.

## 1. Điều kiện tiên quyết (Pre-Cutover Gates)
Trước khi thực hiện bất kỳ thao tác dừng/chuyển đổi nào, Owner bắt buộc xác minh:
1. **Authorization hiện tại đang tắt**: `state/AB84_loop_service/permit.json` không tồn tại hoặc đã hết hạn (`expires_at <= now`).
2. **Không có nhiệm vụ pending/active**: Toàn bộ 8 tệp active slot (`inbox/AB7-SLOT.task.json`, `outbox/AB7-SLOT.result.json`, `state/AB7_SLOT_TRANSPORT.started`, `state/AB7_SLOT_DISPATCH.started`, `state/AB7_SLOT_POST.started`, `state/AB74V32_dispatch.json`, `state/AB74V32_conversation.json`, `state/AB74V32_stop.json`) đều vắng mặt.
3. **Không có hội thoại in-flight**: Không có hội thoại `ab7-slot-once` nào ở trạng thái `RUN_STATE_RUNNING`.
4. **Nếu không idle → STOP & RECONCILE**: Dừng ngay quy trình cutover, không xóa tệp, thực hiện đối soát thủ công.

## 2. Trình tự dừng hệ thống cũ & Dựng hàng rào chống khởi chạy lại (Fence)
1. **Tắt Task Scheduler intake/restart**: Vô hiệu hóa (Disable) tác vụ `AI_AGENT_BRIDGE_RUNTIME_SERVICE` để ngăn khởi chạy lại Worker cũ.
2. **Dừng Worker có trật tự**: Chờ tiến trình Worker cũ thoát sạch; xác minh PID Worker đã thoát hoàn toàn.
3. **Dừng Sidecar qua Owner UI chính thức**: Mở **Automations Dashboard** (`sidecar://dashboard`) và dừng/tắt `ab7-slot-once`.
   - **Cảnh báo bắt buộc**: Thao tác **Pause đơn lẻ là không đủ** nếu chưa có bằng chứng tiến trình Python PID của Sidecar đã thoát hoàn toàn khỏi hệ điều hành.
4. **Kiểm chứng Quiescence & Sao lưu**:
   - Xác minh không còn PID nào của Worker cũ hoặc Sidecar Watcher cũ đang chạy.
   - Kiểm tra cả 2 tệp khóa gốc tồn tại, không bị thay thế và đang rảnh: `state/AB7_slot_recycle.lock` và `state/AB74_runtime_service/watch.lock`.
   - Kiểm tra `state/AB84_loop_service` (checkpoint Issue `#16` nguyên vẹn, không có `halt.json` hay `staging`).
   - Sao lưu nguyên trạng cấu hình `sidecar.json`, XML của Task Scheduler và ghi nhận SHA-256 của từng bản sao lưu.
   - Duy trì fence: giữ Task Scheduler ở trạng thái Disabled cho đến khi hoàn tất cutover hoặc rollback an toàn.

## 3. Staging dưới Dual Lease → One-Sided Role Lease Handoff
1. Controller ứng viên chiếm **Dual Lease** (`DualToRoleHandoff.acquire_dual()`), giữ đồng thời cả 2 khóa gốc (`AB7_slot_recycle.lock` và `watch.lock`).
2. Chuẩn bị đề xuất cập nhật `sidecar.json` cho `ab7-slot-once`:
   - Giữ nguyên `restart_policy: "never"`.
   - Giữ nguyên `workspace_uris: ["file:///D:/AI-SYSTEM/AI_AGENT_BRIDGE_AB1_1A"]`.
   - Giữ nguyên đúng 3 `access_grants` (`AB7_SLOT_RULES.md`, `inbox/AB7-SLOT.task.json`, `outbox/AB7-SLOT.result.json`).
   - Giữ nguyên 2 Hook V3.2 trong `.agents/hooks.json` (`PostToolUse` + `Stop`).
3. Sau khi xác nhận `old_launchers_disabled == True`, Controller gọi `handover_watcher_lock(old_launchers_disabled=True)`:
   - **Chỉ nhả `watch.lock`**, tiếp tục giữ nguyên `AB7_slot_recycle.lock` (Controller Role Lease).
4. Owner bật Watcher ứng viên qua Automations Dashboard ở trạng thái **`READY_NO_DISPATCH`** (real permit vẫn **DISABLED**, `real_adapter_enabled = False`).
5. Xác nhận Watcher chiếm được `LiveRoleLease(role='watcher')` trên `watch.lock`, mở đúng existing Authority DB (`DB_UUID` khớp manifest) và báo `READY_NO_DISPATCH`.

## 4. Trình tự Rollback an toàn
- **Điều kiện được phép Rollback cấu hình**:
  - **CHỈ** được phép rollback khi **chưa có bất kỳ** nỗ lực POST GitHub, dispatch AI, reservation `UNCERTAIN`, hoặc thay đổi nào trên active slot.
  - Phải dừng hoàn toàn Watcher ứng viên (xác minh PID đã thoát) và nhả Role Leases trước khi khôi phục.
  - Khôi phục `sidecar.json` từ bản sao lưu `.bak` (đối chiếu lại SHA-256) và giữ Task Scheduler ở trạng thái an toàn theo quyết định Owner.
- **Điều kiện CẤM Rollback tự động**:
  - Nếu đã xảy ra bất kỳ side effect nào (POST, dispatch, ghi slot, `RESULT_CONFIRMED`, `SLOT_CLEARING`) → **HALT ngay (`HALT_RECONCILE_REQUIRED`)**.
  - Bảo toàn toàn bộ bằng chứng (Authority DB, Anchor DB, HTTP AttemptJournal, archive, slot).
  - **Cấm** tự động khởi chạy lại bản legacy, **cấm** khôi phục/ghi đè DB cũ, **cấm** xóa bằng chứng.

## 5. Xử lý thoát tiến trình & Crash
- Thoát bình thường hoặc thoát có kiểm soát do lỗi: gọi `AuthorityStore.close_on_exit()` để đóng phiên (`ABANDONED` hoặc `HALT_RECONCILE_REQUIRED`) và đồng bộ `IndependentAnchor`.
- **Hard crash** (`SIGKILL` / `os._exit` / mất điện): `finally` sẽ không chạy; mọi lần khởi động lại bắt buộc đi qua **`AuthorityStore.check_startup_gate()`** để phát hiện `active_reservation` hoặc bước ở pha dở dang (`ISSUE_RESERVED`, `DISPATCH_RESERVED`, `RESULT_POST_RESERVED`, `SLOT_CLEARING`, v.v.) và khóa cứng sang `HALT_RECONCILE_REQUIRED` mà không retry hay rollback DB.
