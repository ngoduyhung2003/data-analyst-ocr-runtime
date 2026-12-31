# Kiểm thử cục bộ

Dùng Python đã có sẵn với pypdf 7.4.2; chạy từ thư mục giải nén. `DA_PDF` và `DA_EVIDENCE` trỏ tới bản PDF CEO và ZIP evidence Real Document Sandbox R01 đã có trong workspace.

```powershell
$env:PYTHONPATH = "$PWD/src"
$env:PYTHONDONTWRITEBYTECODE = "1"
$env:DA_PDF = "C:/local/CEO_Q3_2026_SEPARATE_SOURCE.pdf"
$env:DA_EVIDENCE = "C:/local/DATA_ANALYST_B_REAL_DOCUMENT_SANDBOX_R01_EVIDENCE.zip"
$env:DA_R09 = "$PWD/evidence/region_ocr_input.zip"
python -X utf8 -B tests/test_ocr_bridge.py
python -X utf8 -B tests/test_r02_integrated_replay.py
```

Test xác thực PNG và đường nhập stdout sử dụng fixture ảnh. Test metadata lịch sử kiểm ZIP SHA-256 và nguồn PDF thông qua CI 50643366843; bộ evidence cũ không có byte PNG. Cả hai nhóm test đều ghi nhận 0 lượt thực thi OCR mới.
