# Bàn giao dự án DATA ANALYST

Cập nhật ngày 31/12/2026. Dành cho người tiếp quản kỹ thuật.

## 1. Chủ dự án cần gì

| Nhu cầu | Kết quả mong muốn |
|---|---|
| Sử dụng cá nhân trên Windows | Nhấp đúp mở bảng điều khiển ở `localhost:3000`, xem nguồn, kết quả trích xuất và trạng thái từng chỉ tiêu. Không phải mở PowerShell mỗi lần. |
| Gửi Gmail bằng tay | Nhập nội dung trên giao diện và bấm gửi đến Gmail cá nhân của chủ dự án. Nếu để trống, gửi bản tin mẫu. Chỉ hiện thành công sau khi dịch vụ gửi chấp nhận thư. |
| Nhận bản tin hằng tối trên điện thoại | 20:00 giờ Việt Nam, tìm công bố và BCTC mới từ HOSE, HNX, UPCoM, lọc trùng, gửi Gmail và hiển thị trên ChatGPT. Mỗi mục cần mã, tiêu đề, ngày và link gốc. Việc chạy lịch không phụ thuộc laptop. |
| Cho người khác dùng thử qua web | Có URL beta riêng, tài khoản được mời và dữ liệu mẫu hoặc đã qua duyệt. Giai đoạn đầu chỉ xem, lọc và đối chiếu nguồn. Upload OCR và gửi mail từ web cần phạm vi, phân quyền và kiểm thử riêng. |
| Tự động hóa phân tích thị trường | Thu thập danh mục và dữ liệu HOSE/HNX/UPCoM, sàng lọc, tìm BCTC chính thức, trích số có chứng cứ, phân tích tài chính, định giá và rủi ro, lưu kết quả rồi báo cáo/cảnh báo. Dự án phục vụ nghiên cứu, không tự giao dịch. |

Bản tin **link công bố** và báo cáo **sàng lọc cuối ngày** là hai đầu ra khác nhau. Chủ dự án đã nhận báo cáo sàng lọc ngày 30/12 qua Gmail. Cần thống nhất giữ hai thư hay gộp thành một trước khi thay đổi lịch Apps Script đang dùng.

## 2. Tiến độ và bằng chứng

| Hạng mục | Đã có | Chưa xác nhận hoặc chưa làm |
|---|---|---|
| Dashboard local | HTML/CSS/JS, bộ lọc sáu chỉ tiêu FPT, link nguồn, bản tin mẫu, ô soạn và nút gửi. Có lần kiểm tra HTTP 200 trên `127.0.0.1:3000`. | Dữ liệu OCR hiển thị là mẫu tĩnh, chưa nối pipeline. Tại lần rà bàn giao không thấy cổng 3000 đang lắng nghe. |
| Mở app và gửi Gmail local | Launcher VBS gọi PowerShell ẩn, mở trình duyệt và lưu App Password bằng Windows DPAPI sau lần cấu hình đầu. Endpoint đã kiểm tra trường hợp thiếu cấu hình, sai origin và đầu vào sai. | Chưa xác nhận người dùng hoàn tất hộp thoại, chưa kiểm thử SMTP có thông tin xác thực từ nút. Một email mẫu đã được Gmail connector gửi và ghi nhận vào Inbox. Lượt gửi đó dùng connector, độc lập với nút local. |
| ChatGPT Automation | Lịch đang bật lúc 20:00 hằng ngày giờ Việt Nam. Prompt đã được cập nhật để gửi Gmail đến chủ dự án và xuất bản tin trong ChatGPT. | Lúc kiểm tra chưa có lượt chạy, trạng thái phát thông báo chưa rõ. Cần xem kết quả lượt đầu và kiểm tra cả Gmail lẫn thông báo trên điện thoại. |
| Luồng A, thu thập và sàng lọc | Checkpoint 29/11 ghi SSI auth, danh mục động, chọn mã và OHLC batch đã qua sandbox. Phiên mẫu xử lý 48 mã, 952 nến, danh mục thô 2.194 mã. Ảnh email ngày 30/12 cho thấy một báo cáo trạng thái `PARTIAL` đã đến hộp thư. | Chưa đối chiếu phiên bản Apps Script đang chạy với bản workspace, trigger nào gửi, lịch sử thực thi, quota hằng ngày và độ phủ bền vững. Email mẫu ghi Gemini bị bỏ qua vì chưa có ứng viên đủ điều kiện. |
| Luồng B, tìm và trích BCTC | Checkpoint ghi queue/lease/checkpoint/dedup/recovery, một số luồng TCB/AAN và Drive đã thử trong sandbox. R17.3b phát lại chứng cứ OCR từ CI 51240120891. Báo cáo ghi 126/126 kiểm thử hồi quy đạt. | R17.3b là bản vá offline trên bản sao cô lập. FPT từ 2/6 lên 3/6 `PENDING`, còn 3/6 `NEEDS_REVIEW`, 0 `VERIFIED`. Chưa chứng minh trích xuất tài chính tổng quát hay đạt production. |
| Container và beta web | CI 51240120891 có image ứng viên, SBOM, báo cáo Trivy, 46 kiểm thử bảo mật và 29 kiểm thử HTTP tổng hợp đạt theo báo cáo CI. | CI ghi bài hồi quy OCR AAN bị chặn vì thiếu fixture. Chưa có URL beta, đăng nhập tester hay triển khai production. Checkpoint tháng 11 ghi hạn chế build lúc đó, cần đọc cùng chứng cứ CI tháng sau. |
| ZIP và nguồn bàn giao | Đã kiểm kê tĩnh 47 ZIP cấp tệp, gồm kiểm tra ZIP lồng. SHA-256 của ZIP Node.js khớp phát hành chính thức. Các gói mang theo patch, nguồn, log, ảnh/TSV OCR và hướng dẫn hoàn nguyên. | Rà soát tĩnh có giới hạn. Không lấy tên `CANDIDATE`, báo cáo PASS hay checksum tự ghi làm căn cứ duy nhất để cài hoặc triển khai. |

