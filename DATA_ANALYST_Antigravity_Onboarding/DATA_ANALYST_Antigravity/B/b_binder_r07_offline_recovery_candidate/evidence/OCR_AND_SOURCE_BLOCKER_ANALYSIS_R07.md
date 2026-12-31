# B BINDER R07 — PHÂN TÍCH ĐIỂM NGHẼN OCR & NGUỒN TÀI LIỆU CÒN LẠI

> **Phạm vi:** Tài liệu phát triển CEO Q3/2026 Riêng lẻ (9 tệp TSV đóng băng từ CI `50643366843`, PDF SHA-256 `d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601`).
> **Nguyên tắc:** Không nới ngưỡng `min_conf=70`, không dùng đẳng thức kế toán để sửa OCR, không suy diễn khoảng kỳ thiếu bằng tiêu đề quý, giữ nguyên 4 cải tiến `RES-DA03` (`DA03-F01`..`DA03-F04`), `VERIFIED = 0`.

## 1. Trạng thái 6 chỉ tiêu sau Binder R07

| # | Chỉ tiêu | Trạng thái R07 | Trang / Mã / Cột | Giá trị gốc & chuẩn hóa (VND) | Conf (%) | Phân loại điểm nghẽn |
|---|---|---|---|---|---|---|
| 1 | `TOTAL_ASSETS` | **PENDING** (`REPORTED`) | P3 / `280` / `CLOSE` | `7.088.010.821.550` -> `7088010821550` | `81.95` | Không còn điểm nghẽn Binder/OCR |
| 2 | `TOTAL_LIABILITIES` | **PENDING** (`REPORTED`) | P4 / `300` / `CLOSE` | `588.578.129.084` -> `588578129084` | `90.03` | Không còn điểm nghẽn Binder/OCR |
| 3 | `TOTAL_EQUITY` | **NEEDS_REVIEW** (`UNVERIFIED`) | P5 / `400` / `CLOSE` | Rejected candidate `6.499.432.692.466` (`normalized=None`) | **`33.39`** | **OCR_QUALITY_BLOCKER** (ô số tiền `< 70%`) |
| 4 | `NET_REVENUE` | **NEEDS_REVIEW** (`UNVERIFIED`) | P6 / `10` / `YTD_CURRENT` | `130.391.979.624` (`normalized=None`) | `73.63` | **SOURCE_METADATA_LIMIT (`DA03-F02`)** |
| 5 | `NET_PROFIT_AFTER_TAX` | **NEEDS_REVIEW** (`UNVERIFIED`) | P6 / `60` / `YTD_CURRENT` | Rejected candidate `96.693.692.989` (`normalized=None`) | **`36.07`** | **OCR_QUALITY_BLOCKER + SOURCE_METADATA_LIMIT (`DA03-F02`)** |
| 6 | `OPERATING_CASH_FLOW` | **NEEDS_REVIEW** (`UNVERIFIED`) | P7 / `20` / `YTD_CURRENT` | `(4.880.610.655)` (`normalized=None`) | `88.23` | **SOURCE_LABEL_QUALIFIED (`DA03-F03`) + OCR_HEADER_CONF (`DA03-F02`)** |

## 2. Chi tiết vùng OCR và nguyên nhân chính xác cho từng chỉ tiêu `NEEDS_REVIEW`

### A. `TOTAL_EQUITY` (Trang 5, Mã `400`, Cột `CLOSE`)
- **Lý do còn lại:** `["CELL_STATUS_TOKEN_AMBIGUOUS_OR_LOW_CONF", "VALUE_OR_UNIT_INVALID"]`.
- **Chứng cứ đã đạt sạch:** Trang 5 kế thừa header từ trang 4, kỳ `2026-09-30` kế thừa liên tục từ trang 2->3->4->5, phạm vi `SEPARATE` kế thừa từ trang bìa 1, đơn vị `VND`, nhãn `B. VON CHỦ SỞ HỮU (400=410+430)` (`min_conf=92.5%`), mã `400` (`conf=94.5%`).
- **Vùng OCR gây nghẽn chính xác:** `page_05_raw.tsv` (`2482x3509`), bbox `[1514, 1100, 312, 30]`, token `"6.499.432.692.466"`, **`conf = 33.39% < 70%`** (ô `OPEN` liền kề `[1874, 1100, 310, 30]` cũng có `conf = 33.4%`).
- **Nguyên nhân gốc & hướng xử lý đúng:** Dòng tiêu đề mục `B. VỐN CHỦ SỞ HỮU` được in **đậm (bold)** trên bản scan, làm Tesseract 5.5.5 `--psm 6` chấm confidence rất thấp (`33.4%`) cho cả 2 cột số in đậm dù đọc đúng chuỗi chữ số. **Không được hạ ngưỡng `min_conf` và không được dùng `440 - 300` để sửa OCR.** Cần xử lý ở tầng OCR/image preprocessing (ví dụ: crop-region re-OCR với adaptive binarization/upscale hoặc `--psm 7` whitelist số trên vùng ô bảng có đối chứng) ở nhiệm vụ OCR riêng nếu được phê duyệt.

