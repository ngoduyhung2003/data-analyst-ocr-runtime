# BÁO CÁO NGHIỆM THU — M4 AUDIT GUARD & SBOM PARITY (OFFLINE)

- **Checkpoint bảo toàn:** `HEAD 504464987a087540f9de506cae5ce3fe588015e0`, CI `46654109002`, `M4 PASS_PROBE_SCOPE_ONLY`, `Cleanup R2 PASS_SANDBOX`, `SECURITY 46/46 PASS`, `SYNTHETIC HTTP 29/29 PASS`, `55 HIGH / 15 CVE / 0 CRITICAL`, **`VEX được phê duyệt = 0`**.
- **Ranh giới thực thi:** `Offline`, `0 USD`, `0 CI`, không commit/push, không sửa production, không áp dụng VEX thật, không hạ audit gate, không deploy Render.

---

## 1. Kết luận nghiệm thu theo phạm vi

| Hạng mục | Trạng thái | Phạm vi thực tế (không nâng thành PASS của CI thật) |
| :--- | :--- | :--- |
| **`SBOM_PARITY`** | **`PASS_ISOLATED`** | Sinh CycloneDX gốc bằng chính `Trivy 0.76.2` (`raw_outputs/trivy_native.cdx.json`) từ `synthetic_local_image.tar` và quét không-VEX bằng `trivy sbom`: khớp **100% tập `55/55` finding đầy đủ** `(CVE, package, installed_version, epoch, arch, distro, severity, PURL)` với cả synthetic image scan lẫn M4 LIVE `trivy_image.json` (`0` chênh lệch, bao gồm cả `bsdutils` và `login` có `epoch=1`). |
| **`VEX_GUARD`** | **`PASS_ISOLATED`** | Thực thi thực tế `Trivy 0.76.2` + `scripts/m4_vex_guard.py` qua **`16/16` đối chứng** (`2/2` dương trên cả hai đường image & Trivy-native CycloneDX SBOM với fixture `TEST_ONLY` 34 ứng viên; `14/14` âm đều trả `FAIL` đóng đúng thiết kế). |
| **CI thật / Production / VEX chính thức** | **`NOT_RUN` / `BLOCKED`** | Chưa chạy trên GitHub Actions CI thật; `0` VEX được phê duyệt; sau kịch bản giả định 34 VEX vẫn còn **`21` finding active** nên cổng audit vẫn đóng. |

---

## 2. Danh tính công cụ, Trivy DB và tệp đầu vào tái sử dụng

- **Trivy CLI:** `Version: 0.76.2` (`trivy.exe` SHA-256 `dd07adf881a72b54d1a922191d62fa939938df2155be85a727da93b67b24e617`, trích xuất từ gói phát hành chính thức `trivy_0.76.2_windows-64bit.zip` SHA-256 `691f737a7e5566a673c3a74dab9160552ec32101e953b659e5c77443d16dddb6`).
- **Trivy Vulnerability DB (`--skip-db-update --offline-scan`):**
  - `Version`: `2`
  - `UpdatedAt`: `2026-12-01T13:06:31.321709952Z`
  - `NextUpdate`: `2026-12-02T13:06:31.321709542Z`
  - `DownloadedAt`: `2026-12-01T14:17:53.5683125Z`
  - `trivy.db`: `1.860.059.136` byte, SHA-256 `f906254b7daab3532bec3925489345132de78718967d7e5dd98093d0a9ed0f21`.
- **Tệp đầu vào tái sử dụng (không tái tạo):**
  - `synthetic_local_image.tar` (`30.720` B, SHA-256 `e7e5195f4c8afc9eafd574f5f759b78cc738884b308f9386c6641c1945554935`)
  - `m4_live_trivy_image.json` (`609.407` B, SHA-256 `b277c129ca48edca4987e119135076e805b418fd00248318ef789633c4270f61`)
  - `candidates_38_verification.json` (`163.368` B, SHA-256 `f51657e135d549bcf3d3a14bf6925af9ccbb027205142ab01e457bcafaf284da`)
  - `M_substantiated_35_dual_purl.openvex.json` (`16.100` B, SHA-256 `93220cb48ab42def89097bc86489ae6398eaafa8132087da79c70819cc9867f8`).

