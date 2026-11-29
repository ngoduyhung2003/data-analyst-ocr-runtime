# DATA ANALYST — Bộ ứng viên CI OCR Runtime (M2 Handoff)

Bản M2 đã được ChatGPT rà soát và sửa lớp CI; manifest này chỉ bao gồm 19 tệp upload ngoài chính manifest. Không đưa 2 báo cáo local lên repository. Giữ nguyên baseline runtime và lock.

Bộ thư mục `B/ci_candidate/` chứa mã triển khai và GitHub Actions workflow ứng viên cho **Giai đoạn 3 — Luồng B (`EXTRACTION`)**, chuẩn bị cho phép kiểm chứng Linux `amd64` container trên GitHub Actions Free.

> **Cảnh báo:** Đây là gói chuẩn bị tĩnh M2 (`PASS_ISOLATED`). Không được tạo repository, push code hoặc chạy CI khi chưa có nghiệm thu của ChatGPT Master Supervisor và phê duyệt của Owner. `BLOCKED_IMAGE_RUNTIME` chưa được tháo gỡ trong M2.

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
