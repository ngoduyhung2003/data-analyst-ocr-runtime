# B4.2a — READY-ONLY COORDINATOR: KIẾN TRÚC, ERROR REGISTRY & GIỚI HẠN NỀN TẢNG

**Project:** `AI_AGENT_BRIDGE_RUNTIME`
**Task ID:** `AB84D-B42A-READY-COORDINATOR-01`
**Checkpoint:** `B4.2a` (`PASS_ISOLATED` — OFFLINE ONLY, NOT LIVE)
**Baseline kế thừa:** `D:\AI-SYSTEM\AB84D_UNIFIED_LIVE_CANDIDATE_V1_R03` (`129/129` tệp nguyên vẹn byte-for-byte, `SHA256SUMS.txt` hash `ef0bc74114723e2c6f4b204c00f766ee1931749353eff18b6f91aa8e04f313af`).

---

## 1. Đối chiếu 6 Supervisor Findings (không sửa R03 core)

| # | Supervisor Finding | Cách giải quyết trong `ready_only_coordinator.py` (B4.2a) |
|---|---|---|
| 1 | `UNIFIED_LIVE_RUNBOOK_F09.md` yêu cầu `halt.json` absent | Giữ nguyên `UNIFIED_LIVE_RUNBOOK_F09.md` cho LIVE; bổ sung tài liệu tách biệt `F09_READY_ONLY_SUPPLEMENT_B42A.md` cho quy trình READY-only bảo toàn HALT. |
| 2 | `owner_review.local_slot()` từ chối HALT tồn tại | Giữ nguyên `owner_review.local_slot()` (được test #2 xác minh vẫn trả `RUNTIME_HALTED_OR_STAGING` khi có HALT). Xây hàm riêng `verify_legacy_isolation_evidence()` chấp nhận đúng HALT bất biến (`EXPECTED_HALT_SHA256` + `reason == REVIEW_REQUIRED_NO_RETRY`). |
| 3 | `cutover_lock_gate.windows_cutover_lease()` gọi `local_slot()` | Giữ nguyên `cutover_lock_gate.py`; `ReadyOnlyCoordinator` sử dụng trực tiếp `DualToRoleHandoff` kết hợp `verify_legacy_isolation_evidence()`. |
| 4 | `unified_live_candidate.ready_entrypoint()` chưa tích hợp đầy đủ legacy isolation gate | `ReadyOnlyCoordinator` bao bọc vòng đời bên ngoài: chạy `verify_legacy_isolation_evidence()` trước khi chiếm Dual Lease, trong khi giữ Dual Lease, giữa phiên READY và sau khi shutdown. |
| 5 | `DualToRoleHandoff` đã tồn tại nhưng chưa có coordinator cutover hoàn chỉnh | `ReadyOnlyCoordinator.run()` điều phối trọn vẹn: Pre-gate → Fresh Session → Dual Lease → Recheck → Handover chỉ `watch.lock` → Launch Watcher → Xác minh PID/Role/Session/DB Lease + OS Lock → Controlled Shutdown → Post-gate. |
| 6 | `ready_entrypoint()` thoát role lease nhưng chưa tự đóng `AuthorityStore` session | Sau khi Watcher thoát sạch (`returncode == 0`), `watch.lock` và `AB7_slot_recycle.lock` được nhả và ghi nhận `active=False`, `ReadyOnlyCoordinator` gọi `store.close_on_exit(..., abandoned=True)` đóng Authority DB sang trạng thái terminal `ABANDONED` (hoặc `HALT_RECONCILE_REQUIRED` khi lỗi/crash/timeout). |

---

## 2. Kiến trúc READY-only Coordinator (`ready_only_coordinator.py`)

### A. Legacy Isolation Evidence Gate (`verify_legacy_isolation_evidence`)
- **Bảo toàn HALT bất biến:** Bắt buộc `halt.json` tồn tại, không symlink, khớp SHA-256 `afe095b923a9fae93a734cde9bf4d602a0f34c30eabc69a7ef45ec6fb7ecddc0` (mặc định production) và `reason == "REVIEW_REQUIRED_NO_RETRY"`. Thiếu HALT, sai hash, đổi reason hoặc xuất hiện thư mục `staging` đều fail-closed.
- **Tái sử dụng kiểm tra B4.1c:** 6/6 SHA-256 (runtime, HALT, `issue-16.json`, `lifecycle-16.json`, backup Scheduler XML & manifest), 8/8 active slots ABSENT, `jobs == ['1']` (`pending=0`, `issue=16`, `AB7-AB84-A`, `arm==ready==released==done.claim`, `STOP` khớp `fullyIdle=True` & `terminationReason=NO_TOOL_CALL`), `permit.json` đã hết hạn, và tính toàn vẹn của 2 tệp khóa gốc.
- **Quiescence thực tế (không giả lập):** Mặc định gọi `default_windows_quiescence_check()` thực thi PowerShell/CIM kiểm tra Scheduler `AI_AGENT_BRIDGE_RUNTIME_SERVICE` tại `\` ở trạng thái `Disabled` (`Enabled=False`), `0` tiến trình Python legacy/không rõ command line, và PID cũ `24276` vắng mặt.
- **Chặn chạy nhầm trên legacy workspace thật:** `allow_real_legacy_workspace=False` theo mặc định (`REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_OFFLINE_MODE`).

### B. Fresh READY-only Session (`create_fresh_ready_session`, `assert_ready_only_invariants`)
- Tạo thư mục session độc lập (`exist_ok=False`), sinh `plan.json` (`mode='LIVE_PROPOSAL_NOT_AUTHORIZED'`), `manifest.json` (`real_adapter_enabled=False`) và `authority.db` mới hoàn toàn qua `AuthorityStore.initialize()`.
- Bất biến bắt buộc suốt phiên: `status == 'READY_NO_DISPATCH'`, `permit is None`, `active_reservation is None`, `journal_path is None`, `used_journal_seqs == []`, 2 step `A`/`B` đều ở `NEW`.
- **Zero-egress / Zero-dispatch by construction:** Module không import hay tham chiếu `urllib`, `http.client`, `socket`, `UnifiedMeteredTransport`, `Publisher`, `ResultPublisher`, `UnifiedController`, `UnifiedWatcher`, `activate_permit`, `verify_live_bounded_consent`, `verify_rehearsal_bounded_consent`.

### C. Lease Orchestration & Two-Process Handshake
- Chiếm đồng thời `AB7_slot_recycle.lock` rồi `watch.lock` qua `DualToRoleHandoff.acquire_dual()`.
- Recheck legacy evidence + READY invariants dưới Dual Lease, rồi chuyển giao **chỉ `watch.lock`** (`handover_watcher_lock(old_launchers_disabled=True)`), Controller giữ nguyên `AB7_slot_recycle.lock`.
- Khởi chạy tiến trình Watcher độc lập (`unified_live_candidate.py --mode ready-handshake ...`), giới hạn `hold_seconds <= 15.0`, `session_timeout_seconds <= 30.0`.
- **Không tin mình `ready_file`:** Xác minh đồng thời (1) `ready_file` chưa tồn tại trước khi launch, (2) schema payload chuẩn, (3) `pid == proc.pid` đang sống và khác PID Controller, (4) bản ghi DB `AuthorityStore.get_lease('watcher')` có `active=True`, đúng `pid`, `role_id`, `lease_id`, và (5) **thử non-blocking trực tiếp trên OS `watch.lock`** phải trả về **BUSY** (`WATCHER_OS_LOCK_NOT_HELD` nếu rảnh).

### D. Controlled Shutdown & Crash Rejection
- Gửi tín hiệu dừng qua `stop_file` (exclusive `xb`), chờ Watcher thoát trong hạn `session_timeout_seconds`, xác minh `returncode == 0`, DB `watcher` lease `active=False`, `watch.lock` rảnh.
- Nhả `controller_lease`, xác minh DB `controller` lease `active=False`, `AB7_slot_recycle.lock` rảnh.
- Đóng `AuthorityStore` sang trạng thái terminal `ABANDONED` (nếu thành công) hoặc `HALT_RECONCILE_REQUIRED` (nếu lỗi/timeout/tamper).
- Kiểm tra lại toàn vẹn HALT, archive, 8/8 active slots và đối chiếu `lock_before == lock_after` (SHA-256, size, mtime_ns, inode).
- `check_ready_session_admission()` chặn ngay nếu mở lại DB đã terminal hoặc còn lease `active=True` do hard crash (ghi bền vững `HALT_RECONCILE_REQUIRED`).

---

## 3. Error Registry (B4.2a)

| Mã lỗi / Sự cố | Bối cảnh | Xử lý trong B4.2a | Trạng thái |
|---|---|---|---|
| `B42A-E01` | Windows `msvcrt.locking` là mandatory byte-0 lock: gọi `Path.read_bytes()` trên lock file đang bị tiến trình hiện tại hoặc tiến trình con giữ sẽ phát sinh `PermissionError (Errno 13)`. | Tách `capture_lock_integrity(..., read_bytes=True)` cho trước-lease và sau-shutdown (kiểm tra đầy đủ SHA-256 + stat; nếu `PermissionError` → quy đổi fail-closed thành `LEGACY_LOCK_BUSY`), và `read_bytes=False` khi đang giữ lease (chỉ kiểm tra canonical path, non-symlink, `stat()`). | `CLOSED_VERIFIED_WINDOWS` |
| `B42A-E02` | `AB21_WATCH_ONCE_V3.verify_runtime_project()` yêu cầu `ANTIGRAVITY_PROJECT_ID` là chuỗi UUID hợp lệ. | Chuẩn hóa fixture test dùng UUID hợp lệ (`11111111-2222-4333-8444-555555555555`) khớp schema project metadata thực tế. | `CLOSED_VERIFIED_WINDOWS` |
| `B42A-E03` | Subprocess pipe chưa đóng trong khối `finally` khi abort/timeout gây `ResourceWarning`. | Đóng tường minh `proc.stdout` và `proc.stderr` trong `finally` của `ReadyOnlyCoordinator.run()` và fixture test. | `CLOSED_VERIFIED_WINDOWS` |

---

## 4. Danh sách giới hạn nền tảng chưa kiểm chứng (`PENDING_PLATFORM_HANDSHAKE`)

1. **Antigravity Sidecar runtime handshake thật (`PENDING_PLATFORM_HANDSHAKE`):** Chưa chạy `unified_live_candidate.py --mode=ready-handshake` bên trong tiến trình Sidecar thật do Antigravity Automations Dashboard khởi chạy.
2. **Sidecar `sidecar.json` reload / Stop vs Pause semantics:** Chưa xác minh hành vi thực tế của việc đổi `sidecar.json` và thao tác Start/Pause/Stop trên UI khi trỏ vào entrypoint ứng viên.
3. **Effective PAT scope & credential binding:** B4.2a có `GITHUB_REQUESTS=0`, không đọc PAT và không kiểm chứng hiệu lực PAT thật trên GitHub API.
4. **Live Windows legacy workspace execution:** Toàn bộ 15 ca kiểm thử B4.2a và 62 ca hồi quy R03 chạy hoàn toàn trên temporary workspace với fixture locks; **chưa** chạy trên `D:\AI-SYSTEM\AI_AGENT_BRIDGE_AB1_1A` thật.
5. **Threat model same-user:** Cơ chế khóa hợp tác (`msvcrt`) và SQLite local không chống lại mã độc chạy cùng tài khoản Windows cố tình sửa trực tiếp DB hoặc kill tiến trình.
6. **Nguyên nhân gốc của `HALT` (`18:48:56`):** Vẫn `UNVERIFIED` và được bảo toàn nguyên vẹn; B4.2a **không** cấp quyền LIVE và **không** giải quyết điều kiện xóa HALT cho D4.
