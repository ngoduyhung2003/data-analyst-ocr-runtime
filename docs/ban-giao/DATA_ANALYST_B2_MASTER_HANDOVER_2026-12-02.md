# DATA ANALYST — WORK B2 MASTER HANDOVER
**Ngày:** 02/12/2026 (Asia/Ho_Chi_Minh)  
**Vai trò:** Work B2 — tích hợp và nghiệm thu có kiểm soát, thay box Work B cũ; không phải Worker/repository mới.  
**Trạng thái:** Giai đoạn 3, EXTRACTION; `PARTIAL`, audit `BLOCKED`, chờ kết quả Antigravity binary/matcher.  
**Quyền hiện tại:** Chỉ tiếp nhận bàn giao. Không có phê duyệt mới cho commit, CI, VEX, Render hoặc OCR AAN thật.

## 1. Mục tiêu và Master Timeline V2.0
Mục tiêu bất biến: tự thu thập HOSE/HNX/UPCoM → sàng lọc rộng đến hẹp → hàng đợi → Worker tự tìm, đọc, kiểm chứng BCTC chính thức → phân tích tài chính, định giá/rủi ro → AI phản biện bổ sung → lưu chứng cứ và báo cáo/cảnh báo. Không giao dịch tự động, không thay Worker bằng AI thủ công. Apps Script/Sheets là lõi; OCR runtime Python hỗ trợ extraction, GitHub Actions dùng build/audit/test. Render chỉ được xem xét sau khi có chứng cứ và phê duyệt riêng.

Timeline cố định: (1) Luồng A thu thập thị trường; (2) sàng lọc/hàng đợi; (3) Luồng B tự khám phá, đọc/trích xuất/kiểm chứng BCTC; (4) nối tự động phân tích, định giá, rủi ro, báo cáo; (5) AI kiểm định bổ sung nếu có căn cứ; (6) tối ưu/lưu trữ. Tuân thủ Project Instructions V3.3. Không lập roadmap thay thế. A là ưu tiên; B xử lý khi không xung đột. Work A2 đang xử lý targeted readback V0.7, không đụng mã hoặc dữ liệu A.

Phân công: ChatGPT Master Supervisor quyết định/kiểm định; Antigravity phân tích binary và matcher; Work B2 tích hợp/nghiệm thu khi được giao; Gemini Deep Research đã bàn giao; Claude đã phản biện R1. Không lặp nhiệm vụ. Không tự tạo agent, Worker, trigger, spreadsheet, repository hay dịch vụ song song. Box B cũ lưu trữ, không xóa.

## 2. Nguồn và phạm vi kiểm định khi bàn giao
- [DIRECT GITHUB 02/12] Đọc nhánh main và danh sách runs: HEAD `504464987a087540f9de506cae5ce3fe588015e0`; cả 5 runs đã completed, không có CI đang chạy trong danh sách. Lượt trước Supervisor đã đọc job, artifact metadata, diff 6 tệp và log kết quả của M4. Không ghi GitHub.
- [DIRECT FILE 02/12] Đã mở `M4_R1_CI_artifact.zip`, kiểm tra SHA-256 hai lớp ZIP, CRC, manifest cuối 25/25 và manifest đã quét 22/22; đọc `EVIDENCE_SUMMARY.md`, `audit_gate_status.txt`, `SECRET_SCAN_RECEIPT.json`, `m4_runtime_probe.json`. Đã mở R1 audit review, R2 scope review và kiểm tra CRC/manifest 3/3, 4/4; đọc REVIEW.md, run.log R2. Đã đọc M4 offline runbook; archive CRC và SHA-256 khớp. Không chạy lại test suite, không kiểm tra binary thật hoặc Trivy thật trong lượt bàn giao.
- [HISTORICAL REPORT] Các checkpoint Apps Script, AAN, M3, Claude và kết quả Antigravity được giữ từ báo cáo lịch sử. Không coi đó là LIVE readback mới. Không thấy báo cáo hoàn tất binary/matcher sau checkpoint hết quota 21:27 ngày 01/12. Trạng thái Agent hiện tại cần Owner/Agent xác nhận ở đúng box Antigravity. Không suy diễn 3/5 bước là 60% tiêu chí kỹ thuật.

