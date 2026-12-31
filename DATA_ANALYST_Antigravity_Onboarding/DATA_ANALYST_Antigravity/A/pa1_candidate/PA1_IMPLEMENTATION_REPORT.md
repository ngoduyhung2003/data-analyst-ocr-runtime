# Báo cáo Triển khai & Kiểm định Ngoại tuyến — Luồng A PA1 (`PA1_IMPLEMENTATION_REPORT.md`)

- **Baseline đầu vào:** `OHLC_SANDBOX_V32b_CHECKPOINT_163.zip` (`185.207` byte, SHA-256 `4e3e061571659d2029fd3aac9156aaaa2ae263c9e9ab0198096e297e7188ca3c`, `36/36` manifest khớp).
- **Trạng thái kết luận:** **`PARTIAL`** (bản vá PA1 đã hoàn thành tối thiểu `+16/-6` dòng trên `sandbox/OhlcBatchSandbox.gs`, giữ nguyên 100% byte-identical `OhlcRecoveryCore.v32.gs`, vượt qua `5/5` kiểm thử bất biến & benchmark hiệu chuẩn bằng Python `3.15.2`; ghi nhận `PARTIAL` trung thực do1) máy Windows local không cài Node.js nên kịch bản V8 `tests/test_pa1_regression.cjs` chưa chạy trực tiếp bằng `node` tại chỗ, và 2) benchmark chứng minh riêng PA1 vẫn chưa đủ đưa `192/192` mã về `COMPLETE` trong 2 executions có P4).

---

## 1. Ba thay đổi của PA1 & Chứng minh bảo toàn hợp đồng
1. **Loại bỏ `sh.getLastRow()` lặp lại trong `update()` (`OhlcBatchSandbox.gs`):**
   - Trong `staging()`, khởi tạo `nextStagingRow = 2` và cập nhật `nextRow = i + 2` tại mỗi dòng không rỗng (`!r.every(x => x === '')`). Giá trị này trùng khớp toán học với `sh.getLastRow() + 1` trên mọi hình thái bảng (chỉ có header, 48 dòng kế thừa, dòng trống ở giữa, dòng định dạng rỗng cuối bảng).
   - Trong `update()`, dưới `ScriptLock` độc quyền, dòng mới ghi vào `index = nextStagingRow` và chỉ tăng `nextStagingRow = index + 1` **sau khi** `setValues`, `SpreadsheetApp.flush()`, `getValues()` readback và `rows.set(...)` đều thành công. Khi replay mã P4 đã ghi staging, `record` đã tồn tại nên ghi đè đúng `record.index`, không tăng `nextStagingRow`.
   - **Tiết kiệm:** Giảm `stageLastRow` từ **`144` xuống `0`** trên phiên 192 mã.
2. **Loại bỏ `readControl()` trùng lặp trong `request()` (`OhlcBatchSandbox.gs`):**
   - `save(next, prefetchedFresh)` tái sử dụng biến `fresh` vừa đọc trực tiếp từ `PropertiesService` ngay dòng trước trong `request()` (dưới cùng `ScriptLock`, không có I/O xen giữa), vẫn kiểm tra đầy đủ `LOCK_REQUIRED`, `CONTROL_CHANGED`, `LEDGER_ROLLBACK`, `CONTROL_SIZE` và bắt buộc gọi `readControl()` mới sau `setProperty` để kiểm tra `CONTROL_READBACK`. Các vị trí gọi `save(next)` khác (1 tham số) vẫn tự gọi `readControl()`.
   - **Tiết kiệm:** Giảm `propGet` từ **`611` xuống `413`** (`-198` RPC, đúng 1 `getProperty`/HTTP request).
3. **Tái sử dụng kết quả băm SHA-256 thuần (`digestCache` giới hạn `<= 4096` mục):**
   - `digest(x)` là hàm thuần `SHA-256(UTF-8(x))` trên chuỗi canonical bất biến. Nếu bất kỳ ô nào trên Sheets thay đổi 1 ký tự khi readback, chuỗi `oaCanonical_(...)` thay đổi sẽ tạo cache miss và phát hiện sai lệch ngay lập tức.
   - **Tiết kiệm:** Giảm `Utilities.computeDigest` từ **`1.490` xuống `413`** lần gọi (`-72,3%`), trong khi giữ nguyên `OhlcRecoveryCore.v32.gs` (`538e1b19...`).

