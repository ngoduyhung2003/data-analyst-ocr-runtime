# PHƯƠNG ÁN TÍCH HỢP R05 / R03 VÀ ROLLBACK — R16

## 1. Phạm vi tích hợp đề xuất (Không thay đổi kiến trúc OCR R05)

R16 không yêu cầu thay đổi base image Alpine, Tesseract 5.5.5 static, PDFium, Security Gate (0 HIGH / 0 CRITICAL) hay bất kỳ dependency mới nào trong R05 (`numpy` và stdlib Python đã có sẵn).

### Các tệp cần cập nhật khi Master Supervisor phê duyệt đợt tích hợp kế tiếp
1. **OCR Runtime R05 (`deploy/coordinate_binder.py`):**
   - Thay thế bằng `B/b_generalized_extraction_r16_candidate/deploy/coordinate_binder.py` (kế thừa đầy đủ R08 + R14 standalone VND + R16 `QUOTE_NONE`, `RIGHT_ALIGNED_CLUSTER_VALLEY`, `excluded_border_tokens`, `/HN` consolidated profile).
2. **Bổ sung module tổng quát (`deploy/generalized_table.py`, `deploy/merge_extraction.py`, `deploy/replay_region.py`):**
   - Đặt song song cạnh `coordinate_binder.py` làm tầng fallback fail-closed thống nhất cho cả bảng có đường kẻ (`PIXEL_GRID` / `TSV_BORDERED_CLUSTER`) và không đường kẻ (`TSV_BORDERLESS_CLUSTER`).
   - Khi chạy bên trong container R05 (có sẵn `pypdfium2` + `PIL` + `tesseract` 5.5.5), `generalized_table.py` tự động kích hoạt chế độ crop OCR có giới hạn ngân sách (`max_calls`) và kiểm chứng `crop_sha256` ở cấp pixel; khi chạy offline thuần TSV không có `pypdfium2`/`scipy`, tự động dùng chế độ thuần TSV đã xác minh.
3. **Cầu nối R03 (`src/real_doc_sandbox_adapter.py` & `src/ocr_evidence.py`):**
   - Áp dụng bản vá 2 dòng `diffs/r03_tsv_quote_none_recommended.diff` (`quoting=csv.QUOTE_NONE` cho `csv.DictReader`) để ngăn lỗi nuốt dòng TSV khi Tesseract xuất token bắt đầu bằng dấu `"`.
   - **Lưu ý quan trọng về tương thích `region_replay.py`:** `r03_bridge/src/region_replay.py` dòng 46 kiểm tra `receipt["binder_sha256"] == region.sha(binder.__file__)`. Do đó, khi nâng `deploy/coordinate_binder.py` từ R08 (`ea473bee...`) lên R16 trong R03, cần cập nhật rõ một trong hai hướng được Supervisor duyệt:
     - *(Khuyến nghị)* Tách biệt kiểm định hash của `region_ocr_input.zip` (gắn với `input_page_tsv_sha256` & `crop_sha256`) khỏi `binder_sha256` của bản binder đang chạy, HOẶC
     - Chạy lại 1 lượt tái chứng nhận `region_ocr_input.zip` cho CEO trên R16 trong sandbox.

## 2. Một lượt thực thi sandbox R05 đề xuất tiếp theo (nếu được Owner phê duyệt)

Chỉ chạy sau khi Master Supervisor chốt chính sách cho 2 câu hỏi `DA03`:
- **Câu hỏi 1 (`DA03-F01`):** Doanh nghiệp in `B01a-DN/HN` hoặc không in `Thông tư 99/2025/TT-BTC` trên trang CĐKT (KDC, GMD) — có cho phép đọc trang Thuyết minh "Cơ sở lập BCTC / Chế độ kế toán áp dụng" (có chứng cứ token `99/2025/TT-BTC`, `conf >= 70`) để làm bằng chứng chế độ kế toán của cùng tài liệu không?
- **Câu hỏi 2 (`DA03-F02`):** Doanh nghiệp chỉ in `Quý 3 năm 2026` + `Lũy kế từ đầu năm đến cuối kỳ này` trên KQKD/LCTT (GMD) — có cho phép đọc trang Thuyết minh "Kỳ kế toán năm" (khai báo tường minh `từ ngày 01/01 đến ngày 31/12`) làm bằng chứng ngày bắt đầu năm tài chính không?

Nếu chạy 1 lượt sandbox R05 (0 USD, 1 CI run, không sửa `main`):
- Re-OCR 3 vùng mục tiêu trên GMD (`P5` nhãn `300`, `P7` tiêu đề `YTD`, `P7` ô số `60` `1,627.238.759.397`) — tối đa 3 crop calls.
- Chạy kiểm thử lạnh trên 1 tài liệu độc lập chưa từng dùng để phát triển (`FPT` hoặc `HPG`, tối đa 9 trang OCR) để đo độ tổng quát hóa thực tế ngoài tập CEO/KDC/GMD.

## 3. Hướng dẫn Rollback

Toàn bộ R16 được triển khai hoàn toàn trên thư mục cô lập `B/b_generalized_extraction_r16_candidate/` và gói nén `DATA_ANALYST_B_GENERALIZED_EXTRACTION_R16_CANDIDATE.zip`. Không có tệp baseline, nhánh Git, CI workflow hay production nào bị sửa đổi.

- **Rollback cục bộ:** Xóa `B/b_generalized_extraction_r16_candidate/` và `DATA_ANALYST_B_GENERALIZED_EXTRACTION_R16_CANDIDATE.zip`.
- **Rollback sau khi tích hợp (nếu có trong tương lai):** Khôi phục `deploy/coordinate_binder.py` về đúng bản R14 (`SHA-256: 9b5c6fafd4ef8e5d28839b3baac3b9db3f55b5ebb3bcabdbd135c2891601ea5a`) hoặc R08 (`ea473beeb964e2649da4715951b08d36ea31b7097142239daaef101016a5270d`) và gỡ `deploy/generalized_table.py`, `deploy/merge_extraction.py`, `deploy/replay_region.py`.
