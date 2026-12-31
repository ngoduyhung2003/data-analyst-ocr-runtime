# DISPOSABLE SIDECAR RUNBOOK V1_R01 — READY-ONLY PLATFORM TRIAL (DISP-E01 CORRECTED, CHƯA ÁP DỤNG)

> **Trạng thái:** Chỉ là tài liệu chuẩn bị (`PASS_ISOLATED` offline). **KHÔNG** tự tạo/sửa Sidecar thật, **KHÔNG** chạy trên legacy workspace `D:\AI-SYSTEM\AI_AGENT_BRIDGE_AB1_1A`, **KHÔNG** sửa `ab7-slot-once`, `LIVE_AUTHORIZATION=DISABLED`, `PENDING_PLATFORM_HANDSHAKE`.

## Error Registry — DISP-E01 (Khắc phục trong R01)
- **`DISP-E01`:** Trên V1, `run_disposable_platform_handshake()` không truyền disposable identity pins vào `ExternalWatcherCoordinator`, khiến `external_watcher_entrypoint.py` cũ (với `ab7-slot-once` metadata, thiếu `sidecar_id`/`entrypoint_sha256`) vẫn được chấp nhận và ghi `watcher.stop`.
- **Khắc phục R01:** Trước khi gán `verified_identity` hoặc ghi normal/cleanup STOP, Controller ép kiểm tra toàn diện `disposable_mode`, `sidecar_id`, `project_uuid`, `entrypoint_path`, `entrypoint_sha256`, `package_manifest_sha256`, `workspace_path`, cộng read-only Windows launcher inspection (`verify_windows_disposable_launcher`) và EXIT receipt identity matching. Kết quả chỉ báo cáo bằng chứng thực sự quan sát được, không gán lại input `expected_*`. Bổ sung kiểm tra `approved_session_root` và `expected_project_uuid` độc lập.

---

## 1. Kiến trúc đường dẫn & Pinning trước thử nghiệm

| Thành phần | Giá trị / Đường dẫn đề xuất | Ghi chú |
|---|---|---|
| **Fixture Root (độc lập)** | `D:\AI-SYSTEM\AB84D_B42C_DISPOSABLE_ROOT` | Phải là canonical path, không symlink/junction, tách biệt hoàn toàn với `D:\AI-SYSTEM\AI_AGENT_BRIDGE_AB1_1A`. |
| **Nested Fixture Workspace** | `D:\AI-SYSTEM\AB84D_B42C_DISPOSABLE_ROOT\AI_AGENT_BRIDGE_AB1_1A` | Tương thích cấu trúc Coordinator, chứa synthetic HALT/permit/archive/locks (`DISPOSABLE_SYNTHETIC_FIXTURE`). |
| **Session Directory (fresh)** | `D:\AI-SYSTEM\AB84D_B42C_SESSIONS\session_<YYYYMMDD_HHMMSS>` | Tạo mới độc quyền (`exist_ok=False`) ngoài cửa sổ 30s; **KHÔNG** tự động xóa sau thử nghiệm để bảo toàn bằng chứng. |
| **Pinned Package** | `D:\AI-SYSTEM\AB84D_B42_DISPOSABLE_PLATFORM_V1` | Đối chiếu `SHA256SUMS.txt` với `expected_package_manifest_sha256` đã được Supervisor/Owner pin độc lập. |
| **Pinned Entrypoint** | `D:\AI-SYSTEM\AB84D_B42_DISPOSABLE_PLATFORM_V1\disposable_watcher_entrypoint.py` | Đối chiếu `expected_entrypoint_sha256` trước khi khởi chạy; không dùng `unified_live_candidate.py` hay `AB84_LOOP_SERVICE.py`. |
| **Python Executable** | `C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe` | Pin qua `expected_watcher_executable`. |
| **Platform-Assigned Sidecar ID** | `ab84d-ready-probe-once` *(hoặc ID thực tế do nền tảng cấp)* | **Cấm** giả định tên hiển thị là `sidecarId`; đọc `sidecar.sidecarId` thực tế từ metadata sau khi tạo Sidecar thử nghiệm và pin vào `expected_sidecar_id`. **Cấm** dùng `'ab7-slot-once'`. |

---

## 2. Phân biệt Executable / Entrypoint / Launcher Identity trên Windows

1. **Executable identity:** Xác minh bằng `kernel32.QueryFullProcessImageNameW` + `GetProcessTimes` (`creation_time_100ns`) đối chiếu với `expected_watcher_executable` (chống PID reuse và binary khác).
2. **Script / Entrypoint identity:** `disposable_watcher_entrypoint.py` tự tính canonical `entrypoint_path` + `entrypoint_sha256` ghi vào `watcher.ready.json`, đồng thời Controller xác minh SHA-256 tệp entrypoint trên đĩa khớp `expected_entrypoint_sha256`.
3. **Launcher identity (đề xuất cho pha B4.2c được duyệt, không in token):** Kiểm tra `ParentProcessId` và `CommandLine` của tiến trình Watcher qua `Win32_Process` (chỉ đối chiếu mẫu đường dẫn script đã allowlist, tuyệt đối không xuất `Environment` hay giá trị `ANTIGRAVITY_CSRF_TOKEN`), kết hợp xác minh `ANTIGRAVITY_PROJECT_ID` khớp tệp metadata thật dưới `%USERPROFILE%\.gemini\config\projects\<uuid>.json`.

