# DATA ANALYST — B BINDER R07 OFFLINE EVIDENCE RECOVERY CANDIDATE

- **Giai đoạn:** Master Timeline V2.0 — Giai đoạn 3, Luồng B, EXTRACTION.
- **Schema Binder R07:** `b-financial-table-binder-r07-da03-v1`
- **Tệp nguồn ứng viên:** `deploy/coordinate_binder.py` (SHA-256: `691421669e069af6cccca1fb9615c788bc2b2b4992b4f0268934050ba914f8f1`)
- **Nền tảng bắt buộc đã xác minh:**
  - `RES_DA03_R06_VALIDATION_PATCH_R01.zip` (SHA-256: `6ba20dcc5569ce95d23f2b162f1999b5b196651e76a61a4d2682577509086e0e`) -> `deploy/coordinate_binder.py` SHA-256 `57064393317d2a14f93d7cfee503b18b47fdd05e95b63f50454f370a4279ee49` (EXACT MATCH).
  - `DATA_ANALYST_B_FINANCIAL_TABLE_BINDER_R06_CANDIDATE.zip` (SHA-256: `636bdb6338ef367e0e3df7ab39493ddf72c2d39f52d28f65aa7f03605000b267`) -> `deploy/coordinate_binder.py` SHA-256 `fea90bebc2d727d149ab947e9944a1e286566cea9bd9db1be792436df7af9b3c` (EXACT MATCH).
  - `DATA_ANALYST_B_REAL_DOCUMENT_SANDBOX_R01_EVIDENCE.zip` (SHA-256: `893e34c11664415fdf50beef6d68cc947265a847e7de2858ecf45a3cb8678e93`, 9/9 `tsv_sha256` khớp CI `50643366843`).

## 1. Bảo toàn 4 cải tiến RES-DA03
- `DA03-F01` (Asset form+regime profile `b01-dn/200/2014` -> `270`, `b01a-dn/99/2025` -> `280`): **ĐÃ BẢO TOÀN** (`test_da03_patch.py` 30/30 PASS).
- `DA03-F02` (Yêu cầu nguồn ngày/khoảng kỳ tường minh, không suy diễn từ tiêu đề quý, không kế thừa xuyên loại báo cáo, kiểm tin cậy token tiêu đề): **ĐÃ BẢO TOÀN**.
- `DA03-F03` (Chặn nhãn CF20 định tính `"trước thay đổi vốn lưu động"` và kiểm `adjacent_label_tokens`): **ĐÃ BẢO TOÀN**.
- `DA03-F04` (Không nhầm tiêu đề cha lũy kế thành cột số dư, kiểm tương thích họ báo cáo, yêu cầu `"lũy kế từ đầu năm"`): **ĐÃ BẢO TOÀN**.

## 2. Năm nhóm nguyên nhân đã xử lý trong R07
1. **Tiêu đề OCR dính chữ/nhiễu đa tín hiệu:** Tách riêng chuẩn hóa có dấu vết (`header_normalizations`) khỏi raw token/bbox/conf (`VN_MERGED_LEAF_EXACT_CONCAT`, `VN_MERGED_LEAF_OCR_DOUBLE_VOWEL`, `MULTI_SIGNAL_SINGLE_MASO_OCR`, `MULTI_SIGNAL_STACKED_MA_SO_OCR`, `VN_YTD_PARENT_EXACT_SUFFIX_OCR_PREFIX`). Mọi chuẩn hóa đều yêu cầu đối chứng cấu trúc nhiều tín hiệu từ các dòng mã chỉ tiêu và ô số bên dưới; không bao giờ chấp nhận bằng fuzzy đơn lẻ.
2. **Kế thừa phạm vi toàn tài liệu:** Kế thừa phạm vi không mâu thuẫn (`SEPARATE`/`CONSOLIDATED`) có `min_conf >= 70` từ trang bìa/toàn tài liệu (`scope_source="DOCUMENT_LEVEL_INHERITED"`), chặn fail-closed nếu thiếu, mâu thuẫn hoặc độ tin cậy thấp.
3. **Liên kết kỳ, ngày báo cáo, khối 2 cột và bảng tiếp nối:** Phân đoạn khối ngang trong vùng tiêu đề để tách `Mẫu số` / `Thông tư` khỏi tên/địa chỉ công ty; kế thừa bổ sung các trường kỳ/ngày tương thích qua trang tiếp nối liền kề cùng loại báo cáo (kể cả trang tiếp nối lặp tiêu đề `(tiếp theo)`), đồng thời bù nghiêng scan phẳng có giới hạn cứng (`|m| <= 0.03`) chỉ trong gom dòng mà không sửa `raw_bbox`/`norm_bbox`.
4. **Kiểm định độc lập từng ô tài chính:** Đánh giá độc lập ô mục tiêu (`CLOSE`/`YTD_CURRENT`) không bị ô cột bên cạnh (`OPEN`/`PRIOR`) thấp tin cậy làm hỏng, trong khi vẫn giữ chặt trạng thái hàng (`row_status`), chặn lỗi neo mã chỉ tiêu (`ROW_ANCHOR_AMBIGUOUS_OR_LOW_CONF`), chặn trùng mã (`DUPLICATE_CODE`), và không hạ ngưỡng `min_conf = 70`.
5. **Tách biệt trang Thuyết minh BCTC (`NOTES`):** Nhận diện `BẢN THUYẾT MINH BÁO CÁO TÀI CHÍNH` / `Mẫu số B 09a - DN` (không nhầm mục lục trang bìa) để ngăn văn xuôi thuyết minh gây sai loại báo cáo, sai phạm vi hoặc sai đơn vị.

## 3. Kết quả kiểm thử cô lập (`PASS_ISOLATED`)
- `tests/test_da03_patch.py`: **30/30 PASS**
- `tests/regression_r06_port.py`: **17/17 PASS**
- `tests/test_r07_recovery.py`: **22/22 PASS**
- `test_sandbox_adapter_r01.py` (tương thích schema Sandbox Adapter R01): **5/5 PASS**
- **Tổng kiểm thử tự động:** **74/74 PASS_ISOLATED**, `VERIFIED = 0`.

## 4. Kết quả Before/After trên 9 TSV thật (tài liệu phát triển CEO Q3/2026)
- **Gắn kết trang bảng tài chính:** `2/6` (R06 & RES-DA03) -> **`6/6` (R07)** (P2, P3, P4, P5, P6, P7; P8 & P9 tách sạch thành `NOTES`).
- **Số dòng gắn kết:** `36` -> **`152`**.
- **Chỉ tiêu `PENDING` (ngưỡng `min_conf=70` không đổi, 0 `VERIFIED`):**
  - R06: `0/6`
  - RES-DA03: `0/6`
  - R07: **`2/6` (`TOTAL_ASSETS = 7.088.010.821.550 VND`, `TOTAL_LIABILITIES = 588.578.129.084 VND`)**, `4/6 NEEDS_REVIEW` đã định vị chính xác nguyên nhân OCR/nguồn tài liệu (xem `evidence/OCR_AND_SOURCE_BLOCKER_ANALYSIS_R07.md`).