### B. `NET_REVENUE` (Trang 6, Mã `10`, Cột `YTD_CURRENT`)
- **Lý do còn lại:** `["PERIOD_RANGE_MISSING"]` (chỉ duy nhất 1 lý do!).
- **Chứng cứ đã đạt sạch:** Header trang 6 (4 cột `QUARTER_CURRENT/PRIOR`, `YTD_CURRENT/PRIOR`), nhãn `3. Doanh thu thuần bán hàng và cung cấp dịch vụ` (`min_conf=95.8%`), mã `10` (`conf=96.1%`), ô `YTD_CURRENT` `[2496, 779, 274, 32]` = `"130.391.979.624"` (**`conf = 73.63% >= 70%`**), đơn vị `VND`, phạm vi `SEPARATE`.
- **Nguyên nhân gốc:** Bản thân PDF gốc trang 6 (KQKD `Mẫu số B 02a - DN`) chỉ in tiêu đề **`Quy 3 Nam 2026`** (`page_06_raw.tsv`, `y=435`, `min_conf=86.0%`), **KHÔNG in tường minh** dòng `"Từ ngày 01/01/2026 đến ngày 30/09/2026"` trên trang KQKD. Theo quy tắc **`DA03-F02`** (`test_15_quarter_title_only`, `test_19_no_cross_statement_period_inheritance`), Binder không được tự suy diễn ngày đầu năm tài chính từ tiêu đề quý và không được mượn khoảng ngày từ báo cáo khác (LCTT trang 7). Đây là **ranh giới nguồn tài liệu** đúng thiết kế fail-closed.

### C. `NET_PROFIT_AFTER_TAX` (Trang 6, Mã `60`, Cột `YTD_CURRENT`)
- **Lý do còn lại:** `["CELL_STATUS_TOKEN_AMBIGUOUS_OR_LOW_CONF", "PERIOD_RANGE_MISSING", "VALUE_OR_UNIT_INVALID"]`.
- **Vùng OCR gây nghẽn chính xác:** `page_06_raw.tsv` (`3509x2482`, đã xoay ngang), bbox `[2508, 1737, 256, 33]`, token `"96.693.692.989"`, **`conf = 36.07% < 70%`** (ô `YTD_PRIOR` `[2841, 1742, 271, 32]` cũng có `conf = 36.1%`; lưu ý ô `QUARTER_CURRENT` `[1849, 1729, 253, 32]` `"32.099.297.678"` có `conf = 91.9%`).
- **Nguyên nhân gốc:** Dòng `18. Lợi nhuận sau thuế thu nhập doanh nghiệp` in đậm trên nền scan ngang + thiếu khoảng ngày tường minh trên trang 6 (`DA03-F02`). Không hạ ngưỡng `min_conf`.

### D. `OPERATING_CASH_FLOW` (Trang 7, Mã `20`, Cột `YTD_CURRENT`)
- **Lý do còn lại:** `["SEMANTIC_LABEL_REVIEW_REQUIRED", "PERIOD_HEADER_EVIDENCE_INSUFFICIENT"]`.
- **Chứng cứ đã đạt:** Header trang 7 (`Mã`+`$0`, `Nam nay / Nam trước`), khoảng ngày tường minh `Kỳ kế toán từ ngày 01/01/2026 đến ngày 30/09/2026` (`min_conf=83.9%`), đơn vị `VND`, phạm vi `SEPARATE`, mã `20` (`conf=96.9%`), ô `YTD_CURRENT` `[1657, 1630, 255, 37]` = `"(4.880.610.655)"` (`conf = 88.23% >= 70%`).
- **Hai điểm nghẽn thật sự (đều đúng thiết kế fail-closed):**
  1. **`DA03-F03` (`SEMANTIC_LABEL_REVIEW_REQUIRED`):** Chính bản PDF gốc CEO in dòng mã `20` tại `page_07_raw.tsv` (`y=1623..1684`) với nhãn: `"Luu chuyén tiền thuần từ hoạt động kinh doanh trước"` + dòng tiếp theo `"thay đối vốn lưu động"` (`adjacent_label_tokens`, `conf >= 92%`). Theo `DA03-F03`, bất kỳ dòng CF20 nào mang cụm định tính `"trước thay đổi vốn lưu động"` đều **bắt buộc** giữ `NEEDS_REVIEW` để tránh nhầm lẫn giữa chỉ tiêu trước và sau thay đổi vốn lưu động.
  2. **`DA03-F02` (`PERIOD_HEADER_EVIDENCE_INSUFFICIENT`):** Token tiêu đề cột cha `"Livy"` (OCR nhiễu của `"Lũy"`) tại `page_07_raw.tsv` bbox `[1602, 687, 67, 36]` chỉ có **`conf = 21.2% < 70%`** (dù phần hậu tố `"kế từ đầu năm đến cuối quý này"` đạt `96.4%..97.0%`). Giữ nguyên nguyên tắc không bỏ qua token thấp tin cậy của tiêu đề cha.

## 3. Phân biệt tài liệu phát triển và khả năng tổng quát

- Kết quả `2/6 PENDING` và `6/6` trang bảng tài chính được gắn kết ở trên chỉ là bằng chứng **trên tài liệu phát triển** (`CEO Q3/2026 Riêng lẻ`, 9 TSV đóng băng từ CI `50643366843`).
- Tuy toàn bộ cơ chế R07 (tách khối tiêu đề 2 cột, bù nghiêng scan cứng giới hạn `|m| <= 0.03`, xác nhận tiêu đề đa tín hiệu có đối chứng thân bảng, tách trang thuyết minh B09a, kế thừa phạm vi toàn tài liệu không mâu thuẫn, kiểm định độc lập từng ô) đều tổng quát và **không hardcode bất kỳ mã chứng khoán, số trang, tọa độ hay số liệu nào**, khả năng tổng quát thực sự chỉ được xác nhận khi chạy trên tập BCTC độc lập chưa nhìn thấy thuộc nhiều doanh nghiệp, chế độ kế toán (TT200/TT99), cấu trúc cột và chất lượng scan khác nhau.
