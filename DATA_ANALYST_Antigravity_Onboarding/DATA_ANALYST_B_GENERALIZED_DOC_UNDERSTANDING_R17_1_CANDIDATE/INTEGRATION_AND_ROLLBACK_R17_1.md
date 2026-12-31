# R17.1 Evidence Reconciliation & Targeted Recovery — Báo cáo Tích hợp & Rollback

> **Phạm vi nghiệm thu:** `LOCAL_DEVELOPMENT_RUNTIME` / `PASS_ISOLATED` (chỉ kiểm thử ngoại tuyến trên Windows cục bộ cô lập `B/local_dev_ocr_env`, Tesseract `v5.4.0.20240606`, `pypdfium2 5.15.2`, `Pillow 13.0.0`). **KHÔNG** phải `R05_WOLFI_SANDBOX`, `r05_wolfi_attested = false`, `VERIFIED = 0`. R05 Wolfi `Tesseract 5.5.5` không khả dụng cục bộ trên máy Windows (không có Docker).

## 1. Đối soát Chứng cứ R17 (Task 1)

1. **Mâu thuẫn số trang tái sử dụng (`9` vs `12`) và trang OCR mới (`6` vs `3`):**
   - `budget_and_runtime_ledger.json` thống kê toàn nhiệm vụ: `9` trang gốc tiền-R17 (`[1..9]` từ `B/local_fpt_acceptance_evidence`) + `6` trang mới hợp lệ (`[10..15]`) + `1` lượt thử bị validator chặn ở p10 (`OCR_RAW_ONLY_CONTRACT_VIOLATION`, không ghi tệp) = **`7/9`** lượt OCR toàn trang.
   - `discovery_report.json` của R17 chỉ phản ánh **đầu vào cục bộ của Pass 2 (`task-1449`)**, vốn nạp `9` trang gốc `[1..9]` + `3` trang đã OCR ở Pass 1 (`task-1423`, `[10..12]`) = `12` trang nạp sẵn, rồi dò thêm `3` trang `[13..15]`.
   - **Đã khắc phục:** `discovery_report.json` trong gói R17.1 ghi rõ bảng ranh giới thực thi theo mốc thời gian + mã tác vụ, khớp 100% với `budget_and_runtime_ledger.json` (`9` tiền-R17 + `3` Pass 1 + `3` Pass 2 + `1` aborted = `7/9`).
2. **Mâu thuẫn `regime_declared = false` vs `99/2025/TT-BTC` trang 15:**
   - **Xác nhận:** Là **stale intermediate metadata** (không phải lỗi tích hợp của `page_discovery.py`). Pass 2 ghi `discovery_report.json` lúc `09:34:07+07:00` **trước** khi bản vá `_CONSOLIDATION_COMPANION_CIRCULARS` (`202/2014/TT-BTC`, `43/2026/TT-BTC`) được áp lúc `09:35:09+07:00`.
   - **Chứng minh trực tiếp (0 lượt OCR mới):** Chạy `page_discovery.discover_document_pages(..., max_new_full_pages=0)` trên 15 trang hiện có trả về `regime_declared = True` (`99/2025/tt-btc`), `fy_declared = True`, `stop_reason = "ALL_SECTIONS_AND_NOTES_EVIDENCE_FOUND"`.
   - **Sửa mã nguồn:** `run_r17_local_acceptance.py` luôn đồng bộ `discovery_report` với kết quả `notes_accounting_evidence` và `budget_and_runtime_ledger` cuối cùng.
3. **Toàn vẹn hash & kế thừa `scope`/`unit` trên 15/15 trang:**
   - `15/15` trang khớp `pdf_sha256` (`e32a7edba4e40fd08af58587abaf8b95c9c7b70cd120c14e5f33b6153b1c9e14`) và `tsv_sha256`.
   - Trang `1` (`DISCLOSURE_LETTER`), `8–9` (`EXPLANATORY_REPORT`, gồm `MILLION_VND` trang 8), `12–15` (`FINANCIAL_NOTES`) bị cô lập khỏi metadata bảng chính; trang `5` kế thừa `VND` từ trang `4` (CĐKT); trang `11` kế thừa `VND` từ trang `10` (LCTT); bảng chi tiết lưu tại `evidence/RECONCILIATION_AND_TARGETED_RECOVERY_REPORT.json`.

