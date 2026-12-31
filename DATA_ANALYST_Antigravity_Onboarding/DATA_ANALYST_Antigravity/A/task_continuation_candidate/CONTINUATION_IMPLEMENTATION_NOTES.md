# DATA ANALYST — LUỒNG A: TASK CONTINUATION IMPLEMENTATION (V3.2c)

## 1. Phạm vi & Bảo toàn Baseline
- `sandbox/OhlcRecoveryCore.v32.gs`: **không thay đổi** (`SHA-256: 538e1b1931b04f12c7d5bcaf88053b3308464d73c8ca68c5e9ff71034d091c9c`).
- Giữ nguyên tối ưu PA1 (`nextStagingRow` trong bộ nhớ, loại bỏ đọc `PropertiesService` lặp trong `request()`, cache SHA-256 trong phạm vi 1 execution).
- Không triển khai phân vùng toàn thị trường, `SESSION_INIT`, `Window-lite` hoặc PA2.
- Không hardcode mã cổ phiếu, ngày giao dịch/thực thi, số lượng nến, task ID hay trần `200` OHLC trong `sandbox/OhlcBatchSandbox.gs`. Các thông số của Checkpoint 163 và giới hạn thử nghiệm `ohlc: 36` chỉ đặt trong `tests/fixtures/continuation_task_fixture.json`.

## 2. Thứ tự Đặt chỗ Tuần tự Không Giả định `setProperties()` Nguyên tử
Mọi thao tác cập nhật `PropertiesService` chỉ dùng `getProperty(k)` / `setProperty(k, v)` đơn khóa kèm đối chiếu readback `oaCanonical_` ngay lập tức theo thứ tự từ ngoài vào trong:
1. **Kiểm tra trước trong bộ nhớ (0 ghi):** xác thực `ScriptLock`, đối chiếu `OHLC_V32_ACTIVE`, tính thử `oaReserve_` / `oaAdmit_` của Core V3.2b, kiểm tra trần `executionDayLimits` (`OHLC_V32_DAY_<YYYY-MM-DD>` theo múi giờ `Asia/Ho_Chi_Minh`) và `sessionLimits` (`OHLC_V32_SESSION_<targetSession>`). Nếu bất kỳ phạm vi nào chạm trần, dừng an toàn trước khi ghi bất kỳ khóa nào.
2. **Ghi khóa 1 — Ngân sách ngày thực thi (`OHLC_V32_DAY_<execDay>`):** kiểm tra đơn điệu `LEDGER_ROLLBACK`, `setProperty` + readback (`dailyQuota: "DAILY_QUOTA_UNVERIFIED"`).
3. **Ghi khóa 2 — Ngân sách & manifest phiên mục tiêu (`OHLC_V32_SESSION_<targetSession>`):** kiểm tra đơn điệu `LEDGER_ROLLBACK`, `setProperty` + readback (`dailyQuota: "DAILY_QUOTA_UNVERIFIED"`).
4. **Ghi khóa 3 — Điều khiển task đang chạy (`OHLC_V32_ACTIVE`):** giữ nguyên `LEDGER_ROLLBACK` trong `save()` (chặn đổi `taskId` trái phép qua `TASK_SWITCH_REQUIRES_SEAL`), `setProperty` + readback trước khi gọi `UrlFetchApp.fetch`.

Nếu sập nguồn giữa bước 2 và bước 4, bộ đếm ngày/phiên chỉ có thể **đếm thừa bảo thủ tối đa +1** cho lần thực thi/request bị ngắt, tuyệt đối không đếm thiếu, không giảm bộ đếm và không làm hỏng trạng thái phục hồi của `OHLC_V32_ACTIVE`.