## 3. Các PASS lịch sử giữ nguyên (không hồi quy vô cớ)
- Queue, lease, checkpoint, recovery, dedup, tranh khóa, 6/6 integration, B.4/B.5 TCB trong phạm vi đã thử, handoff và CREATING. Không suy diễn TCB/AAN đã có VERIFIED tài chính.
- Cold run phi tài chính AAN FY2025 hợp nhất: B.4 tự khám phá tài liệu chính thức; Google Drive intake và DOCUMENT_ACCESS đã đạt trong phạm vi kiểm thử. PDF 42.856.038 byte, file ID `1NUmB8KriCW6H6GazOdrdRankjupfkbpm`, SHA-256 `e808ff98f64b27c80e402b3102b608ec2b2ce2262bb9c8340423cd0476c1a769`. Không dùng ID này hardcode trong logic chung. Không tải lại chỉ để lặp PASS. Tài liệu là fixture lịch sử, không cấp quyền chia sẻ hoặc tải PDF thật trong lượt mới.
- Drive OCR HTML export 200, 5.522.670 byte, 3.338 đoạn p, không có bảng; XDOC G1–G7 PASS_ISOLATED, fixture 3/3 VERIFIED; AAN thực 0/3 VERIFIED. Không nâng fixture thành production. Registry TA FY2025 270 → Q1/2026 280, TL 300, TE 400, TF 440 theo checkpoint lịch sử; giữ scope/kỳ/đơn vị/chuẩn kế toán, không tự sửa số bằng đẳng thức.
- Tách DOCUMENT_ACCESS / EXTRACTION / VERIFICATION / FINANCIAL_PERSISTENCE / END_TO_END. AAN real OCR image mới NOT_RUN; real VERIFIED=0. Chưa nghiệm thu tự động end-to-end.
- Lưu từng chỉ tiêu doanh nghiệp, URL chính thức, SHA-256, kỳ, riêng/hợp nhất, mã/tên, giá trị gốc/đơn vị/chuẩn hóa, dòng/cột/trang/vị trí có chứng cứ, ngữ cảnh, quy tắc kiểm tra, thời điểm, VERIFIED/PENDING/NEEDS_REVIEW. Thiếu bằng chứng thì NEEDS_REVIEW, chặn định giá. Không tự sửa OCR, không cài đáp án vào parser. Work đối chứng chỉ sau khi cố định kết quả Worker.

## 4. Repo và CI baseline đã nghiệm thu
Repository hiện có: https://github.com/ngoduyhung2003/data-analyst-ocr-runtime (private; quyền đọc không đồng nghĩa quyền chia sẻ). Không cần clone mới hoặc upload lại source đã commit chỉ để khôi phục ngữ cảnh.

| Run | Kết quả đúng phạm vi |
|---|---|
| 46253943044 | BUILD PASS; 61 HIGH/21 advisory, runtime chưa chạy |
| 46377044063 | REBUILT; 6 findings giảm, còn 55 HIGH/15 CVE; build PASS |
| 46426420328 | Native fix Tesseract 5.5.5 static PASS; runtime cleanup & audit fail; không dùng artifact cũ để chia sẻ do khoảng thiếu secret scan |
| 46645402627 | M3 Cleanup & Evidence Safety R2 PASS_SANDBOX; audit fail; commit `36f9e180a85b4f2f8375784ab880cfd06d585eab` |
| 46654109002 | M4 PASS_PROBE_SCOPE_ONLY; R2 regression PASS_SANDBOX; final gate failure do audit |

