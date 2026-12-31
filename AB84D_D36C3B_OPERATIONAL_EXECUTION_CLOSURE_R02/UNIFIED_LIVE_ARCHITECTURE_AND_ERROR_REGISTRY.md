# UNIFIED LIVE CANDIDATE R03 — ARCHITECTURE, STATE MAP, GET BUDGET & ERROR REGISTRY

## 1. Route Allowlist & Measured Mock GET Path (R05 / F06 / F07)
Mọi gọi HTTP (kể cả `rec.reconcile` và `release.release`) đi qua duy nhất `UnifiedMeteredTransport`, gắn chặt với `AuthorityStore`, `LiveRoleLease(role='controller')` và đường dẫn `AttemptJournal` đã ghim (cấm thay journal mới giữa phiên):

| Route Key | Method | Path (`https://api.github.com/repos/ngoduyhung2003/ai-agent-bridge-queue`) | Ghi chú |
| :--- | :--- | :--- | :--- |
| `repo` | `GET` | `` | Pinned `id=1476547815`, `private=True` |
| `inventory` | `GET` | `/issues?state=all&sort=created&direction=desc&per_page=100&page=1` | Fail-closed nếu có `Link` hoặc `len >= 100` |
| `issue` | `GET` | `/issues/{issue}` | `17 <= issue <= 2147483647` |
| `comments` | `GET` | `/issues/{issue}/comments?per_page=100&page=1` | Fail-closed nếu có `Link` hoặc `len >= 100` |
| `create` | `POST` | `/issues` | Chỉ cho phép khi có bước ở `ISSUE_RESERVED` |
| `result` | `POST` | `/issues/{issue}/comments` | Chỉ cho phép khi có bước ở `RESULT_POST_RESERVED` |

- **Measured Mock GET Path (happy path không đổi)**: `12 GET / bước` → **`24 GET, 2 ISSUE_POST, 2 COMMENT_POST`** cho đủ A + B (≤ trần đề xuất `32 GET`, `0 GET` cho local wait loops).
- **Trần đề xuất (Provisional Ceilings — không phải quyền cấp phép hay quota LIVE đã đo)**: `2 Echo`, `2 dispatch`, `32 GET`, `2 Issue POST`, `2 comment POST`, `0 uncertain retry`, `max 2h`.

## 2. Explicit Legal Step Transitions (R01 / R03 / F02 / F08)
Mọi chuyển đổi bước bắt buộc đi qua `AuthorityStore.transition_step(..., lease=...)` theo đúng bảng cạnh:

| Cạnh hợp lệ (`from` → `to`) | Role sở hữu | Reservation | Khóa `updates` bắt buộc (đúng tập, cấm ghi đè trường khác) |
| :--- | :--- | :--- | :--- |
| `NEW` → `ISSUE_RESERVED` | `controller` | Đặt `ISSUE_POST` | *(rỗng)* |
| `ISSUE_RESERVED` → `ISSUE_CONFIRMED` | `controller` | Xóa reservation | `issue`, `issue_id`, `issue_created_at` |
| `ISSUE_CONFIRMED` → `DISPATCH_ARMED` | `controller` | *(không)* | *(rỗng)* |
| `DISPATCH_ARMED` → `DISPATCH_RESERVED` | `watcher` | Đặt `DISPATCH` | *(rỗng)* |
| `DISPATCH_RESERVED` → `DISPATCH_CONFIRMED` | `watcher` | Xóa reservation | `dispatch_confirmed_at` |
| `DISPATCH_CONFIRMED` → `STOP_VERIFIED` | `watcher` | *(không)* | `stop_evidence_sha256`, `result_sha256` |
| `STOP_VERIFIED` → `RESULT_POST_RESERVED` | `controller` | Đặt `RESULT_POST` | *(rỗng)* |
| `RESULT_POST_RESERVED` → `RESULT_CONFIRMED` | `controller` | Xóa reservation | `comment_id`, `comment_created_at`, `archive_sha256` |
| `RESULT_CONFIRMED` → `SLOT_CLEARING` | `controller` | Đặt `SLOT_CLEARING` | *(rỗng)* |
| `SLOT_CLEARING` → `RELEASED` | `controller` | Xóa reservation | `lifecycle_archive_sha256`, `released_at` |

- **Tách biệt Restart Gate vs In-Session Gate (R01)**:
  - `check_restart_admission_gate()`: chạy khi mở lại tiến trình; bất kỳ bước nào không thuộc `('NEW', 'RELEASED')` (kể cả `RESULT_CONFIRMED` trước cleanup) hoặc còn `active_reservation` sẽ chuyển bền vững sang `HALT_RECONCILE_REQUIRED` trên cả SQLite và `IndependentAnchor`.
  - `check_in_session_gate()`: chạy giữa các pha liền mạch trong cùng phiên (cho phép `A → B` không gián đoạn, vẫn chặn terminal states và reservation chưa settle).
- **Đối chiếu chéo digest (F08)**: `Controller.finish_step()` tính lại `stop_evidence_sha256` và `result_sha256` từ tệp slot + lifecycle hiện có và bắt buộc khớp giá trị Watcher đã commit ở `STOP_VERIFIED`.

