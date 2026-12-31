# AI Mechanical CAD Copilot — Repository chính (0.2.0-dev)

Bản hợp nhất đầu tiên của M0 (đọc DXF), M1.1 (thẻ tri thức + RAG), AI CAD Lab V0 (Ollama benchmark). **Chỉ đọc; không sửa CAD; chưa fine-tune mô hình; chưa kết nối ChatGPT trực tiếp đến PC.**

## Tại sao không tiếp tục tạo ZIP M1.2, M1.3?

Từ mốc này, tất cả module nằm trong **một mã nguồn có quản lý Git**. Khi sửa lỗi, sửa module liên quan, chạy hồi quy, commit và ghi CHANGELOG. ZIP này chỉ là **bản bootstrap chuyển đổi** từ ba gói trước; không phải mô hình phát hành nối tiếp.

## Cấu trúc

- `mechcad/cad_parser.py` — DXF parser và cảnh báo hình học quan sát được (chỉ đọc).
- `mechcad/knowledge.py` — thẻ tri thức trích nguồn và truy xuất đơn giản; kết nối Ollama để diễn giải.
- `mechcad/ollama_lab.py` — chạy benchmark độc lập baseline/RAG, **không đọc đáp án**.
- `mechcad/local_gateway.py` — API cục bộ bảo vệ bằng bearer token cho các hành động chỉ đọc; **không phải MCP công khai**.
- `kien_thuc/` — nguồn sách, 16 thẻ tri thức có phạm vi/giới hạn, không chứa PDF gốc.
- `benchmark/` — 24 DXF tổng hợp, nhãn kiểm tra cú pháp, bài kiểm tra truy xuất.
- `data/01_BO_DE_CHO_AI.md` — bộ 25 tình huống; không đặt đáp án ở đây.
- `tests/` — các kiểm thử hồi quy từ M0, M1.1 và Lab + gateway.
- `docs/` — kiến trúc, quyền, kế hoạch, tồn đọng.
- `cad_copilot.py`, `co_khi_kien_thuc.py`, `lab.py` — entrypoint tương thích cách dùng cũ.

## Chạy trên Windows

1. Giải nén **một lần** vào thư mục làm việc chính, không chép đè các bản cũ.
2. Mở CMD tại thư mục dự án, chạy `python -m pip install -r requirements.txt` nếu chưa cài `ezdxf`.
3. Nhấp đúp `CHAY_KIEM_THU.bat` để kiểm tra toàn bộ.
4. Nhấp đúp `CHAY_DXF_MAU.bat` để xuất JSON/CSV/Markdown vào `reports/mau_dxf`.
5. Khi có Ollama, chạy `python lab.py status` hoặc `python lab.py ask "Lực kẹp có được tính như bậc tự do định vị không?" --rag`.

Mỗi command chạy riêng; phần CAD không phụ thuộc Ollama. **Để tránh ghi đè DXF gốc, mọi kiểm tra chỉ tạo báo cáo ở thư mục mới.**

## Cầu nối Ollama

Chỉ dùng gateway trên `127.0.0.1` có token. Không công khai `11434` hay `8791`. Gateway là giao diện kỹ thuật để thử nghiệm, **ChatGPT trong cuộc hội thoại này chưa thể gọi nó trực tiếp**. Để ChatGPT truy cập cần triển khai MCP server được xác thực và kết nối qua cơ chế chính thức có cấp quyền; không có bất kỳ kết nối từ xa nào được thiết lập trong gói này.

## Giới hạn

- Chỉ DXF; chưa nhận DWG/PDF. Các lệnh đọc có thể thiếu diễn giải khối INSERT lồng nhau và DIMENSION phức tạp.
- 24 DXF tổng hợp không chứng minh hiểu bản vẽ cơ khí thật.
- 16 thẻ tri thức là bản tuyển chọn nhỏ từ sách scan, chưa phải 11 cuốn được số hóa đầy đủ.
- HTTP 500 phía Ollama có thể vẫn tái diễn; chương trình xử lý được lỗi nhưng không tự chữa lỗi driver/bộ nhớ.
- Không thay thế tiêu chuẩn dự án, không tự sửa CAD, không thay đổi trọng số mô hình.

Xem `docs/MILESTONES.md` và `docs/SECURITY.md`.

### Báo cáo chẩn đoán có thể gửi trực tiếp

Nhấp đúp `CHAY_KIEM_THU.bat`: vừa chạy hồi quy, vừa kiểm tra Ollama và GPU NVIDIA (nếu có), rồi ghi `reports/diagnostics/latest.md`. Người dùng chỉ cần gửi tệp Markdown này để xem kết quả, không phải chụp nhiều màn hình. Thông tin GPU giúp quyết định có thể huấn luyện LoRA cục bộ hay cần máy chủ riêng.