**Baseline mới nhất M4:**
- main `504464987a087540f9de506cae5ce3fe588015e0`
- Run `46654109002`, job `142665830312`, attempt 1; https://github.com/ngoduyhung2003/data-analyst-ocr-runtime/actions/runs/46654109002
- Image config ID `sha256:6f98ab2dbd5e69d3b03a05c1442c3f4259f8e71a2187c75909333bfe63a31d8a` (không phải OCI manifest digest).
- Artifact `15490942306`, 711.073 byte, outer SHA-256 `4b9eeda8b85afd489f520ad453ff0f4d6dca70cf706e717db1a2bda254372e88`, inner `83d5ce334cca15156949dba9304a15a31ceab3d08dccf27562f73c9f3e183c7d`. Library ID `libfile_085e9cf659f48191a270231be057041b`; [lien-ket-noi-bo-da-an]
- Chỉ 6 thay đổi được Owner duyệt và đã commit: `.github/workflows/ocr-runtime-ci.yml`, `SHA256SUMS.txt`, `UPLOAD_ALLOWLIST.txt`, `ci/verify_source_integrity.sh`, `deploy/Dockerfile`, `tests/m4_runtime_probe.py` (thêm mới). R2 Cleanup/Package, audit, app.py/page_ocr.py, dependency lock giữ nguyên theo preflight/diff.
- Source integrity PASS (21 allowlist, 20 hashes), BUILD PASS, NATIVE_INVENTORY PASS. Security 46/46 và HTTP synthetic 29/29. R2 receipt CLEAN, package_evidence success, SEALED_ARCHIVE_READBACK PASS, upload duy nhất ci_evidence.zip. Image gate=1, SBOM gate=1, secret gate=0; final gate FAIL là đúng thiết kế.
- 1/1 CI đã dùng hết quyền cũ, không retry. Runner 4m30s, workflow 5m18s theo Work. Peak 99,88 MiB/512 MiB, OOMKilled=false, CPU mẫu 0,14%. Không suy diễn telemetry synthetic sang PDF AAN thật/Render.

## 5. Runtime M4 — phạm vi PASS và giới hạn
- Build rootfs: 0 tệp thường còn SUID/SGID trên filesystem gốc; runtime probe đọc lại bản ghi build, không phải quét toàn filesystem runtime. SGID thư mục và file capabilities chưa kiểm kê.
- `protect_parent()` dưới UID 10001, không cờ Docker no-new-privileges trong riêng probe (giữ các cô lập còn lại): NNP 0→1, Dumpable 1→0. Đây là kiểm thử lời gọi hàm riêng, không phải startup Uvicorn không nhiễu hoặc Render. Không suy diễn Dumpable kế thừa qua exec (offline đã có con Dumpable=1).
- 60 mẫu page_ocr và 23 mẫu Tesseract, UID/NNP đúng; không thấy SQLite trong maps tại các mẫu. Không có thời lượng lấy mẫu thực tế; không chứng minh SQLite hoàn toàn vắng mặt hoặc không thể nạp. SQLite 3.46.1, ENABLE_FTS5 và ENABLE_SESSION đều bật ở process kiểm kê riêng. Static review 3 tệp app và 500 tệp site-packages theo mẫu, không phải call graph hoàn chỉnh.
- 18 Pillow bundled libs, gồm libtiff riêng `libtiff-20b7e810.so.6.3.0`; PDFium binary SHA-256 `c76dc0f7839644bfa7c3e3107a6068df714e339c861bb7d4519907b821d427f9`, metadata hash=null, binary-to-commit chưa chứng minh. fstab 0 mục rủi ro/sai format, Ghostscript không thấy qua PATH. Không suy PATH absence là filesystem proof.
- Tesseract 5.5.5 static; OCR scan-only PDF, giới hạn tài nguyên hiện có; OCR_AS_MB chưa được quyết định từ AAN thật. Bảo toàn app.py, page_ocr.py, coordinate_binder.py, dependency pins, tests, R2 receipt và rollback; không tự build Leptonica. Không hạ bảo mật để chạy trên Render.
- Claude độc lập R1: READY_FOR_BOUNDED_LIVE_CI, 0 BLOCKER/HIGH, 2 MEDIUM/3 LOW. MEDIUM: lấy mẫu SQLite có thể quá sớm; lỗi fstab/static/inventory có thể dừng probe, adjudication chưa thử offline đầy đủ. LOW: Dumpable trước phải có đối chứng (LIVE thực tế 1); file caps/SGID thư mục chưa đo; không suy từ probe sang startup/Render. Supervisor giữ R1, đã LIVE đúng phạm vi, không cần phản biện lại.

