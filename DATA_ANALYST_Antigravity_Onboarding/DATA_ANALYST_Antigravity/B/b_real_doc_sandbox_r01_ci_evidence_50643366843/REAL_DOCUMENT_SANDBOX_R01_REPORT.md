# BÁO CÁO NGHIỆM THU — B REAL DOCUMENT SANDBOX R01 (CEO Q3/2026)

- **Ngày thực thi:** `2026-12-20`
- **Trạng thái tổng thể:** **`PARTIAL`** (phạm vi `REAL_DOCUMENT_SANDBOX R01`):
  - **Hạ tầng, Security Gate, Runtime, Truy xuất PDF & OCR thật (9 trang / 3 batch):** **`PASS_SANDBOX`** (`0 HIGH / 0 CRITICAL`, `46/46` Security Tests, `30/30` Synthetic HTTP, `M4 PASS_PROBE_SCOPE_ONLY`, `SECRET_SCAN_RECEIPT: CLEAN`, `0` tệp `.pdf` trong evidence).
  - **Trích xuất 6 chỉ tiêu tài chính bởi Binder R06 trên OCR thật:** **`PARTIAL` (`0/6 PENDING`, `6/6 NEEDS_REVIEW`, `0 VERIFIED`)** — cơ chế fail-closed hoạt động đúng (không bịa số, không tự sửa OCR, không nâng `VERIFIED`), đồng thời bộc lộ chính xác các dạng nhiễu OCR tiêu đề thật trên BCTC mẫu `Thông tư 99/2025/TT-BTC`.
- **Định danh thực thi:**
  - Repository: `ngoduyhung2003/data-analyst-ocr-runtime`
  - Nhánh thử nghiệm: `b-real-doc-sandbox-r01` (xuất phát từ R05 `f143dbfdab83692f151e6505945af4ae7e79700d`; `main` giữ nguyên `e088397597e6f316a4142fa8e84483b9429c065c`, chưa deploy Render)
  - Commit: `e14a6d61bf1a491087d99b31a95e83994af79696`
  - CI Run ID: **`50643366843`** (Job `156268372067`, `conclusion: success`, `6m40s`, `billable.UBUNTU.total_ms = 0`, **`0 USD`**, **1/1 CI run**, **0 retry**, **1/1 GET HNX**)
  - Image Config ID: `sha256:3b2a4421f35626482d2bbb8f9b4a4d3146d0dc7f40c0411ff9e6547c5db8f26a` (`141,934,185` B, `User=10001`, `wolfi 20230201`)

---

## 1. Kết quả đo 7 chỉ số bắt buộc (cố định từ raw evidence CI `50643366843`)

| # | Chỉ số đo | Trạng thái | Giá trị thực tế ghi nhận |
|---|---|---|---|
| 1 | `DOCUMENT_ACCESS` | **`PASS_SANDBOX`** | 1 GET duy nhất từ `https://owa.hnx.vn/ftp///cims/2026/10_W5/000000017000816_BCTC_cong_ty_me_Q3.2026_VI_signed.pdf` -> khớp tuyệt đối `7,868,701` byte & SHA-256 `d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601`, `30` trang; PDF tạm đã xóa trước đóng gói (`0` `.pdf` trong artifact) |
| 2 | `OCR_EXECUTION` | **`PASS_SANDBOX`** | Đúng **`9` trang / `3` batch** (trang `1..9`, không OCR 30 trang). Trang 1–5 & 7–9 giữ `pixel_orientation_correction_ccw_deg=0`, `binder_coordinate_rotation_deg=0` (chặn double rotation dù PDF `/Rotate=270`). **Trang 6 (bảng KQKD xoay ngang)** tự động phát hiện & xoay `270° CCW` thành công, đọc rõ toàn bộ bảng 4 cột |
| 3 | `HEADER_RECOGNITION` | **`PARTIAL`** | `1` trang giải mã tiêu đề tường minh (Trang 4 `BALANCE_SHEET`: `CLOSE/OPEN`), `1` trang nối tiếp thành công (Trang 5 kế thừa Trang 4), `7` trang `NEEDS_REVIEW` (Trang 1 bìa, Trang 8–9 Thuyết minh là đúng kỳ vọng; Trang 2–3 CĐKT, Trang 6 KQKD, Trang 7 LCTT bị chặn bởi lỗi OCR tiêu đề thật) |
| 4 | `TABLE_BINDING` | **`PARTIAL`** | Phát hiện đủ 3 báo cáo (`BALANCE_SHEET` trang 2–5, `INCOME_STATEMENT` trang 6, `CASH_FLOW` trang 7), `document_scopes_observed=["SEPARATE"]`, `document_units_observed=["VND"]`; tổng `46` dòng được bind (`10` `PENDING`, `36` `NEEDS_REVIEW`) trên Trang 4–5 |
| 5 | `FINANCIAL_EXTRACTION` | **`PARTIAL` (`0/6 PENDING`)** | `0/6 PENDING`, `6/6 NEEDS_REVIEW`, `0 VERIFIED` (chi tiết từng chỉ tiêu ở Mục 2) |
| 6 | `EVIDENCE_COMPLETENESS` | **`PASS_SANDBOX`** | `9/9` raw TSV + `9/9` page meta + `binder_r06_document_output.json` + `six_indicators_report.json` + `sandbox_metrics_summary.json`; `EVIDENCE_SHA256SUMS.txt` `53/53 PASS`; `SECRET_SCAN_RECEIPT.json` `CLEAN` (`50/50` tệp, `3,713,115` B); `zero_verified_confirmed=true` |
| 7 | `RUNTIME_AND_MEMORY` | **`PASS_SANDBOX`** | Tổng thời gian sandbox `41.112s` (tổng Tesseract `27.459s`), `max_page_self_vmhwm_kib = 105,940 KiB` (~103,5 MiB), `max_tesseract_vmhwm_kib = 151,648 KiB` (~148,1 MiB), `adapter_peak_vmhwm_kib = 127,664 KiB` (~124,7 MiB) — sâu dưới trần `512 MiB` |

