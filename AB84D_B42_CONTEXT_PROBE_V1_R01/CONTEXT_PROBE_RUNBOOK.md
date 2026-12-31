# AB84D B4.2b — CONTEXT PROBE RUNBOOK & LAUNCHER OBSERVATION (R01)

**Task ID:** `AB84D-B42B-CONTEXT-PROBE-R01`  
**Candidate Workspace:** `D:\AI-SYSTEM\AB84D_B42_CONTEXT_PROBE_V1_R01`  
**Pinned Sidecar ID:** `ab84d-context-probe`  
**Status:** `OFFLINE_ONLY` (Chưa đăng ký trên nền tảng)

---

## 1. OS Read-Only Launcher Observation (Trước & Trong Khi Chạy)

Không coi tên parent process riêng lẻ hoặc metadata tự báo cáo là đủ để xác minh `platform_launcher_verified`. Trước khi Owner bật Sidecar đúng 1 lần, chuẩn bị công cụ quan sát OS read-only (PowerShell):

```powershell
# Quan sát read-only tiến trình python.exe và tiến trình cha (không chỉnh sửa hệ thống)
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Select-Object ProcessId, ParentProcessId, CreationDate, ExecutablePath
```

- Đối chiếu `ProcessId`, `ParentProcessId`, `CreationDate`, `ExecutablePath` từ OS với `pid`, `ppid`, `process_creation_time_utc`, `python_executable` trong stdout JSON của `context_probe.py`.
- Truy xuất thêm tiến trình cha (`ParentProcessId`) bằng `Get-CimInstance Win32_Process -Filter "ProcessId=<PPID>"` để xác minh chuỗi ancestor.
- Nếu cửa sổ quan sát quá ngắn để bắt snapshot OS, chỉ được phép đề xuất một khoảng giữ tiến trình hữu hạn **tối đa 10 giây** (ví dụ `time.sleep(<=10)` trong bản probe được phê duyệt riêng), tuyệt đối không chạy daemon hoặc vòng lặp vô hạn.

---

## 2. Owner Runbook (4 Phases)

> [!IMPORTANT]
> Nếu ở bất kỳ bước nào nền tảng yêu cầu **Connect an account**, **Restart Antigravity**, hoặc thay đổi **`user_config.json`**, hãy **DỪNG** và báo **BLOCKED**.

### Phase 1: Đăng ký cấu hình (Sau khi có Owner Approval)
- Owner phê duyệt tạo `~/.gemini/config/sidecars/ab84d-context-probe/sidecar.json` từ `sidecar.PROPOSED.json`.
- Không chỉnh sửa `user_config.json`.

### Phase 2: Xác minh trạng thái Paused
- Mở **Automations Dashboard** (`sidecar://dashboard`).
- Xác minh `AB84D Context Probe` ở trạng thái **Paused** và 3 Automation legacy vẫn **Paused**.

### Phase 3: Chạy đúng một lần (Cần Owner Approval riêng)
- Bật công cụ quan sát OS read-only, sau đó Owner nhấn chạy thủ công đúng 1 lần.

### Phase 4: Thu thập bằng chứng & Bảo toàn
- Lưu stdout JSON, snapshot OS process table, xác nhận exit code hữu hạn và không có restart ngoài dự kiến (`restart_policy: "never"`).