---

## 2. Benchmark Trước/Sau (Phân biệt Số liệu Thực đo vs Mô phỏng Ngoại tuyến)

### 2.1. Số liệu thực đo LIVE từ Baseline Checkpoint 163 (`logs/runtime.json`, `execution-1/2.jsonl`)
- **Kết quả thực tế:** `163/192 COMMITTED` (`status: RUNNING`, dừng `BUDGET_TIME`), tổng `346.871 ms` (`Ex 1: 150.244 ms runtimeMs` dừng P4 tại `seq=71`; `Ex 2: 195.124 ms runtimeMs`).
- **Độ trễ thành phần thực đo:** `http_ohlc` TB = `374,6 ms`, `staging` (`setValues+flush+getValues`) TB = `563,0 ms`, `commit` (`setValues+flush+getValues`) TB = `612,1 ms`; khoảng hở `symbolMs` ngoài 3 pha trên là `366,6 ms` (`seq < 48`, không gọi `getLastRow`) và `541,9 ms` (`seq >= 48`, có gọi `getLastRow` → suy ra chi phí thực đo trung bình của `sh.getLastRow()` ≈ **`175,3 ms/lần`**).

### 2.2. Kết quả mô phỏng ngoại tuyến trên cùng chuỗi dữ liệu (`tests/pa1_benchmark_results.json`)
| Kịch bản & Hồ sơ giả định độ trễ | Baseline V3.2b (mô phỏng) | PA1 (mô phỏng) | Chênh lệch & Trạng thái 2 executions (`deadline=195s`) |
| :--- | :--- | :--- | :--- |
| **P4 `interruptAfterMs=150000`** — *Thận trọng* (`lastRow=150ms, propGet=70ms, digestPair=5ms`) | `164/192` (`BUDGET_TIME`) | **`180/192`** (`BUDGET_TIME`) | **+16 mã**, vẫn thiếu 12 mã |
| **P4 `interruptAfterMs=150000`** — *Thực nghiệm trung tâm* (`lastRow=175,4ms, propGet=85ms, digestPair=8ms`) | `164/192` (`BUDGET_TIME`) | **`184/192`** (`BUDGET_TIME`) | **+20 mã**, vẫn thiếu 8 mã |
| **P4 `interruptAfterMs=150000`** — *Lạc quan* (`lastRow=220ms, propGet=100ms, digestPair=12ms`) | `164/192` (`BUDGET_TIME`) | **`189/192`** (`BUDGET_TIME`) | **+25 mã**, vẫn thiếu 3 mã |
| **P4 `interruptSeq=57`** — *Thực nghiệm trung tâm* (Ex 2 phải gánh 135 mã trong 195s) | `151/192` (`BUDGET_TIME`) | **`165/192`** (`BUDGET_TIME`) | **+14 mã**, vẫn thiếu 27 mã |

---

## 3. Đánh giá khả năng đạt 192 mã & Khuyến nghị PA2
- **PA1 KHÔNG ĐỦ để đảm bảo `192/192 COMPLETE` trong 2 executions với kịch bản P4 và `deadline = 195 s`:** Riêng tổng 3 thành phần không đổi trong PA1 (`HTTP 374,6 ms + Staging flush/readback 563,0 ms + Commit flush/readback 612,1 ms`) đã là **`1.549,7 ms/mã`**, cộng `~250 ms` cho 3 RPC `PropertiesService` còn lại ≈ **`1.800 ms/mã`**, vượt ngưỡng tối đa `~1.400–1.560 ms/mã` cần thiết cho Execution 2 sau P4.
- **Khuyến nghị:** **Giữ lại PA1 làm nền tảng sạch**, đồng thời **CẦN TRIỂN KHAI PA2 (gom lô ghi/flush/readback theo cửa sổ liên tiếp `W = 16`)** để giảm 93,7% số lần `SpreadsheetApp.flush()` (`386 → ~26` lần), đưa chi phí về `~700–850 ms/mã`, hoàn tất an toàn `192/192` mã dưới P4 và mở đường mở rộng lên `~1.700` mã toàn thị trường.