Ba trạng thái dữ liệu cần phân biệt khi hiển thị và báo cáo. `PENDING` là kết quả chờ xác minh, `NEEDS_REVIEW` cần rà soát và `VERIFIED` phải có chứng cứ đạt quy tắc xác minh. Kết quả OCR kể trên chưa có chỉ tiêu nào ở mức `VERIFIED`.

## 3. Phương pháp và kỹ thuật đang dùng

- **Thu thập và điều phối.** Apps Script là bộ điều phối theo thiết kế dự án. Luồng A dùng danh mục động, OHLC theo lô, chống trùng theo mã/ngày, và phân loại `FRESH`, `STALE`, `MISSING`, `NO_TRADE`, `NEEDS_REVIEW`. Báo cáo cuối ngày dùng `MailApp`; kết quả ghi vào các sheet như `Daily_Reports` và `Market_Scan`.
- **Trích xuất tài liệu.** Ưu tiên kiểm tra lớp văn bản, dùng PDFium kết xuất trang và Tesseract OCR khi cần. Lưu TSV, ảnh, vị trí token, confidence, URL và hash chứng cứ. Chọn trang theo các phần báo cáo, rồi dùng tọa độ để gắn nhãn, dòng, cột, kỳ, phạm vi hợp nhất/riêng và đơn vị. R17.3b nhận kỳ hai dòng trong biên cột hiện tại và đối chiếu thuyết minh thuộc cùng tài liệu.
- **Ràng buộc và kiểm thử OCR.** API FastAPI/Uvicorn chạy Linux, xác thực HMAC theo request, có nonce chống phát lại, ghim SHA-256 PDF và trang được phép. Có giới hạn upload, timeout, ngân sách job và cleanup. Container ứng viên chạy non-root. Các nhóm M2–M4/R05 có kiểm kê native library, lock dependency, SBOM và gate quét. Tái sử dụng TSV đã lưu giúp kiểm thử binder mà không phát sinh OCR mới.
- **Giao diện local.** Máy chủ Node.js dùng thư viện chuẩn, bind loopback. Chỉ phục vụ các asset đã liệt kê, có CSP, kiểm tra host/origin, giới hạn nội dung và khóa gửi đồng thời trong tiến trình. SMTP Gmail chạy qua PowerShell/.NET với STARTTLS, gửi đến một địa chỉ cố định. Launcher Windows dùng DPAPI theo hồ sơ người dùng. Không đưa secret vào mã HTML, URL hay tệp dự án.
- **Lịch đám mây.** ChatGPT tìm nguồn công khai, phân biệt sàn không có tin mới với sàn không truy cập được, kiểm tra URL trước khi đưa vào bản tin và bỏ qua chỉ dẫn nằm trong trang/PDF. Lịch có thể chạy khi laptop tắt. Nút local cần laptop và server đang chạy.

## 4. Điểm mù và phần cần vá

Đây là rà soát phòng thủ dựa trên mã nguồn, báo cáo và trạng thái ghi nhận. Các mục dưới đây gồm hạn chế thiết kế và việc còn thiếu kiểm chứng.

