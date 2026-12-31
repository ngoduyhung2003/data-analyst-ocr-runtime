# DATA ANALYST — Bộ ứng viên CI OCR Runtime (M3 Audit Remediation)

Bản vá M3 kế thừa trực tiếp từ `DATA_ANALYST_M2_CI_REVIEWED.zip` (commit `b2939ba17b5d04bad60f20a9ac718757defe2aad`, Run `46253943044`); manifest `SHA256SUMS.txt` chỉ bao gồm đúng 19 tệp upload ngoài chính manifest. Các tài liệu kiểm định local (`M3_ADVISORY_CLASSIFICATION.md`, `VEX_DRAFT_PROPOSAL.openvex.json`, `DIFF_FROM_M2_REVIEWED.patch`, `STATIC_REVIEW_REPORT_M3.md`, `HANDOFF_ALL_SHA256SUMS.txt`) không đưa lên repository.

Các thay đổi có mục tiêu trong `B/ci_candidate_m3_remediation/`:
- Vá Debian DSA-6657-1 (`libzstd1=1.5.7+dfsg-1+deb13u1`) cho `CVE-2026-124851` với kiểm tra fail-closed và lưu `apt-cache policy`.
- Xóa sạch toàn bộ mã, `_vendor`, `dist-info`, binary `pip*` và `ensurepip/_bundled` khỏi final runtime image; tách bước pre-provision `tests/requirements-test.lock` ra container helper bên ngoài final runtime image.
- Giữ nguyên 100% `app.py`, `page_ocr.py`, `coordinate_binder.py`, 16 dependency runtime khóa hash, G0–G7, và cổng Trivy fail-closed (không `--ignore-unfixed`, không hạ severity, không tự áp dụng VEX chưa được phê duyệt).
- Cho phép bước kiểm thử runtime cô lập chạy thu thập chứng cứ sau khi build thành công, nhưng bước cuối `Enforce mandatory audit and runtime gates` vẫn **fail-closed** nếu Trivy hoặc runtime thất bại.

> **Cảnh báo:** Chỉ là gói chuẩn bị offline M3 remediation. Không push, không chạy CI, không tạo repo mới, không deploy Render khi chưa có kiểm định của ChatGPT Master Supervisor và phê duyệt của Owner.

---

## 1. Phạm vi tệp được phép đưa lên GitHub
Chỉ upload **đúng 20 tệp** liệt kê trong `UPLOAD_ALLOWLIST.txt`. Không upload toàn bộ workspace, không upload `STATIC_REVIEW_REPORT.md`, `M2_HANDOFF_REPORT.md`, không upload bất kỳ tệp PDF, secret, token hay log nào.

## 2. Điều kiện mở khóa trước khi kích hoạt M3
1. **Billing Gate (`BLOCKED_BILLING_GATE` → mở khi xác minh đủ):**
   - Xác nhận tài khoản ở gói **GitHub Free**, chưa gắn thẻ/phương thức thanh toán hoặc đã bật **Spending limit = $0** cho GitHub Actions & Packages (cơ chế chặn vượt hạn mức phải được xác minh trực tiếp trong GitHub Billing UI bởi Owner).
   - Repository tạo mới bắt buộc ở chế độ **Private**.
   - Chỉ sử dụng standard runner `ubuntu-24.04`, `workflow_dispatch`, tối đa 1 lượt chạy/lần kiểm chứng (`timeout-minutes: 30`), artifact retention 1 ngày, tổng artifact <= 10 MB.
2. **OCR Fixture Gate (`BLOCKED_FIXTURE`):**
   - M3 mặc định chạy `tests/test_security.py` (46/46 API security) và `tests/test_container_http_synthetic.py` (synthetic image-only PDF để chứng minh PDFium 5.15.2 + Tesseract 5.5.5 + `vie+eng` + `configs/tsv` + `cgroup` telemetry + container restart).
   - **Không** dùng synthetic fixture để tuyên bố OCR AAN đã PASS. Hồi quy trên PDF gốc AAN (`42.856.038` byte, SHA-256 `e808ff98...`) giữ nguyên trạng thái `NOT_RUN (BLOCKED_FIXTURE)` cho đến khi có quy trình tiếp nhận an toàn được duyệt riêng.

## 3. Quy trình bàn giao sang Private Repository (chỉ thực hiện ở M3 sau khi được duyệt)
1. Tạo thư mục sạch bên ngoài workspace này (hoặc clone repository Private trống).
2. Sao chép **chỉ đúng 20 tệp** có tên trong `UPLOAD_ALLOWLIST.txt` giữ nguyên cấu trúc đường dẫn tương đối và xuống dòng LF.
3. Kiểm tra lại cục bộ `sha256sum -c` theo `SHA256SUMS.txt` (ngoại trừ chính `SHA256SUMS.txt`) và xác nhận `git status` không chứa tệp lạ, PDF, secret hoặc log.
4. Commit & push lên nhánh chính của Private Repository, sau đó kích hoạt thủ công **1 lượt duy nhất** workflow **OCR Runtime Candidate Verification** (`workflow_dispatch`) trên tab Actions.
5. Tải artifact `ocr-runtime-ci-evidence` (retention 1 ngày) để nộp ChatGPT Master Supervisor nghiệm thu M3.
