# ĐỀ XUẤT CẤU HÌNH SIDECAR — B4.2a READY-ONLY (TÀI LIỆU ĐỀ XUẤT, CHƯA ÁP DỤNG)

> **CẢNH BÁO:** Đây **CHỈ LÀ TÀI LIỆU ĐỀ XUẤT**. **KHÔNG** chỉnh sửa `%USERPROFILE%\.gemini\config\sidecars\ab7-slot-once\sidecar.json`, **KHÔNG** bật Automation `AB7 Queue Watcher`, và **KHÔNG** kích hoạt R03 trong nhiệm vụ B4.2a.
> Mọi thay đổi thực tế lên `sidecar.json` cần phê duyệt riêng của Project Owner ở pha sau (`B4.2b` / `D3.6d`) sau khi đã kiểm tra lại SHA-256 bản sao lưu B4.1a (`78967A3EB0F4451DE8967C6C93821DC4BA0328491D7217FFB4F395844B9300E5`).

---

## 1. Nguyên tắc bảo toàn cấu hình Sidecar `ab7-slot-once`

1. **Giữ nguyên định danh Sidecar:** `ab7-slot-once`.
2. **Giữ nguyên `restart_policy`:** `"never"` (không tự khởi chạy lại vòng lặp khi tiến trình thoát có kiểm soát).
3. **Giữ nguyên Workspace cố định:** `D:\AI-SYSTEM\AI_AGENT_BRIDGE_AB1_1A`.
4. **Giữ nguyên đúng 3 `access_grants` cũ (không mở rộng quyền):**
   - `read_file(D:/AI-SYSTEM/AI_AGENT_BRIDGE_AB1_1A/AB7_SLOT_RULES.md)`
   - `read_file(D:/AI-SYSTEM/AI_AGENT_BRIDGE_AB1_1A/inbox/AB7-SLOT.task.json)`
   - `write_file(D:/AI-SYSTEM/AI_AGENT_BRIDGE_AB1_1A/outbox/AB7-SLOT.result.json)`
5. **Giữ nguyên 2 Hook V3.2** trong `.agents/hooks.json`.
6. **Không nhúng secret/token** (PAT, CSRF token) vào `sidecar.json`, `manifest.json` hoặc tham số dòng lệnh.

---

## 2. Đề xuất lệnh khởi chạy Watcher cho pha READY-only (chưa áp dụng)

### Giai đoạn 1 — Chẩn đoán thoáng qua (`ready-diagnostic`, tùy chọn)
```json
{
  "command": "<LOCALAPPDATA>\\Python\\pythoncore-3.15-64\\python.exe",
  "args": [
    "-B",
    "D:\\AI-SYSTEM\\AB84D_B42_READY_COORDINATOR_V1\\unified_live_candidate.py",
    "--mode=ready-diagnostic",
    "--manifest=<SESSION_DIR>\\manifest.json",
    "--plan=<SESSION_DIR>\\plan.json",
    "--role=watcher",
    "--project-dir=<USERPROFILE>\\.gemini\\config\\projects"
  ],
  "restart_policy": "never"
}
```
*Kỳ vọng:* In `READY_DIAGNOSTIC_ONLY`, `lease_held=false`, `persistent_ready=false`, `github_requests=0`, `ai_dispatch=0`, `live_authorization=DISABLED`.

### Giai đoạn 2 — Bắt tay READY-only có giới hạn thời gian (`ready-handshake`)
```json
{
  "command": "<LOCALAPPDATA>\\Python\\pythoncore-3.15-64\\python.exe",
  "args": [
    "-B",
    "D:\\AI-SYSTEM\\AB84D_B42_READY_COORDINATOR_V1\\unified_live_candidate.py",
    "--mode=ready-handshake",
    "--manifest=<SESSION_DIR>\\manifest.json",
    "--plan=<SESSION_DIR>\\plan.json",
    "--role=watcher",
    "--project-dir=<USERPROFILE>\\.gemini\\config\\projects",
    "--hold-seconds=15",
    "--ready-file=<SESSION_DIR>\\watcher.ready.json",
    "--stop-file=<SESSION_DIR>\\watcher.stop"
  ],
  "restart_policy": "never"
}
```
*Kỳ vọng:* Giữ thực sự `LiveRoleLease(role='watcher')` trên `state/AB74_runtime_service/watch.lock` tối đa 15 giây trong khi Controller giữ `state/AB7_slot_recycle.lock`, phát tín hiệu `READY_NO_DISPATCH` (`lease_held=true`, `real_adapter_enabled=false`, `live_authorization=DISABLED`, `github_requests=0`, `ai_dispatch=0`), rồi thoát có kiểm soát khi Controller tạo `watcher.stop`.

---

## 3. Các điểm cần xác minh trên nền tảng thật trước khi áp dụng (`PENDING_PLATFORM_HANDSHAKE`)

- Xác minh Antigravity Sidecar có truyền đầy đủ `ANTIGRAVITY_PROJECT_ID`, `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN` và `agentapi` trên `PATH` cho entrypoint mới mà không làm đổi hoặc mất 3 `access_grants`.
- Xác minh thao tác dừng/Pause trên Automations Dashboard kết thúc sạch tiến trình Python mới và nhả `watch.lock` trong 60 giây.
- Xác minh quy trình khôi phục `sidecar.json` từ bản sao lưu `.bak` (đối chiếu SHA-256) ngay sau khi hoàn tất dry-validation READY-only.
