# Residual Risks (`CAD-M1.3-GW-SEC-01-R04`)

1. **OLL-SEC-01 (`OPEN`):** Cấu hình `OLLAMA_NO_CLOUD=1` và `OLLAMA_HOST=127.0.0.1:11434` chưa được kiểm chứng runtime trên tiến trình Ollama thật (không khởi động Ollama trong R04).
2. **Trạng thái runner Ollama thật chưa được kiểm chứng:** Mọi kiểm thử R04 dùng mock Ollama cục bộ trên loopback; khi Gateway kích hoạt quarantine do timeout hoặc unknown completion, Gateway fail closed (từ chối `/ask` tiếp theo) và không tự kill runner. Cần quy trình vận hành kiểm tra runner thật trước khi khởi động lại phiên mới.
3. **Close-delimited HTTP 200:** Client Ollama chủ động fail closed nếu phản hồi `HTTP 200` không có `Content-Length` lẫn `Transfer-Encoding: chunked` để tránh mơ hồ cắt ngắn. Ollama chuẩn (Go `net/http`) luôn gửi `Content-Length` hoặc `Transfer-Encoding: chunked`.
4. **Token entropy:** `_validate_token_format()` kiểm tra cú pháp ASCII/độ dài; entropy phụ thuộc tiến trình điều phối gọi `generate_session_token()`.
5. **CLAUDE_REVIEW (`PENDING`) & GATEWAY_LIVE (`NOT_AUTHORIZED`).**
