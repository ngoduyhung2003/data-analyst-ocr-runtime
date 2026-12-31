# ROOT CAUSE ANALYSIS — FINANCIAL TABLE BINDER R06

## 1. Xác minh sự hiện diện của PDF CEO (`d1ad7df8...`)
- **Kết quả tìm kiếm trong workspace:** Tệp PDF nhị phân CEO (`7.868.701` byte, SHA-256 `d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601`) **KHÔNG tồn tại** trong workspace hiện tại (chỉ có 3 tệp PDF khác của HPG, FPT, KDC trong `B/tier1_financial_extraction_r01/samples/`). Tuân thủ nghiêm giới hạn: **không tải lại từ HNX** và **không đọc ngoài workspace**.
- **Chứng cứ metadata đã có sẵn trong workspace (`B/text_layer_preflight_real_doc_r01/classification_audit.md`):**
  - Tài liệu được xác nhận `30/30` trang là `IMAGE_SCAN` (`total_chars=0`, `RICOH MP 3054`).
  - Toàn bộ 30 trang có `page_rect_pt=[0.0, 0.0, 842.04, 595.44]` và `rotation=270`; riêng trang 6, 23, 28 là bảng ngang (landscape) bị quét xoay tương đối so với các trang dọc.
- **Giới hạn tách bạch rõ:** Toàn bộ kiểm thử tái hiện và kiểm thử hồi quy R06 dưới đây sử dụng **`SYNTHETIC_TOKEN_FIXTURE`** (token + bbox mô phỏng), **KHÔNG phải** kết quả OCR thật từ PDF CEO.

## 2. Tái hiện thực nghiệm lỗi trên nguyên bản R05 `coordinate_binder.py`
Chạy trực tiếp trên tệp nguyên trạng R05 `B/ocr_runtime_r05_ci_repo/deploy/coordinate_binder.py` (`SHA-256: 67b16bfb17225b1141a9985e96f5580f48f4706c8c1bba9f6ca6cec36a366f8f`, script `handoff_evidence/repro_r05_binder_bugs.py`, kết quả `handoff_evidence/r05_repro_results.json`):

| Kịch bản kiểm thử (`SYNTHETIC_TOKEN_FIXTURE`) | Kết quả R05 nguyên bản | Nguyên nhân gốc trong mã R05 | Kết quả R06 |
|---|---|---|---|
| `CTRL_R05_RIGID_ANNUAL_2LINE_MASO_THUYETMINH` | `PENDING` (1 dòng) | Khớp đúng khuôn cứng duy nhất của R05 | `PENDING` (1 dòng, bảo toàn tương thích ngược) |
| `H1_QUARTERLY_SO_CUOI_QUY` (`Số cuối quý / Số đầu năm`) | **`NEEDS_REVIEW` (`HEADER_UNRESOLVED`)** | Dòng 28 hardcode duy nhất `['so','cuoi','nam']` và `['so','dau','nam']` | **`PENDING`** (`CLOSE`, `OPEN`, `QUARTERLY`) |
| `H2_SINGLE_LINE_MA_SO` (`Mã số` 1 dòng ngang hàng tiêu đề) | **`NEEDS_REVIEW` (`HEADER_UNRESOLVED`)** | Dòng 41 bắt buộc `0 < cy(c[0]) - cy(t)` (`Mã` phải nằm cao hơn hẳn dòng cột số) | **`PENDING`** (`code_layout=SINGLE_LINE`) |
| `H3_ABBREVIATED_TM` (`Thuyết minh` viết tắt `TM`) | **`NEEDS_REVIEW` (`HEADER_UNRESOLVED`)** | Dòng 46 bắt buộc token literal `'minh'` | **`PENDING`** (`note_layout=ABBREVIATED`) |
| `H4_CONTINUATION_PAGE_NO_HEADER` (trang 2 không lặp tiêu đề) | **`NEEDS_REVIEW` (`HEADER_UNRESOLVED`)** | R05 chỉ có `bind(words)` đơn trang, không có cơ chế nối trang có kiểm chứng | **`PENDING`** (`continuation=True`, `inherited_header_from_page=1`) |
| `H5_ROTATED_90_TABLE` (bảng xoay 90°/180°/270°) | **`NEEDS_REVIEW` (`HEADER_UNRESOLVED`)** | Không có chuẩn hóa tọa độ khi xoay trang; trục X/Y đảo ngược làm hỏng `overlap()` và `cx()` | **`PENDING`** (chuẩn hóa chính xác `90°/180°/270°`, lưu cả `raw_bbox` và `norm_bbox`) |
| `H6_KQKD_MULTITIER_QUY_LUYKE` (4 cột đa tầng `Quý IV` + `Lũy kế` x `Năm nay/Năm trước`) | **`NEEDS_REVIEW` (`HEADER_UNRESOLVED`)** | Hardcode đúng 2 cột `CLOSE`/`OPEN`, không phân giải tầng tiêu đề cha-con | **`PENDING`** (`QUARTER_CURRENT`, `QUARTER_PRIOR`, `YTD_CURRENT`, `YTD_PRIOR`) |

## 3. Khoảng trống bổ sung được phát hiện & xử lý trong R06
- R05 chưa trích xuất và kiểm chứng **đơn vị tiền tệ** (`đồng` / `nghìn đồng` / `triệu đồng` / `tỷ đồng`) và **phạm vi báo cáo** (`Hợp nhất` vs `Riêng lẻ`) -> dễ gây nhầm đơn vị hoặc trộn phạm vi khi chuẩn hóa.
- R05 chưa có lớp trích xuất 6 chỉ tiêu tài chính chống nhầm báo cáo (ví dụ mã `20` xuất hiện ở cả KQKD *Lợi nhuận gộp* và LCTT *Lưu chuyển tiền thuần từ HĐKD*).
- R05 từ chối dấu phẩy ngăn cách hàng nghìn chuẩn (`1,234,567`), nhưng R06 vẫn từ chối chặt dấu hỗn hợp (`1.234,567`), dấu gạch ngang đơn (`-`), và chữ số OCR hỏng (`1.2O4.567`) — không bao giờ tự sửa bằng đẳng thức kế toán.