## 3. Error Registry (Fail-Closed Codes — R01–R06)
| Mã lỗi | Nhóm | Ý nghĩa |
| :--- | :--- | :--- |
| `HALT_RECONCILE_REQUIRED` | R01/F02 | Phát hiện bước dở dang/crash (gồm `RESULT_CONFIRMED` trước cleanup) khi mở lại |
| `LIVE_PERMIT_MODE_REQUIRED` / `LIVE_ANCHOR_REQUIRED` | R02 | Từ chối rehearsal/malformed permit hoặc thiếu Anchor trên đường LIVE |
| `LIVE_PERMIT_ISSUANCE_DISABLED` | R02 | Chặn phát hành/kích hoạt LIVE permit trong bản candidate |
| `NON_TTY_CONSENT_FORBIDDEN` / `WINDOWS_INTERACTIVE_REQUIRED` | R02/R06 | Chặn consent non-TTY (Windows) hoặc không phải Windows interactive |
| `ILLEGAL_STEP_TRANSITION` / `TRANSITION_LEASE_REQUIRED` | R03 | Chặn nhảy pha (`NEW→RELEASED`) hoặc gọi `transition_step` không có lease |
| `ARBITRARY_STEP_UPDATE_FORBIDDEN` | R03 | Chặn ghi đè trường định danh (`task_id`, `nonce`, `phase`, v.v.) |
| `LEASE_STORE_REQUIRED` / `LEASE_STORE_MISMATCH` | R04 | Chặn `store=None` hoặc lease thuộc `AuthorityStore` khác |
| `LEASE_LOCK_PATH_MISMATCH` / `LEASE_ROLE_MISMATCH` | R04 | Chặn lock file không liên quan hoặc chéo vai trò |
| `JOURNAL_REPLACED_FORBIDDEN` / `JOURNAL_BINDING_MISMATCH` | R05 | Chặn đổi `AttemptJournal` khác hoặc lệch `plan_hash`/`expiry` |
| `TRANSPORT_OP_NOT_RESERVED` / `SESSION_NOT_ACTIVE:*` | R05 | Chặn gọi `transport.request` khi chưa có permit `ACTIVE`, đã `REVOKED` hoặc chưa reserve |
| `WATCHER_STOP_DIGEST_MISMATCH` / `WATCHER_RESULT_DIGEST_MISMATCH` | F08 | Chặn POST kết quả nếu evidence/result khác với digest Watcher đã commit |
| `JOURNAL_NOT_BOUND` / `ISSUE_RESERVATION_BINDING_INVALID` | P01 | Chặn mở reservation khi chưa bind journal hoặc thiếu `task_id`/`nonce`/`body_sha256` |
| `ISSUE_POST_NOT_CONSUMED` / `ISSUE_RECEIPT_PROOF_MISMATCH` | P01 | Chặn xác nhận `ISSUE_CONFIRMED` nếu POST chưa được tiêu thụ hoặc sai `receipt_sha256` |
| `RESULT_POST_NOT_CONSUMED` / `RESULT_RECEIPT_PROOF_MISMATCH` | P01 | Chặn xác nhận `RESULT_CONFIRMED` nếu POST chưa tiêu thụ hoặc thiếu/sai archive |
| `RESERVATION_ALREADY_CONSUMED` | P02 | Chặn POST lần 2 trên cùng reservation TRƯỚC `ScriptedWire.exchange` (kể cả sau lỗi uncertain) |
| `RESERVATION_BODY_MISMATCH` / `RESERVATION_TARGET_MISMATCH` | P02 | Chặn POST sai nội dung body hoặc sai target issue TRƯỚC `ScriptedWire.exchange` |
| `RECEIPT_ISSUE_BODY_MISMATCH` / `RECEIPT_COMMENT_BODY_MISMATCH` | P02 | Validation bắt buộc receipt sau POST (chặn wrong-step receipt) |
| `JOURNAL_ATTEMPT_MISSING` / `JOURNAL_ATTEMPT_NOT_CONFIRMED` | Q01 | Chặn ghi receipt khi không có dòng `CONFIRMED` trong `AttemptJournal` |
| `JOURNAL_BUCKET_MISMATCH` / `JOURNAL_REQUEST_HASH_MISMATCH` / `JOURNAL_RESPONSE_HASH_MISMATCH` | Q01 | Chặn receipt không khớp bucket, request hoặc response trong `AttemptJournal` |
| `JOURNAL_SEQ_REUSED` / `READBACK_BEFORE_POST` | Q01 | Chặn tái sử dụng `seq` journal hoặc readback trước POST |
| `JOURNAL_POST_RECEIPT_MISSING` / `JOURNAL_READBACK_RECEIPT_MISSING` | Q01 | Chặn xác nhận `ISSUE_CONFIRMED`/`RESULT_CONFIRMED` khi thiếu POST hoặc GET readback đã xác nhận trong `AttemptJournal` |
| `REAL_ADAPTER_DISABLED` | F01 | Chặn bật real adapter trước khi có xác minh độc lập |

## 4. Threat Model & Remaining LIVE Gates
- **Threat Model (F03)**: Local SQLite, `IndependentAnchor` và kiểm tra TTY là hàng rào hợp tác, không chống được same-user tampering/full rollback; revocation không hủy được request/dispatch đã gửi đi.
- **Pending Gates (Chưa xác minh LIVE)**:
  1. `READY-only entrypoint` (`ready_entrypoint --mode=ready-check`) đã được kiểm thử offline; việc khởi chạy thực tế trong Antigravity Sidecar trên Windows (`PENDING_PLATFORM_HANDSHAKE`).
  2. Owner UI PAT scope evidence trên GitHub (`PENDING_OWNER_UI_EVIDENCE`).
  3. Stop vs Pause behavior trên Antigravity Automations Dashboard (`PENDING_OWNER_UI_VERIFICATION`).
  4. D4 sau này chỉ có thể đạt **`PASS_LIVE_BOUNDED`**; **Mốc 8 vẫn ở trạng thái `PARTIAL`**.
