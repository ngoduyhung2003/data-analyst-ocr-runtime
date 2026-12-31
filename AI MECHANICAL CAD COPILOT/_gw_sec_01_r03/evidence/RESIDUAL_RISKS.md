# Residual Risks (`CAD-M1.3-GW-SEC-01-R03`)

1. **OLL-SEC-01 (`OPEN`):** Đã ghi yêu cầu `OLLAMA_NO_CLOUD=1` và `OLLAMA_HOST=127.0.0.1:11434` trong `docs/SECURITY.md`; chưa khởi động Ollama kiểm chứng runtime.
2. **Upstream runner after timeout:** Sau khi HTTP client cắt đúng hard deadline và Gateway bật quarantine trước khi nhả semaphore, Gateway không tự kill tiến trình Ollama; cần quy trình vận hành xác minh runner trước khi khởi động phiên mới.
3. **Token entropy:** `_validate_token_format()` kiểm tra cú pháp; entropy phụ thuộc tiến trình điều phối gọi `generate_session_token()`.
4. **mechcad/knowledge.py:** Nằm ngoài phạm vi sửa đổi; `ResourceWarning` trong `test_ollama_resilience.py` được đóng tại tầng test.
5. **CLAUDE_REVIEW:** `PENDING`.
