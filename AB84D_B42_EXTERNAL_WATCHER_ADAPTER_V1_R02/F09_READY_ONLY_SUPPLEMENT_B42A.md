# F09 SUPPLEMENT — READY-ONLY COORDINATOR (B4.2a, HALT-PRESERVING)

> **Lưu ý quan trọng:** Tài liệu này là phần bổ sung riêng cho pha **READY-only validation (B4.2)**, **KHÔNG** thay thế và **KHÔNG** chỉnh sửa `UNIFIED_LIVE_RUNBOOK_F09.md` (runbook LIVE gốc của R03).
> **Trạng thái:** Chỉ dùng cho chuẩn bị & kiểm chứng offline (`PASS_ISOLATED`). Chưa được phê duyệt thực thi trên legacy workspace thật, chưa áp dụng `sidecar.json`, `LIVE_AUTHORIZATION=DISABLED`.

---

## 1. Khác biệt phạm vi giữa F09 LIVE gốc và F09 READY-only Supplement

| Tiêu chí | `UNIFIED_LIVE_RUNBOOK_F09.md` (R03 LIVE gốc) | `F09_READY_ONLY_SUPPLEMENT_B42A.md` (READY-only) |
|---|---|---|
| Trạng thái `halt.json` | Yêu cầu `halt.json` vắng mặt (`owner_review.local_slot()`) | **Bắt buộc `halt.json` tồn tại nguyên vẹn** đúng SHA-256 `afe095b923a9fae93a734cde9bf4d602a0f34c30eabc69a7ef45ec6fb7ecddc0` và `reason == "REVIEW_REQUIRED_NO_RETRY"` |
| Vai trò của HALT | Blocker cho LIVE | **Bằng chứng bất biến** (không phải quyền kích hoạt; mọi thay đổi trên HALT lập tức BLOCKED) |
| Permit / Authorization | Cần Owner LIVE Permit riêng | **Permit = `None`** (cấm cả rehearsal permit) |
| Network / Dispatch | Metered transport (khi LIVE được duyệt) | **0 GitHub requests, 0 AI dispatch, không có đường gọi transport/publisher** |
| Kết thúc phiên | COMPLETE hoặc HALT | Đóng Authority DB sang terminal `ABANDONED` (hoặc `HALT_RECONCILE_REQUIRED` nếu có lỗi), **không thể tái kích hoạt** |

---

## 2. Điều kiện tiên quyết (Pre-READY Gate — tái sử dụng B4.1c)

Trước khi chạy `ReadyOnlyCoordinator`, hệ thống bắt buộc xác minh trực tiếp (không dùng dữ liệu giả lập hoặc snapshot cũ):
1. Scheduled Task `\AI_AGENT_BRIDGE_RUNTIME_SERVICE` ở trạng thái `Disabled` (`Enabled=False`).
2. `0` tiến trình `python*.exe` chạy `AB84_LOOP_SERVICE.py` hoặc không rõ `CommandLine`; PID cũ `24276` không tồn tại.
3. `6/6` mã SHA-256 khớp nguyên vẹn: `AB84_LOOP_SERVICE.py`, `halt.json`, `issue-16.json`, `lifecycle-16.json`, `AI_AGENT_BRIDGE_RUNTIME_SERVICE.xml`, `manifest.json` (B4.1a backup).
4. `8/8` active slot files vắng mặt; không có thư mục `staging`.
5. `jobs` chỉ có job `1` (Issue `#16`, `AB7-AB84-A`, `arm==ready==released==done.claim`, `STOP` khớp `fullyIdle=True` và `terminationReason=NO_TOOL_CALL`).
6. `permit.json` **bắt buộc tồn tại**, đúng schema (`version=1`, `max_jobs=2`, `expires_at`), đã hết hạn (`expires_at <= now`), khớp expiry lịch sử `2026-11-30T11:49:08Z`, và trên operational gate phải khớp SHA-256 baseline đã được thu thập read-only & phê duyệt độc lập (giữ bất biến xuyên suốt pre/dual/mid/post).
7. Hai tệp khóa gốc (`state/AB7_slot_recycle.lock`, `state/AB74_runtime_service/watch.lock`) tồn tại, không symlink, `size >= 1`, đang rảnh; ghi nhận snapshot SHA-256 + `stat` (`ino`, `dev`, `size`) trước phiên và ràng buộc identity xuyên suốt phiên.

---

## 3. Trình tự điều phối READY-only (Two-Process Dual-to-Role Handoff)

