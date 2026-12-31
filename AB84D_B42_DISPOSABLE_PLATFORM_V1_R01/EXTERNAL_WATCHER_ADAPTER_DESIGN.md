# AB84D B4.2b-R02 — EXTERNAL WATCHER INTEGRATION ADAPTER (FINAL BOUNDED CORRECTION)

**Project:** `AI_AGENT_BRIDGE_RUNTIME`
**Task ID:** `AB84D-B42B-EXTERNAL-WATCHER-R02`
**Checkpoint:** `B4.2b` → `R02` (`PASS_ISOLATED` — OFFLINE PROTOTYPE ONLY; `PENDING_PLATFORM_HANDSHAKE`)
**Baselines được bảo toàn 100% nguyên vẹn (0 byte thay đổi):**
- R03 Core (`129/129`): `ef0bc74114723e2c6f4b204c00f766ee1931749353eff18b6f91aa8e04f313af`
- Coordinator R02 (`143/143`): `fb44b75525e241a134323d361ff4c1c40673e87d283684dc0509b619c19afddc`
- Adapter V1 (`150/150`): `0edf48c33d3f42e10c4e4883ee5926051e838941b5656721e45ce8a01dfca286`
- Adapter R01 (`153/153`): `1eebc45b951c3c011b8a72e4fe1295c0595daa6a87c6ae11e09acbd1d0e22c57`

---

## 0. Error Registry — Khắc phục ADP-E03 (residual ADP-E02) & ADP-E01/E02

| Mã lỗi | Phát hiện độc lập | Khắc phục trong Adapter R02 (không sửa R02/R03 core) | Kiểm chứng (Probe + Regression) |
|---|---|---|---|
| `ADP-E03` | Trên R01, khi lần kiểm tra OS identity đầu tiên trả `inspection_verified=False`, Controller từ chối `EXTERNAL_PROCESS_INSPECTION_UNVERIFIED` nhưng khối `finally` vẫn kiểm tra `observed_pid is not None` và ghi `watcher.stop` tới PID chưa được xác minh. | Tách biệt hoàn toàn `observed_*` (dữ liệu thô từ receipt) khỏi `verified_identity` (chỉ được gán sau khi vượt qua đầy đủ OS PID + creation time + executable, DB role/session/lease và OS `watch.lock == BUSY`). Trước khi ghi cleanup STOP, bắt buộc re-verify tươi cả OS identity lẫn DB lease và không bao giờ ghi đè `watcher.stop` hiện hữu. Nếu chưa xác minh được → không ghi STOP, dựa vào `handoff.revoked.json` và kiểm tra physical quiescence (`BLOCKED_UNCERTAIN_NO_RETRY` nếu không chứng minh được). | Probe `AB84D_EXTERNAL_R01_SUPERVISOR_PROBE.py`: `PROBE_PASS`, `STOP_EXISTS=False`, exit `0`; `test_17`–`test_20` PASS. |
| `ADP-E01` | Late admission race (`after_admission`) trên V1. | Giữ nguyên khóa đồng bộ `admission_fence.lock` từ R01 (lưu ý: nhánh emergency revocation khi `admission_fence.lock` đang bận luôn fail-closed bằng `BLOCKED_UNCERTAIN_NO_RETRY`, không tuyên bố atomicity tuyệt đối ngoài fence). | `test_11` PASS. |
| `ADP-E02` | Pre-READY cleanup gap (`before_ready`) trên V1. | Giữ nguyên kiểm tra physical quiescence kể cả khi `verified_identity is None`, kết hợp `ADP-E03` không bao giờ gửi STOP tới PID chưa xác minh. | `test_12`, `test_13` PASS. |

### Related Hardening trong R01
- **Arm deadline theo ngân sách còn lại:** `deadline_utc` và `bound_hold_seconds` được tính từ `rem_at_arm = session_deadline - time.monotonic()`, ràng buộc vào `external_session_contract.json` (`max_hold_seconds`) và `handoff.armed.json` (`test_14`).
- **Process identity đầy đủ:** Thiếu `creation_time_100ns` hoặc `executable_path` trên tiến trình sống bị đánh dấu `inspection_verified=False`; POSIX và pre-STOP đều kiểm tra `executable_mismatch`; operational entrypoint yêu cầu `expected_watcher_executable` độc lập (`test_14`, `test_15`).
- **Kiểm chứng revocation & cleanup errors:** `_revoke_handoff_verified()` xác minh `handoff.revoked.json` tồn tại và `handoff.armed.json` đã xóa; mọi lỗi revocation/cleanup/lease/HALT nâng thành `BLOCKED_UNCERTAIN_NO_RETRY`.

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
