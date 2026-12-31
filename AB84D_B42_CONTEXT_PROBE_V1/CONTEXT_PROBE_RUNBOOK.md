# AB84D B4.2b — CONTEXT PROBE RUNBOOK & LAUNCHER EVIDENCE PLAN

**Task ID:** `AB84D-B42B-CONTEXT-PROBE-PREP-01`  
**Candidate Workspace:** `D:\AI-SYSTEM\AB84D_B42_CONTEXT_PROBE_V1`  
**Proposed Sidecar ID:** `ab84d-context-probe`  
**Status:** `OFFLINE_PREPARATION_ONLY` (Chưa đăng ký trên nền tảng)

---

## 1. Launcher Evidence Plan (Task C)

Để xác minh độc lập `platform_launcher_verified`, Owner hoặc công cụ read-only độc lập cần đối chiếu các bằng chứng sau (không coi tên parent process hoặc metadata tự báo cáo riêng lẻ là đủ):

1. **Process executable**: Đối chiếu đường dẫn thực thi từ OS process table (ví dụ `Get-CimInstance Win32_Process` / Process Explorer) với `python_executable` trong stdout JSON.
2. **PID và creation time**: Đối chiếu `pid` và `process_creation_time_utc` từ OS với stdout JSON.
3. **Parent process và ancestor identity**: Truy xuất `ppid` và cây tiến trình cha (ví dụ Antigravity / Node / Sidecar host) bằng công cụ OS read-only.
4. **Command arguments**: Đối chiếu rằng tiến trình chạy đúng `D:/AI-SYSTEM/AB84D_B42_CONTEXT_PROBE_V1/context_probe.py` ở mức kiểm tra chính sách/hash, không in command line thô vào log công khai.
5. **Actual platform-assigned Sidecar ID**: Đối chiếu `ab84d-context-probe` từ trạng thái Dashboard và metadata được phép đọc.
6. **Project UUID**: Đối chiếu `antigravity_project_id` hợp lệ (nếu nền tảng cấp).
7. **Process exit**: Xác nhận tiến trình kết thúc hữu hạn với exit code rõ ràng (`0` nếu đủ context, `2` nếu thiếu context).
8. **Không có restart ngoài dự kiến**: Xác nhận `restart_policy: "never"` có hiệu lực, không có tiến trình mới sinh ra sau khi kết thúc.

---

## 2. Owner Runbook (Task E)

> [!IMPORTANT]
> Nếu ở bất kỳ bước nào nền tảng yêu cầu **Connect an account**, **Restart Antigravity**, hoặc thay đổi **`user_config.json`**, hãy **DỪNG** và báo **BLOCKED**.

### Phase 1: Đăng ký cấu hình (Sau khi có Owner Approval)
- Owner phê duyệt bằng văn bản việc tạo thư mục `~/.gemini/config/sidecars/ab84d-context-probe/`.
- Sao chép `sidecar.PROPOSED.json` thành `~/.gemini/config/sidecars/ab84d-context-probe/sidecar.json`.
- Không chỉnh sửa `user_config.json`.

### Phase 2: Xác minh trạng thái Paused
- Mở **Automations Dashboard** (`sidecar://dashboard`).
- Xác minh `AB84D Context Probe` xuất hiện ở trạng thái **Paused** (chưa tự chạy).
- Xác minh cả 3 Automation legacy vẫn ở trạng thái **Paused**.

### Phase 3: Chạy đúng một lần (Cần Owner Approval riêng)
- Xin Owner Approval riêng cho 1 lần chạy thử duy nhất.
- Owner nhấn chạy thủ công đúng 1 lần trên Dashboard (hoặc ghi nhận nếu bị chặn bởi `Connect an account`).

### Phase 4: Thu thập bằng chứng & Bảo toàn
- Thu thập stdout JSON của `context_probe.py` và ảnh chụp/thông tin OS process table (PID, PPID, creation time, exit code).
- Xác minh tiến trình đã thoát và Sidecar trở lại trạng thái không chạy / không tự restart.
- Bảo toàn toàn bộ log/evidence trước khi dọn dẹp Sidecar probe.
