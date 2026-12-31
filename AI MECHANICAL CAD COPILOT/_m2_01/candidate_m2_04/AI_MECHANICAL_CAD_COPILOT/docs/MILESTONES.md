# Mốc nghiệm thu và trạng thái

| Mốc | Mục tiêu | Nghiệm thu | Hiện trạng |
|---|---|---|---|
| M0 | Đọc DXF chỉ đọc | Kiểm thử nguồn không đổi, ghi handles/layers | Đã chạy mẫu trên Windows của chủ dự án |
| M1 | Thẻ kiến thức + RAG | 16/16 tra cứu top-3; 2/3 phản hồi Qwen ví dụ (1 HTTP 500) | Prototype; chưa xác nhận đủ ổn định |
| M1.1 | Hồi phục lỗi Ollama | Mock tests cho HTTP 500, báo cáo lỗi trung thực | Đã kiểm thử mock; chưa nghiệm thu Windows bản sửa |
| M1.5 | **Hợp nhất repository** | 25/25 kiểm thử hồi quy; 1 mã nguồn; gateway local-only | Đã kiểm thử offline; chưa nghiệm thu trên Windows |
| M2 | Phân tích DXF, cấu trúc hình chiếu/dimension | Dữ liệu gán nhãn; số liệu precision/recall; nguồn cho rule | Chưa triển khai |
| M3 | UI chỉ đọc / audit | Chọn handle, mở bằng chứng, xuất báo cáo; không sửa | Chưa triển khai |
| M4 | MCP có xác thực và đánh giá AI | Quyền hẹp, audit, không public Ollama; kiểm thử online | Chưa triển khai |
| M5 | Fine-tuning có điều kiện | Benchmark holdout, tập huấn luyện độc lập, GPU đủ | Chưa triển khai |

**Mốc tiếp theo ưu tiên:** chạy hồi quy repo trên Windows và thu thông tin GPU, sau đó phát triển cấu trúc DIMENSION/BLOCK của M2.
