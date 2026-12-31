# DATA ANALYST — R16 GENERALIZED FINANCIAL TABLE EXTRACTION REPORT

**Ngày:** 2026-12-21  
**Giai đoạn:** Master Timeline V2.0 — Giai đoạn 3, Luồng B (`EXTRACTION`)  
**Trạng thái tổng thể:** **`PARTIAL`** (Động cơ hình học tổng quát + hồi quy ngoại tuyến: **`PASS_ISOLATED` 95/95**; trích xuất tài liệu thật trên bằng chứng OCR có sẵn: **11/18 `PENDING`**, **7/18 `NEEDS_REVIEW`**, **`VERIFIED = 0`**, **0 lượt OCR mới**).

---

## 1. Tóm tắt kết quả Trước / Sau (R15 → R16)

| Doanh nghiệp | SHA-256 PDF nguồn | R15 Baseline | R16 Candidate | Thay đổi & Ghi chú |
|---|---|---|---|---|
| **CEO** (Q3/2026 Riêng) | `d1ad7df8...c6a601` | 5/6 `PENDING` | **5/6 `PENDING`** | Bảo toàn nguyên vẹn 100% (CFO giữ `NEEDS_REVIEW` do nhãn nguồn `trước thay đổi vốn lưu động` — `DA03-F03`). |
| **KDC** (Q3/2026 Hợp nhất) | `40013ea1...97352` | 5/6 `PENDING` (chỉ chạy được với `pypdfium2`+`scipy` pixel grid) | **5/6 `PENDING`** (thuần TSV `TSV_BORDERED_CLUSTER`, không cần `pypdfium2`/`scipy`) | 7/7 trang chính (P6–P12) nhận diện cấu trúc bảng thuần TSV (kể cả P10, P12 từng `GRID_UNSUPPORTED` ở R15). `TOTAL_ASSETS` giữ `NEEDS_REVIEW` (`ASSET_FORM_CODE_UNRESOLVED`, `DA03-F01`). |
| **GMD** (Q3/2026 Riêng) | `f8961bd4...fae3ac` | 0/6 `PENDING` (`GRID_UNSUPPORTED`) | **1/6 `PENDING`** (`TOTAL_EQUITY = 10.628.320.412.509 VND`) | 7/7 trang chính (P3–P9) nhận diện hình học `RIGHT_ALIGNED_CLUSTER_VALLEY` & `TSV_BORDERLESS_CLUSTER` (0 `GRID_UNSUPPORTED`). Khắc phục lỗi ẩn `csv.DictReader` nuốt 138 từ (P3) & 177 từ (P7, cứu dòng 60 NPAT), khắc phục cắt biên trái cột căn phải, loại ký tự nhiễu viền `—` (P8). 5/6 còn lại giữ `NEEDS_REVIEW` do các cổng OCR/DA03 có căn cứ thật. |
| **Tổng cộng** | — | **10/18 `PENDING`** | **11/18 `PENDING`**, **7/18 `NEEDS_REVIEW`**, **`0 VERIFIED`** | Không hạ `min_conf = 70`, không sửa số bằng đẳng thức, không hardcode doanh nghiệp/tọa độ/đáp án. |

---

## 2. Nguyên nhân gốc rễ đã phân tích & cách xử lý tổng quát

1. **Lỗi ẩn xuyên pipeline: `csv.DictReader` nuốt dòng sau dấu `"` (TSV Quote-Swallowing):**
   - **Phát hiện:** `coordinate_binder.load()` (cũng như `real_doc_sandbox_adapter.parse_tsv_words()` và `ocr_evidence.validate_tsv()` trong R03) gọi `csv.DictReader(f, delimiter="\t")` với mặc định `quoting=csv.QUOTE_MINIMAL`. Khi Tesseract xuất một token nhiễu bắt đầu bằng `"` (GMD P3 dòng 32 và GMD P7 dòng 21), Python coi đó là chuỗi trích dẫn chưa đóng và **nuốt toàn bộ phần còn lại của trang** (GMD P3 mất `138` từ: `332` → `470`; GMD P7 mất `177` từ: `253` → `430`, **nuốt hoàn toàn dòng `60` Lợi nhuận sau thuế**).
   - **Xử lý:** Chuyển sang `quoting=csv.QUOTE_NONE` trong `deploy/coordinate_binder.py` (`load()`). Ghi nhận bản vá khuyến nghị 2 dòng cho R03 trong `diffs/r03_tsv_quote_none_recommended.diff`.

