# B4.2a-R02 — READY-ONLY COORDINATOR: KIẾN TRÚC, ERROR REGISTRY & GIỚI HẠN NỀN TẢNG

**Project:** `AI_AGENT_BRIDGE_RUNTIME`
**Task ID:** `AB84D-B42A-READY-COORDINATOR-R02`
**Checkpoint:** `B4.2b` → `R02` (`PASS_ISOLATED` — OFFLINE ONLY, NOT LIVE)
**Baselines được bảo toàn nguyên vẹn:**
- R03: `D:\AI-SYSTEM\AB84D_UNIFIED_LIVE_CANDIDATE_V1_R03` (`129/129` tệp nguyên vẹn byte-for-byte, `SHA256SUMS.txt` hash `ef0bc74114723e2c6f4b204c00f766ee1931749353eff18b6f91aa8e04f313af`).
- B4.2a V1: `D:\AI-SYSTEM\AB84D_B42_READY_COORDINATOR_V1` (`137/137` tệp nguyên vẹn byte-for-byte, `SHA256SUMS.txt` hash `1178f90dac3a149decf450b067e3167c277c799d54e5e73fe9d94016be16b9ca`).
- B4.2a-R01: `D:\AI-SYSTEM\AB84D_B42_READY_COORDINATOR_V1_R01` (`140/140` tệp nguyên vẹn byte-for-byte, `SHA256SUMS.txt` hash `8942ae2a1a37449377ddb48d3dc15c847eadf1e5dafa008c682c00b83867134b`).

---

## 1. Cập nhật Error Registry — Khắc phục E06–E07 & R3 (từ `AB84D_B42_R01_SUPERVISOR_AUDIT.md`)

| Mã lỗi | Phát hiện độc lập trên R01 | Khắc phục trong R02 (`ready_only_coordinator.py`) | Kiểm chứng (Probe + Regression) |
|---|---|---|---|
| `R01-E06` (`R1`) | Deadline chỉ kiểm tra trước `close_on_exit`, không kiểm tra sau finalization; không readback terminal; `finally` nuốt lỗi `handoff.close()` và `store.halt()`. | Kiểm tra deadline cả TRƯỚC (`FINALIZATION_DEADLINE_EXCEEDED_BEFORE_CLOSE`) và SAU `close_on_exit` (`FINALIZATION_LATE_AFTER_DEADLINE_COMMITTED_ABANDONED`), bắt buộc terminal readback (`store.snapshot()['status'] == 'ABANDONED'`). Mọi lỗi persistence/readback, `handoff.close()`, `store.halt()` hoặc emergency cleanup đều không bị nuốt mà nâng thành `BLOCKED_UNCERTAIN_NO_RETRY`. Ghi rõ `deadline_enforcement_scope='COOPERATIVE_CHECKPOINTS_BOUNDED_NOT_HARD_REALTIME'` vì `AuthorityStore.tx()` của R03 dùng `sqlite timeout=2`. | Probe R1: `FINALIZATION_LATE_AFTER_DEADLINE_COMMITTED_ABANDONED`; `test_26`, `test_27` PASS. |
| `R01-E07` (`R2`) | `_verify_legacy_permit()` chỉ lấy hash lần đầu quan sát và chấp nhận permit hết hạn khác ngày (`2026-11-29T00:00:00Z`). | Ràng buộc bắt buộc `expires_at == '2026-11-30T11:49:08Z'` (`LEGACY_PERMIT_EXPIRY_IDENTITY_MISMATCH`), phân biệt `preflight_observed_sha256` với `approved_baseline_sha256`. Operational entrypoint `run_operational_ready_handshake()` yêu cầu truyền tường minh `expected_permit_sha256` (thu thập read-only & duyệt độc lập trước operational gate; không tạo hash baseline giả). | Probe R2: `LEGACY_PERMIT_EXPIRY_IDENTITY_MISMATCH`; `test_28`, `test_30` PASS. |
| `R01-R3` (`R3`) | Trên Windows, `hold_expiry_mono = watcher_ready_at + hold_seconds` có thể bị phồng nếu quan sát `ready_file` trễ, khiến child thoát tự nhiên trước khi ghi STOP lọt qua. R03 `ready_entrypoint` không có child STOP ack. | Neo mốc bảo thủ `conservative_hold_expiry_mono = watcher_launched_at + hold_seconds` (chặn R3 với `WATCHER_NATURAL_TIMEOUT_AMBIGUOUS`). Phân loại trung thực `shutdown_classification='BOUNDED_EXIT_BEFORE_CONSERVATIVE_HOLD_BOUND_UNACKED_BY_CHILD'`, `stop_receipt_consumption_verified=False`, không giả lập STOP ack. Đề xuất tối thiểu nếu cần STOP ack thật sau này: R03 `ready_entrypoint` bổ sung `exit_reason` (`STOP_FILE`/`HOLD_EXPIRED`) và `stop_file_sha256` vào JSON `READY_HANDSHAKE_EXITED`. | Probe R3: `WATCHER_NATURAL_TIMEOUT_AMBIGUOUS`; `test_29` PASS. |