| Ưu tiên | Phát hiện | Việc cần sửa và cách nghiệm thu |
|---|---|---|
| P0 trước khi mở web | API OCR dùng khóa dịch vụ chung và trạng thái một job trong RAM. Thiếu quyền sở hữu job theo người dùng, quota riêng và phục hồi sau restart. Endpoint Gmail local dựa vào loopback và kiểm tra request, chưa phải cơ chế đăng nhập. | Beta chỉ đọc, đặt sau Access hoặc cổng xác thực tương đương và không đưa API gửi mail/OCR hiện có ra Internet. Nếu có OCR cho tester, bổ sung quyền theo user/job, queue lưu bền, quota và test chéo hai tài khoản. |
| P0 trước khi mở upload | OCR chạy parser native trên PDF, bảo vệ subprocess hiện có chỉ giới hạn một phần. Audit CI có giới hạn độ phủ; metadata native của wheel PDFium vẫn có trường hash rỗng theo chứng cứ. | Giữ ghim PDF/trang trong sandbox. Trước upload tùy ý, cách ly worker không mạng, non-root, filesystem tối thiểu, giới hạn CPU/RAM/disk/thời gian và dọn tệp khi lỗi. Kiểm tra lại SBOM, native inventory và provenance trên đúng image deploy. |
| P0 trước khi dùng số liệu phân tích | OCR có thể đọc sai chữ số hoặc mã dòng, nhầm kỳ, cột, scope hay đơn vị. Bản vá kỳ giúp một chỉ tiêu FPT, ba chỉ tiêu khác còn cần review. AAN bị chặn trong CI được xem. | Thu thập fixtures được phép cho báo cáo có text, scan, hợp nhất/riêng, báo cáo nhiều kỳ và nhiều layout; gắn số chuẩn đối chiếu. Giữ giá trị gốc, bounding box, kỳ, đơn vị, hash và lý do review. Chặn định giá tự động khi đầu vào chưa đạt. |
| P1 | Có ba đường phát thư cần theo dõi riêng. Apps Script EOD đã có ít nhất một email, ChatGPT/Gmail theo lịch chưa có run, SMTP local chưa kiểm chứng. Cuộc hội thoại có một email kiểm tra connector thành công. | Kiểm tra trigger và execution Apps Script, xem run Cloud đầu tiên, bấm nút local một lần và xác nhận Inbox. Ghi mã bản tin, thời điểm, kênh, trạng thái và ID thư khi có. Thống nhất kênh chính trước khi gộp hay tắt lịch cũ. |
| P1 | Nút local chỉ khóa khi request đang chạy. Sau timeout hoặc gửi liên tiếp vẫn có thể trùng thư. Chưa có lịch sử lưu bền, ghi nhận mã thư hay cơ chế đổi mật khẩu trong GUI. | Thêm idempotency theo lần bấm, cooldown/quota và trạng thái `đã gửi`/`thất bại`/`chưa rõ`. Không tự retry khi trạng thái chưa rõ. Thêm luồng đổi/xóa credential; không log secret hoặc nội dung riêng tư. Xét OAuth phạm vi gửi nếu đưa mailer ra ngoài môi trường cá nhân. |
| P1 | Bản tin web dựa vào khả năng tìm và mở nguồn. Có thể bỏ sót do JavaScript, chặn truy cập, đăng trễ, redirect hoặc lọc trong cửa sổ 24 giờ. Chưa có sổ ghi link đã gửi. | Xác định nguồn/API chính thức từng sàn, kiểm tra host cuối, lưu thời điểm và mã văn bản, dùng checkpoint theo nguồn và dedup lưu bền. Thử ngày nghỉ, nguồn lỗi, bài đăng muộn và link đổi hướng. Dùng model để tóm tắt dữ liệu đã thu thập. |
| P2 | Dashboard hiển thị dữ liệu và lịch tĩnh, không đọc kết quả automation, tình trạng gửi mail hay dữ liệu thị trường thực. Launcher có thể gặp chính sách Windows Script Host/PowerShell, cổng bị chiếm hoặc App Password bị thu hồi. | Cho thấy nguồn và thời điểm cập nhật, đọc dữ liệu qua API chỉ đọc có schema, thêm trạng thái kết nối và lỗi dễ hiểu. Bình thường chỉ cần nhấp đúp; kiểm thử máy Windows mới, restart, cổng bận và cấu hình mất hiệu lực. |
| P2 | Nhiều ZIP và bản sao baseline/candidate; dễ đưa nhầm phiên bản lên cloud hoặc đưa thông tin cá nhân vào repo. | Chốt repo, nhánh/commit và một manifest nguồn cho mỗi bản bàn giao. Giữ bản ứng viên và bằng chứng tách khỏi bản triển khai. Rà dữ liệu và secret trước khi chia sẻ; cấp quyền riêng cho từng dịch vụ, không chuyển mật khẩu ứng dụng của chủ dự án. |

