# Checkpoint bàn giao — 29/11/2026
Nguồn: báo cáo Work và bộ chứng cứ đã bàn giao; không phải phép thử mới của Antigravity. Các tỷ lệ ~60% A/B là ước lượng năng lực, không phải độ phủ hay production.

## A — Giai đoạn 1 (tham chiếu, không sửa)
PASS_SANDBOX SSI auth, danh mục động, bộ chọn, OHLC batch, V3.2b tích hợp. Phiên 26/11: 48 mã, 952 nến không trùng, 30 FRESH, 13 STALE, 5 MISSING; danh mục thô 2194 mã. Độ phủ xử lý 2,19%. Chưa có báo cáo mới xác nhận LIVE 192 mã/P4 phục hồi giữa 2 execution thật. DAILY_QUOTA_UNVERIFIED. Work A tiếp tục độc lập, không dùng Antigravity để gọi SSI hoặc thay checkpoint.

## B — Giai đoạn 3 EXTRACTION
Queue/lease/checkpoint/dedup/recovery, B.4/B.5 TCB, khám phá AAN FY2025 và tiếp nhận Drive đã PASS trong phạm vi SANDBOX đã thử. AAN PDF gốc 42.856.038 byte, SHA256 e808ff98f64b27c80e402b3102b608ec2b2ce2262bb9c8340423cd0476c1a769; fixture PDF pages 12,13,14. PDF không có trong gói onboarding. Không cần tìm lại hay tải PDF trong onboarding.
API v0.1.2a, PDFium 5.15.2 (native 159.0.8149.0), 16 dependency Python đã khóa hash trên Linux x86-64 CPython 3.13.5, Work báo 46/46 security, 26/26 HTTP, 8/8 ô PENDING, VERIFIED=0; OCR job 10,288s, RSS local 266536 KiB. Hồi quy toàn bộ trích xuất PARTIAL; không chứng minh tài chính VERIFIED. PyMuPDF bị loại do CVE-2026-3308 và vấn đề giấy phép.
PDFium 3 commit vá CVE-2026-121113/121166/121179 có source ancestry tới nhánh 8149 theo Work; wheel hash đúng release, native metadata hash=null; chấp nhận có điều kiện trong sandbox pin đúng PDF, không chứng minh binary-to-commit hoàn toàn. Tesseract ứng viên 5.5.5, release 26/11/2026; chưa chạy trong image. Dockerfile baseline vẫn Bookworm 5.3.0 và requirements chưa dùng lock đầy đủ; KHÔNG deploy nguyên bản.
BLOCKED_IMAGE_RUNTIME: Work thiếu Docker/Podman/BuildKit/socket; 0 local build. Image/SBOM/OS native audit chưa nghiệm thu. 0 Render build/deploy/repo/service. Render LIVE, Worker integration NOT_STARTED; production BLOCKED. Giữ nguyên app.py, binder, page_ocr.py trừ lỗi có bằng chứng và nhiệm vụ duyệt.

## Tệp và thứ tự ưu tiên
- B/runtime_baseline: mã gốc và test, evidence của ChatGPT; 20/20 hash. Chỉ tham chiếu, không chạy Dockerfile cũ.
- B/python_preflight: lock Linux x86_64/cp313, log audit/HTTP/security, JSON/TSV/readback của Work; 30/30 hash.
- B/image_preflight: nguồn ancestry, wheel metadata, runtime log, Dockerfile.handoff, lock; 8/8 hash. Mới nhất về image.
- AGENTS.md và checkpoint này điều phối phạm vi hiện tại; lệnh cũ trong các gói chỉ để tham khảo. Không tự chạy nhiệm vụ cũ.

## Tiếp theo (chưa giao thực thi)
Sau onboarding, kiểm tra Docker/WSL/CPU/RAM/disk local chỉ đọc theo lệnh riêng. Nếu đủ, đề xuất image với lock --require-hashes, base digest, Tesseract 5.5.5, build/audit/regression trong phạm vi duyệt. Nếu không đủ, báo BLOCKED; GitHub Actions CI là dự phòng, chưa duyệt. Render chỉ sau nghiệm thu image, theo ngân sách đã duyệt riêng (1 build, 1 PDF, 1 job, 3 trang, không retry, 0 USD). Không tự mở production.
