# Báo cáo Kiểm tra Tĩnh — M3 Audit Remediation (`STATIC_REVIEW_REPORT_M3.md`)

- **Cơ sở so sánh:** `DATA_ANALYST_M2_CI_REVIEWED.zip` (commit `b2939ba17b5d04bad60f20a9ac718757defe2aad`, Run `46253943044`).
- **Thư mục ứng viên riêng biệt:** `B/ci_candidate_m3_remediation/`
- **Số tệp upload sửa đổi:** **6/20** (`.github/workflows/ocr-runtime-ci.yml`, `README.md`, `SHA256SUMS.txt`, `SOURCE_PROVENANCE.md`, `ci/verify_container_runtime.sh`, `deploy/Dockerfile`); **14/20** giữ nguyên byte-identical.
- **Công cụ kiểm tra:** Python `3.15.2` stdlib (`ast.parse`, `json.loads`, `hashlib`, `re`, `difflib`) — không cài công cụ mới (`hadolint`/`shellcheck`/`actionlint`/`PyYAML` vẫn không có trên máy local).

## Kết quả kiểm tra tĩnh
| Hạng mục | Kết quả | Bằng chứng |
| :--- | :--- | :--- |
| LF check trên toàn bộ tệp upload | `PASS` | `19/19` tệp (trừ `SHA256SUMS.txt` cũng LF) không có `\r` |
| 5 tệp baseline bất biến (`app.py`, `page_ocr.py`, `coordinate_binder.py`, `requirements-linux-x86_64-cp313.lock`, `test_security.py`) | `PASS` | `5/5` khớp byte-identical SHA-256 gốc |
| Python AST parse (không thực thi) | `PASS` | `5/5` tệp `.py` hợp lệ cú pháp |
| VEX Draft JSON (`VEX_DRAFT_PROPOSAL.openvex.json`) | `PASS` | Hợp lệ JSON, 15 phát biểu cho 15 advisory OS chưa có bản vá, gắn nhãn `UNAPPROVED` / `DRAFT_PROPOSAL`, **không** truyền vào Trivy |
| `deploy/Dockerfile` remediation | `PASS` | Khóa `libzstd1=1.5.7+dfsg-1+deb13u1` (DSA-6657-1), lưu `apt-cache policy`, xóa sạch `pip` + `_vendor` + `dist-info` + `ensurepip/_bundled` khỏi `/opt/venv` và `/usr/local`, không dùng `dist-upgrade`/`unstable`, giữ `USER 10001` và đúng 16 gói runtime |
| `ci/verify_container_runtime.sh` | `PASS` | Không gọi `/opt/venv/bin/pip` trong final image; pre-provision 3 gói test-only ở container tạm bên ngoài; chạy `test_security.py` trên final image với `--network none` |
| `ci/audit_and_sbom.sh` & `.github/workflows/ocr-runtime-ci.yml` | `PASS` | Không dùng `--ignore-unfixed`, không dùng `--vex`, giữ `--severity HIGH,CRITICAL --exit-code 1`, bước cuối `Enforce mandatory audit and runtime gates (fail-closed)` chặn job nếu Trivy hoặc runtime thất bại |
| Quét secret & tệp cấm | `PASS` | `0` tệp `.pdf`/`.env`/`.pem`/`.key`, `0` chuỗi lộ secret |
| Manifest upload `SHA256SUMS.txt` | `PASS` | Đúng **19** mục khớp `set(UPLOAD_ALLOWLIST.txt) - {'SHA256SUMS.txt'}` (tương thích 100% `ci/verify_source_integrity.sh`) |

## Giới hạn
- Không tuyên bố `PASS_BUILD`, `PASS_RUNTIME`, `PASS_SECURITY_AUDIT`, hoặc `PASS_REGRESSION` vì M3 remediation chỉ chuẩn bị offline, chưa chạy lại GitHub Actions CI.