### Evidence Hardening trong R02
1. **Operational Package Provenance:** `run_operational_ready_handshake()` bắt buộc nhận `expected_package_manifest_sha256` độc lập (`APPROVED_PACKAGE_MANIFEST_HASH_REQUIRED`), không tự suy ra từ gói đang chạy (`test_30`).
2. **Honest Zero-Effect Evidence:** Trả về `zero_effect_evidence` lấy giá trị từ stdout tiến trình con đã xác minh + trạng thái `agentapi_canary_checked` kèm `evidence_scope_note='COOPERATIVE_BOUNDARY_CHECKS_NOT_OS_NETWORK_SANDBOX'`, không dựa vào literal counters đơn độc (`test_29`).
3. **Đồng bộ Runbook F09 READY-only Supplement:** [F09_READY_ONLY_SUPPLEMENT_B42A.md](F09_READY_ONLY_SUPPLEMENT_B42A.md) đã cập nhật Mục 2 bước 6–7 và Mục 3 bước 6 khớp 100% thứ tự post-evidence → finalization → terminal readback → deadline check.

---

## 2. Error Registry lịch sử — B4.2a-R01 (E01–E05, giữ nguyên)

| Mã lỗi | Phát hiện độc lập trên V1 | Khắc phục trong R01 (`ready_only_coordinator.py`) | Kiểm chứng (Probe + Regression) |
|---|---|---|---|
| `B42B-E01` (`Q01`) | `verify_legacy_isolation_evidence()` bỏ qua khi `permit.json` vắng mặt và vẫn trả `permit_expired=True`. | `_verify_legacy_permit()` bắt buộc `permit.json` tồn tại (`LEGACY_PERMIT_MISSING`), đúng schema (`version==1`, `max_jobs==2`, `expires_at` là ISO timestamp), đã hết hạn (`LEGACY_PERMIT_ACTIVE`), và so khớp SHA-256 + metadata xuyên suốt pre/dual/mid/post (`LEGACY_PERMIT_CHANGED`). | Probe Q01: `LEGACY_PERMIT_MISSING`; `test_16` PASS. |
| `B42B-E02` (`Q02`) | Coordinator không kiểm tra lại Watcher còn sống / giữ lease sau mid-session gate trước khi tạo STOP; Watcher tự thoát sớm vẫn báo `READY_HANDSHAKE_COMPLETE_CLOSED`. | Ngay trước khi ghi `stop_file`, re-verify `proc.poll() is None` (`WATCHER_EXITED_BEFORE_STOP`), DB `watcher` lease `active=True` đúng PID/role/lease (`WATCHER_LEASE_INACTIVE_BEFORE_STOP`), OS `watch.lock` BUSY (`WATCHER_OS_LOCK_NOT_HELD_BEFORE_STOP`), và còn biên độ hold-window (`WATCHER_HOLD_WINDOW_EXHAUSTED_BEFORE_STOP`). Ghi STOP receipt gắn session, xác minh thoát trước `hold_expiry_mono` (`WATCHER_NATURAL_TIMEOUT_AMBIGUOUS`) và đúng thứ tự 2 JSON stdout events (`READY_NO_DISPATCH` → `READY_HANDSHAKE_EXITED`). Không sửa R03 core. | Probe Q02: `WATCHER_EXITED_BEFORE_STOP` (DB `HALT_RECONCILE_REQUIRED`); `test_17` PASS. |
| `B42B-E03` (`Q04`) | Quiescence check cuối trễ 3.5s vẫn trả thành công ở 4.106s dù cấu hình 2s; các lệnh `powershell` dùng timeout cứng 15s; `kill()` không chờ `wait()`. | Một `session_deadline` monotonic duy nhất xuyên suốt toàn phiên; `_remaining_budget()` kiểm tra trước & sau mọi thao tác blocking (truyền `timeout` còn lại cho `default_windows_quiescence_check`, `proc.communicate`, SQLite, post-evidence). Không bao giờ báo thành công sau deadline (`SESSION_TIMEOUT_EXCEEDED`). Emergency cleanup có ngân sách riêng (`EMERGENCY_CLEANUP_BUDGET_SECONDS=5.0`), luôn gọi `proc.wait()` sau `kill()`; nếu không xác minh được tiến trình con đã thoát → ghi DB và raise `BLOCKED_UNCERTAIN_NO_RETRY`. | Probe Q04: `SESSION_TIMEOUT_EXCEEDED`; `test_18` PASS. |
| `B42B-E04` (`Q06`) | Đóng `AuthorityStore` sang `ABANDONED` trước post-evidence gate; HALT tamper ở post-check khiến DB kẹt ở `ABANDONED` / `CLOSED_ON_EXIT`. | Chỉ gọi `store.close_on_exit(..., abandoned=True)` ở bước **cuối cùng**, SAU KHI post-evidence gate, lock/permit integrity và final deadline check đều PASS. Mọi lỗi sau admission ghi `store.halt(failure_reason, ...)` → `HALT_RECONCILE_REQUIRED` với `halt_reason` chính xác. | Probe Q06: `HALT_HASH_MISMATCH`, persisted `HALT_RECONCILE_REQUIRED` / `HALT_HASH_MISMATCH`; `test_19` PASS. |
| `B42B-E05` (`Q05`) | Kiểm tra stale `watcher.ready.json` nằm ngoài `try/finally`, để session thất bại nằm lại ở `READY_NO_DISPATCH`. | Đưa toàn bộ kiểm tra sau identity-verification vào khối `try/except/finally` fail-closed; thêm marker single-use `session.admitted` (exclusive `xb`) phát hiện crash trước khi chiếm lease (`INTERRUPTED_BEFORE_LEASE_ACQUISITION`); kiểm tra stale READY & stale STOP đều chuyển DB sang `HALT_RECONCILE_REQUIRED`; DB sai identity bị từ chối trước khi ghi bất kỳ byte nào. | Probe Q05: `STALE_READY_FILE_FORBIDDEN`, persisted `HALT_RECONCILE_REQUIRED`; `test_20` PASS. |

