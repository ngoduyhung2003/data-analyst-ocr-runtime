# AI CAD Copilot — Báo cáo kiểm kê DXF M0

- Tệp nguồn: `D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_m2_01\AI_MECHANICAL_CAD_COPILOT\examples\MAU_KIEM_TRA.dxf`
- SHA-256 nguồn: `b4d562eb390cc7fb5b7fdabefe4ee22dea5848c70f422ffb3126a3ffa9e9e7ab`
- Phiên bản DXF: `AC1027`
- Đã phân tích: 9 đối tượng; 4 layer; 1 cảnh báo cần xác minh.
- Chế độ: **chỉ đọc — không sửa DXF — không sử dụng AI để đoán chức năng nét**.

## Số lượng theo kiểu đối tượng

| Kiểu | Số lượng |
|---|---:|
| ARC | 1 |
| CIRCLE | 1 |
| INSERT | 1 |
| LINE | 4 |
| LWPOLYLINE | 1 |
| TEXT | 1 |

## Số lượng theo layer

| Layer | Số lượng |
|---|---:|
| 0 | 2 |
| NET_KHUAT | 1 |
| NET_THAY | 6 |

## Cảnh báo (chưa kết luận lỗi)

### 1. COINCIDENT_LINES_CANDIDATE
- Mức: CẦN XÁC MINH · Handles: `8C, 8D`
- Căn cứ dữ liệu: Các LINE có tọa độ đầu/cuối trùng trong dung sai so sánh 1e-6 đơn vị DXF.
- Bước tiếp theo: Kiểm tra bản vẽ và chức năng đường; không tự xóa hoặc gộp đối tượng.


## Giới hạn

- Chưa xác định đường thấy/khuất dựa trên layer hoặc linetype.
- Chưa kiểm tra dung sai, độ nhám, ký hiệu mặt cắt hay tính đúng của bản vẽ lắp.
- Chưa đọc DWG trực tiếp; cần xuất DXF bằng phần mềm CAD trước.
- BBox cho một số kiểu đối tượng có thể không khả dụng hoặc chỉ gần đúng; không dùng làm kích thước gia công.
- Các dòng trùng có thể là chủ ý của người vẽ và chỉ được gắn nhãn cần xác minh.