## 2. Kết quả Phục hồi OCR Có mục tiêu (Task 2 — `6/6` lượt bổ sung)

- **`OPERATING_CASH_FLOW` (`p10`, mã `20` — 2/6 lượt):**
  - Trước R17.1: `NEEDS_REVIEW` (`INDICATOR_NOT_FOUND`, nhãn bị vỡ `TC TY tery nua iY...`, `conf=8.98`).
  - Sau R17.1: Nhãn 2 dòng phục hồi với đồng thuận từ 2/2 (`up2`: `'Lưu chuyển tiền thuần từ/(sử dụng vào) hoạt động kinh doanh'` `min_conf=80.75`; `auto3`: `'Lưu chuyển tiền thuần từ/(sử dụng vào} hoạt động kinh doanh'` `min_conf=81.10`); bind sạch dòng `20`, cột `CURRENT (30/09/2026)`, giá trị **`951.977.889.614` (`conf=94.92`)**, `VND`, `CONSOLIDATED`. Tuy nhiên vẫn giữ **`NEEDS_REVIEW` (`PERIOD_SOURCE_UNRESOLVED`)** vì 2 từ `'đến'` (`id=45`) và `'ngày'` (`id=46`) trong tiêu đề đầu trang 10 có `conf = 0.0 < 70` — tuyệt đối không hạ `min_conf = 70` hay bỏ qua cổng DA03-F02.
- **`TOTAL_LIABILITIES` (`p5`, mã `300` — 2/6 lượt):**
  - Ảnh gốc in `31.290.111.378.462`, nhưng Tesseract 5.4.0 đọc toàn trang thành `31,280.111.378.462` (`conf=79.80`), còn OCR vùng đọc `21,.290.111.378.462` (`up2`, `conf=0.95`) và `217 ,.290.111.378.462` (`auto3`, `conf=33.74`) -> xung đột chuỗi chữ số & conf quá thấp (`NUMERIC_DIGIT_SEQUENCE_CONFLICT_WITH_RAW`), nhãn cũng kẹt `NOPHAITRA` -> **`NEEDS_REVIEW` (giới hạn nội tại Tesseract 5.4.0)**.
- **`NET_PROFIT_AFTER_TAX` (`p7`, dòng 18 — 2/6 lượt chỉ đọc chẩn đoán):**
  - Ảnh gốc in `60`, nhưng Tesseract 5.4.0 đọc toàn trang `69` (`conf=81.11`) và OCR vùng chẩn đoán vẫn đọc `69` (`up2=89.43`) / `59` (`auto3=67.93`). Không bao giờ ghi đè mã high-conf `69 → 60` -> **`NEEDS_REVIEW` (giới hạn nội tại Tesseract 5.4.0)**.

## 3. Rollback

Baseline `B/b_integrated_acceptance_r01_ci_repo` (`f35ce2227c380c1411ee41fcec823ea46fdc77d7`), evidence R01 (`B/local_fpt_acceptance_evidence`, `25/25 PASS`), ZIP R17 (`e10f4787...`) và `WORKSPACE_SHA256SUMS.txt` (`64/64 PASS`) **không bị thay đổi**. Hoàn nguyên hoàn toàn bằng lệnh:

```powershell
Remove-Item -Recurse -Force "B\r17_1_targeted_recovery_evidence","B\r17_1_reconciled_evidence"
Remove-Item -Force "DATA_ANALYST_B_GENERALIZED_DOC_UNDERSTANDING_R17_1_CANDIDATE.zip"
```
