# Hướng dẫn Rollback — M3 Cleanup & Evidence Safety Candidate

## 1. Khi nào cần Rollback
Thực hiện rollback ngay lập tức nếu xuất hiện bất kỳ dấu hiệu nào sau đây khi kiểm định hoặc chạy thử nghiệm:
- Lỗi cú pháp/thực thi ngoài dự kiến trong `ci/verify_container_runtime.sh` hoặc `ci/package_evidence.sh`.
- `ci/verify_source_integrity.sh` báo lệch `SHA256SUMS.txt` hoặc phát hiện tệp ngoài `UPLOAD_ALLOWLIST.txt`.
- Bất kỳ ca kiểm thử nào trong `check_cleanup.py` (11 ca) hoặc `check_cleanup_extended.py` (22 ca) thất bại trên Linux.
- Xuất hiện bất kỳ nghi ngờ nào về việc nới lỏng hàng rào bảo mật runtime (`UID 10001`, `--network none`, `--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, cổng Trivy fail-closed, hoặc trần 10 MB artifact).

## 2. Trạng thái Baseline chuẩn để khôi phục
- **Gói baseline chuẩn:** `DATA_ANALYST_M3_NATIVE_INVENTORY_FIX.zip`
  - Kích thước: `37.147` byte
  - SHA-256: `5fc4d373082f777ab443a4534ebea3bf05f73d0118323ea186c200b9f981356f`
  - Số mục manifest: `19` hash (trong tổng số `20` tệp thuộc `UPLOAD_ALLOWLIST.txt`)
- **Commit đối chiếu trên repository `ngoduyhung2003/data-analyst-ocr-runtime`:**
  - Commit: `1dde0e9559941b680f7885db50b4f969107d3ac8`
  - CI run tham chiếu: `46426420328`

### Hash gốc của 3 tệp thay đổi trong bản ứng viên này
| Tệp | SHA-256 Baseline (`DATA_ANALYST_M3_NATIVE_INVENTORY_FIX.zip`) |
| :--- | :--- |
| `ci/verify_container_runtime.sh` | `cacc33a96cd040544451bac1c39ba14809848ed993985892549f1dac447a13ea` |
| `ci/package_evidence.sh` | `5cdbbb0a15a4defaa5540801052c75a9dca2a17f222cae1587111b10d04e78ac` |
| `SHA256SUMS.txt` | `df0c4c1f7361387ca4c8989a33173a6349ed58d6b13e6335c7be7bd1a44ac6ea` |

## 3. Các bước Rollback ngoại tuyến (trước khi push lên GitHub)
1. Xóa thư mục staging/ứng viên hiện tại (không chạm vào các thư mục baseline gốc trong workspace).
2. Giải nén lại nguyên vẹn 20 tệp từ `DATA_ANALYST_M3_NATIVE_INVENTORY_FIX.zip` (kiểm tra trước SHA-256 của ZIP phải đúng `5fc4d373082f777ab443a4534ebea3bf05f73d0118323ea186c200b9f981356f`).
3. Hoặc áp dụng ngược bản vá bằng lệnh:
   ```bash
   patch -R -p1 < DIFF_FROM_M3_NATIVE_INVENTORY_FIX.patch
   ```
4. Chạy kiểm chứng toàn vẹn nguồn:
   ```bash
   bash ci/verify_source_integrity.sh
   rm -rf ci_evidence
   ```

## 4. Các bước Rollback nếu đã commit trên nhánh thử nghiệm Git (chỉ do Owner thực hiện nếu từng đẩy lên repo Private)
1. Đưa nhánh về đúng commit baseline đã nghiệm thu trước đó (ưu tiên `git revert` để giữ lịch sử kiểm toán, không force-push nếu không được yêu cầu):
   ```bash
   git revert --no-edit HEAD
   # Kiểm chứng cây thư mục khớp commit 1dde0e9559941b680f7885db50b4f969107d3ac8:
   git diff 1dde0e9559941b680f7885db50b4f969107d3ac8 -- .
   bash ci/verify_source_integrity.sh
   rm -rf ci_evidence
   ```
2. Lưu ý: Nếu rollback về `1dde0e9559941b680f7885db50b4f969107d3ac8`, không kích hoạt chạy lại CI cho đến khi có bản vá thay thế vì baseline cũ vẫn còn 6/11 khoảng hở cleanup/packaging đã được ghi nhận.