---

## 3. Kết quả kiểm thử SBOM Parity & VEX Guard (`16/16` đối chứng đạt)

- **SBOM Parity (`sbom_parity_comparison.json`):**
  - `baseline_image_no_vex.json`: `55` findings.
  - `baseline_trivy_native_cdx_no_vex.json`: `55` findings.
  - `exact_set_match(image, trivy_native_cdx) = True`, `only_in_image = []`, `only_in_trivy_native_cdx = []`.
  - Trivy-native CycloneDX bảo toàn `aquasecurity:trivy:SrcName` và dùng cùng chuẩn PURL (`?arch=...&distro=debian-13.8&epoch=1`), khắc phục hoàn toàn điểm mù `49/55` của Syft CycloneDX trên `trivy sbom` mà **không** sửa đổi SBOM của Syft.
- **Fixture `TEST_ONLY` 34 ứng viên (`fixtures/TEST_ONLY_34_candidates_NOT_APPROVED.openvex.json`):**
  - Rút từ 34 ứng viên có điều kiện của Claude (loại `libtiff6 / CVE-2026-52490` và 3 hàng `util-linux` `76642`/`78409`/`78410`).
  - Cả hai đường (`image_with_TEST_ONLY_34_vex.json` và `trivy_native_cdx_with_TEST_ONLY_34_vex.json`) cho cùng tập **34 suppressed** và **21 active** (trong đó `libtiff6 / CVE-2026-52490` giữ nguyên trạng thái ACTIVE).
- **Bảng tóm tắt 16 đối chứng (`vex_guard_control_results.json`):**
  - **Dương (`2/2 PASS`):** `POS_01_image_scan_vex34_with_parity`, `POS_02_trivy_native_cdx_vex34_with_parity`.
  - **Âm (`14/14 FAIL` đóng đúng kỳ vọng):**
    - `NEG_01` thừa statement không khớp (`CVE-2026-99999`) → `FAIL` (`G3_UNAPPROVED_EXTRA_STATEMENT`).
    - `NEG_02` thừa suppression (`libtiff6 / CVE-2026-52490` → 35 suppressed) → `FAIL` (`G3` + `G4_EXTRA_UNAPPROVED_SUPPRESSION`).
    - `NEG_03` thiếu 1 statement/suppression (33 suppressed) → `FAIL` (`G3` + `G4_MISSING_EXPECTED_SUPPRESSION`).
    - `NEG_04` bỏ qualifier bắt buộc `&epoch=1` trên `bsdutils` (dù Trivy OpenVEX vẫn suppress 34!) → `FAIL` (`G3_MISSING_MANDATORY_EPOCH`).
    - `NEG_05` bỏ `arch`, `NEG_06` bỏ `distro`, `NEG_07` bỏ `@version` → đều `FAIL` đóng.
    - `NEG_08` sai version (`perl-base`), `NEG_09` sai epoch (`epoch=2`), `NEG_10` sai arch (`arm64`) → đều `FAIL` đóng.
    - `NEG_11` thêm 1 tệp `/usr/local/bin/untracked_probe` ngoài `dpkg` vào rootfs trong khi giữ nguyên 100% `/var/lib/dpkg/status` & 55 PURL (Trivy vẫn suppress 34!) → `FAIL` (`G2_ARTIFACT_CONTENT_MISMATCH` trên `image_config_id`, `diff_ids`, `full_rootfs_manifest_sha256`).
    - `NEG_12` chỉ cung cấp chứng cứ `SPDX_ONLY` không có full rootfs/DiffIDs → `FAIL` (`G2_INSUFFICIENT_BINDING_MODE`).
    - `NEG_13` sai hash `full_rootfs_manifest_sha256` → `FAIL`.
    - `NEG_14` thiếu chứng cứ binding và sai phiên bản Trivy (`0.76.1`) → `FAIL` (`G1` + `G2`).

