# Báo cáo Bàn giao M2 — GitHub Actions CI Preparation (`M2_HANDOFF_REPORT.md`)

- **Giai đoạn:** Master Timeline V2.0 — Giai đoạn 3, Luồng B, `EXTRACTION`
- **Trạng thái M2:** `PASS_ISOLATED` (chỉ chuẩn bị bộ mã ứng viên và kiểm tra tĩnh; `BLOCKED_IMAGE_RUNTIME` **chưa** được tháo gỡ)

---

## 1. Tóm tắt bộ ứng viên đã chuẩn bị trong `B/ci_candidate/`
- **5 bản sao nguyên vẹn từ baseline (khớp byte-identical SHA-256):**
  - `deploy/app.py`, `deploy/page_ocr.py`, `deploy/coordinate_binder.py`, `deploy/requirements-linux-x86_64-cp313.lock`, `tests/test_security.py`.
- **Mã cấu hình container & context mới:**
  - `deploy/Dockerfile`: multi-stage 3 tầng trên `python:3.13-slim-trixie@sha256:e123d49d13f666b842ae2b925bf30703910481c67c89edc0a6b42e09d2b2168d` (`linux/amd64`), biên dịch Tesseract `5.5.5` từ commit `4292f6890aa86ef64eba32090358f40f69dd6d28`, khóa hash `eng.traineddata`, `vie.traineddata`, `configs/tsv`, cài 16 dependency Python bằng `--require-hashes`, xác minh không có `PyMuPDF`/`fitz`, chạy non-root `USER 10001`.
  - `deploy/.dockerignore` và `.gitignore`: khóa theo danh sách cho phép (`UPLOAD_ALLOWLIST.txt`, đúng 20 tệp).
- **Workflow & script CI (5 script + 1 workflow + 1 test synthetic HTTP):**
  - `.github/workflows/ocr-runtime-ci.yml`: `workflow_dispatch`, `ubuntu-24.04`, 1 job, `timeout-minutes: 30`, `contents: read`, khóa full commit SHA cho `actions/checkout` và `actions/upload-artifact` (`retention-days: 1`).
  - `ci/verify_source_integrity.sh`, `ci/install_pinned_audit_tools.sh`, `ci/audit_and_sbom.sh`, `ci/verify_container_runtime.sh`, `ci/package_evidence.sh`.
  - `tests/requirements-test.lock` và `tests/test_container_http_synthetic.py`.
- **Tài liệu chứng cứ bàn giao:**
  - `README.md`, `SOURCE_PROVENANCE.md`, `UPLOAD_ALLOWLIST.txt`, `STATIC_REVIEW_REPORT.md`, `M2_HANDOFF_REPORT.md`, `SHA256SUMS.txt`.

## 2. Trạng thái các Gate sau M2
| Gate | Trạng thái | Ghi chú |
| :--- | :--- | :--- |
| M2 Static Preparation | `PASS_ISOLATED` | Kiểm tra tĩnh đạt; 64/64 baseline gốc nguyên vẹn |
| Container Image Runtime (`BLOCKED_IMAGE_RUNTIME`) | `BLOCKED` | Chưa build và chưa chạy container thật |
| CI Execution & Billing Gate (`BLOCKED_BILLING_GATE`) | `BLOCKED` | Chưa xác minh hard cap `$0` / cơ chế chặn vượt hạn mức trong GitHub Billing UI |
| AAN Real PDF OCR Regression (`BLOCKED_FIXTURE`) | `NOT_RUN` / `BLOCKED` | PDF gốc AAN không có trong gói onboarding; synthetic fixture không chứng minh OCR AAN |

## 3. Tiêu chí nghiệm thu M3 (sau khi được ChatGPT & Owner phê duyệt)
1. 1 lượt `workflow_dispatch` duy nhất trên Private Repository (`ubuntu-24.04`), chi phí 0 USD.
2. `verify_source_integrity.sh` đạt 20/20 allowlist & SHA-256.
3. `docker build --platform linux/amd64` thành công; ghi nhận Image ID/digest và `dpkg-manifest.txt`.
4. Syft tạo đủ `sbom.spdx.json` và `sbom.cdx.json`; Trivy đạt 0 lỗ hổng `HIGH`/`CRITICAL` và 0 secret.
5. Non-root `UID=10001`, fail-closed startup khi thiếu secret, `tesseract 5.5.5` + `vie`/`eng` + `configs/tsv` + `pypdfium2 5.15.2` (`159.0.8149.0@sourcebuild-toolchained`) hợp lệ.
6. `tests/test_security.py` đạt `SUMMARY 46 PASS`; `tests/test_container_http_synthetic.py` đạt toàn bộ assert + restart boot_id, `VERIFIED=0`; có `docker stats` & `cgroup` telemetry.
7. Artifact `ocr-runtime-ci-evidence` <= 10 MB, 1-day retention, không chứa PDF/secret, đầy đủ `EVIDENCE_SHA256SUMS.txt`.
