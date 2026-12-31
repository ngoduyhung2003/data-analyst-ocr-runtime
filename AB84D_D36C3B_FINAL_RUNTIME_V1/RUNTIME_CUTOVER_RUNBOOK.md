# RUNTIME CUTOVER RUNBOOK — `AB84D-D36C3B-FINAL-RUNTIME-INTEGRATION-01`

**Candidate:** `D:\AI-SYSTEM\AB84D_D36C3B_FINAL_RUNTIME_V1`  
**Policy:** `OWNER_APPROVED_COOPERATIVE_OS_PILOT` (Cooperative process threat model; không yêu cầu cryptographic host attestation cho pilot).  
**Trạng thái hiện tại:** `LIVE_AUTHORIZATION=DISABLED`, `PRODUCTION_CONFIGURATION_CHANGES=0`.

---

## 1. Exact Prerequisites Trước Khi Cutover
1. **Owner Approval cho Runtime Cutover & Legacy HALT Disposition:** Phê duyệt riêng bằng văn bản cho phép chuyển trạng thái `legacy_halt_disposition = 'EXPLICIT_OWNER_CUTOVER_APPROVED'` và xác nhận `cutover_lock_gate_sha256`.
2. **Independent Platform Pins:**
   - Host binary: `C:\Users\Asus-FPT\AppData\Local\Programs\antigravity\resources\bin\language_server.exe` (`SHA-256: a8895eeba5c358b02ef369ce239e334aa4627b2a4e95763497b5242e098ebdee`).
   - Pinned Owner account name (`expected_owner_account`) cho `GetUserNameW`.
   - Exact Sidecar ID, Project UUID, entrypoint path/SHA-256, và đúng 3 `access_grants` (`AB7_SLOT_RULES.md`, `inbox/AB7-SLOT.task.json`, `outbox/AB7-SLOT.result.json`).
3. **Read-Only AgentAPI Capability Check (nếu cần xác minh trên máy thật):**
   ```powershell
   Get-Command agentapi | Select-Object Source
   agentapi --help
   ```
   *(Tuyệt đối không chạy `new-conversation` hoặc `send-message` trong bước kiểm tra.)*

## 2. Quiescence & Cutover Sequence (Chỉ Sau Khi Có Owner Approval)
1. Xác minh 5/5 Sidecars đều ở trạng thái `Paused` và Scheduler legacy `Disabled`.
2. Tạo fresh session directory + `AuthorityStore` + `IndependentAnchor` + `AttemptJournal`.
3. Khởi chạy Watcher process (`run_operational_watcher`) → chiếm `watch.lock`, ghi `READY_NO_DISPATCH` & `watcher_lease_evidence`.
4. Khởi chạy Controller process (`run_operational_controller`) trên Windows foreground interactive console → xác minh multi-process Watcher lease (`watch.lock == BUSY`, `pid != os.getpid()`), thu fresh Owner consent, ghi durable `consent_issuances` vào `IndependentAnchor`, chuyển `ACTIVE_LIVE_BOUNDED`.
5. Thực thi bounded Step A → Step B qua `UnifiedMeteredTransport` (`OperationalHTTPSWire`) và `AgentAPIDispatchAdapter` (`allow_live_dispatch=True` chỉ khi đã cutover).
6. Terminal close (`COMPLETE` hoặc `ABANDONED`) và nhả toàn bộ physical locks.

## 3. Rollback Boundary
- Mọi lỗi sau admission hoặc uncertain side effect đều ghi `HALT_RECONCILE_REQUIRED` vào `AuthorityStore`, khóa `AttemptJournal`, **không auto-retry**, giữ nguyên toàn bộ evidence và Pause Sidecar ngay lập tức.
