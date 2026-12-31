# KẾ HOẠCH CI TÍCH HỢP & ROLLBACK — OCR RUNTIME RECOVERY R05

## 1. Phạm vi & Ngân sách CI tích hợp (Đúng 1 lượt)
- **Workflow giữ nguyên nguyên trạng:** `.github/workflows/ocr-runtime-ci.yml` (`workflow_dispatch`, `ubuntu-24.04`, `timeout-minutes: 30`, `retention-days: 1`, `ci_evidence.zip <= 10 MB`).
- **Chi phí:** **0 USD** (GitHub Actions Free tier, spending limit `\$0`).
- **Số lượt chạy:** **Đúng 1 lượt** sau khi Master Supervisor kiểm định và Owner phê duyệt đưa 5 tệp bản vá R05 lên nhánh thử nghiệm (chưa push/chạy CI trong bước ngoại tuyến này).
- **Ngoại trừ bắt buộc:** `0` VEX (`VEX_APPLIED=0`), `0` `--ignore-unfixed`, `0` deploy Render, `0` OCR PDF AAN/CEO thật, `0` sửa Luồng A.

## 2. Trình tự 5 chặng xác minh trong 1 lượt CI tích hợp
1. **Source Integrity & Tooling:** `ci/verify_source_integrity.sh` (`20/20` SHA-256) + cài đặt `syft v1.57.2` và `trivy v0.76.2` có kiểm chứng SHA-256 (`ci/install_pinned_audit_tools.sh`).
2. **Build (`linux/amd64`, `--no-cache`):** Build 3-stage `deploy/Dockerfile` trên `docker.io/chainguard/wolfi-base@sha256:1b4dfd90...`:
   - `tesseract-builder`: build Tesseract `5.5.5` tĩnh (`libtesseract.a`) + kiểm chứng SHA-256 `eng.traineddata`, `vie.traineddata`, `configs/tsv`.
   - `python-builder`: cài 16 wheel khóa hash từ `deploy/requirements-linux-x86_64-cp313.lock` vào `/opt/venv` (`--without-pip`).
   - `runtime`: xác nhận `tesseract 5.5.5`, `pypdfium2 5.15.2`, `OpenSSL 4.0.x >= 4.0.4`, `0` pip/whl, `0` set-ID regular files (`BUILD_ROOTFS_SETID_REGULAR_FILES=0`), xuất `/usr/share/licenses/apk-manifest.txt`.
3. **SBOM, Security Audit & Rootfs Inventory (`ci/audit_and_sbom.sh` — nguyên trạng):**
   - Syft SPDX + CycloneDX (`sbom.spdx.json`, `sbom.cdx.json`)
   - Trivy `0.76.2` image scan (`--severity HIGH,CRITICAL --exit-code 1`), Syft SBOM scan, Trivy-native CycloneDX + SBOM scan, `PY_TRIVY_META`, `PY_SBOM_PARITY`, `PY_MERGED_ROOTFS_INVENTORY`, và `trivy image --scanners secret`.
   - **Tiêu chí đạt Security Gate LIVE:** toàn bộ 9 mã thoát `TABLE_RC`, `IMAGE_GATE_RC`, `SBOM_GATE_RC`, `TRIVY_CDX_GEN_RC`, `TRIVY_NATIVE_SBOM_RC`, `TRIVY_META_RC`, `SBOM_PARITY_RC`, `ROOTFS_INVENTORY_RC`, `SECRET_GATE_RC` đều bằng **`0`** (`0 HIGH / 0 CRITICAL`).
4. **M4 Isolated Probe & Full Runtime Regression (`tests/m4_runtime_probe.py` + `ci/verify_container_runtime.sh`):**
   - `m4_runtime_probe.json`: `status == "PASS_PROBE_SCOPE_ONLY"`, `nnp_child_exec` PASS, `positive_control_sqlite_mapped` có `libsqlite3.so.*`, `pdfium_dist_provenance` khớp `RECORD`, `fstab_present: False`.
   - `verify_container_runtime.sh`: `RUNTIME_UID=10001`, fail-closed thiếu secret, `ldd /usr/local/bin/tesseract` không `not found`, `libtesseract.a` tồn tại, **`SUMMARY 46 PASS`** (`test_security.py`), **`SUMMARY 29 PASS`** (`test_container_http_synthetic.py`), `NetworkMode=none`, Cleanup R2 `SECRET_SCAN_RECEIPT.json` CLEAN.
5. **Evidence Packaging & Final Fail-Closed Gate:**
   - `ci/package_evidence.sh` đóng gói `ci_evidence.zip <= 10 MB`, `SEALED_ARCHIVE_READBACK=PASS`, upload artifact 1 ngày.
   - Bước cuối kiểm tra `m4_probe=success`, `audit_sbom=success`, `runtime_verify=success`, `package_evidence=success`.

## 3. Điều kiện dừng & Readback bắt buộc
- **Dừng ngay sau 1 lượt CI** (không auto-retry nếu lỗi). Tải `ci_evidence.zip` về phân tích ngoại tuyến.
- Nếu fail do lỗi build C++/GCC 16 hoặc thiếu `.so` khi chạy `ldd`: tải `docker_build.log` / `container_inventory.log` xử lý ngoại tuyến thành R05.1 trước khi xin lượt CI khác.
- Nếu fail do xuất hiện CVE mới trên Wolfi: kiểm tra `trivy_image.json` và `apk-manifest.txt`, không hạ Security Gate, không tự thêm VEX.

---

## 4. Hướng dẫn Rollback về R04 (`e088397597e6f316a4142fa8e84483b9429c065c`)
Chỉ 5 tệp thay đổi so với R04 (`deploy/Dockerfile`, `ci/verify_container_runtime.sh`, `tests/m4_runtime_probe.py`, `SOURCE_PROVENANCE.md`, `SHA256SUMS.txt`).

```bash
git checkout e088397597e6f316a4142fa8e84483b9429c065c -- \
  deploy/Dockerfile \
  ci/verify_container_runtime.sh \
  tests/m4_runtime_probe.py \
  SOURCE_PROVENANCE.md \
  SHA256SUMS.txt
bash ci/verify_source_integrity.sh
```
Hoặc dùng `git revert <r05_commit_sha>` và xác nhận `SOURCE_INTEGRITY: PASS` khớp 20/20 hash của R04. Không ảnh hưởng Luồng A hay Render production (vì chưa triển khai).
