# Chính sách quyền & Bảo mật — áp dụng bắt buộc

- Không phát hành API Ollama `11434` hoặc gateway `8791` ra mạng. Chỉ lắng nghe `127.0.0.1`.
- **Vòng đời credential (fail-closed):** Gateway **không** tự sinh token và **không** in token ra `stdout`/`stderr` hay nhật ký. Tiến trình điều phối sinh token phiên bằng `secrets.token_urlsafe(36)` và truyền qua biến môi trường tiến trình con `AI_CAD_API_TOKEN`; Gateway dừng với mã lỗi nếu thiếu hoặc token không hợp lệ.
- **Xác thực & kiểm soát HTTP:** So sánh bằng `hmac.compare_digest`, từ chối header `Authorization` trùng/sai định dạng/non-ASCII, từ chối `Host`/`Origin` ngoài loopback hoặc malformed (`403`), từ chối `Transfer-Encoding` không hỗ trợ, `Content-Length` trùng hoặc không phải ASCII decimal (`400`), JSON trùng khóa (`400`) và phương thức ngoài `GET`/`POST` (`405`).
- **Phạm vi endpoint & model:** Chỉ cho phép `GET /health`, `GET /models`, `POST /ask` với `mode` thuộc `baseline`/`rag` và model allowlist `qwen3:1.7b`. Client nội bộ chỉ cho phép allowlist `/api/tags`, `/api/chat`, `/api/version`, `/api/ps`. Không có shell, xóa file, sửa CAD, tải mô hình hay fine-tune.
- **Kiểm soát tài nguyên, hard deadline & quarantine:**
  - `BoundedThreadingHTTPServer` kiểm soát giới hạn kết nối/worker **trước khi tạo worker thread** (từ chối `503` và đóng kết nối ngay khi bão hòa).
  - `_DeadlineStream` áp dụng đồng thời inactivity timeout (`5s`) và hard wall-clock deadline (`10s`) xuyên suốt request line, headers và body (`408` khi quá hạn).
  - Giới hạn tối đa 1 inference đồng thời (`429` khi bận); profile Gateway yêu cầu `strict_done=True` (`done=true`).
  - Client Ollama vô hiệu hóa proxy, từ chối HTTP redirect, giới hạn phản hồi `2 MiB`, áp dụng wall-clock deadline đọc phản hồi và không trả chi tiết lỗi upstream cho client.
  - Khi xảy ra timeout suy luận phía upstream, Gateway chuyển sang trạng thái **quarantine** (fail closed `503` cho các `/ask` tiếp theo, không tự kill Ollama) vì HTTP timeout không đồng nghĩa runner đã dừng.
- **Cô lập Ollama Cloud (điều kiện nghiệm thu runtime — `OLL-SEC-01` hiện vẫn `OPEN` cho tới khi kiểm chứng thực tế):**
  - Bắt buộc cấu hình môi trường runtime cục bộ:
    - `OLLAMA_HOST=127.0.0.1:11434`
    - `OLLAMA_NO_CLOUD=1`
- Không sao chép giáo trình PDF gốc, mô hình, khóa hay đáp án benchmark vào Git.
- Trước khi triển khai MCP từ xa, cần xác thực, TLS, kiểm soát người dùng và phê duyệt từng công cụ, lưu nhật ký và thử nghiệm xâm nhập.
- Gateway *không* tự tạo kết nối ChatGPT → Windows. Secure remote access chưa cấu hình.
