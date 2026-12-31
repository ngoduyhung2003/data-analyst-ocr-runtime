# KẾT QUẢ KIỂM THỬ CÔ LẬP (R05 — 2026-12-19)

- **Kiểm thử cô lập ngoại tuyến / tiền-CI:** **`PASS_ISOLATED` (`16/16 PASS`)** (script `handoff_tests/run_r05_isolated_tests.py`, log JSON `handoff_tests/r05_isolated_test_results.json`)
- **Build Docker `linux/amd64`, 46/46 Security Tests, 29/29 Synthetic HTTP, M4 Probe LIVE:** **`NOT_RUN`** (host Windows không có Docker daemon/WSL2; tuân thủ giới hạn không cài Docker/WSL2 và không chạy CI)
- **Trạng thái Security Gate LIVE:** **`NOT_RUN`** (không tuyên bố Security Gate đạt trước khi chạy CI tích hợp thật trên `ubuntu-24.04`)

## 1. Bảng kết quả 16 phép kiểm tra cô lập (`16/16 PASS`)

| # | Tên phép kiểm tra | Kết quả | Chứng cứ |
|---|---|---|---|
| 1 | `LF_ONLY_ALL_21_ALLOWLIST_FILES` | PASS | `0` tệp CRLF trong 21 tệp allowlist |
| 2 | `MINIMAL_DIFF_ONLY_5_FILES_CORE_OCR_UNCHANGED` | PASS | Chỉ 5 tệp đổi (`deploy/Dockerfile`, `ci/verify_container_runtime.sh`, `tests/m4_runtime_probe.py`, `SOURCE_PROVENANCE.md`, `SHA256SUMS.txt`); 16 tệp giữ nguyên |
| 3 | `CRITICAL_R04_FILES_BYTE_IDENTICAL` | PASS | `app.py`, `page_ocr.py`, `coordinate_binder.py`, `requirements-linux-x86_64-cp313.lock`, `ocr-runtime-ci.yml`, `audit_and_sbom.sh`, `package_evidence.sh`, `test_security.py`, `test_container_http_synthetic.py` khớp 100% byte-for-byte với R04 |
| 4 | `BASH_VERIFY_SOURCE_INTEGRITY_20_OF_20` | PASS | Chạy thật `bash ci/verify_source_integrity.sh` -> `SOURCE_INTEGRITY: PASS` |
| 5 | `BASH_SYNTAX_CHECK_ALL_5_CI_SCRIPTS` | PASS | Chạy thật `bash -n` trên cả 5 script `ci/*.sh` -> 0 lỗi |
| 6 | `PYTHON_AST_ALL_6_PY_FILES` | PASS | Parse AST sạch 6/6 tệp `.py` |
| 7 | `NO_VEX_NO_IGNORE_UNFIXED_IN_AUDIT` | PASS | `0` cờ `--vex`, `0` cờ `--ignore-unfixed` |
| 8 | `DOCKERFILE_WOLFI_DIGEST_PIN_AND_STATIC_TESS_GUARDS` | PASS | 3/3 stage ghim digest Wolfi, `-DCMAKE_INSTALL_LIBDIR=lib -DBUILD_SHARED_LIBS=OFF`, `USER 10001`, không còn `apt-get`/`dpkg`/`trixie` |
| 9 | `DOCKERFILE_OPENSSL_4_0_GUARD_POS_AND_NEG` | PASS | `4.0.4`/`4.0.5` PASS; `4.0.3`/`3.5.10` FAIL |
| 10 | `DOCKERFILE_SETID_PYTHON_SNIPPET_AST_VALID` | PASS | Khối Python quét/xóa set-ID trong `Dockerfile` hợp lệ AST |
| 11 | `PROBE_FSTAB_AND_BINDER_CONTRACT_CHECK` | PASS | `fstab_review` (+/-) & `coordinate_binder.bind([])` trả `NEEDS_REVIEW` (`HEADER_UNRESOLVED`) |
| 12 | `TRIVY_0_76_2_WOLFI_BASE_REMOTE_ZERO_HIGH_CRITICAL` | PASS | Quét thật Trivy `0.76.2` trên `wolfi-base@sha256:1b4dfd90...` -> **`0 HIGH / 0 CRITICAL`** (`handoff_evidence/trivy_wolfi_base_remote.json`) |
| 13 | `TRIVY_0_76_2_WOLFI_50APK_16PYPI_CLOSURE_ZERO_HIGH_CRITICAL` | PASS | Quét thật Trivy `0.76.2` trên SBOM mô phỏng 50 APK Wolfi + 16 PyPI -> **`0 HIGH / 0 CRITICAL`** (`handoff_evidence/trivy_wolfi_r05_closure_sim.json`) |
| 14 | `TRIVY_0_76_2_AZURELINUX3_REJECTION_EVIDENCE_RECORDED` | PASS | Quét thật Trivy `0.76.2` trên `azurelinux/base/core:3.0` -> **`9 HIGH / 0 CRITICAL`** (`handoff_evidence/trivy_azurelinux3_core_remote.json`) |
| 15 | `PY_SBOM_PARITY_WOLFI_ZERO_FINDING_POSITIVE` | PASS | Chạy thật `PY_SBOM_PARITY` từ `ci/audit_and_sbom.sh` trên cặp Wolfi 0 finding -> `status=PASS`, `count=0/0` |
| 16 | `PY_SBOM_PARITY_WOLFI_ZERO_FINDING_NEGATIVE_WRONG_IMAGEID` | PASS | Đối chứng âm sai `ImageID` ở 0 finding -> `rc=1`, `status=FAIL` (fail-closed) |

## 2. Rủi ro còn cần xác nhận ở 1 lượt CI tích hợp thật
1. Khả năng biên dịch thực tế Tesseract `5.5.5` + `leptonica-dev` (`1.87.0-r3`) + `giflib-dev` trên GCC `16.2.0` / CMake `4.5.2` của Wolfi (đặc biệt cảnh báo C++ mới hoặc symbol linkage của `libleptonica.a`).
2. `ldd /usr/local/bin/tesseract` không có `not found` trong stage `runtime`.
3. `pypdfium2` (`libpdfium.so`) render thực tế PDF tổng hợp + Tesseract `vie+eng` TSV + `46/46` Security Tests + `29/29` Synthetic HTTP + M4 probe (`nnp_child_exec`, `positive_control_sqlite_mapped`, `pdfium_dist_provenance`, `fstab_present: False`).
4. Trivy `0.76.2` LIVE trên image đã build thật (`trivy_image.json`, `trivy_sbom_table.txt`, `trivy_native_sbom.json`) đạt `0 HIGH / 0 CRITICAL` và `SBOM_PARITY_RC=0`, `ROOTFS_INVENTORY_RC=0`, `TRIVY_SECRET_GATE_RC=0`.