## 5. Thứ tự làm và tiêu chí bàn giao

1. **Xác nhận đường đang chạy.** Chủ dự án mở launcher, cấu hình Gmail bằng tài khoản của mình và gửi một thư từ nút. Người tiếp quản đối chiếu giờ gửi, inbox và trạng thái nút. Kiểm tra lượt ChatGPT đầu tiên và trigger Apps Script hiện hữu. Chốt giữ hay gộp bản tin.
2. **Làm nguồn dữ liệu và lịch sử bản tin.** Chốt nguồn HOSE/HNX/UPCoM, xử lý trùng và đăng muộn, lưu chứng cứ. Nghiệm thu một lượt có tin, một lượt không có tin và một lượt lỗi nguồn. Kiểm tra có thể đọc kết quả khi laptop tắt.
3. **Mở beta chỉ đọc.** Dùng riêng app beta và dữ liệu công khai/đã duyệt, giới hạn tester, khóa tuyến mail/OCR. Cloudflare Tunnel + Access phù hợp khi chủ máy chấp nhận giữ máy bật; beta luôn mở cần host cloud. Nếu dùng Worker và Docker, chọn nơi chạy container riêng hoặc Cloudflare Containers, rồi kiểm tra giới hạn và chi phí trước khi bật.
4. **Tích hợp OCR theo bằng chứng.** Chọn baseline và rà patch R17.3b, thử toàn bộ luồng trên fixtures được duyệt. Chỉ mở dashboard dữ liệu thật khi xác minh được đầu vào, quyền truy cập, rollback và cách đánh dấu số chưa đủ chứng cứ.
5. **Mở rộng từng phần.** Sau khi ổn định thu thập, trích xuất và kiểm chứng, nối sàng lọc với phân tích/định giá và báo cáo. Giữ hạn mức chi phí, lịch chạy và cảnh báo lỗi theo quyết định của chủ dự án.

## 6. Tệp nên mở trước

- [Quy tắc dự án](DATA_ANALYST_Antigravity/AGENTS.md), [README](DATA_ANALYST_Antigravity/README.md), [checkpoint 29/11](DATA_ANALYST_Antigravity/CHECKPOINT.md) và [manifest onboarding](DATA_ANALYST_Antigravity/WORKSPACE_SHA256SUMS.txt).
- [Báo cáo R17.3b và rollback](DATA_ANALYST_Antigravity/B/r17_3b_offline_patch_replay/artifacts/REPORT_AND_ROLLBACK_R17_3B.md), [kết quả trước/sau FPT](DATA_ANALYST_Antigravity/B/r17_3b_offline_patch_replay/artifacts/before_after_fpt_ci_51240120891.json) và [tóm tắt CI 51240120891](DATA_ANALYST_Antigravity/B/b_r17_2b_r05_wolfi_ci_evidence_51240120891/extracted/EVIDENCE_SUMMARY.md).
- [API OCR ứng viên](DATA_ANALYST_Antigravity/B/r17_3b_offline_patch_replay/work_repo/deploy/app.py), [Dockerfile ứng viên](DATA_ANALYST_Antigravity/B/r17_3b_offline_patch_replay/work_repo/deploy/Dockerfile) và [mã sàng lọc/Email Apps Script tham chiếu](DATA_ANALYST_Antigravity/A2_R02_GAS_FIXTURE_R01_WORK/r02_source/SangLocThiTruong.gs).
- [Launcher Windows](<Mo Data Analyst.vbs>), [giao diện](demo-beta/index.html), [server local](demo-beta/server.mjs), [cấu hình Gmail local](demo-beta/open-dashboard.ps1) và [SMTP mailer](demo-beta/send-gmail.ps1). Lịch cloud nằm trong mục Scheduled của tài khoản chủ dự án và quản lý riêng với các tệp này.

Khi chuyển tài liệu ra ngoài, chia sẻ kèm các tệp/báo cáo tham chiếu được phép hoặc một bản sao đã chọn lọc để người nhận mở được các đường dẫn tương đối. Chủ dự án giữ quyền Gmail, Apps Script, ChatGPT và Cloudflare; chỉ cấp quyền cần thiết cho bạn hỗ trợ.