### Lỗi kỹ thuật Windows trước đó (từ B4.2a V1 — vẫn duy trì)
- `B42A-E01` (`CLOSED_VERIFIED_WINDOWS`): Xử lý Windows mandatory byte-0 `msvcrt` lock (`read_bytes=True` trước/sau, `read_bytes=False` khi giữ lease).
- `B42A-E02` (`CLOSED_VERIFIED_WINDOWS`): UUID hợp lệ cho `ANTIGRAVITY_PROJECT_ID` trong fixture Sidecar.
- `B42A-E03` (`CLOSED_VERIFIED_WINDOWS`): Đóng tường minh `stdout`/`stderr` pipes trong `finally`.

---

## 2. Sáu hạng mục Additional Hardening trong R01

1. **Package/Manifest Integrity at Admission (`verify_package_manifest_integrity`):** Tự kiểm chứng `owner_review.package_hash(PKG_DIR)` tại admission trên đường operational thay vì tin hash do caller truyền vào (`test_21`).
2. **Lock File Identity Binding (`_verify_lock_identities`):** Ràng buộc `st_ino`, `st_dev`, `st_size` của 2 lock files xuyên suốt Dual Lease, handover, pre-STOP và post-shutdown (`LOCK_IDENTITY_CHANGED`, `test_22`).
3. **Lock Contention vs I/O / Permission Error Separation (`_is_lock_contention_oserror`, `_probe_lock_state`):** Chỉ phân loại `BUSY` với đúng mã contention (`winerror in (32, 33)` trên Windows; `EAGAIN/EWOULDBLOCK/EACCES` trên POSIX); các `OSError` khác báo rõ `LOCK_IO_OR_PERMISSION_ERROR` (`test_22`).
4. **Child Process Boundary Evidence:** Kiểm chứng file canary `agentapi_invocations.log` vắng mặt (`child_agentapi_invocations=0`, `UNEXPECTED_AGENTAPI_INVOCATION` nếu xuất hiện) kết hợp xác minh 2 JSON stdout events của tiến trình con (`github_requests=0`, `ai_dispatch=0`, `live_authorization=DISABLED`). Ghi nhận rõ đây là kiểm chứng ranh giới tiến trình hợp tác, không phải OS-wide network sandbox (`test_23`).
5. **Operational Entrypoint Isolation (`run_operational_ready_handshake`):** Cô lập hoàn toàn khỏi mọi test hook (`quiescence_checker`, `expected_hashes`, `expected_halt_sha256`, `watcher_launcher`, `watcher_env`, `mid_session_hook`, `clock`, `existing_session`, `verify_package`) (`test_24`).
6. **Giữ nguyên `PENDING_PLATFORM_HANDSHAKE`:** Kết quả trả về ghi tường minh `execution_mode='DIRECT_SUBPROCESS_OFFLINE_ONLY'` và `platform_handshake_status='PENDING_PLATFORM_HANDSHAKE'`.

---

## 3. Giới hạn nền tảng chưa kiểm chứng (`PENDING_PLATFORM_HANDSHAKE`)

1. **Antigravity Sidecar thật:** Direct subprocess trong kiểm thử offline không chứng minh Antigravity Sidecar thật truyền đúng context/grants hoặc hành vi Start/Pause/Stop trên Automations Dashboard.
2. **Effective PAT scope & GitHub API:** `GITHUB_REQUESTS=0`; chưa đọc PAT và chưa kiểm chứng quyền ghi/đọc thực tế trên GitHub.
3. **Legacy workspace thật:** Chưa chạy coordinator trên `D:\AI-SYSTEM\AI_AGENT_BRIDGE_AB1_1A`; mặc định bị chặn bởi `REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_OFFLINE_MODE`.
4. **Same-user threat model & OS lock identity:** Khóa `msvcrt`/SQLite là cơ chế hợp tác cùng tài khoản Windows; trạng thái lock `BUSY` không chứng minh mật mã danh tính tiến trình giữ khóa trước tiến trình độc hại cùng user.
5. **Nguyên nhân gốc của `HALT` (`18:48:56`):** Vẫn `UNVERIFIED` và được bảo toàn nguyên vẹn; không xóa HALT, không cấp LIVE permit.