## 6. Audit checkpoint — 55 HIGH, 15 CVE, 0 CRITICAL
Mọi finding vẫn active. VEX được duyệt=0. M4 không giảm số finding. So sánh package/version/PURL và finding R2–M4 khớp theo Work và review đã lưu. Phân nhóm theo hồ sơ R1/R2: 4 draft strongest (3 CVE), 34 fan-out hypothesis, 17 giữ lại ngoài phạm vi. 4 ứng viên mạnh: CVE-2026-52490/libtiff6 (tiffcrop), CVE-2026-9538/perl-base (Archive::Tar), CVE-2026-16742/libsystemd0 và libudev1 (systemd-homed). Không mặc nhiên NOT_AFFECTED. Cần advisory chính thức, exact installed package/architecture/epoch, provenance, hash binary, link/build proof và giới hạn.

35/38 ứng viên khác qualifier upstream; 8/38 khác biểu diễn epoch bsdutils/login (overlap). 49/55 khác PURL theo R1. Không xóa qualifier/epoch để khớp rộng. 532 assertion Python nội bộ: 38 positive + 494 negative, mô hình tài liệu 30/38 image→SBOM, 3/38 reverse. KHÔNG phải actual matcher. Trivy 0.76.2 execution NOT_RUN trong nghiên cứu Supervisor. CycloneDX root không có PURL OCI, raw Trivy metadata không có RepoDigests; config ID không phải manifest digest. Chưa đủ để chứng minh VEX image-level portable.

Các nhóm còn lại: util-linux 36 findings, OpenSSL 6, ncurses 4, SQLite 3, systemd 2, TIFF 2, ACL 1, Perl 1 (tổng 55). Gemini nghiên cứu đã bàn giao RESEARCH_PARTIAL; không lấy báo cáo làm bằng chứng cuối. Không khẳng định hiện chưa có bản vá nếu không kiểm tra mới. Không trộn Debian sid hoặc tự rebuild Leptonica. Chưa có căn cứ phê duyệt VEX/ignore rule nào. Không sửa severity, không giảm audit gate, không dùng wildcard CVE hoặc package-only exemption. Không suy static/absence mẫu = not affected. Native scanner coverage vẫn có giới hạn.

## 7. Tài liệu nguồn đang có (chỉ đọc phần cần thiết khi có nhiệm vụ)
| Tệp | Byte | SHA-256 / vai trò |
|---|---:|---|
| M4_R1_CI_artifact.zip | 711073 | `4b9eeda8b85afd489f520ad453ff0f4d6dca70cf706e717db1a2bda254372e88` — LIVE; manifest 25/25, 22/22 |
| DATA_ANALYST_M4_AUDIT_APPLICABILITY_REVIEW_R1.zip | 48732 | `089bedcafdc20019aa48cfd24bac38296404abef70ee791b4c7c1e681e1ca37c` — 55 findings, 22 packages; manifest 3/3 |
| DATA_ANALYST_M4_AUDIT_SCOPE_R2.zip | 14029 | `ed0b9f6bfd723e1ae22274acde5a7ac080272adc6c1136caa35197120f3715e9` — 38 ứng viên; manifest 4/4 |
| DATA_ANALYST_M4_HARDENING_R1_OFFLINE.zip | 83882 | `e520353abdd5e25b6cf9960b9186d5895ea64103afcb4dd90f1bba24bed83cba` — lịch sử candidate đã commit, không upload lại |

Các ZIP do Owner đã lưu. Không nhất thiết đính kèm lại tất cả lúc khởi tạo B2. GitHub và Library là nguồn chứng cứ, không suy link là quyền truy cập. Nếu thiếu bytes cần thiết, đề nghị đúng tệp, không dựng lại theo suy đoán. Kiểm tra quyền trước khi gửi nguồn cho agent khác. Không xuất secret, token, raw env, tệp nhạy cảm, PDF doanh nghiệp ngoài phạm vi cho phép.

## 8. Nhiệm vụ đang dang dở và bước tiếp theo DUY NHẤT
Antigravity `M4 BINARY APPLICABILITY & TRIVY MATCHER VERIFICATION`, cùng workspace DATA ANALYST Luồng B, Carbon Medium / Request Review, đã nhận ba ZIP ở mục 7 (M4 LIVE, R1 review, R2 scope). Lượt cuối 01/12 báo BLOCKED_QUOTA, 3/5 bước UI, 41 phút; thông báo refresh 23:22:11. Chưa có báo cáo hoàn thành được xác minh ngày 02/12. Không tự đánh dấu PASS, không tự retry hay giao trùng. Owner kiểm tra đúng box; nếu quota cho phép tiếp tục từ checkpoint, dùng lại tệp trung gian. Không bật Overages.

