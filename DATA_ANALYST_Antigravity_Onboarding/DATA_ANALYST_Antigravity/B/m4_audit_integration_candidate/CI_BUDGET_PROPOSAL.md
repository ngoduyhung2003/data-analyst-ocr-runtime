# ĐỀ XUẤT NGÂN SÁCH 1 LƯỢT CI — M4 AUDIT INTEGRATION CANDIDATE

> **Lưu ý:** Đề xuất duy nhất này cần **ChatGPT Master Supervisor kiểm định** trước khi trình **Owner phê duyệt**. Hiện tại chưa có lượt CI nào được chạy (`0 CI`, `0 USD`).

## 1. Thông số ngân sách đề xuất (duy nhất 1 lượt)

| Hạng mục | Giới hạn cứng |
|---|---|
| Số lượt CI | **Đúng 1 lượt** `workflow_dispatch` trên `.github/workflows/ocr-runtime-ci.yml` |
| Runner & chi phí | `ubuntu-24.04` (GitHub Actions Free tier, spending limit `\$0`, ngân sách **0 USD**) |
| Thời gian tối đa | `timeout-minutes: 30` (giữ nguyên cấu hình workflow hiện hành) |
| Số lần retry tự động | **0** (nếu lỗi, tải artifact về phân tích ngoại tuyến, không bấm re-run) |
| Lưu trữ artifact | `retention-days: 1`, `ci_evidence.zip <= 10 MB` (ước tính ~6.5–6.8 MB) |
| Phạm vi ngoại trừ bắt buộc | **0 VEX** (`VEX_APPLIED=0`), **0 deploy Render**, **0 OCR PDF AAN thật**, **0 sửa Luồng A** |

## 2. Mục tiêu nghiệm thu của 1 lượt CI này

1. Bảo toàn toàn bộ kết quả PASS từ CI `46654109002`: `SOURCE_INTEGRITY`, `BUILD`, `NATIVE_INVENTORY`, `SECURITY 46/46`, `SYNTHETIC HTTP 29/29`, `Cleanup & Evidence Safety R2`, `M4 PASS_PROBE_SCOPE_ONLY`.
2. Xác nhận `audit_and_sbom.sh` chạy **LIVE** trên image thật:
   - Sinh `trivy_native.cdx.json`, `trivy_native_sbom.json`, `trivy_tool_and_db_identity.json`.
   - `sbom_parity_report.json` đạt `status == "PASS"` với `vex_applied == false` và `only_in_image == []`, `only_in_sbom == []`.
   - `rootfs_inventory_summary.json` + `rootfs_inventory_sha256sums.txt` thu đủ full merged container rootfs qua `docker export` (`setid_regular_files_count == 0`, `0` whiteout leak, `0` unresolved hardlink).
   - Giữ nguyên cổng `trivy image` làm cổng audit có thẩm quyền (`55 HIGH` dự kiến vẫn làm bước `audit_sbom` exit `1` như CI `46654109002` — đây là hành vi fail-closed kỳ vọng khi chưa có VEX được duyệt).
3. Xác nhận `m4_runtime_probe.json` thu thêm chứng cứ thực tế:
   - `nnp_child_exec`: `uid=[10001]*4`, `nnp=1`, `prctl_nnp=1`, `cap_eff=0000000000000000`, `cap_prm=0000000000000000`.
   - `sqlite_compile_options_separate_process.positive_control_sqlite_mapped`: phát hiện được `libsqlite3.so.*` (chứng minh positive control hoạt động).
   - `pdfium_dist_provenance`: xác nhận SHA-256 `libpdfium.so` khớp wheel `RECORD` (giữ nguyên open note `version.json hash=null`).

## 3. Điều kiện dừng và readback bắt buộc

- **Dừng ngay sau 1 lượt CI** (dù kết quả như thế nào); tải `ci_evidence.zip` về để Supervisor nghiệm thu độc lập.
- **Readback bắt buộc:** kiểm tra `SECRET_SCAN_RECEIPT.json`, `EVIDENCE_MANIFEST_SHA256.txt`, `audit_gate_status.txt`, `sbom_parity_report.json`, `rootfs_inventory_summary.json`, `m4_runtime_probe.json`, và đối chiếu `checked_source_hashes.txt` khớp 20/20 với gói ứng viên.
- Nếu gặp bất kỳ lỗi hạ tầng hoặc vượt ngưỡng `10 MB`: dừng, không retry, áp dụng `ROLLBACK_GUIDE.md` hoặc điều chỉnh ngoại tuyến.
