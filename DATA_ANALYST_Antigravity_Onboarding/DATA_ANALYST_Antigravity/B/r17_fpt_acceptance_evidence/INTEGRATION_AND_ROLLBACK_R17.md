# R17 Generalized Financial Document Understanding — Hướng dẫn Tích hợp & Rollback

> **Phạm vi nghiệm thu:** `LOCAL_DEVELOPMENT_RUNTIME` / `PASS_ISOLATED` trên Windows cục bộ cô lập (`B/local_dev_ocr_env`, Python 3.15.2, `pypdfium2 5.15.2`, `Pillow 13.0.0`, Tesseract portable `v5.4.0.20240606`). **KHÔNG** phải `R05_WOLFI_SANDBOX`, **KHÔNG** thay thế Security Gate CI, **KHÔNG** giả mạo R05 runtime attestation (`r05_wolfi_attested = false`, `VERIFIED = 0`).

## 1. Baseline & Danh sách Tệp thay đổi (so với `f35ce2227c380c1411ee41fcec823ea46fdc77d7`)

Không thay đổi `Dockerfile`, `r05_policy.json`, `requirements-*.lock`, `ci/audit_and_sbom.sh`, `ci/verify_container_runtime.sh`, `ci/package_evidence.sh`, `.github/workflows/ocr-runtime-ci.yml`, `deploy/app.py`, `deploy/page_ocr.py` hay Security Gate R05 Wolfi.

| Tệp | Loại | Lý do kỹ thuật |
|---|---|---|
| `r03_r16/src/deploy/document_structure.py` | **Mới** | Bộ phân loại 8 vai trò trang tổng quát (`DISCLOSURE_LETTER`, `COVER`, `BALANCE_SHEET`, `INCOME_STATEMENT`, `CASH_FLOW_STATEMENT`, `EXPLANATORY_REPORT`, `FINANCIAL_NOTES`, `UNKNOWN`) + tóm tắt metadata theo nhóm báo cáo. |
| `r03_r16/src/deploy/coordinate_binder.py` | **Sửa** | (1) Cô lập `scope`/`unit` khỏi `DISCLOSURE_LETTER`, `EXPLANATORY_REPORT`, `FINANCIAL_NOTES` trong khi giữ nguyên kiểm tra xung đột thật giữa các bảng chính & `COVER`; (2) Hỗ trợ tiêu đề 2 tầng so sánh theo năm (`Quý III` / `Lũy kế` × `Năm YYYY / Năm YYYY-1`), dải ngày 2 dòng cho LCTT (`Từ ngày ... / đến ngày ...`), dải ngày tiêu đề 1–2 dòng (`Cho kỳ hoạt động từ ngày ... đến ngày ...`); (3) Phân biệt thông tư hợp nhất bổ sung (`202/2014/TT-BTC`, `43/2026/TT-BTC`) với thông tư chế độ kế toán doanh nghiệp (`200/2014/TT-BTC`, `99/2025/TT-BTC`); (4) Gắn `alternate_period_cells`, `row_anchor_diagnostic`, `code_conflict_diagnostics` (đánh dấu rõ xung đột mã high-conf không được suy đoán ghi đè). |
| `r03_r16/src/page_discovery.py` | **Mới** | Cơ chế dò tìm ranh giới động (`DYNAMIC_BOUNDARY_DISCOVERY`) thay thế `SEQUENTIAL_FALLBACK` khi thiếu Mục lục, tái sử dụng trang đã OCR trước, tự động tìm LCTT & trang Thuyết minh mở đầu với trần cứng `≤ 9` trang OCR mới và dừng sớm khi đủ bằng chứng. |
| `r03_r16/src/deploy/bounded_regional_ocr.py` | **Mới** | OCR vùng có giới hạn dựa trên hình học (trần cứng `≤ 12` lượt, 2 công thức độc lập `up2`/`auto3`, không hạ `min_conf = 70`, không sửa theo đẳng thức kế toán, bảo toàn 100% chuỗi chữ số gốc, cấm suy đoán đổi mã high-conf như `69 → 60`, lưu nguyên raw TSV + crop + SHA-256). |
| `r03_r16/src/run_r17_local_acceptance.py` | **Mới** | Runner chấp nhận tích hợp cục bộ `LOCAL_DEVELOPMENT_RUNTIME` (tái sử dụng 9 trang FPT cố định, chạy discovery + binder + bounded regional OCR, đóng băng kết quả & `EVIDENCE_SHA256SUMS.txt`). |
| `tests/test_r17_generalized_doc_understanding.py` | **Mới** | 12 ca kiểm thử đơn vị & đối chứng âm bao phủ cả 4 năng lực A/B/C/D của R17. |

## 2. Hướng dẫn Tích hợp lên Nhánh Sandbox (khi được Owner phê duyệt)

1. Từ nhánh sandbox sạch tại đúng commit baseline `f35ce2227c380c1411ee41fcec823ea46fdc77d7`:
   - Áp bản vá `DIFF_VS_BASELINE_f35ce222.patch` (hoặc chép 6 tệp trong `source/` vào đúng vị trí tương ứng).
   - Cập nhật `UPLOAD_ALLOWLIST.txt` và `SHA256SUMS.txt` của repo sandbox cho 5 tệp mới + `coordinate_binder.py`.
2. Trước khi chạy CI trên R05 Wolfi (`Tesseract 5.5.5`):
   - Chạy kiểm thử đơn vị & rotation PDFium thật:
     ```powershell
     B\local_dev_ocr_env\Scripts\python.exe -m unittest tests\test_r17_generalized_doc_understanding.py tests\test_integrated_r03_r16.py -v
     ```
   - Xác nhận hồi quy `DA03` (`30/30`), `R07` (`22/22`), `R16` (`27/27`) và `CEO/KDC/GMD` (`11/18 PENDING`, `0 VERIFIED`).
3. Trên CI R05 Wolfi (khi Owner duyệt 1 lượt CI mới):
   - Nối `page_discovery.discover_document_pages()` vào `run_integrated_acceptance_r01.py` (giữ nguyên trần `≤ 9` trang OCR container, `--network none`, `--read-only`, `--user 10001:10001`, Security Gate `0 HIGH / 0 CRITICAL`, `VEX=0`).
   - Giữ nguyên tách biệt `LOCAL_DEVELOPMENT_RUNTIME` và `R05_WOLFI_SANDBOX`.

## 3. Hướng dẫn Rollback

- **Trạng thái hiện tại:** Repo baseline `B/b_integrated_acceptance_r01_ci_repo` (`f35ce2227c380c1411ee41fcec823ea46fdc77d7`), evidence cố định `B/local_fpt_acceptance_evidence` (`25/25 PASS`), và `WORKSPACE_SHA256SUMS.txt` (`64/64 PASS`) **chưa hề bị sửa đổi**.
- **Rollback toàn bộ thử nghiệm R17 cục bộ:**
  ```powershell
  Remove-Item -Recurse -Force "B\b_r17_generalized_doc_understanding_candidate"
  Remove-Item -Recurse -Force "B\r17_fpt_acceptance_evidence"
  Remove-Item -Recurse -Force "B\r17_mission_cache"
  Remove-Item -Force "DATA_ANALYST_B_GENERALIZED_DOC_UNDERSTANDING_R17_CANDIDATE.zip"
  ```
- **Rollback sau khi áp patch lên nhánh sandbox Git:** `git checkout -- . && git clean -fd` (hoặc `git reset --hard f35ce2227c380c1411ee41fcec823ea46fdc77d7`).
