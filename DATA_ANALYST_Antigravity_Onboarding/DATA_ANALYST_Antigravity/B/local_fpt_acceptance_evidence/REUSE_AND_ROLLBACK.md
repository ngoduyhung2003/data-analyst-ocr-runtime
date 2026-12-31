# Hướng dẫn Tái sử dụng & Rollback — Local Development OCR Runtime (`B/local_dev_ocr_env`)

> **PHẠM VI:** `LOCAL_DEVELOPMENT_RUNTIME` (chỉ phục vụ phát triển & kiểm thử cục bộ trên Windows, **KHÔNG** phải `R05_WOLFI_SANDBOX`, **KHÔNG** thay thế Security Gate CI, **KHÔNG** dùng để tuyên bố `PASS_SANDBOX`).

## 1. Thành phần đã cài đặt cô lập

Mọi thành phần nằm hoàn toàn trong hai thư mục mới thuộc workspace dự án — **không** chỉnh sửa Python hệ thống, **không** sửa `PATH` toàn hệ thống, **không** ghi Windows Registry, **không** dùng quyền Admin, **không** cài Docker/WSL:

| Thành phần | Đường dẫn | Phiên bản & Chứng cứ |
|---|---|---|
| Python venv cô lập | `B/local_dev_ocr_env/Scripts/python.exe` | Python `3.15.2` (AMD64) |
| `pypdfium2` | Wheel PyPI chính thức (`requirements-local-dev.lock`) | `5.15.2` (`159.0.8149.0@sourcebuild-toolchained`), SHA-256 `74d1bace34fb01c660d0b64344d5a4b7d276942b7c6623c88ab59ea21c5acfbd` |
| `Pillow` | Wheel PyPI chính thức (`requirements-local-dev.lock`) | `13.0.0`, SHA-256 `d4737f50d23ddd11d6685faacbb9252887dde0bc7997127757247983d74399d6` |
| Tesseract portable | `B/local_dev_ocr_env/tesseract/tesseract.exe` | UB-Mannheim `v5.4.0.20240606` (Leptonica `1.84.1`), giải nén portable bằng 7-Zip `26.06` (không chạy installer). Installer SHA-256 `c885fff6998e0608ba4bb8ab51436e1c6775c2bafc2559a19b423e18678b60c9` khớp độc lập `microsoft/winget-pkgs`; Authenticode signer `CN=Universität Mannheim` (`GEANT Code Signing CA 4`, thumbprint `2F92CB990D57719BDCCA2D72134378614A040D9B`, lưu ý chứng chỉ 2024 đã quá hạn so với đồng hồ 2026-12 do không có RFC-3161 timestamp, không `HashMismatch`). |
| `tessdata` đã ghim hash | `B/local_dev_ocr_env/tessdata/` | Tái sử dụng nguyên trạng từ workspace: `eng.traineddata` (`7d4322bd...`), `vie.traineddata` (`79df64ca...`), `configs/tsv` (`59d079bb...`, khớp pin R05). Đã xóa toàn bộ `tessdata` đi kèm gói UB-Mannheim. |
| Chứng cứ nguồn gốc | `B/local_dev_ocr_env/RUNTIME_PROVENANCE.json` | Ghi nhận đầy đủ URL, SHA-256, Authenticode và output kiểm chứng. |

## 2. Hướng dẫn Tái sử dụng

### 2.1 Chạy kiểm thử rotation PDFium thật (`test_09` + toàn bộ `test_integrated_r03_r16.py`)
```powershell
B\local_dev_ocr_env\Scripts\python.exe -m unittest B\b_integrated_acceptance_r01_ci_repo\tests\test_integrated_r03_r16.py -v
```
- Yêu cầu kết quả: `10/10 PASS`, `0 skipped` (bao gồm `test_09_live_pdfium_real_pdf_rotations_0_90_180_270` với `pypdfium2 5.15.2` thật và đối chứng âm vượt dung sai `>0.05 pt`).

### 2.2 Chạy lại pipeline OCR + R03 + R16 cục bộ trên PDF mẫu (tối đa 9 trang)
```powershell
B\local_dev_ocr_env\Scripts\python.exe B\local_dev_ocr_env\run_local_fpt_acceptance.py
```
- Giới hạn bộ nhớ máy hiện tại (~7.4 GB RAM): script tự động khóa `OMP_THREAD_LIMIT=1` và xử lý tuần tự 1 trang/lần (`DPI=300`, giải phóng ảnh sau mỗi trang).
- Không ghi PDF vào thư mục evidence (`B/local_fpt_acceptance_evidence/`).
- Kết quả luôn gắn nhãn `runtime_scope = "LOCAL_DEVELOPMENT_RUNTIME"`, `r05_wolfi_attested = false`, `verification = "NOT_PERFORMED"`, `verified_count = 0`.

### 2.3 Chạy hồi quy CEO/KDC/GMD và R16 (dùng Python hệ thống có sẵn `numpy`)
```powershell
python C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch\verify_integrated_r01.py
```
- Kỳ vọng: `102/102` unit/regression tests PASS; `CEO 5/6`, `KDC 5/6`, `GMD 1/6` => `11/18 PENDING`, `0 VERIFIED`.

## 3. Hướng dẫn Rollback (hoàn nguyên sạch 100%)

Vì môi trường phát triển cục bộ hoàn toàn cô lập và không thay đổi Git, production, `PATH` hệ thống hay Registry, việc rollback chỉ cần xóa hai thư mục sau:

```powershell
Remove-Item -Recurse -Force "d:\AI-SYSTEM\DATA_ANALYST_Antigravity_Onboarding\DATA_ANALYST_Antigravity\B\local_dev_ocr_env"
Remove-Item -Recurse -Force "d:\AI-SYSTEM\DATA_ANALYST_Antigravity_Onboarding\DATA_ANALYST_Antigravity\B\local_fpt_acceptance_evidence"
```

Sau khi xóa, xác minh trạng thái baseline:
1. `git -C B\b_integrated_acceptance_r01_ci_repo rev-parse HEAD` phải vẫn là `f35ce2227c380c1411ee41fcec823ea46fdc77d7` với `git status --porcelain` trống.
2. `WORKSPACE_SHA256SUMS.txt` tại thư mục gốc giữ nguyên `64/64 PASS`.
