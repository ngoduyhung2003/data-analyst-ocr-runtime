# UNIFIED LIVE CANDIDATE — ARCHITECTURE, STATE MAP, GET BUDGET & ERROR REGISTRY

## 1. Route Allowlist & Measured Mock GET Path (F06/F07)
Mọi gọi HTTP (kể cả `rec.reconcile` và `release.release`) đều đi qua một lớp duy nhất `UnifiedMeteredTransport`:

| Route Key | Method | Path (`https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-queue`) | Ghi chú |
| :--- | :--- | :--- | :--- |
| `repo` | `GET` | `` | Pinned `id=1476547815`, `private=True` |
| `inventory` | `GET` | `/issues?state=all&sort=created&direction=desc&per_page=100&page=1` | Fail-closed nếu có `Link` hoặc `len >= 100` |
| `issue` | `GET` | `/issues/{issue}` | `17 <= issue <= 2147483647` |
| `comments` | `GET` | `/issues/{issue}/comments?per_page=100&page=1` | Fail-closed nếu có `Link` hoặc `len >= 100` |
| `create` | `POST` | `/issues` | Tạo Echo task theo schema Agent Bridge 1.0 |
| `result` | `POST` | `/issues/{issue}/comments` | Đăng Echo result theo schema Agent Bridge 1.0 |

### Measured Mock GET Path (đã xác minh bằng `test_f02_f06_full_two_step_A_to_B_and_unmetered_egress_denied`)
- **Mỗi bước (A hoặc B)**:
  - `begin_step`: `repo` (1 GET) + `inventory` (1 GET) + `create` (1 ISSUE_POST) + `issue` readback (1 GET) + `comments` readback (1 GET) = **4 GET, 1 ISSUE_POST**.
  - `finish_step`: `inventory` pre-check (1 GET) + `comments` pre-check (1 GET) + `result` (1 COMMENT_POST) + `rec.reconcile(release=False)` (2 GET) + `release.release()` (4 GET) = **8 GET, 1 COMMENT_POST**.
  - **Tổng 1 bước**: `12 GET`, `1 ISSUE_POST`, `1 COMMENT_POST`.
  - **Tổng 2 bước (A + B)**: **`24 GET`, `2 ISSUE_POST`, `2 COMMENT_POST`** (nằm trong trần đề xuất `32 GET`, dự phòng 8 GET, không nới trần).
- **Trần đề xuất (Provisional Ceilings — không phải quyền cấp phép hay quota LIVE đã đo)**:
  `2 Echo`, `2 dispatch`, `32 GET`, `2 Issue POST`, `2 comment POST`, `0 uncertain retry`, `max 2h`.
- **Local wait loops**: `0 GitHub GET`.
- **Reconciliation vs Idempotency**: `task_id`, `nonce`, và exact Issue/Comment receipts chỉ phục vụ **reconciliation cục bộ**, không tạo server-side idempotency phía GitHub.

## 2. Session & Step State-Transition Map (F02/F08)
- **Session States (đơn điệu)**:
  - `READY_NO_DISPATCH` → `ACTIVE` → `COMPLETE` | `HALT_RECONCILE_REQUIRED` | `REVOKED` | `ABANDONED`.
  - Mọi trạng thái kết thúc (`COMPLETE`, `HALT_RECONCILE_REQUIRED`, `REVOKED`, `ABANDONED`) **không thể tái kích hoạt**.
- **Step States cho A và B (đơn điệu)**:
  - `NEW` → `ISSUE_RESERVED` → `ISSUE_CONFIRMED` → `DISPATCH_ARMED` → `DISPATCH_RESERVED` → `DISPATCH_CONFIRMED` → `STOP_VERIFIED` → `RESULT_POST_RESERVED` → `RESULT_CONFIRMED` → `SLOT_CLEARING` → `RELEASED`.
  - Bước `B` bị từ chối cho tới khi `A.phase == 'RELEASED'` và active slot hoàn toàn trống.
  - Bất kỳ crash/restart nào khi bước nằm trong tập dở dang (`ISSUE_RESERVED`, `ISSUE_UNCERTAIN`, `DISPATCH_RESERVED`, `DISPATCH_UNCERTAIN`, `RESULT_POST_RESERVED`, `RESULT_POST_UNCERTAIN`, `SLOT_CLEARING`) hoặc còn `active_reservation` sẽ chuyển phiên sang `HALT_RECONCILE_REQUIRED`.

