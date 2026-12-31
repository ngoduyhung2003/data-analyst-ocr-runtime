# Checkpoint R03

**PASS_ISOLATED cho kiểm thử ngoại tuyến. LIVE OCR NOT_RUN.** Mã nguồn R02 được đưa vào candidate nguyên byte, không thay các cơ chế bind, recovery, CFO hoặc preflight. R05 image và dependency lock giữ nguyên. Worker raw-only và collector chạy từ thư mục mount riêng.

## Chứng cứ mới

- Kiểm hợp đồng stdout, parse TSV và PNG, SHA-256, page identities, rotation, runtime package inventory và tổ hợp kích thước. Host kiểm lại rotation và kích thước PDF theo Preflight. Meta phân biệt PDF rotation, hiệu chỉnh ảnh và Binder rotation 0.
- Bản evidence lịch sử CEO có 9/9 trang đạt kiểm PDF/TSV/metadata, gồm một trang hiệu chỉnh hướng ảnh sau render. SHA-256 PNG gốc là metadata trong ZIP đã pin; PNG gốc không có trong bộ lịch sử này. Các test PNG hash/dimensions trực tiếp dùng fixture. Đường nhập stdout dùng fixture ảnh có ghi rõ trong test và trả 0 lượt OCR mới.
- Hồi quy CEO qua đúng CLI R02 giữ **5/6 PENDING**, CFO **NEEDS_REVIEW**, **0 VERIFIED**, **0 OCR mới**. Sáu chỉ tiêu khớp bản R02 lưu, giữ receipt Region OCR và chẩn đoán CFO. Các PASS cũ giữ nguyên phạm vi.
- Suite bridge **14/14 PASS**, suite tích hợp R02 bị ảnh hưởng **4/4 PASS**, không skip. Môi trường test Windows, Python 3.15.2 và pypdf 7.4.2. Docker/Tesseract R05 không được gọi trong test. Source chạy Linux trong container đã chuẩn bị nhưng chưa được thực thi.

## Ràng buộc vận hành

- Bản thử nhận tối đa 12.000.000 byte và 9 trang OCR với chính sách render scan-only. Trang văn bản hoặc mixed bị chặn. Nhánh mới không dùng fallback xoay do lịch sử chọn fallback theo sniffing bằng binder; trang có orientation gây khó nhận cần chứng cứ riêng.
- Chẩn đoán image/OS/kiến trúc/UID đến từ Docker inspect của image cục bộ đúng ID. Collector xác thực phiên bản Python, 16 package và SHA-256 của worker/lock/policy rồi trả provenance. Host xác thực lại image ID theo đường dẫn thực thi và so engine/train data rồi mới bàn giao. Nhập bundle cũ kiểm provenance dưới dạng chứng cứ lưu trữ, không xác nhận container thực sự vừa chạy.
- Không sửa production, chạy CI, push, cài dependency hoặc tải PDF. **0 USD bổ sung.** Lượt tiếp theo là một job KDC riêng tư sau khi có image R05 đã phê duyệt và xác nhận quota như trong CI execution plan.
