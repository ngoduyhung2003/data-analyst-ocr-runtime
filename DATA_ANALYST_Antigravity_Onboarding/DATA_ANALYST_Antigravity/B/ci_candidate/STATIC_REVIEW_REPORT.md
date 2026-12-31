# Báo cáo Kiểm tra Tĩnh — M2 (`STATIC_REVIEW_REPORT.md`)

- **Phạm vi kiểm tra:** Chỉ đọc và phân tích tĩnh trên `B/ci_candidate/` (không cài công cụ mới, không chạy mã ứng dụng, không build Docker, không chạy CI, chi phí **0 USD**).
- **Thời điểm kiểm tra:** `2026-11-29`

---

## 1. Công cụ kiểm tra tĩnh hiện có và giới hạn
| Công cụ | Trạng thái trên máy local | Phương thức kiểm tra thay thế đã dùng | Giới hạn còn lại |
| :--- | :--- | :--- | :--- |
| `hadolint` | `NOT_INSTALLED` | Kiểm tra tĩnh chuỗi/cấu trúc `deploy/Dockerfile` bằng Python `3.15.2` | Chưa kiểm tra lint style Dockerfile mức `hadolint` |
| `shellcheck` | `NOT_INSTALLED` | Kiểm tra shebang `#!/usr/bin/env bash`, `set -euo pipefail`, không CRLF, khớp đường dẫn | Chưa kiểm tra phân tích luồng shell mức `shellcheck` (sẽ chạy thực tế trên `ubuntu-24.04` ở M3) |
| `actionlint` | `NOT_INSTALLED` | Kiểm tra cấu trúc không tab `\t` và regex chính sách trên `.github/workflows/ocr-runtime-ci.yml` | Chưa kiểm tra schema đầy đủ của GitHub Actions bằng `actionlint` |
| `PyYAML` | `PyYAML_AVAILABLE: False` | Kiểm tra không tab và chính sách từ khóa bắt buộc bằng Python stdlib | Chưa parse cây YAML đầy đủ bằng PyYAML/actionlint |
| `docker` / `bash` | `NOT_INSTALLED` | Kiểm tra tĩnh văn bản | Chưa xác nhận `PASS_BUILD`, `PASS_RUNTIME`, `PASS_SECURITY_AUDIT`, `PASS_REGRESSION` |
| Python `3.15.2` (`py`) | Có sẵn (stdlib `ast`, `re`, `pathlib`) | `ast.parse` không thực thi trên 5 tệp `.py`, kiểm tra LF, lock, allowlist, quét secret | `ast.parse` kiểm tra cú pháp Python, không thay thế kiểm thử runtime trên CPython `3.13` Linux |

---

## 2. Kết quả kiểm tra 12 hạng mục Mục 9
| Hạng mục kiểm tra tĩnh | Kết quả | Chi tiết bằng chứng |
| :--- | :--- | :--- |
| 1. Cấu trúc Dockerfile | `PASS_STATIC` | 3-stage (`tesseract-builder`, `python-builder`, `runtime`), `FROM --platform=linux/amd64 python:3.13-slim-trixie@sha256:e123...`, không có `pymupdf==`/`fitz==`, `USER 10001`, LF |
| 2. Cú pháp & cấu trúc workflow YAML | `PASS_STATIC_FALLBACK` | Không chứa ký tự tab `\t`; dùng kiểm tra cấu trúc thay thế do thiếu `PyYAML`/`actionlint` |
| 3. Đường dẫn và build context | `PASS_STATIC` | `deploy/.dockerignore` deny-by-default (`*`), chỉ cho phép đúng 5 tệp trong `deploy/`; workflow build `deploy/` |
| 4. Dependency lock | `PASS_STATIC` | `deploy/requirements-linux-x86_64-cp313.lock`: 16 gói đều có `--hash=sha256:`, khớp SHA-256 `0ccd3c89...` với bản gốc; `tests/requirements-test.lock`: 3 gói test-only đều có `--hash=sha256:` |
| 5. Tương thích phiên bản & kiến trúc | `PASS_STATIC` | Base image `linux/amd64` CPython 3.13 (Trixie) khớp lock `x86_64`/`cp313` và `pypdfium2` manylinux x86-64; runner `ubuntu-24.04` |
| 6. Quyền hạn workflow | `PASS_STATIC` | `permissions: contents: read`; `persist-credentials: false`; không dùng secret/token ngoài `GITHUB_TOKEN` mặc định chỉ đọc |
| 7. GitHub Actions event | `PASS_STATIC` | Duy nhất `workflow_dispatch:`; không có `push:`, `pull_request:`, `schedule:`, `strategy:`, `matrix:` |
| 8. Timeout & concurrency | `PASS_STATIC` | `timeout-minutes: 30`; `concurrency.cancel-in-progress: false`; 1 job duy nhất |
| 9. Artifact size policy | `PASS_STATIC` | `retention-days: 1`, `if-no-files-found: error`; `ci/package_evidence.sh` kiểm tra `MAX_BYTES=10000000`, fail-closed nếu vượt 10 MB |
| 10. Secret exposure | `PASS_STATIC` | Quét pattern token/key (`AIza`, `ghp_`, `sk-`, `PRIVATE KEY`, `OCR_SANDBOX_SECRET=`) trên toàn `B/ci_candidate/`: **0 phát hiện** |
| 11. Tệp cấm đưa lên GitHub | `PASS_STATIC` | Không có `.pdf`, `.env`, `.pem`, `.key`; `.gitignore` khớp 1-1 với 20 tệp trong `UPLOAD_ALLOWLIST.txt`, loại trừ 2 báo cáo review M2 |
| 12. Tính nhất quán & cú pháp Python/Shell | `PASS_STATIC` | `ast.parse` đạt **5/5** tệp Python; **17/17** tệp Linux đều dùng **LF** (0 CRLF); **5/5** script `ci/*.sh` đạt shebang + `set -euo pipefail` và được workflow gọi đúng đường dẫn |

---

## 3. Tuyên bố giới hạn nghiệm thu
- Không tuyên bố `PASS_BUILD`, `PASS_RUNTIME`, `PASS_SECURITY_AUDIT`, hay `PASS_REGRESSION` trong báo cáo này vì chưa thực thi build container hay chạy kiểm thử trong Linux `amd64`.
- Toàn bộ kết quả trên thuộc phạm vi kiểm tra tĩnh cục bộ **M2 (`PASS_ISOLATED`)**.