1. **Khởi tạo Fresh Session:** Tạo thư mục session mới (không dùng lại DB cũ), sinh draft `plan.json` (`LIVE_PROPOSAL_NOT_AUTHORIZED`), `manifest.json` (`real_adapter_enabled=False`) và `authority.db` (`status=READY_NO_DISPATCH`, `permit=None`, `journal_path=None`, step `A/B = NEW`).
2. **Chiếm Dual Lease:** Gọi `DualToRoleHandoff.acquire_dual()` chiếm đồng thời `AB7_slot_recycle.lock` rồi `watch.lock` theo đúng thứ tự legacy.
3. **Recheck dưới Dual Lease:** Kiểm tra lại toàn bộ legacy evidence (không đọc byte 0 đang khóa trên Windows) và READY invariants.
4. **Chuyển giao một chiều:** Gọi `handover_watcher_lock(old_launchers_disabled=True)` — **chỉ nhả `watch.lock`**, Controller tiếp tục giữ `AB7_slot_recycle.lock`.
5. **Khởi chạy & Xác minh Watcher READY (giới hạn `hold_seconds <= 15s`, `session_timeout <= 30s`):**
   - Xác minh `ready_file` và `stop_file` chưa tồn tại trước khi chạy.
   - Khi `ready_file` xuất hiện, xác minh đồng thời: payload chuẩn, `pid == proc.pid` đang sống, bản ghi DB `watcher` lease `active=True` đúng `role_id/lease_id/pid`, **và OS `watch.lock` thực sự đang ở trạng thái BUSY**.
   - Xác minh Controller vẫn giữ `AB7_slot_recycle.lock` và kiểm tra lại legacy evidence giữa phiên (phát hiện ngay nếu HALT bị thay đổi).
6. **Controlled Shutdown & Terminal Finalization (đồng bộ B4.2a-R02):**
   - Ngay trước khi ghi `stop_file`: xác minh lại `proc.poll() is None`, DB `watcher` lease `active=True`, OS `watch.lock` BUSY, và còn biên độ trước mốc bảo thủ `watcher_launched_at + hold_seconds`.
   - Tạo `stop_file` (exclusive `xb`), chờ Watcher thoát sạch trong thời gian còn lại của `session_timeout` và trước `watcher_launched_at + hold_seconds`. (Lưu ý: R03 `ready_entrypoint` chỉ kiểm tra `stop_file.exists()`, không phát child STOP ack receipt; kết quả được phân loại trung thực là `BOUNDED_EXIT_BEFORE_CONSERVATIVE_HOLD_BOUND_UNACKED_BY_CHILD`).
   - Xác minh `returncode == 0`, đúng 2 JSON stdout events (`READY_NO_DISPATCH` → `READY_HANDSHAKE_EXITED`), DB `watcher` lease `active=False`, OS `watch.lock` rảnh.
   - Nhả `controller_lease`, xác minh DB `controller` lease `active=False`, OS `AB7_slot_recycle.lock` rảnh.
   - **Chạy Post-Shutdown Evidence Gate TRƯỚC khi đóng Authority DB:** xác minh `6/6` hashes (bao gồm HALT bất biến), `permit.json` khớp expiry `2026-11-30T11:49:08Z` và `permit_before == permit_after`, `8/8` active slots absent, và `lock_before == lock_after`.
   - Kiểm tra deadline trước khi gọi `AuthorityStore.close_on_exit(..., abandoned=True)`, đọc lại (readback) xác minh DB đã commit `ABANDONED`, và **kiểm tra lại deadline ngay sau finalization** (từ chối báo thành công nếu hoàn tất sau deadline). Nếu lỗi persistence hoặc lỗi giải phóng lease/cleanup → báo `BLOCKED_UNCERTAIN_NO_RETRY`.

---

## 4. Xử lý lỗi, Crash & Không tự khởi động lại Legacy

- Bất kỳ sai lệch nào (timeout, HALT đổi hash, lock bận/bị thay thế, ready-file giả, Watcher thoát lỗi): lập tức dừng tiến trình con, nhả lease, đóng Authority DB sang `HALT_RECONCILE_REQUIRED`, bảo toàn toàn bộ bằng chứng, **không retry tự động**.
- Nếu xảy ra hard crash để lại lease `active=True` trong Authority DB: lần mở lại qua `check_ready_session_admission()` tự động ghi `HALT_RECONCILE_REQUIRED` và từ chối chạy tiếp.
- **Cấm** tự động bật lại Task Scheduler `AI_AGENT_BRIDGE_RUNTIME_SERVICE` hoặc Automation `AB7 Queue Watcher` sau khi kết thúc hoặc gặp lỗi.
