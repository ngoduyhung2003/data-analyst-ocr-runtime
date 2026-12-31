# KẾ HOẠCH NGHIỆM THU TÍCH HỢP REAL_DOCUMENT_SANDBOX (OCR R05 + BINDER R06)

## 1. Mục tiêu & Ràng buộc bất biến
- **Tài liệu mục tiêu:** PDF BCTC CEO (`7.868.701` byte, SHA-256 `d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601`, `30/30` trang `IMAGE_SCAN`, `rotation=270`, có bảng xoay ngang tại trang 6, 23, 28 theo hồ sơ `B/text_layer_preflight_real_doc_r01/`).
- **Mục tiêu 1 đợt chạy có giới hạn:** Chạy tích hợp OCR Runtime R05 (`f143dbfd` + `coordinate_binder.py` R06) trên các trang BCTC chính (CĐKT, KQKD, LCTT) của PDF CEO thật để đánh giá chất lượng nhận diện + liên kết bảng + trích xuất 6 chỉ tiêu trong thực tế.
- **Ràng buộc an toàn:**
  - `0 USD`, **không** deploy Render production, **không** tạo Worker/trigger/spreadsheet mới, **không** đưa PDF CEO lên GitHub (cả repo lẫn artifact).
  - Mọi kết quả chỉ dừng ở `PENDING` / `NEEDS_REVIEW` (`verification="NOT_PERFORMED"`), tuyệt đối không tự nâng thành `VERIFIED`.
  - Giới hạn cứng: đúng **1 đợt thực thi**, **0 retry tự động**, timeout tối đa `30 phút`.

## 2. Đánh giá phương án chạy Sandbox bằng tài nguyên hiện hữu (0 USD)

| Phương án | Cơ chế thực thi | Ưu điểm | Giới hạn / Điều kiện cần Owner duyệt |
|---|---|---|---|
| **Phương án A (Đề xuất ưu tiên — Local Linux/Docker Sandbox ngoại tuyến)** | Chạy container OCR R05+R06 trên máy/môi trường Linux có Docker/Podman cục bộ với PDF CEO bản local (`--network none --read-only --cap-drop=ALL --security-opt=no-new-privileges:true --memory=512m --cpus=1`) | 100% ngoại tuyến, `0 USD`, PDF không bao giờ rời máy cục bộ, không cần kết nối mạng | Host Windows hiện tại **không có Docker/WSL2** (và agent bị cấm tự cài Docker/WSL2); cần Owner chạy trên môi trường có Docker hoặc cấp quyền môi trường Linux sandbox |
| **Phương án B (Dự phòng — Ephemeral GitHub Actions Sandbox, không lưu PDF)** | Chạy 1 lượt `workflow_dispatch` cô lập trên runner `ubuntu-24.04` miễn phí (còn ~1.970 phút/tháng): tải PDF CEO từ URL công bố HNX gốc vào `/tmp` tạm thời -> xác minh cứng SHA-256 `d1ad7df8...` -> nạp vào container `--network none` -> xóa sạch PDF trước `package_evidence.sh` -> chỉ tải về JSON/TSV ứng viên đã quét secret (<= 10 MB) | Không cần cài Docker/WSL2 trên Windows, dùng ngay hạ tầng CI `0 USD` đã đạt `PASS_SANDBOX`, không có byte PDF nào vào GitHub repo hay artifact | Cần Owner phê duyệt rõ việc tải 1 lần từ URL công bố HNX trên runner tạm thời (tương ứng ngoại lệ có kiểm soát cho giới hạn không tải thêm BCTC) |

## 3. Quy trình thực thi 1 đợt có giới hạn (áp dụng cho cả Phương án A & B)
1. **Xác minh đầu vào fail-closed:**
   - Kiểm tra SHA-256 của PDF đầu vào khớp chính xác `d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601` (`7.868.701` byte). Sai hash -> dừng `BLOCKED`.
   - Kiểm tra `ci/verify_source_integrity.sh` của gói R05+R06 đạt `20/20 PASS`.
2. **Kiểm chứng phân vùng trang BCTC trước khi OCR toàn bộ (giới hạn tài nguyên):**
   - `app.py` giới hạn `MAX_PAGES_PER_JOB=3` và `MAX_JOBS_PER_HOUR=3` (tối đa 9 trang/phiên).
   - Chọn tối đa **3 batch (<= 9 trang)** tương ứng đúng các trang CĐKT, KQKD, LCTT (ví dụ các trang đầu BCTC, có xử lý riêng trang xoay ngang như trang 6 nếu nằm trong tập BCTC chính) — không OCR mù quáng toàn bộ 30 trang thuyết minh.
3. **Thực thi OCR + Binder R06 trong container cô lập (`--network none`):**
   - Chạy `page_ocr.py` -> sinh `tsv` + `render_sha256` + `tsv_sha256` + `page_rect_pt` + `rotation`.
   - Chạy `coordinate_binder.bind_document(pages)` -> tạo báo cáo 6 chỉ tiêu kèm `bbox_raw`, `bbox_normalized`, `unit`, `scope`, `period`, `reasons`.
4. **Kiểm tra readback & an toàn đầu ra:**
   - Xác nhận `0` trạng thái `VERIFIED` trong toàn bộ JSON đầu ra.
   - Xác nhận không có tệp `.pdf`, không rò secret (`SECRET_SCAN_RECEIPT.json` `CLEAN`).
   - Ghi nhận tỷ lệ: (a) số trang giải mã được header (`PENDING` vs `HEADER_UNRESOLVED`), (b) số trang nối tiếp thành công, (c) số chỉ tiêu trong 6 chỉ tiêu đạt `PENDING/REPORTED` vs `NEEDS_REVIEW` kèm lý do cụ thể.
5. **Điều kiện dừng:** Dừng ngay sau 1 đợt (dù 6/6 hay 0/6 chỉ tiêu đạt `PENDING`), xuất gói chứng cứ đọc lại về cho Master Supervisor nghiệm thu độc lập. Không tự retry.
