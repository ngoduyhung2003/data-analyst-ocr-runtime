# F09 — CUTOVER & ROLLBACK RUNBOOK (R03 — READY-ONLY, NOT EXECUTED)

> **Trạng thái**: Chỉ là quy trình chuẩn bị (`READY_ONLY`). Không thực hiện cutover, không sửa `sidecar.json` hoặc Task Scheduler trong nhiệm vụ này.
> **Phân biệt bắt buộc (P03)**:
> - `--mode=ready-diagnostic`: kiểm tra thoáng qua (`READY_DIAGNOSTIC_ONLY`, `lease_held=False`, `persistent_ready=False`) — chỉ dùng chẩn đoán cấu hình/manifest/context, **không** đại diện cho trạng thái READY thường trực.
> - `--mode=ready-handshake`: bắt tay READY có giới hạn thời gian (`READY_NO_DISPATCH`, `lease_held=True`, `persistent_ready=True`) — giữ thực sự `LiveRoleLease` xuyên suốt khoảng READY với `0` mạng / `0` dispatch và thoát có kiểm soát qua `--stop-file` hoặc `--hold-seconds`. Việc chạy thực tế trong Antigravity Sidecar vẫn ở trạng thái `PENDING_PLATFORM_HANDSHAKE`.

## 1. Điều kiện tiên quyết (Pre-Cutover Gates)
Trước khi dừng/chuyển đổi, Owner bắt buộc xác minh:
1. **Authorization hiện tại đang tắt**: `state/AB84_loop_service/permit.json` không tồn tại hoặc đã hết hạn (`expires_at <= now`).
2. **Không có nhiệm vụ pending/active**: Toàn bộ 8 tệp active slot (`inbox/AB7-SLOT.task.json`, `outbox/AB7-SLOT.result.json`, `state/AB7_SLOT_TRANSPORT.started`, `state/AB7_SLOT_DISPATCH.started`, `state/AB7_SLOT_POST.started`, `state/AB74V32_dispatch.json`, `state/AB74V32_conversation.json`, `state/AB74V32_stop.json`) đều vắng mặt.
3. **Không có hội thoại in-flight**: Không có hội thoại `ab7-slot-once` nào ở trạng thái `RUN_STATE_RUNNING`.
4. **Nếu không idle → ABORT & RECONCILE**: Dừng ngay quy trình cutover, không xóa tệp, thực hiện đối soát thủ công.

## 2. Q02 — Dừng Worker Legacy có kiểm soát & Dựng hàng rào chống khởi chạy lại (Fence)
> **Bằng chứng mã nguồn (`AB84_LOOP_SERVICE.py`, dòng 260–279)**: Hàm `worker(root, once=False)` giữ `rec.lock(root)` suốt vòng lặp vô hạn `while True:` (`time.sleep(60)`) và **chỉ thoát khi `once=True` hoặc có ngoại lệ**. Nó **KHÔNG tự thoát** khi queue idle, hết permit, hay khi Disable Task Scheduler.
> **Phân biệt bắt buộc**:
> - **Disable Task Scheduler** (`Disable-ScheduledTask`): chỉ dựng hàng rào ngăn lần khởi chạy tương lai; **không** làm dừng tiến trình Worker đang chạy.
> - **Dừng tiến trình Worker đang chạy**: bắt buộc thực hiện bằng thao tác dừng có kiểm soát được **Owner phê duyệt riêng** sau khi đã xác minh trạng thái idle.
> - **Năng lực nền tảng còn mở**: Antigravity không có CLI/RPC chính thức để dừng Sidecar; Stop vs Pause trên UI cần xác minh bằng PID thực tế (`PENDING_OWNER_UI_VERIFICATION`). **Cấm chờ mù quáng và cấm kill cưỡng bức mù quáng.**

1. **Xác minh Idle trước khi dừng (Pre-Stop Gate)**:
   - Xác minh `permit.json` không tồn tại hoặc đã hết hạn, `0` tệp active slot, `pending=0` trong `state/AB84_loop_service`, `0` hội thoại in-flight.
   - **Nếu không idle → HALT & ABORT CUTOVER NGAY** (không dừng Worker khi đang xử lý chu kỳ `cycle()`).
2. **Định danh chính xác PID Worker & Dựng Fence #1 (Disable Scheduler)**:
   - Xác định đúng PID có `CommandLine` khớp `AB84_LOOP_SERVICE.py worker` (cấm nhắm nhầm tiến trình Python khác).
   - Chạy `Disable-ScheduledTask -TaskName 'AI_AGENT_BRIDGE_RUNTIME_SERVICE'` và xác minh trạng thái `Disabled`.
3. **Dừng Worker có kiểm soát (Owner-Approved Bounded Stop — Timeout 30 giây)**:
   - Sau khi xác nhận lại trạng thái idle và được **Owner phê duyệt riêng**, thực thi `Stop-ScheduledTask -TaskName 'AI_AGENT_BRIDGE_RUNTIME_SERVICE'` để gửi yêu cầu dừng tiến trình tác vụ đã đăng ký.
   - Theo dõi đúng PID Worker đã ghi nhận trong tối đa **30 giây** (kiểm tra mỗi 2 giây).
   - **Nếu hết 30 giây mà PID Worker chưa thoát → HALT & ABORT CUTOVER NGAY** (không tự ý `Stop-Process -Force` mù quáng, báo Owner kiểm tra thủ công).
