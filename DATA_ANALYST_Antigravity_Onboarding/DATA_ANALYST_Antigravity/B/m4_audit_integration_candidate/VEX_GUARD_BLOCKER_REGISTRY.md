# VEX GUARD BLOCKER REGISTRY — M4 AUDIT INTEGRATION CANDIDATE

- **Checkpoint:** `ngoduyhung2003/data-analyst-ocr-runtime` @ `504464987a087540f9de506cae5ce3fe588015e0` (CI `46654109002`)
- **Trạng thái VEX_GUARD:** `PARTIAL` (giữ nguyên 16 đối chứng gốc đúng phạm vi; **KHÔNG** tích hợp hoặc kích hoạt VEX trong bản vá ứng viên này)
- **Số VEX được phê duyệt:** `0` (`VEX_APPLIED=0`, `0` cờ `--vex` trong `ci/audit_and_sbom.sh`)

## 1. Sáu khoảng thiếu của `verify_guard()` do Supervisor phát hiện

| ID | Khoảng thiếu trong `verify_guard()` (hồ sơ `M4_AUDIT_GUARD_SBOM_PARITY`) | Trạng thái trong bản vá hiện tại | Yêu cầu đóng blocker trước khi xét tích hợp VEX |
|---|---|---|---|
| `BLK-VEX-01` | Thiếu parity report vẫn `PASS` | **OPEN (chưa tích hợp VEX guard)**; đã xử lý riêng ở lớp `SBOM_PARITY` (fail-closed `MISSING_FILE`) | Bắt buộc nạp và kiểm tra `sbom_parity_report.json` tồn tại, `status == "PASS"`, SHA-256 khớp và bind cùng `ImageID`/`DiffIDs` |
| `BLK-VEX-02` | `ArtifactType` không hợp lệ vẫn `PASS` | **OPEN (chưa tích hợp VEX guard)**; đã chặn chặt ở `PY_SBOM_PARITY` (`container_image` và `cyclonedx`) | Xác thực `SchemaVersion == 2` và `ArtifactType` đúng cho mọi báo cáo đầu vào (`container_image` / `cyclonedx`) |
| `BLK-VEX-03` | PURL có qualifier ngoài chính sách vẫn `PASS` | **OPEN** | Áp allowlist qualifier theo loại PURL (ví dụ `deb`: chỉ cho phép tập qualifier được duyệt như `arch`, `distro`, `epoch`, `upstream`); từ chối mọi qualifier lạ hoặc lặp khóa |
| `BLK-VEX-04` | Sai `upstream` qualifier vẫn `PASS` | **OPEN** | So khớp chính xác toàn bộ qualifier bao gồm `upstream` (hoặc đối chiếu chặt với PURL trong finding thực tế của Trivy) thay vì bỏ qua |
| `BLK-VEX-05` | Thiếu `full_rootfs_file_count` vẫn `PASS` | **OPEN** | Bắt buộc trường `full_rootfs_file_count` (kiểu `int > 0`), `full_rootfs_manifest_sha256` và đối chiếu tệp `rootfs_inventory_summary.json` từ `docker export` thật |
| `BLK-VEX-06` | Sai `ImageID` của SBOM report vẫn `PASS` | **OPEN (chưa tích hợp VEX guard)**; đã chặn chặt ở `PY_SBOM_PARITY` (`IMAGE_ID_MISMATCH_IN_SBOM_SCAN`) | Bắt buộc `Metadata.ImageID` và `Metadata.DiffIDs` của cả image scan, CycloneDX SBOM và SBOM scan khớp 100% với `docker image inspect` |

## 2. Giới hạn ngữ nghĩa của hàm dựng rootfs manifest tổng hợp (synthetic)

| ID | Vấn đề | Giải pháp trong bản vá hiện tại | Ghi chú |
|---|---|---|---|
| `BLK-ROOTFS-01` | Hàm tổng hợp layer đơn giản trong synthetic test không xử lý đủ ngữ nghĩa container nhiều layer, whiteout (`.wh.*`, `.wh..wh..opq`), hardlink/symlink và file đặc biệt | **Đã loại khỏi đường chạy CI thật:** `ci/audit_and_sbom.sh` dùng `docker create` + `docker export` stream trực tiếp vào `PY_MERGED_ROOTFS_INVENTORY` để thu full rootfs từ filesystem container đã hợp nhất đúng ngữ nghĩa OverlayFS | Không dùng hàm tổng hợp synthetic làm bằng chứng production; chặn fail-closed nếu còn `.wh.*`, hardlink không phân giải được, setuid/setgid regular file hoặc export rỗng |

## 3. Khẳng định ranh giới

- Bản vá ứng viên này **chỉ** tích hợp phần `SBOM_PARITY` không VEX (`VEX_APPLIED=0`), thu thập full merged rootfs inventory thật và bổ sung nhỏ cho `tests/m4_runtime_probe.py`.
- Không kích hoạt VEX, không hạ tiêu chuẩn audit, không lặp lại 16 phép kiểm tra VEX guard đã chạy trước đó.