---

## 3. Cấu hình Sidecar thử nghiệm (chưa áp dụng)

- **Command:** `C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe`
- **Arguments:**
  ```json
  [
    "-B",
    "D:\\AI-SYSTEM\\AB84D_B42_DISPOSABLE_PLATFORM_V1\\disposable_watcher_entrypoint.py",
    "--session-dir", "<SESSION_DIR>",
    "--project-dir", "<USERPROFILE>\\.gemini\\config\\projects",
    "--expected-sidecar-id", "<ACTUAL_PLATFORM_SIDECAR_ID>",
    "--hold-seconds", "15"
  ]
  ```
- **`restart_policy`:** `"never"`
- **Access Grants tối thiểu (đúng 3 grants trên Nested Fixture Workspace, không wildcard):**
  - `read_file(D:/AI-SYSTEM/AB84D_B42C_DISPOSABLE_ROOT/AI_AGENT_BRIDGE_AB1_1A/AB7_SLOT_RULES.md)`
  - `read_file(D:/AI-SYSTEM/AB84D_B42C_DISPOSABLE_ROOT/AI_AGENT_BRIDGE_AB1_1A/inbox/AB7-SLOT.task.json)`
  - `write_file(D:/AI-SYSTEM/AB84D_B42C_DISPOSABLE_ROOT/AI_AGENT_BRIDGE_AB1_1A/outbox/AB7-SLOT.result.json)`

---

## 4. Trình tự thực thi (chỉ khi có phê duyệt B4.2c riêng)

1. **Pha 1 — Chuẩn bị Fixture & Session (ngoài cửa sổ 30s):**
   - Gọi `prepare_disposable_fixture_root(fixture_root)` tạo synthetic HALT (`REVIEW_REQUIRED_NO_RETRY`), expired permit (`2026-11-30T11:49:08Z`), archive, 2 fixture locks và ghi nhận `fixture_hashes`, `fixture_halt_sha256`, `fixture_permit_sha256`.
   - Gọi `prepare_disposable_ready_session(...)` tạo `manifest.json`, `plan.json`, `authority.db`, `external_session_contract.json` (gắn `handshake_nonce` và `expected_sidecar_id`) và `admission_fence.lock`.
2. **Pha 2 — Khởi chạy Controller (`run_disposable_platform_handshake`):**
   - Chạy với `hold_seconds=15.0` (tối đa 15s), `session_timeout_seconds=30.0` (tối đa 30s) — **không tự nới giới hạn cho thao tác UI**.
   - Controller kiểm tra `default_windows_quiescence_check` thật, verify 6/6 fixture hashes + HALT + permit, chiếm Dual Lease trên 2 fixture locks, ghi `handoff.armed.json` dưới `admission_fence.lock`, nhả riêng fixture `watch.lock`.
3. **Pha 3 — Owner khởi chạy Watcher qua Antigravity Automations Dashboard:**
   - Owner bấm Start Sidecar thử nghiệm ngay khi Controller báo `handoff.armed.json` sẵn sàng.
   - `disposable_watcher_entrypoint.py` xác minh `verify_disposable_sidecar_context()` (Sidecar ID, UUID project, 3 grants, `agentapi`, rules — không gọi `agentapi`, không in token), vào `admission_fence.lock`, chiếm fixture `watch.lock`, ghi `watcher.ready.json`.
4. **Pha 4 — STOP Consumption & Terminal Readback:**
   - Controller xác minh OS identity (`PID + creation_time_100ns + executable_path`), DB lease `active=True`, fixture `watch.lock == BUSY`, ghi `watcher.stop` gắn `session_id/handshake_nonce/PID/lease_id`.
   - Watcher tiêu thụ `watcher.stop`, nhả `watch.lock`, ghi `watcher.exit.json` (`exit_reason == 'STOP_FILE_CONSUMED'`, `stop_file_sha256`).
   - Controller xác minh OS process thoát, DB lease inactive, fixture `watch.lock == FREE`, ghi `handoff.revoked.json` (chặn late launch/replay), chạy post-evidence gate, đóng `AuthorityStore` sang `ABANDONED` + readback + kiểm tra deadline sau finalization.

---

## 5. Xử lý lỗi, Rollback & Bảo toàn bằng chứng

- **Không tự retry** khi timeout (`EXTERNAL_WATCHER_READY_TIMEOUT`), late launch (`HANDOFF_REVOKED_NO_LATE_LAUNCH`), hoặc cleanup uncertainty (`BLOCKED_UNCERTAIN_NO_RETRY`).
- **Bảo toàn bằng chứng:** **KHÔNG** tự động xóa `<SESSION_DIR>` hay `<FIXTURE_ROOT>` sau thử nghiệm (kể cả khi PASS hay FAIL). Giữ nguyên `authority.db`, `watcher.ready.json`, `watcher.stop`, `watcher.exit.json`, `handoff.revoked.json` để Supervisor kiểm toán.
- **Rollback Sidecar:** Sau khi xác minh `0` tiến trình Python của Sidecar thử nghiệm đang chạy, Owner xóa Sidecar thử nghiệm khỏi Automations Dashboard. Không đụng tới `ab7-slot-once`, `AI_AGENT_BRIDGE_AB1_1A`, `halt.json`, `permit.json` hay Task Scheduler `AI_AGENT_BRIDGE_RUNTIME_SERVICE`.