Output dự kiến `DATA_ANALYST_M4_BINARY_MATCHER_VERIFICATION.zip`: 38 rows, advisory/official exact package provenance/hash, binary/linkage evidence, applicability, justification nếu đủ, invalidation conditions; actual Trivy 0.76.2 fixture tests với positive/negative controls hoặc NOT_RUN/BLOCKED; tách BINARY_APPLICABILITY / TRIVY_MATCHER / OVERALL_STATUS. Không áp VEX, không repo mutation. Không ép 38 PASS; 17 retained ngoài phạm vi giữ nguyên.

Sau khi Antigravity bàn giao, **Supervisor kiểm định trước** và quyết định một bước nhỏ có giá trị (không mặc định tạo thêm một vòng nghiên cứu hoặc CI). Work B2 chỉ nhận nhiệm vụ mới sau quyết định đó. Nếu Antigravity vẫn bị blocker công cụ/nguồn, ghi nguyên nhân và phương án thực thi nhỏ nhất; không bắt đầu lại. Nếu cần LIVE verification, phải có ứng viên, phạm vi, budget, backup/rollback, không xung đột, Owner approval riêng. Không dùng quyền 1/1 CI cũ. Nếu VEX hợp lệ được đề xuất, phải bound exact artifact/package identity, test actual matcher đúng version & negative controls, preserve raw scan, fail-closed; VEX chưa được phê duyệt. Nếu vẫn còn findings không có phương án, audit tiếp tục BLOCKED; Supervisor đánh giá phương án an toàn, không tự bỏ gate. Render và AAN thật chỉ sau phê duyệt riêng, không coi M4 probe là Render PASS.

## 9. Tài nguyên, bảo mật, rollback
- Work trước M4 (ảnh Owner 01/12 20:04): 5h 85% còn, weekly 9% còn, credits 0. Sau M4 và hiện 02/12 UNMEASURED, cần đo trước khi có nhiệm vụ Work mới. Không coi box mới reset quota hoặc chắc chắn tiết kiệm. Work mặc định Sol/Light/Standard nếu có, nâng effort khi có lý do.
- GitHub compute sau M4 theo Work 0,06/12 USD, storage 0/0,5 GB, billable 0 USD; chưa đo lại 02/12. Ngân sách mới = 0 commit, 0 CI, 0 chi phí tới khi Owner duyệt. Không tự bật Billing, mua credits, cấp quyền, đổi key, mở scope, bật GeminiFreeGate.
- Giữ audit raw outputs, R2 sealed archive, secret receipt, manifest/hash readback. Nếu có sửa sau này, backup Git tree/source trước; rollback bằng revert commit cụ thể được duyệt sau khi kiểm tra xung đột, không force-push/reset lịch sử. Không xóa evidence đã thu; nếu gate fail báo đúng phạm vi, không tự retry. Production chỉ sau PASS_SANDBOX tương ứng + tác động/backup/rollback + Owner duyệt. Không giao dịch.

## 10. Khởi tạo B2 — không phải lệnh LIVE
Đọc tài liệu này và Project Instructions V3.3. Xác nhận đúng project và checkpoint, PASS cần bảo toàn, audit blocker và việc Antigravity chưa bàn giao. Không đọc lại cả lịch sử Work B, không nghiên cứu lại CVE, không chạy lại CI hoặc preflight rộng khi chưa có bản ứng viên mới. Không thực hiện side effect. Nếu cần nêu thiếu chứng cứ cụ thể. Chốt `CONTEXT_READY — WAITING_FOR_ANTIGRAVITY_EVIDENCE` trong phạm vi thông tin hiện có, hoặc cập nhật chỉ khi có báo cáo mới thực sự được cung cấp. Dừng. Khi Supervisor giao nhiệm vụ tiếp theo, kiểm tra nguồn/HEAD/budget/quyền phù hợp tại thời điểm đó.
