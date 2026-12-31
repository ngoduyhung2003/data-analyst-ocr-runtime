# BÁO CÁO KIỂM THỬ HỒI QUY & KIỂM THỬ ĐỐI KHÁNG (R06)

- **Trạng thái kiểm thử cô lập:** **`PASS_ISOLATED` (`19/19 PASS`)** (script `handoff_tests/test_financial_table_binder_r06.py`, log JSON `handoff_tests/r06_test_results.json`)
- **Loại dữ liệu kiểm thử:** **`SYNTHETIC_TOKEN_FIXTURE`** (tổng hợp).
- **Trạng thái OCR / trích xuất PDF CEO thật (`d1ad7df8...`):** **`NOT_RUN`** (tệp PDF CEO không có trong workspace; chưa chạy sandbox thực tế).

## 1. Tổng hợp kết quả `19/19 PASS_ISOLATED`

| Nhóm kiểm thử | Số ca | Kết quả | Nội dung xác minh |
|---|---:|---|---|
| Toàn vẹn nguồn & diff tối thiểu | 2 | **2/2 PASS** | `0` CRLF; chỉ 2 tệp đổi (`deploy/coordinate_binder.py`, `SHA256SUMS.txt`), 19 tệp giống byte-for-byte R05; `bash ci/verify_source_integrity.sh` đạt `20/20 PASS` |
| Hồi quy tương thích ngược R05 | 4 | **4/4 PASS** | Khuôn cứng CĐKT năm R05 (`CLOSE/OPEN/split`), trang synthetic non-BCTC (`HEADER_UNRESOLVED`), trùng mã số cùng trang (`DUPLICATE_CODE`), `load()` TSV level 5 |
| Khắc phục 6 lỗi tái hiện + 6 chỉ tiêu | 5 | **5/5 PASS** | Quý (`Số cuối quý`, 1 dòng `Mã số`, `TM`, `nghìn đồng`), Bán niên (tiêu đề ngày `30/06/2026`, không có cột TM, `Riêng`), KQKD 4 cột đa tầng (`Quý IV` + `Lũy kế` 2 dòng x `Năm nay/Năm trước`, số âm ngoặc đơn, dòng `công ty mẹ` không gây xung đột phạm vi), bảng xoay `90°/180°/270°`, nối trang 1->2 + trích đủ 6/6 chỉ tiêu chuẩn hóa VND |
| Kiểm thử đối kháng 7 nhóm lỗi | 8 | **8/8 PASS** | Đủ cả 7 nhóm bắt buộc (chi tiết bảng dưới); mọi ca đều fail-closed `NEEDS_REVIEW` và `0` xuất hiện `VERIFIED` |

## 2. Bằng chứng kiểm thử đối kháng 7 nhóm bắt buộc

| Nhóm đối kháng | Ca kiểm thử | Kết quả thực tế |
|---|---|---|
| 1. Nhầm cột | `ADV1_WRONG_COLUMN_STRADDLING_SPLIT_REJECTED` | Token lệch biên giao 2 cột -> `NEEDS_REVIEW` (`TOKEN_AMBIGUOUS_OR_LOW_CONF`) |
| 2. Nhầm kỳ | `ADV2A_WRONG_PERIOD_4COL_MISSING_PARENT_TIERS` & `ADV2B_REVERSED_PERIOD_DATES_BIND_TO_TRUE_ROLE` | 4 cột thiếu tầng cha -> `HEADER_AMBIGUOUS_PERIOD_TIERS`; cột ngày đảo ngược `01/01` trái / `31/12` phải -> `CLOSE` vẫn gán đúng cột `31/12` |
| 3. Nhầm đơn vị | `ADV3_WRONG_MISSING_CONFLICTING_NONVND_UNIT` | Thiếu đơn vị, xung đột `đồng` vs `triệu đồng` giữa 2 trang, hoặc `USD` -> đều `NEEDS_REVIEW`, `normalized_value_vnd=None` |
| 4. Nhầm phạm vi | `ADV4_WRONG_OR_MISSING_SCOPE_BLOCKED` | Thiếu phạm vi hoặc xung đột `Hợp nhất` vs `Riêng` -> `NEEDS_REVIEW` (`SCOPE_MISSING_SCOPE` / `SCOPE_CONFLICTING_SCOPE`) |
| 5. Thiếu tiêu đề | `ADV5_MISSING_HEADER_FAILS_CLOSED` | Trang 1 không có tiêu đề -> `NEEDS_REVIEW` (`HEADER_UNRESOLVED`) |
| 6. OCR sai chữ số | `ADV6_OCR_CORRUPTED_DIGIT_NO_ACCOUNTING_IDENTITY_REPAIR` | 9 chuỗi nhiễu (`1.2O4.567`, `1.23l.456`, `1.234.56`, `1.234,567`, `-`, ...) đều trả `None`; ô vốn CSH `6O0` giữ `NEEDS_REVIEW`, **không** tự sửa thành `600` từ `1.000 - 400` |
| 7. Nối trang / xoay thiếu chứng cứ | `ADV7_CONTINUATION_GAP_MISALIGN_WIDTH_AND_ROTATION_GUARDS` | Nhảy trang `1->3` (`CONTINUATION_PAGE_GAP`), lệch cột `Mã số` (`CONTINUATION_ALIGNMENT_INSUFFICIENT`), lệch khổ dọc->ngang (`CONTINUATION_PAGE_WIDTH_MISMATCH`), xoay thiếu `page_size` (`ROTATION_PAGE_SIZE_REQUIRED`), góc `45°` (`UNSUPPORTED_ROTATION`) -> đều `NEEDS_REVIEW` |