---

## 4. Các điều kiện còn thiếu (ngoài phạm vi kiểm chứng guard/parity lần này)

1. **Xác minh chữ ký Debian GPG (`InRelease`):** Chưa chạy `gpgv` với `debian-archive-keyring` đã ghim hash để xác thực chữ ký, fingerprint, `Date` và `Valid-Until` của `InRelease` (phát hiện H1 của Claude).
2. **Provenance & build-graph từ nguồn Debian gốc (không hardcode eligibility):** Cần truy xuất build-graph trực tiếp từ `.orig` + `.debian.tar.xz` đã ghim hash trong `Sources.xz` (đặc biệt `systemd 257.13`, `util-linux`, `openssl`), lưu raw capture + SHA-256, và loại bỏ logic gán cứng `eligible` (H5, M2).
3. **Bằng chứng `libtiff6 / CVE-2026-52490` (`NEEDS_EVIDENCE`):** Chưa ánh xạ đầy đủ từng hunk trong `libtiff/tif_*.c` của commit gộp `b04e935cb` (tách khỏi `tools/tiffcrop.c` và `CVE-2026-36849`); chưa tách được thì giữ nguyên ở nhóm active/REJECTED (H2).
4. **Full rootfs inventory trong CI:** Artifact M4 hiện chỉ có `2.834` hash SPDX `dpkg` (`sbom.spdx.json`); cần bổ sung bước xuất manifest toàn bộ tệp regular của rootfs container + `ImageID` + `DiffIDs` trong CI để cấp đầu vào cho cổng `FULL_ARTIFACT_CONTENT_BINDING_V1` của `m4_vex_guard.py` (B1, M1).
5. **21 findings còn lại trong kịch bản giả định 34 VEX:** Gồm `17` retained + `3` `util-linux` (`76642`/`78409`/`78410`) + `1` `libtiff6 / CVE-2026-52490` (`will_not_fix` / `fix_deferred` / `affected` chưa có `FixedVersion`). Do đó ngay cả nếu 34 ứng viên được phê duyệt sau này, cổng audit vẫn ở trạng thái đóng cho đến khi có bản vá Debian/upstream hoặc quyết định chính sách được Owner phê duyệt (H4).

---

## 5. Phương án tích hợp tiếp theo duy nhất có căn cứ

**Tích hợp bước kiểm tra `SBOM_PARITY` (chỉ bổ sung quan sát, chưa bật `--vex`) và xuất full rootfs inventory vào `ci/audit_and_sbom.sh` ở một nhánh/bản vá ứng viên ngoại tuyến trước khi xin duyệt 1 lượt CI:**
- Giữ nguyên `syft` (`sbom.spdx.json`, `sbom.cdx.json`) làm inventory độc lập (không sửa đổi SBOM của Syft) và giữ `trivy image` là cổng có thẩm quyền.
- Bổ sung sinh `trivy_native.cdx.json` bằng chính `trivy image --format cyclonedx`, chạy `trivy sbom` không-VEX trên `trivy_native.cdx.json`, và chạy cổng so tập `SBOM_PARITY` fail-closed (so toàn bộ định danh `(CVE, package, version, epoch, arch, distro, severity, PURL)` với `trivy_image.json`).
- Đồng thời xuất `full_rootfs_manifest_sha256` (toàn bộ regular files của container + `ImageID` + `DiffIDs`) trong bước runtime/audit để làm nền tảng cho `m4_vex_guard.py` khi Owner hoàn tất 4 điều kiện phê duyệt còn thiếu (GPG, provenance nguồn Debian, hunk `libtiff`, và quyết định xử lý 21 findings còn lại).
