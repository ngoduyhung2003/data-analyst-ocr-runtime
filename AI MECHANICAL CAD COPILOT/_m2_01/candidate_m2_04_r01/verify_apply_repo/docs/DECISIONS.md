# Quyết định kiến trúc

- ADR-001: Một mã nguồn Git duy nhất, nhập M0/M1.1/Lab, giữ CLI cũ bằng entrypoint mỏng.
- ADR-002: Knowledge data có một nguồn duy nhất ở `kien_thuc/the_tri_thuc.json`; lab không lưu bản copy thứ hai.
- ADR-003: Tách hoàn toàn inference Ollama và huấn luyện LoRA; không fine-tune khi chưa có đánh giá holdout và GPU đủ.
- ADR-004: DXF parser chạy offline, không phụ thuộc Ollama; mọi cảnh báo hình học chưa chắc là lỗi kỹ thuật.
- ADR-005: Local API dùng bearer token, chỉ loopback; MCP/remote là mốc khác.