## 3. Máy trạng thái Chuyển giao (Handoff) Idempotent & Tự phục hồi (`H0 → H4`)
1. **H0 (Kiểm định chỉ đọc, 0 ghi, 0 HTTP):**
   - Xác minh `OHLC_V32_ACTIVE` đang giữ `parentTaskId` khớp `parentTaskHash`, `parentPlanHash`, đã cạn ngân sách (`executions` hoặc `ohlc`).
   - **Ranh giới an toàn:** chỉ chấp nhận khi `parent.inflight === null` hoặc trỏ đúng vào dòng cuối cùng của tiền tố `COMMITTED` (`seq === firstPending - 1`); từ chối (`HANDOFF_UNSAFE_INFLIGHT` / `HANDOFF_UNSAFE_TAIL_STATUS` / `HANDOFF_UNSAFE_PARTIAL_STAGING`) nếu còn dòng đang fetch dở hoặc có dữ liệu staging dở dang, ngăn chặn việc reset `attempt` để lách `OA_MAX_ATTEMPTS_PER_ROW = 3`.
   - **Tái kiểm chứng `rowHash` thực tế:** chạy `oaValidatePlan_` và `oaCommitEvidence_` trực tiếp trên các dòng 10 cột đọc tươi từ `OHLC_BATCH_STAGING` cho toàn bộ chuỗi tổ tiên đã niêm phong + tiền tố `COMMITTED` của task cha, đối chiếu `protectedDigest`, số nến bảo vệ và số nến baseline.
2. **H1a (`OHLC_V32_DAY_<execDay>`) & H1b (`OHLC_V32_SESSION_<targetSession>`):** nạp một lần duy nhất (`seededTasks`) số liệu `used` của task cha vào sổ cái phiên, ghi nhận liên kết `handoffs[parentTaskId]` (chặn task con cạnh tranh bằng `PARENT_ALREADY_SUPERSEDED`), tăng `executions + 1` kèm readback.
3. **H2 (`OHLC_TASK_LEDGER`):** ghi bất biến toàn văn `parentControl` và bản ghi `seal` (`sealHash`) kèm `SpreadsheetApp.flush()` + readback (idempotent nếu chạy lại sau crash).
4. **H3 (`OHLC_PLAN`):** ghi nối phần đuôi `PENDING` sang `childTaskId` (`seq = 0..K-1`, giữ nguyên `item` gốc đã đóng băng, không đụng tới các dòng của task cha); idempotent và tự sửa nếu lần ghi trước bị ngắt dở ở cuối bảng.
5. **H4 (`activateChildControl` trên `OHLC_V32_ACTIVE`):** chỉ cho phép chuyển `OHLC_V32_ACTIVE` sang task con sau khi đối chiếu khớp chứng cứ niêm phong cha-con trên cả `OHLC_TASK_LEDGER`, `OHLC_V32_SESSION_<targetSession>` và bảo toàn bất đẳng thức tổng bộ đếm `session.used[k] >= sealedAncestors.used[k] + child.used[k]` (`LEDGER_ROLLBACK`).

## 4. Trạng thái Kiểm thử Ngoại tuyến
- `python3 tests/verify_continuation_offline.py`: **9/9 nhóm kiểm thử PASS_ISOLATED** trên Python `3.15.2` (bao gồm kiểm tra SHA-256 Core, kiểm tra cú pháp/không hardcode toàn bộ `.gs`/`.cjs`, quét 128/128 điểm ngắt Multipage Core, mô phỏng hoàn tất 192/192 từ snapshot thật Checkpoint 163 giữ nguyên 3.538 + 952 nến, P4 liên ngày `2026-11-30 -> 2026-12-01`, quét chèn lỗi 34 ranh giới `before`/`after` + ghi dở `OHLC_PLAN`, chặn ghi đè/tạo trùng và kiểm tra trần ngân sách 3 tầng + chuỗi `C01 -> C02`).
- Các tệp `.cjs` (`test_core_v32.cjs`, `sim_multipage.cjs`, `test_adapter_v32b.cjs`, `test_pa1_regression.cjs`, `test_continuation_v32c.cjs`): **`NOT_RUN` trên máy local** do môi trường Windows hiện tại không cài đặt `node` (tuân thủ quy tắc không tự cài phần mềm). Đã kiểm tra tĩnh cân bằng dấu ngoặc/chuỗi/LF để sẵn sàng chạy trên Node `v22.16.0`.