## 3. Threat Model & Giới hạn (F03)
- Cơ chế local SQLite (`AuthorityStore`), `IndependentAnchor` và kiểm tra TTY/Windows Console là hàng rào hợp tác (cooperative guard), **không chống được** phần mềm độc hại chạy cùng tài khoản OS (same-user tampering hoặc full filesystem rollback).
- **Revocation** chặn các bước/tick kế tiếp nhưng **không thể hủy** HTTP POST hoặc lệnh dispatch đã gửi đi trước thời điểm thu hồi.
- Hash manifest và TTY đơn lẻ không phải bằng chứng xác thực mật mã chống tiến trình độc hại cùng user.

## 4. Error Registry (Fail-Closed Codes)
| Mã lỗi | Ý nghĩa |
| :--- | :--- |
| `REAL_ADAPTER_DISABLED` | Cố bật hoặc gọi real adapter khi chưa có xác minh độc lập |
| `MANIFEST_CONTAINS_SECRET` | Manifest chứa mẫu token/secret |
| `AUTHORITY_DB_MISSING` / `FILE_MISSING` | Thiếu Authority DB (cấm tự tạo DB mới im lặng) |
| `DB_IDENTITY_MISMATCH` | `db_uuid` trong DB không khớp manifest |
| `SIDECAR_CONTEXT_MISSING` / `SIDECAR_GRANTS_INVALID` | Thiếu biến môi trường Sidecar hoặc lệch đúng 3 grants |
| `CONTROLLER_CANNOT_DISPATCH` | Controller cố gọi dispatch AI |
| `SESSION_NOT_ACTIVE:*` / `HALT_RECONCILE_REQUIRED` | Phiên chưa active hoặc đã dừng chờ đối soát sau crash/lỗi |
| `STEP_A_NOT_RELEASED` / `SLOT_NOT_CLEAN` | Cố chạy B trước khi A `RELEASED` hoặc còn stale artifacts |
| `LATE_WRITE_DETECTED` / `ARCHIVE_TAMPERED` | Phát hiện ghi muộn vào slot hoặc thay đổi archive trước commit `RELEASED` |
| `LIVE_PERMIT_ISSUANCE_DISABLED` | Chặn phát hành LIVE permit mặc định trong bản candidate |
| `NON_TTY_CONSENT_FORBIDDEN` / `LIVE_CONSENT_SOURCE_FORBIDDEN` | Từ chối consent qua pipe/non-TTY/fixture/env/import |
| `CHALLENGE_EXPIRED` / `PERMIT_EXPIRED` / `CLOCK_ROLLBACK` | Hết hạn challenge/permit hoặc đồng hồ lùi |
| `CROSS_DB_REPLAY` / `SESSION_TERMINAL_NO_REACTIVATE` | Phát hiện replay sang DB khác hoặc tái kích hoạt phiên đã đóng |
| `LEGACY_LOCK_BUSY` / `LEASE_INACTIVE` / `LEASE_ROLE_MISMATCH` | Khóa đang bận, lease đã hết hiệu lực hoặc sai vai trò |
| `OLD_LAUNCHERS_NOT_DISABLED` | Cố nhả Watcher lock khi chưa xác nhận tắt launcher cũ |
| `STEP_GET_BUDGET_INSUFFICIENT` / `READBACK_BUDGET` | Không đủ ngân sách GET dự trữ trước khi bắt đầu bước/POST |
| `HTTP_UNCERTAIN_NO_RETRY` | Lỗi HTTP/readback/pagination/repo không chắc chắn — dừng ngay, không retry |

## 5. Remaining LIVE Gates & Scope Boundaries
1. **Owner UI PAT Scope Evidence**: Fine-grained PAT format đã kiểm tra, nhưng phạm vi repo/quyền thực tế của token trên GitHub vẫn là cổng bằng chứng Owner UI bắt buộc (chưa đọc PAT, chưa gọi mạng).
2. **Independent Verification trước khi bật Real Adapter**: `real_adapter_enabled` và `allow_live_issuance` vẫn bị khóa `False` cho tới khi Master Supervisor & Owner nghiệm thu độc lập.
3. **Phạm vi công nhận**: Thành công D4 sau này chỉ có thể là **`PASS_LIVE_BOUNDED`** (không tuyên bố `PASS_LIVE` trong nhiệm vụ này); **Mốc 8 vẫn ở trạng thái `PARTIAL`** cho đến khi chuyển giao tự trị các quyết định mới của Supervisor được xác minh độc lập.
