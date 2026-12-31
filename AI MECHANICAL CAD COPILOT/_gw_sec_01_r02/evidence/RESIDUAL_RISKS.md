# Residual Risks (`CAD-M1.3-GW-SEC-01-R02`)

1. **OLL-SEC-01 (`OPEN`):** Đã ghi yêu cầu `OLLAMA_NO_CLOUD=1` và `OLLAMA_HOST=127.0.0.1:11434` trong `docs/SECURITY.md`; chưa kiểm chứng runtime thực tế với Ollama.
2. **Upstream runner after timeout:** Gateway chuyển sang trạng thái quarantine (fail closed `503`) sau khi timeout suy luận và không tự kill Ollama; cần quy trình vận hành/Supervisor xác minh runner trước khi khởi động phiên mới.
3. **Token entropy:** `_validate_token_format()` chỉ kiểm tra cú pháp (độ dài >= 32, ASCII không khoảng trắng); entropy phụ thuộc tiến trình điều phối gọi `generate_session_token()`.
4. **mechcad/knowledge.py:** Nằm ngoài phạm vi sửa đổi; `ResourceWarning` trong `test_ollama_resilience.py` được đóng tường minh tại tầng test.
5. **CLAUDE_REVIEW:** `PENDING`.