---

## 2. Kết quả từng chỉ tiêu trong 6 chỉ tiêu tài chính (đã cố định trước mọi đối chứng)

| Chỉ tiêu | Trạng thái | Provenance Tier | Trang / Dòng / Giá trị thô OCR | Lý do `NEEDS_REVIEW` thực tế |
|---|---|---|---|---|
| `TOTAL_ASSETS` (270) | `NEEDS_REVIEW` | `UNVERIFIED` | Chưa bind (nằm ở phần CĐKT Trang 2–3) | `INDICATOR_NOT_FOUND` (Trang 2 OCR dính chữ `'SÓCUÓIQUÝ'` / `'ĐÀẦUNĂM'` -> `HEADER_UNRESOLVED`, chặn nối tiếp sang Trang 3) |
| `TOTAL_LIABILITIES` (300) | `NEEDS_REVIEW` | `UNVERIFIED` | Trang 4, mã `300`, `raw_value="588.578.129.084"` (`conf=90.03%`, `unit=VND`) | `ROW_STATUS_NEEDS_REVIEW` (ô cột `OPEN` cùng dòng chưa đạt), `SCOPE_MISSING_SCOPE` (phạm vi `RIÊNG` chỉ ghi trên trang bìa 1, chưa kế thừa từ bìa sang Trang 4) |
| `TOTAL_EQUITY` (400) | `NEEDS_REVIEW` | `UNVERIFIED` | Trang 5 (nối tiếp từ Trang 4), mã `400`, `row_label="B. VON CHỦ SỞ HỮU (400=410+430)"` | `ROW_STATUS_NEEDS_REVIEW`, `CELL_STATUS_TOKEN_AMBIGUOUS_OR_LOW_CONF` (lệch nhẹ biên/độ nghiêng scan ~0.5°), `SCOPE_MISSING_SCOPE` |
| `NET_REVENUE` (10) | `NEEDS_REVIEW` | `UNVERIFIED` | Chưa bind (Trang 6 KQKD) | `INDICATOR_NOT_FOUND` (Trang 6 đã xoay đúng 270° CCW và đọc rõ số, nhưng OCR tiêu đề `'Lũy'` -> `'Lay'` và `'Mã số'` -> `'Misi'`) |
| `NET_PROFIT_AFTER_TAX` (60) | `NEEDS_REVIEW` | `UNVERIFIED` | Chưa bind (Trang 6 KQKD) | `INDICATOR_NOT_FOUND` (cùng nguyên nhân tiêu đề Trang 6 ở trên) |
| `OPERATING_CASH_FLOW` (20) | `NEEDS_REVIEW` | `UNVERIFIED` | Chưa bind (Trang 7 LCTT) | `INDICATOR_NOT_FOUND` (Trang 7 đã đọc rõ `'Nam nay'` / `'Nam trước'`, nhưng OCR `'Mã số'` -> `'Mã'` + `'$0'` -> `HEADER_CODE_ANCHOR_MISSING`) |

---

## 3. Chẩn đoán kỹ thuật (không tự mở R07 hay chạy thêm CI)

Lượt chạy thực tế trên PDF CEO (`Thông tư 99/2025/TT-BTC`, `Mẫu B 01a/02a/03a-DN`) xác nhận:
1. **OCR Runtime R05 (Wolfi + Tesseract 5.5.5 + PDFium 5.15.2) hoạt động xuất sắc trên BCTC scan thật:** tốc độ ~`3s/trang`, đỉnh RAM ~`148 MiB`, xử lý đúng `rotation=270` không double-rotation, và tự động xoay thành công bảng KQKD ngang ở Trang 6.
2. **Toàn bộ 3 BCTC chính (CĐKT, KQKD, LCTT) nằm trọn trong Trang 2–7** (nằm gọn trong ngân sách `<= 9` trang).
3. **4 điểm hở cụ thể trên lớp Binder R06 cần đánh giá cho bước tiếp theo (chưa sửa trong lượt này):**
   - Dính từ tiêu đề OCR không khoảng trắng (`SÓCUÓIQUÝ`, `ĐÀẦUNĂM`, `Mãsố`) trên Trang 2.
   - Biến thể OCR nhẹ ở tiêu đề cột/mã (`Lũy` -> `Lay`/`Livy` kèm `kế từ đầu năm đến cuối quý này`, `Mã số` -> `Misi` hoặc `Mã` + `$0`) trên Trang 6–7.
   - Kế thừa phạm vi (`SEPARATE` / `CONSOLIDATED`) từ trang bìa (Trang 1) khi tài liệu chỉ khai báo 1 phạm vi duy nhất không xung đột.
   - Nới/tính biên cột theo phương sai độ nghiêng scan nhỏ (~0.5° trên trang dọc) và không đánh fail cả ô `CLOSE` sạch (`conf=90.03%`) chỉ vì ô `OPEN` cạnh đó bị mờ nếu người gọi kiểm tra từng ô độc lập.

## 4. Trạng thái Rollback
- Nhánh `main` vẫn nguyên vẹn tại `e088397597e6f316a4142fa8e84483b9429c065c`.
- Nhánh `r05-wolfi-recovery-candidate` vẫn nguyên vẹn tại `f143dbfdab83692f151e6505945af4ae7e79700d`.
- Nhánh thử nghiệm `b-real-doc-sandbox-r01` (`e14a6d61...`) hoàn toàn cô lập, không merge, không deploy Render.