4. **Dừng Sidecar `ab7-slot-once` qua Owner UI (Timeout 60 giây)**:
   - Owner mở **Automations Dashboard** (`sidecar://dashboard`) và dừng/Pause `ab7-slot-once`.
   - **Pause đơn lẻ là không đủ**: kiểm tra PID tiến trình Python của Sidecar trong tối đa **60 giây**.
   - **Nếu hết 60 giây mà PID Sidecar chưa thoát → HALT & ABORT CUTOVER NGAY** (không kill mù quáng, không sửa `sidecar.json`).
5. **Kiểm chứng Quiescence, `halt.json` & Sao lưu**:
   - Xác minh `0` PID Worker cũ và `0` PID Sidecar cũ đang chạy; cả 2 tệp khóa gốc (`state/AB7_slot_recycle.lock`, `state/AB74_runtime_service/watch.lock`) tồn tại, không bị thay thế và đang rảnh.
   - Kiểm tra `state/AB84_loop_service`: không có `halt.json` hay `staging` (nếu `halt.json` xuất hiện do ngoại lệ lúc dừng → **HALT & RECONCILE**), checkpoint Issue `#16` nguyên vẹn.
   - Sao lưu nguyên trạng `sidecar.json`, XML Task Scheduler và lưu SHA-256 từng bản sao lưu.
   - Duy trì fence: giữ Task Scheduler ở trạng thái `Disabled` cho đến khi hoàn tất cutover hoặc rollback an toàn.

## 3. Staging dưới Dual Lease → One-Sided Role Lease Handoff & READY Dry-Validation
1. Controller ứng viên chiếm **Dual Lease** (`DualToRoleHandoff.acquire_dual()`), giữ đồng thời cả `AB7_slot_recycle.lock` và `watch.lock` gắn với `AuthorityStore`.
2. Chuẩn bị đề xuất `sidecar.json` cho `ab7-slot-once`:
   - Giữ `restart_policy: "never"`, `workspace_uris: ["file:///D:/AI-SYSTEM/AI_AGENT_BRIDGE_AB1_1A"]`, đúng 3 `access_grants` cũ và 2 Hook V3.2 trong `.agents/hooks.json`.
   - Giai đoạn chẩn đoán thoáng qua dùng `--mode=ready-diagnostic` (nhả lock trước khi thoát, báo `READY_DIAGNOSTIC_ONLY`).
   - Giai đoạn dry-validation giữ vai trò dùng `--mode=ready-handshake --manifest=<path> --plan=<path> --role=watcher --project-dir=<path> --hold-seconds=15 --ready-file=<path> --stop-file=<path>`, giữ thực sự `LiveRoleLease(role='watcher')` xuyên suốt khoảng READY (`real_adapter_enabled=False`, real permit `DISABLED`, `github_requests=0`, `ai_dispatch=0`).
3. Chỉ sau khi xác nhận `old_launchers_disabled == True` (Scheduler Disabled + 0 PID cũ), Controller gọi `handover_watcher_lock(old_launchers_disabled=True)`:
   - **Chỉ nhả `watch.lock`**, giữ nguyên `AB7_slot_recycle.lock` (Controller Role Lease).
4. Owner bật Watcher ứng viên (khi đã được phê duyệt tích hợp nền tảng) và xác nhận tín hiệu `READY_NO_DISPATCH` với `lease_held=True` và DB `watcher.active=True` trong suốt thời gian chờ, rồi kết thúc có kiểm soát qua `--stop-file`.

## 4. Trình tự Rollback an toàn
- **Được phép Rollback cấu hình CHỈ KHI**:
  - Chưa có bất kỳ nỗ lực POST GitHub, dispatch AI, reservation `UNCERTAIN`, hay thay đổi nào trên active slot.
  - Đã dừng hoàn toàn ứng viên (xác minh PID thoát trong timeout 60 giây) và nhả hết Role Leases.
  - Khôi phục `sidecar.json` từ bản `.bak` (đối chiếu SHA-256).
- **CẤM Rollback tự động sau bất kỳ side effect nào**:
  - Nếu đã xảy ra bất kỳ POST, dispatch, ghi slot, `RESULT_CONFIRMED` hoặc `SLOT_CLEARING` → **HALT (`HALT_RECONCILE_REQUIRED`)**.
  - Bảo toàn toàn bộ bằng chứng (Authority DB, Anchor DB, HTTP AttemptJournal, archive, slot).
  - **Cấm** tự động khởi chạy lại bản legacy, **cấm** khôi phục DB cũ, **cấm** xóa bằng chứng.

## 5. Xử lý thoát tiến trình & Crash
- Thoát bình thường hoặc lỗi có kiểm soát: gọi `AuthorityStore.close_on_exit()` đóng phiên và đồng bộ `IndependentAnchor`.
- **Hard crash** (`os._exit` / mất điện): mọi lần mở lại bắt buộc đi qua **`AuthorityStore.check_restart_admission_gate()`**; bất kỳ bước nào không ở `NEW` hoặc `RELEASED` (bao gồm cả `RESULT_CONFIRMED` trước cleanup) lập tức ghi bền vững `HALT_RECONCILE_REQUIRED` vào SQLite + Anchor, không retry và không rollback DB.
