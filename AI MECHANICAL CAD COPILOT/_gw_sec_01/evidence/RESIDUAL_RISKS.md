# Residual Risks (`CAD-M1.3-GW-SEC-01`)

1. **OLL-SEC-01 (Ollama Cloud Isolation):** Đã bổ sung yêu cầu cấu hình `OLLAMA_NO_CLOUD=1` và `OLLAMA_HOST=127.0.0.1:11434` vào `docs/SECURITY.md`, nhưng **chưa** khởi động Ollama để kiểm chứng runtime trong nhiệm vụ này (`OLL-SEC-01` giữ trạng thái `OPEN`).
2. **Tổng timeout suy luận (Total inference wall-clock timeout):** `urllib` sử dụng `timeout=120` ở mức socket read timeout, không tự động hủy tiến trình runner phía Ollama nếu server gửi từng byte chậm hoặc treo nội bộ.
3. **Token entropy:** `_validate_token_format()` chỉ kiểm tra cú pháp (độ dài >= 32, ASCII không khoảng trắng), không chứng minh entropy; entropy phụ thuộc vào tiến trình điều phối gọi `generate_session_token()` (`secrets.token_urlsafe(36)`).
4. **mechcad/knowledge.py:** Nằm ngoài phạm vi sửa đổi (`ALLOWED PATCH SCOPE`); `ResourceWarning` trong `tests/test_ollama_resilience.py` được xử lý bằng `addCleanup(err.close)` tại tầng test.
5. **Independent Review:** `INDEPENDENT_REVIEW: PENDING`.
