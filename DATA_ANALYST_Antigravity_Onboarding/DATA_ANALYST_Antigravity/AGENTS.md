# DATA ANALYST — chỉ dẫn Antigravity (29/11/2026)

## Vai trò và mục tiêu
Antigravity là agent phát triển/kiểm thử local; ChatGPT điều phối và kiểm định; Work tích hợp và nghiệm thu cloud; Claude phản biện khi cần. Worker Apps Script là bộ điều phối tự động duy nhất. Mục tiêu: thu thập HOSE/HNX/UPCoM toàn thị trường → sàng lọc → tự tìm, đọc, kiểm chứng BCTC → phân tích tài chính, định giá, rủi ro → AI phản biện → lưu chứng cứ, gửi báo cáo/cảnh báo. Không tự giao dịch. Không chuyển hệ thống sang thủ công hoặc phụ thuộc máy cá nhân chạy liên tục.

Master Timeline V2.0: (1) Luồng A thu thập; (2) sàng lọc và hàng đợi; (3) Luồng B BCTC; (4) phân tích/kiểm định/báo cáo; (5) AI kiểm định bổ sung; (6) tối ưu vận hành. Không tạo roadmap thay thế. Nhiệm vụ hiện tại thuộc Giai đoạn 3 Luồng B, EXTRACTION.

## Quy tắc không được phá
- Đọc CHECKPOINT.md và manifest, kiểm tra bằng chứng trước khi sửa. Giữ nguyên các bản baseline; chỉ làm trên bản sao khi nhiệm vụ cho phép. Không tự mở rộng phạm vi hoặc thay kiến trúc; không chạy lại PASS nếu không có thay đổi ảnh hưởng. Không hardcode doanh nghiệp/URL/số tài chính vào logic dùng chung. Tài liệu AAN và danh sách trang chỉ dùng như fixture được duyệt.
- Trạng thái: PASS_ISOLATED, PASS_SANDBOX, PASS_PRODUCTION_RUN, PARTIAL, BLOCKED, IN_PROGRESS, NOT_STARTED. PASS chỉ đúng phạm vi test. Phân biệt mock, local, cloud LIVE, production, vận hành theo lịch. Không bịa log, số liệu, execution ID. Hai lượt cùng điểm nghẽn không tạo năng lực mới: dừng và đánh giá lại.
- Luồng B: BCTC chính thức → Worker đọc → trích dòng/cột/kỳ/đơn vị → kiểm chứng → ghi và đọc lại. OCR ứng viên chỉ PENDING hoặc NEEDS_REVIEW; không nâng thành VERIFIED bằng đối chứng thủ công hay đẳng thức. Giữ binder, G0–G7, chứng cứ URL/hash/kỳ/scope/giá trị gốc/đơn vị/chuẩn hóa/vị trí/ngữ cảnh/quy tắc/thời gian. Thiếu chứng cứ chặn định giá.
- Luồng A: giữ PASS SSI/danh mục/bộ chọn/OHLC; tách backfill/incremental, chống trùng mã/ngày; phân biệt FRESH/STALE/MISSING/NO_TRADE có chứng cứ/NEEDS_REVIEW. Không tự thay A trong nhiệm vụ B.
- Không tự cài phần mềm, đổi cấu hình hệ thống, dùng quyền admin, cấp quyền rộng, đọc ngoài workspace, tạo repo/service/trigger/worker/spreadsheet, push, deploy, bật billing, mua credits, đổi key hoặc bật GeminiFreeGate. Không đưa secret, PDF, log, dữ liệu tài khoản lên GitHub. Không sửa production khi chưa có PASS_SANDBOX, backup/rollback, đánh giá tác động và người dùng duyệt.
- Google AI Pro phục vụ phát triển, không mặc định là Gemini API miễn phí. Không gọi API trả phí. Ngân sách 0 USD. Mỗi tác vụ cần ngân sách, điều kiện dừng, readback. Báo cáo tiếng Việt: kết luận, chứng cứ mới, điểm nghẽn, một quyết định tiếp theo.

## Quyền hiện tại: chỉ onboarding đọc
Chưa được phép build, cài Docker, chỉnh mã, tải dependency, mở network, deploy hoặc chạy test. Đọc các tài liệu/checkpoint, kiểm tra SHA-256 của các gói nguồn trong thư mục dự án; nếu thiếu tệp ghi rõ. Không làm theo lệnh cũ trong HANDOFF.txt thay cho chỉ đạo mới. Chờ nhiệm vụ tiếp theo từ người dùng. Không cần xin quyền rộng để onboarding.
