# AB84D B4.2b — EXTERNAL WATCHER INTEGRATION ADAPTER (PROTOTYPE V1)

**Project:** `AI_AGENT_BRIDGE_RUNTIME`
**Task ID:** `AB84D-B42B-EXTERNAL-WATCHER-01`
**Checkpoint:** `B4.2b` (`PASS_ISOLATED` — OFFLINE PROTOTYPE ONLY; `PENDING_PLATFORM_HANDSHAKE`)
**Baselines được bảo toàn 100% nguyên vẹn (0 byte thay đổi):**
- R03 Core (`129/129`): `ef0bc74114723e2c6f4b204c00f766ee1931749353eff18b6f91aa8e04f313af`
- Coordinator R02 (`143/143`): `fb44b75525e241a134323d361ff4c1c40673e87d283684dc0509b619c19afddc`

---

## 1. Giải quyết Blocker tích hợp (`Popen` trong R02 vs External Sidecar Launcher)

Trong R02 (`ready_only_coordinator.py` dòng 931–1048), Controller tự `subprocess.Popen` tiến trình Watcher và phụ thuộc `proc.pid`, `proc.poll()`, `proc.communicate()`, `returncode`, `stdout`. Khi Antigravity Sidecar là launcher thực tế, Controller **không** sở hữu handle `Popen`.

Adapter V1 tách biệt hoàn toàn lớp tích hợp thành 2 tệp mới mà **không sửa R02 hoặc R03 core**:
- **`external_watcher_adapter.py`** (Controller side — **0** import `subprocess`, **0** lời gọi `Popen`).
- **`external_watcher_entrypoint.py`** (Watcher side — tái sử dụng `validate_session_manifest`, `AuthorityStore`, `LiveRoleLease`, `check_watcher_context`, `canonical_role_lock_path` của R03).

---

## 2. Thiết kế 12 điểm bắt buộc

1. **Tách chuẩn bị session khỏi cửa sổ handshake 30s:**
   - **Pha 1 (`prepare_external_ready_session`):** Tạo `session_dir` mới (`plan.json`, `manifest.json`, `authority.db`, `external_session_contract.json` kèm 128-bit `handshake_nonce`) ngoài cửa sổ 30s.
   - **Pha 2 (`ExternalWatcherCoordinator.run_handshake`):** Giữ cứng giới hạn `MAX_READY_HOLD_SECONDS = 15.0` và `MAX_SESSION_TIMEOUT_SECONDS = 30.0`, **không** tự nới giới hạn cho thao tác UI.
2. **Gate trước khi Watcher chiếm khóa:** Watcher chỉ được phép chạy sau khi Controller hoàn tất fresh legacy evidence gate (`verify_legacy_isolation_evidence` từ R02), chiếm Dual Lease, ghi `handoff.armed.json` và nhả riêng `watch.lock`.
3. **Không dùng `Popen` hay giả lập `returncode`:** Controller kiểm tra tiến trình ngoài trực tiếp bằng OS API (`inspect_external_process`: Windows `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` + `GetExitCodeProcess` + `GetProcessTimes` + `QueryFullProcessImageNameW`; POSIX `/proc/<pid>/stat` & `/proc/<pid>/exe`).
4. **Ràng buộc danh tính đầy đủ:** `session_id`, `authority_db_uuid`, `watcher_role_id`, `handshake_nonce`, `pid`, `creation_time_100ns` (chống PID reuse), `executable_path`, `lease_id`.
5. **Chống Duplicate Watcher:** `LiveRoleLease` trên `watch.lock` kết hợp tạo độc quyền (`xb`) `watcher.ready.json` và `watcher.exit.json`.
6. **Phân biệt STOP consumption thực sự với natural timeout:**
   - Khi `watcher.stop` xuất hiện và khớp `action`, `session_id`, `handshake_nonce`, `watcher_pid`, `watcher_lease_id`: Watcher ghi `exit_reason='STOP_FILE_CONSUMED'` kèm `stop_file_sha256` vào `watcher.exit.json`.
   - Nếu hết `hold_seconds` tự nhiên: Watcher ghi `exit_reason='HOLD_TIMEOUT_EXPIRED'`, `stop_file_sha256=None` → Controller từ chối (`WATCHER_NATURAL_TIMEOUT_NOT_CONTROLLED_STOP` / `WATCHER_EXITED_BEFORE_STOP`).
7. **Chống late launch và replay:** Khi timeout hoặc kết thúc, Controller ghi `handoff.revoked.json`, xóa `handoff.armed.json` và đóng Authority DB sang terminal (`ABANDONED` / `HALT_RECONCILE_REQUIRED`).
8. **Cleanup uncertainty fail-closed:** Không blind force-kill tiến trình ngoài quyền quản lý; nếu không xác minh được OS process đã thoát, `watch.lock` đã rảnh, lease đã nhả hoặc terminal DB đã persist → nâng thành `BLOCKED_UNCERTAIN_NO_RETRY`.
9. **Operational Entrypoint cô lập (`run_operational_external_handshake`):** Không có bất kỳ test hook nào; bắt buộc truyền `expected_package_manifest_sha256` và `expected_permit_sha256` độc lập.
10. **Zero-effect:** Không permit, không network, không POST, không AI dispatch, không in secret.

---

## 3. Giới hạn nền tảng còn mở (`PENDING_PLATFORM_HANDSHAKE`)

1. Chưa chạy `external_watcher_entrypoint.py` bên trong tiến trình Antigravity Sidecar thật (`ab7-slot-once`).
2. Hành vi UI Start/Pause/Stop trên Automations Dashboard trong cửa sổ 30s (không nới timeout) vẫn cần kiểm chứng quy trình vận hành thực tế ở pha được Owner phê duyệt (`B4.2c`).
3. Cơ chế khóa `msvcrt`, file receipt và OS inspection là cơ chế hợp tác cùng tài khoản Windows, không chống mã độc chạy cùng user.
4. `permit.json` SHA-256 (`771efe496be12e7f820475ef1782bd94f55133fc65fa3b08c62d57f138ba5650`) vẫn ở trạng thái `OBSERVED_PENDING_APPROVAL`.
5. Nguyên nhân gốc `HALT` (`18:48:56`) vẫn `UNVERIFIED` và được bảo toàn.
