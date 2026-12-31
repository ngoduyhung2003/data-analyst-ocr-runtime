# Chính sách quyền — áp dụng bắt buộc

- Không phát hành API Ollama 11434 hoặc gateway 8791 ra mạng. Chỉ lắng nghe `127.0.0.1`.
- Gateway yêu cầu Bearer token sinh ngẫu nhiên khi chạy; không dùng token mặc định và không ghi token vào nhật ký.
- Cho phép `GET /health`, `GET /models`, `POST /ask` (câu hỏi đơn thuần, không truy cập filesystem). Không có shell, xóa file, sửa CAD, tải mô hình hay chạy fine-tune.
- `POST /ask` giới hạn độ dài và model đã chọn; từ chối request quá lớn/không hợp lệ. Trả lỗi thực khi Ollama lỗi.
- Không sao chép giáo trình PDF gốc, mô hình, khóa hay đáp án benchmark vào Git.
- Trước khi triển khai MCP từ xa, cần xác thực, TLS, kiểm soát người dùng và phê duyệt từng công cụ, lưu nhật ký và thử nghiệm xâm nhập.
- Gateway *không* tự tạo kết nối ChatGPT → Windows. Secure remote access chưa cấu hình.
