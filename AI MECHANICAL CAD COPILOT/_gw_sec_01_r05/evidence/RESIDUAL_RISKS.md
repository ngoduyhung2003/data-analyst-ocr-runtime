# Residual Risks (`CAD-M1.3-GW-SEC-01-R05`)

1. **OLL-SEC-01 (`OPEN`):** Cấu hình `OLLAMA_NO_CLOUD=1` và `OLLAMA_HOST=127.0.0.1:11434` chưa được kiểm chứng runtime trên tiến trình Ollama thật.
2. **Ranh giới tin cậy giao thức (Protocol Trust Boundary):** Hoàn tất giao dịch HTTP **không** phải bằng chứng tiến trình runner OS đã dừng; `done=true` là tín hiệu giao thức chỉ tin cậy trong ranh giới tin cậy upstream cục bộ đã cấu hình, không chứng minh trạng thái OS process thật.
3. **Quarantine không tự reset & không tự kill runner:** Khi kích hoạt quarantine (`timed_out`, `http_error`, `unknown`), cần quy trình vận hành xác minh runner thật trước khi khởi động phiên mới.
4. **Token entropy:** `_validate_token_format()` kiểm tra cú pháp; entropy phụ thuộc tiến trình điều phối gọi `generate_session_token()`.
5. **CLAUDE_REVIEW_01** được chấp nhận ở mức phân tích read-only; **GATEWAY_LIVE (`NOT_AUTHORIZED`)**.
