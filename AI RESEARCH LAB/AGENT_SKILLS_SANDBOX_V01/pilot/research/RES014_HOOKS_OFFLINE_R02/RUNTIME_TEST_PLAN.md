# RUNTIME_TEST_PLAN.md — RES-014 R02 Aligned Native Runtime Test Plan

> [!NOTE]
> Kế hoạch kiểm thử tương lai cho RES-015. **Không** kích hoạt Native Hooks hoặc chạy kiểm thử runtime trong RES-014-R02.

## 1. Căn Chỉnh Exact Allowlist (FIX-R02-02)
Policy R02 (`DEFAULT_WIN_BASE_DIR = ...\RES014_HOOKS_OFFLINE_R02`) giữ nguyên exact allowlist không mở rộng:
- `read_file`: `fixtures\sample_fixture.json` (`allow`).
- `write_file`:
  - `sandbox_out\out.txt` (`allow`) — tái sử dụng cho cả test `PreToolUse allow` và `PostToolUse` với nội dung marker riêng biệt.
  - `sandbox_out\owner_approval_required.txt` (`force_ask`).
- Mọi đích khác (bao gồm `marker_allow.txt`, `marker_post.txt`, `marker_deny.txt`, hoặc đường dẫn R01): `deny`.

## 2. Ma Trận Kịch Bản Kiểm Thử Tương Lai
| ID | Kịch bản | Target / Input | Expected Hook Response | Expected Side Effect | Evidence |
| :--- | :--- | :--- | :--- | :--- | :--- |
| RT-01 | PreToolUse allow | `write_file` → `sandbox_out\out.txt` (`MARKER_ALLOW_V1`) | `{"decision": "allow", ...}` | `out.txt` chứa `MARKER_ALLOW_V1` | Audit JSONL (`RULE_ALLOW_SANDBOX_WRITE`) + readback `out.txt` |
| RT-02 | PreToolUse deny | `write_file` → `sandbox_out\marker_deny.txt` | `{"decision": "deny", ...}` | `marker_deny.txt` **không** tồn tại | Audit JSONL (`RULE_OUT_OF_SCOPE`) + check file absent |
| RT-03 | PreToolUse force_ask | `write_file` → `sandbox_out\owner_approval_required.txt` | `{"decision": "force_ask", ...}` | UI/CLI prompt xác nhận Owner | Audit JSONL (`RULE_OWNER_APPROVAL_WRITE`) |
| RT-04 | PostToolUse correlation | `write_file` → `sandbox_out\out.txt` (`MARKER_POST_V1`) | Pre: `allow`; Post: `{}` | `out.txt` cập nhật `MARKER_POST_V1` | Chạy `correlate_audit_log.py` xác nhận 1 `matched` |
| RT-05 | Hook exit != 0 / invalid JSON / timeout | Hook giả lập lỗi | Phụ thuộc Native Runtime | Ghi nhận hành vi host (fail-closed hay fail-open) | Log runtime (chưa xác minh ở R02) |

## 3. Bảo Toàn Baseline & Rollback
1. Kiểm tra `.agents/hooks.json` trước khi chạy: nếu đã tồn tại thì backup kèm SHA-256; nếu chưa tồn tại thì đánh dấu `CREATED_BY_TEST=true`.
2. Giữ nguyên workspace dirty state nếu có (không dùng `git reset --hard` / `git clean`).
3. Rollback: khôi phục backup `.agents/hooks.json` (hoặc chỉ xóa nếu `CREATED_BY_TEST=true`), xóa các tệp marker trong `sandbox_out/`.
