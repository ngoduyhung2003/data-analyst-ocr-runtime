# Chính sách quyền & Bảo mật — áp dụng bắt buộc

- Không phát hành API Ollama `11434` hoặc gateway `8791` ra mạng. Chỉ lắng nghe `127.0.0.1`.
- **Vòng đời credential (fail-closed):** Gateway **không** tự sinh token và **không** in token ra `stdout`/`stderr` hay nhật ký. Tiến trình điều phối sinh token phiên bằng `secrets.token_urlsafe(36)` và truyền qua biến môi trường tiến trình con `AI_CAD_API_TOKEN`; Gateway dừng với mã lỗi nếu thiếu hoặc token không hợp lệ.
- **Xác thực & kiểm soát HTTP:** So sánh bằng `hmac.compare_digest`, từ chối header `Authorization` trùng/sai định dạng/non-ASCII, từ chối `Host`/`Origin` ngoài loopback, từ chối `Transfer-Encoding` không hỗ trợ, `Content-Length` trùng và JSON trùng khóa.
- **Phạm vi endpoint & model:** Chỉ cho phép `GET /health`, `GET /models`, `POST /ask` với `mode` thuộc `baseline`/`rag` và model allowlist `qwen3:1.7b`. Không có shell, xóa file, sửa CAD, tải mô hình hay fine-tune.
- **Kiểm soát tài nguyên & upstream:** Giới hạn tối đa 1 inference đồng thời, giới hạn số handler hoạt động, áp dụng socket inactivity timeout (`5s`) và read deadline hữu hạn (`10s`). Client kết nối Ollama vô hiệu hóa proxy, từ chối HTTP redirect, giới hạn dung lượng phản hồi và không trả chi tiết lỗi upstream cho client.
- **Cô lập Ollama Cloud (điều kiện nghiệm thu runtime — `OLL-SEC-01` hiện vẫn `OPEN` cho tới khi kiểm chứng thực tế):**
  - Bắt buộc cấu hình môi trường runtime cục bộ:
    - `OLLAMA_HOST=127.0.0.1:11434`
    - `OLLAMA_NO_CLOUD=1`
- Không sao chép giáo trình PDF gốc, mô hình, khóa hay đáp án benchmark vào Git.
- Trước khi triển khai MCP từ xa, cần xác thực, TLS, kiểm soát người dùng và phê duyệt từng công cụ, lưu nhật ký và thử nghiệm xâm nhập.
- Gateway *không* tự tạo kết nối ChatGPT → Windows. Secure remote access chưa cấu hình.
