# RES-014 R01: Hardened Native Hooks Offline Policy Engine Candidate

Bản sửa bảo mật R01 khắc phục toàn bộ phát hiện kiểm toán độc lập (FIX-01 đến FIX-09) trên ứng viên V1, giữ nguyên hoàn toàn thư mục V1 và ZIP V1.

## Môi Trường Kiểm Thử Thực Tế
- OS: Windows
- Python: `Python 3.15.2` (chạy với `python -B` không sinh `__pycache__`)
- Kết quả: 35/35 PASS, 0 FAIL, 1 NOT_TESTED (symlink/junction).

## Giới Hạn
- Lexical Windows path validation **không** phải là OS filesystem isolation.
- Chưa kích hoạt `hooks.json` hoặc kiểm thử trên Antigravity Native Runtime.