2. **Bảng không đường kẻ căn phải bị cắt biên trái (GMD P3–P9) & ranh giới cột trang tiếp nối (CEO P4→P5):**
   - **Phát hiện:** Trên bảng không đường kẻ căn phải như GMD, tiêu đề `Số cuối kỳ` hẹp và căn phải (`x=1642..1795`), trong khi số 14 chữ số (`11.133.456.253.821`, `10.628.320.412.509`) vươn sang trái tới `x=1517..1799`. Trung điểm ngây thơ `(note_right + header_x0)/2 = 1537` cắt đứt 14–20px bên trái giá trị (`TOKEN_AMBIGUOUS_OR_LOW_CONF`).
   - **Xử lý (`_refine_column_bounds_from_geometry` & `detect_tsv_table_geometry`):**
     - Gom cụm 1D theo **mép phải (`x1`)** có chặn đường kính (chống single-linkage chaining và loại bỏ năm 4 chữ số `2025`/`2026` trên tiêu đề).
     - Xác minh 1-1 không chồng lấn giữa các cụm số và cột tiêu đề (`>= 2` số/cột, khoảng trống dương giữa các cụm).
     - Áp dụng **chia biên bất đối xứng theo hình học kế toán căn phải**: vì số kế toán căn phải và chỉ mở rộng **về bên trái** trên các dòng dài hơn (kể cả trang tiếp nối như CEO P5 dòng `400`), ranh giới giữa cột `i` và `i+1` bám sát `col[i].max_x1 + min(0.45 * gap, max(0.6 * h_med, 14px))`. Nếu cụm thưa hoặc chồng lấn, tự động fail-closed về trung điểm bảo thủ (bảo toàn đối chứng `ADV1`).

3. **Hợp nhất nhận diện bảng có đường kẻ và không có đường kẻ thuần TSV (`deploy/generalized_table.py`):**
   - R15 `grid_table.py` phụ thuộc cứng `pypdfium2` + `scipy.ndimage.binary_opening` để tìm đường kẻ dọc trên pixel ảnh → GMD bị `GRID_UNSUPPORTED` (0/6) và không thể chạy replay trên môi trường thiếu `pypdfium2`/`scipy`.
   - R16 hợp nhất 3 chế độ thuần hình học vào cùng một chuẩn biên `[label_l, code_l, code_r, val_0_l, ..., val_k_r]`:
     - `PIXEL_GRID` (tùy chọn khi có `pypdfium2` + `scipy` + PDF),
     - `TSV_BORDERED_CLUSTER` (cụm ký tự `|` dọc + cụm mép phải `x1` + cột mã số VAS dọc — **tái tạo 5/6 KDC trên 7/7 trang P6–P12 không cần render ảnh**),
     - `TSV_BORDERLESS_CLUSTER` (cụm mép phải `x1` + thung lũng khoảng trắng + cột mã số VAS dọc — **nhận diện 7/7 trang GMD P3–P9**).

4. **Ký tự nhiễu viền ngoài rìa nhãn (`—` conf `30.9%` trên GMD P8 dòng `20`):**
   - **Xử lý:** Chỉ tách các token thuần ký tự kẻ/chấm không chứa bất kỳ chữ cái hoặc chữ số nào (`not re.search(r"[a-z0-9]", fold(text))`) nằm ở **hai đầu mút** vùng nhãn vào `excluded_border_tokens` (giữ nguyên token gốc). Tuyệt đối không loại bỏ bất kỳ từ ngữ/bổ ngữ thật nào (`trước thay đổi vốn lưu động` vẫn bị chặn tuyệt đối).

5. **Cổng `TOTAL_ASSETS` KDC & GMD (`ASSET_FORM_CODE_UNRESOLVED`, `DA03-F01`):**
   - KDC in `B01a-DN/HN` (không có chữ `Mẫu số`, **không in `Thông tư 99/2025/TT-BTC`** trên cả 9 trang đã OCR P1–P12). GMD không in cả `Mẫu số` lẫn `Thông tư` trên P1–P9.
   - Do `B01a-DN/HN` tồn tại trong **cả** TT200/2014 (mã `270`) và TT99/2025 (mã `280`), R16 bổ sung hỗ trợ tường minh các cặp `(b01-dn/hn, 200/2014/tt-btc) -> 270`, `(b01a-dn/hn, 200/2014/tt-btc) -> 270`, `(b01a-dn/hn, 99/2025/tt-btc) -> 280` khi **có đủ cả mẫu số lẫn thông tư**, nhưng **kiên quyết giữ KDC và GMD ở `NEEDS_REVIEW` (`ASSET_FORM_CODE_UNRESOLVED`)** để không phá vỡ `DA03-F01`.

---

## 3. Chi tiết 7/18 chỉ tiêu còn `NEEDS_REVIEW` (Blocker thực tế)

