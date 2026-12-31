# DATA ANALYST — Live OCR Evidence Bridge R03

**PASS_ISOLATED cho cầu nối kiểm thử ngoại tuyến. LIVE OCR chưa chạy.** Candidate nối raw OCR R05 với Unified R02. Mã nguồn Unified R02 và kết quả hồi quy CEO được bảo toàn.

## Luồng thực thi

1. Host đọc bản PDF cục bộ có giới hạn và kiểm dung lượng cùng SHA-256. Preflight R02 chạy trên host với pypdf 7.4.2. Chỉ các trang scan được phép chọn cho nhánh R05.
2. Docker dùng đúng image config ID đã pin với `--pull never`. Input và mã cầu nối là mount read-only. Container không có mạng, chạy UID 10001 và ghi tệp tạm trong /tmp. Image R05 giữ danh sách 16 package.
3. Collector kế thừa mô hình adapter lịch sử: subprocess độc lập cho từng trang, thư mục tạm, stdout transport. Worker R05 có cờ `--raw-only` để render và gọi Tesseract mà không import Binder. Không dùng dừng sớm dựa trên Binder hoặc fallback xoay để chọn OCR khác trong R03.
4. Host xác thực chuỗi stdout, metadata trang, SHA-256 PDF/TSV/PNG, kích thước TSV/PNG, rotation, runtime, package lock và nguồn script. Chỉ xuất manifest khi đủ toàn bộ tập trang yêu cầu và có footer hợp lệ. Sau đó host dùng `replay_records` hiện có của R02 và chạy Binder R08 toàn tài liệu.
5. Host gắn `NEW_OCR_EXECUTION` sau khi lệnh container do chính host khởi chạy thành công và chứng cứ được chấp nhận. Nhập stdout đã lưu luôn trả `STORED_TSV_REPLAY` và `new_ocr_calls=0`. Số lượt từ footer lịch sử có trường riêng.

## Cách sử dụng

Lệnh `python src/run_ocr_bridge.py --help` hiển thị các tham số. Cần PDF hiện có, `--expected-bytes`, `--sha256`, `--pages` tăng dần, `--max-pages`, mã doanh nghiệp, ngày, scope và thư mục đầu ra mới. Truyền thêm `--bundle` và `--bundle-sha256` để nhập stdout đã lưu. Dùng cả hai cờ hoặc bỏ cả hai. File PDF tạm chỉ tồn tại trong vùng staging. Tệp đầu ra gồm stdout, TSV, PNG, manifest và kết quả Unified.

Xem [phương án CI duy nhất](CI_EXECUTION_PLAN.md), [checkpoint](CHECKPOINT.md), [source diff](SOURCE_DIFF.patch), `EVIDENCE_MANIFEST.json`, `SHA256SUMS.txt` và `evidence/tests/`.
