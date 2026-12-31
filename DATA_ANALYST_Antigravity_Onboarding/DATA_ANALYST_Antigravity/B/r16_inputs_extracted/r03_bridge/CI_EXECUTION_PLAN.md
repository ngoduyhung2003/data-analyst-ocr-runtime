# Phương án CI duy nhất — KDC Q3/2026

**CHUẨN BỊ. Chưa chạy job.** Đề xuất đúng một lần `workflow_dispatch` trên môi trường CI Linux x86-64 riêng tư hiện có, sau khi Owner duyệt. Không thay workflow sản xuất. Phương án dùng PDF gốc đã lưu cục bộ và image R05 đã duyệt dưới dạng OCI archive có provenance do Owner cấp qua kho nội bộ sẵn có. Job sẽ dừng trước OCR nếu thiếu một trong hai đầu vào.

## Đầu vào đã xác định

| Thuộc tính | Giá trị |
|---|---|
| Tài liệu | Tập đoàn KIDO (KDC), BCTC hợp nhất quý III/2026 |
| URL PDF chính thức đã ghi trong provenance Tier-1 | https://www.kdc.vn/files/documents/BCTC%20Hop%20Nhat%2030.09.2026_VN.pdf |
| Đối chiếu tại chỗ | Tệp KDC cục bộ khớp 11.972.797 byte và SHA-256 dưới đây. URL lấy từ provenance hiện có. |
| SHA-256 | `40013ea1bf1e990e144a5e9e6a404197d792c810af5c13f1e5c14c4c05697352` |
| Kỳ / phạm vi | 2026-09-30, CONSOLIDATED |
| Giới hạn | 9 trang đầu, trang 1–9 trong 57 trang. Preflight lưu trữ cho thấy chín trang được chọn đều IMAGE_SCAN. Đây là phạm vi thử, các bảng nằm ngoài phạm vi sẽ được ghi là chưa quan sát. |
| Image config ID yêu cầu | `sha256:b31bdda2bb9f5ec63a6ecd9f365ba4754c0b2873b729749b6e04380d78a50daa` từ CI R05 lịch sử |
| Host | Linux x86-64, Docker, Python host có sẵn với pypdf 7.4.2. Container giữ lock 16 package R05. |

## Quyền, tài nguyên và chi phí

- Owner phê duyệt một job, quyền đọc đầu vào và quyền ghi artifact vào kho evidence riêng tư. Runner cần Docker cục bộ và quyền nạp image đã duyệt. Job chỉ đọc source và ghi artifact của lượt này, không có quyền write repository, pull request hay deploy. Không mount credential, host socket, home hoặc kho chung vào container.
- Trước dispatch, xác nhận runner có OCI archive đúng image ID, SHA-256 archive do nguồn nội bộ duyệt, sẵn Python host và còn ít nhất 20 phút Linux trong quota được phép. Chưa có OCI archive khả dụng trong đầu vào R02/R03. CI evidence cũ chỉ xác nhận cấu hình đã chạy trong lịch sử.
- Một job tối đa 20 phút. Lệnh container tối đa 720 giây, worker tối đa 260 giây/trang dưới giới hạn toàn lượt. Tối đa 9 lần gọi Tesseract, 1 vCPU, 512 MiB RAM, tmpfs 128 MiB, 64 PID, không retry. Chừa khoảng 512 MiB đĩa chứng cứ ngoài dung lượng image. Giới hạn stdout khoảng 210 MB; xuất artifact sau khi toàn bộ checksum và manifest hợp lệ.
- Chi phí bổ sung được phép **0 USD**. Ước lượng trần **20 phút Linux** của quota đã cấp, chưa có phê duyệt quota hoặc Billing. Bỏ dispatch nếu không xác nhận được khả năng chạy trong quota hiện có. Job không tải PDF, không pull/build image và không cài dependency.

## Các bước trong job được đề xuất

1. Đặt artifact candidate, PDF cục bộ đã duyệt và image R05 vào scratch của job từ kho nội bộ có sẵn. Kiểm SHA-256 candidate, manifest và image archive. Nạp image cục bộ rồi đối chiếu image config ID, Linux amd64 và UID 10001. Không chạy nếu sai một điều kiện.
2. Chạy từ candidate đã giải nén với Python host có sẵn.

```bash
python -B src/run_ocr_bridge.py "$KDC_PDF" \
  --expected-bytes 11972797 \
  --sha256 40013ea1bf1e990e144a5e9e6a404197d792c810af5c13f1e5c14c4c05697352 \
  --pages 1 2 3 4 5 6 7 8 9 --max-pages 9 \
  --issuer KDC --period-end 2026-09-30 --scope CONSOLIDATED \
  --source-url 'https://www.kdc.vn/files/documents/BCTC%20Hop%20Nhat%2030.09.2026_VN.pdf' \
  --output "$RUNNER_TEMP/kdc-r03-evidence"
```

3. Cố định SHA-256 stdout, manifest và kết quả R02 trước khi đối chiếu PDF gốc. Kết quả có thể nghiệm thu **đường OCR trực tiếp** nếu image đúng pin, hoàn tất số trang khai báo, `ocr_mode=NEW_OCR_EXECUTION`, đủ SHA-256 và chứng cứ trang; kiểm tra riêng kết quả 6 chỉ tiêu, lỗi nguồn/kỳ/scope và trạng thái. Giữ `VERIFIED=0`. Gói evidence private chỉ chứa chứng cứ và log, PDF gốc ở ngoài artifact. Lỗi hoặc timeout dừng ngay và lưu trạng thái chặn trong job log, không thử lần hai.