| Doanh nghiệp | Chỉ tiêu | Trang / Mã | Giá trị / Token quan sát | Lý do chặn fail-closed | Hướng khắc phục hợp lệ (không hạ gate) |
|---|---|---|---|---|---|
| **CEO** | `OPERATING_CASH_FLOW` | P7 / `20` | `(4.880.610.655)` | `SEMANTIC_LABEL_REVIEW_REQUIRED`, `PERIOD_HEADER_EVIDENCE_INSUFFICIENT` | **Bản chất nguồn PDF** in `"trước thay đổi vốn lưu động"` (`DA03-F03`). Không được nâng `PENDING`. |
| **KDC** | `TOTAL_ASSETS` | P7 / `280` | `12.698.694.587.168` (`c=92.0%`) | `ASSET_FORM_CODE_UNRESOLVED` | Cần chứng cứ công bố `Thông tư 99/2025/TT-BTC` (VD: trang Thuyết minh cơ sở lập BCTC) khi có ngân sách OCR/runtime R05, hoặc quyết định chính sách của Master Supervisor. |
| **GMD** | `TOTAL_ASSETS` | P4 / `280` | `11.133.456.253.821` (`c=91.1%`) | `ASSET_FORM_CODE_UNRESOLVED` | Tương tự KDC: P3–P6 không in `Mẫu số` và `Thông tư` (`DA03-F01`). |
| **GMD** | `TOTAL_LIABILITIES` | P5 / `300` | `505.135.841.312` (`c=92.7%`) | `INDICATOR_NOT_FOUND` (nhãn OCR `C- NỢ PHẢÁI TRẢ`, `PHẢÁI` `c=44.5% < 70%`) | 1 lượt Region OCR vùng nhãn `[168, 709, 513, 735]` trên runtime R05 (Tesseract 5.5.5). |
| **GMD** | `NET_REVENUE` | P7 / `10` | `415.361.236.713` (`c=91.5%`) | `PERIOD_HEADER_EVIDENCE_INSUFFICIENT` (`cuối` `c=50.2%`) + thiếu khoảng ngày (`DA03-F02`) | (1) 1 lượt Region OCR tiêu đề cha P7; (2) P7–P8 GMD chỉ ghi `Quý 3 năm 2026`, không có `"Từ ngày 01/01/2026 đến ngày 30/09/2026"` trên P1–P9 → cần kiểm tra trang Thuyết minh kỳ kế toán hoặc quyết định chính sách `DA03-F02`. |
| **GMD** | `NET_PROFIT_AFTER_TAX` | P7 / `60` | `1,627.238.759.397` (`c=87.9%`) | `CELL_STATUS_TOKEN_AMBIGUOUS_OR_LOW_CONF` (lẫn dấu `,` và `.`) + `PERIOD_HEADER_EVIDENCE_INSUFFICIENT` + thiếu khoảng ngày | (1) 1 lượt Region OCR ô số liệu `[1828, 1916, 2042, 1934]` trên R05; (2) giống `NET_REVENUE` ở trên. |
| **GMD** | `OPERATING_CASH_FLOW` | P8 / `20` | `4.112.078.249` (`c=81.8%`) | `PERIOD_RANGE_MISSING` | P8 GMD chỉ ghi `Quý 3 năm 2026` + `Lũy kế từ đầu năm đến cuối kỳ này`, không ghi ngày bắt đầu năm tài chính (`DA03-F02`). |

---

## 4. Giới hạn tổng quát hóa & môi trường

- **Tài liệu độc lập chưa từng dùng để phát triển:** Trong workspace có 2 PDF độc lập (`B/tier1_financial_extraction_r01/samples/candidate_01_hpg_q3_2026_consolidated.pdf` và `candidate_02_fpt_q3_2026_consolidated.pdf`), nhưng **chưa có OCR TSV lưu sẵn** (HPG là `MIXED` text layer lỗi, FPT là `IMAGE_SCAN`). Máy chủ Windows hiện tại chỉ có `Python 3.15.2` + `numpy 2.5.5`, **không có `tesseract`, `pypdfium2`, `PIL`, `scipy`, `pypdf`**, và giới hạn nhiệm vụ cấm cài phần mềm hoặc chạy CI mới. Vì vậy, kiểm thử tổng quát hóa trên PDF thật độc lập (HPG/FPT) được ghi nhận trung thực là **`NOT_RUN_NO_OCR_RUNTIME_OR_STORED_TSV`**.
- **Bù đắp kiểm thử tổng quát hóa cô lập (`PASS_ISOLATED`):** Đã xây dựng và vượt qua 3 kịch bản tổng hợp chưa từng dùng trong phát triển (`test_22`..`test_24`): bảng không kẻ năm TT200 đơn vị Triệu đồng (6/6), bảng có kẻ bán niên thuần TSV không cần render ảnh (6/6), bảng không kẻ xoay 90° (khôi phục tọa độ chính xác), cùng các ca đối kháng chồng lấn cụm, ký tự lẫn dấu `,`/`.` và liên kết kỳ R08 (`test_25`..`test_27`).
- **Tập kiểm thử phụ thuộc môi trường ngoài (`NOT_RUN`):**
  - `test_r08_period_link.py` bản gốc: `NOT_RUN` (thiếu `CEO_Q3_2026_SEPARATE_SOURCE.pdf` do R01 đã xóa PDF tạm đúng quy định; đã kiểm thử logic trực tiếp qua CEO pinned TSV replay và `test_27`).
  - `r03_bridge/tests/test_ocr_bridge.py` & `test_r02_integrated_replay.py`: `NOT_RUN` (thiếu `pypdf` trên Windows host; đã chạy trực tiếp `region_replay.py` và `cash_flow_source_conflict.py` trên CEO trong `run_r16_replay.py`).
