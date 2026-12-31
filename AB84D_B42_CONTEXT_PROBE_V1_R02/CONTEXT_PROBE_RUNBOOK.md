# AB84D B4.2b — CONTEXT PROBE RUNBOOK & FINITE OS OBSERVER (R02)

**Task ID:** `AB84D-B42B-CONTEXT-OBSERVATION-01`  
**Candidate Workspace:** `D:\AI-SYSTEM\AB84D_B42_CONTEXT_PROBE_V1_R02`  
**Pinned Sidecar ID:** `ab84d-context-probe`  
**Observation Window:** Cố định `5.0` giây (tối đa `10.0` giây, hữu hạn)

---

## 1. Finite OS Observer (Chạy Trước Khi Owner Bật Sidecar)

Trước khi Owner nhấn chạy thử đúng 1 lần trên Automations Dashboard, bật một script PowerShell **read-only hữu hạn** (ví dụ vòng lặp tối đa 15 giây, mỗi 0.5 giây quét 1 lần rồi tự thoát, **không xuất command line thô**):

```powershell
$deadline = (Get-Date).AddSeconds(15)
while ((Get-Date) -lt $deadline) {
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Select-Object ProcessId, ParentProcessId, CreationDate, ExecutablePath |
    Format-Table -AutoSize
  Start-Sleep -Milliseconds 500
}
```

- Vì `context_probe.py` có cửa sổ quan sát cố định `5.0` giây, OS observer sẽ bắt được `ProcessId`, `ParentProcessId`, `CreationDate`, `ExecutablePath` mà không cần xuất command line thô.
- Không coi tên parent process riêng lẻ là bằng chứng `platform_launcher_verified`.

---

## 2. Owner Runbook (4 Phases)

> [!IMPORTANT]
> Nếu nền tảng yêu cầu **Connect an account**, **Restart Antigravity**, hoặc thay đổi **`user_config.json`**, hãy **DỪNG** và báo **BLOCKED**.

1. **Phase 1 (Sau Owner Approval):** Sao chép `sidecar.PROPOSED.json` vào `~/.gemini/config/sidecars/ab84d-context-probe/sidecar.json` (không sửa `user_config.json`).
2. **Phase 2:** Kiểm tra `AB84D Context Probe` ở trạng thái **Paused** trên Dashboard; 3 Automation legacy vẫn **Paused**.
3. **Phase 3 (Cần Owner Approval riêng):** Chạy Finite OS Observer, sau đó Owner nhấn chạy đúng 1 lần.
4. **Phase 4:** Đối chiếu stdout JSON (`observed_env_presence`, `verified_context_present`, `pid`, `ppid`) với snapshot OS, xác nhận tiến trình thoát hữu hạn và không tự restart.
