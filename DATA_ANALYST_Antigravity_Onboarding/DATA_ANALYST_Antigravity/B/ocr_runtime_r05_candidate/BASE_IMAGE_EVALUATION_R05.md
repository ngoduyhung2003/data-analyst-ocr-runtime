# ĐÁNH GIÁ HAI BASE IMAGE THAY THẾ (R05 — 2026-12-19)

## 1. Bối cảnh & Yêu cầu kỹ thuật bắt buộc
- Checkpoint R04 (`e088397597e6f316a4142fa8e84483b9429c065c`, CI `47498076183`) dùng `python:3.13-slim-trixie` còn **`48 HIGH / 12 CVE / 0 CRITICAL`** thuộc gói OS Debian 13; đánh giá Debian stable delta 16/12 kết luận `NO_ACTIONABLE_DELTA`.
- Không hạ Security Gate, không dùng `--ignore-unfixed`, không dùng VEX.
- Yêu cầu ABI cứng: `pypdfium2==5.15.2` (`libpdfium.so`), `pillow==13.0.0`, `pydantic_core==2.50.5` là wheel **`manylinux_2_17_x86_64` phụ thuộc `glibc`**. Do đó các image nền `musl` (như Alpine) không đáp ứng ABI mà không phải build lại PDFium/wheel hoặc dùng `gcompat`.

## 2. So sánh trực tiếp 2 phương án chính thức (dữ liệu truy vấn ngày 2026-12-19)

| Tiêu chí | Phương án 1 (**CHỌN**): Chainguard Wolfi (`docker.io/chainguard/wolfi-base`) | Phương án 2 (**LOẠI**): Microsoft Azure Linux 3.0 (`mcr.microsoft.com/azurelinux/base`) |
|---|---|---|
| Nguồn chính thức & digest `linux/amd64` | Docker Hub publisher chính thức `chainguardian`, cập nhật `2026-12-19T05:12:26Z`. Digest `linux/amd64`: `sha256:1b4dfd90f611a62cff61d230aa6d9ced17626bae9f3364ea9eacd68768cd5ec6` (index `sha256:08fde33c...`, `8.18 MB`) | MCR chính thức: `core:3.0` (`sha256:ca46b51e02ec0740196a3caeb5c0682dba51fd3c329a2e2d1f70963abeae187e`), `python:3.12` (`sha256:8c6133f05d3247d5a6ae893737dc5a442c56c8315d5e6bdc2a05882696ef7545`, cập nhật cuối `2026-03-04`); `python:3.13` trả HTTP 404 |
| Quét Trivy `0.76.2` thực tế (DB `2026-12-19`) | **Base image:** **`0 HIGH / 0 CRITICAL`** (`wolfi 20230201`, 24 gói). **Mô phỏng đầy đủ 50 gói APK runtime + 16 gói Python:** **`0 HIGH / 0 CRITICAL`** (và `0 MEDIUM / 0 LOW`) | **Base `core:3.0` & `python:3.12`:** đã có **`9 HIGH / 0 CRITICAL`** (`CVE-2026-141595` `expat`, `CVE-2026-103111` `pcre2` x6, `CVE-2026-124851` `zstd-libs`, dù đã có bản fix cần upgrade) |
| ABI & PDFium `5.15.2` | **`glibc-2.44`** (`ld-linux-x86-64.so.2`, `libgcc`) — tương thích hoàn toàn `manylinux_2_17_x86_64` | **`glibc`** (tương thích `manylinux_2_17`), nhưng không có CPython 3.13 |
| Python 3.13 & Lockfile R04 | Có sẵn `python-3.13==3.13.18_git20261215-r0` và `py3.13-pip==26.3.1-r0` -> **tái sử dụng nguyên trạng 16/16 wheel hash** trong `deploy/requirements-linux-x86_64-cp313.lock` | **Không có Python 3.13** trong `azl3-base` hay `azl3-extended` (chỉ có `python3 3.12.16-2.azl3`) -> làm vỡ lockfile `cp313` |
| Leptonica & Tesseract `5.5.5` | Có sẵn `leptonica-dev==1.87.0-r3` (`libleptonica.a` tĩnh + `LeptonicaConfig.cmake` + `lept.pc`) và đầy đủ codec runtime `giflib`, `libjpeg-turbo`, `openjpeg`, `libpng16-16`, `libwebp`, `tiff==4.7.2-r6` (tất cả `0 CVE`) + `build-base`, `cmake 4.5.2`, `git`, `curl`, `pkgconf` -> build nguyên vẹn **Tesseract 5.5.5 static (`libtesseract.a`)** | **Không có `leptonica` và không có `tesseract`** trong cả `azl3-base` lẫn `azl3-extended` -> phải biên dịch từ nguồn cả Leptonica, codec ảnh, Tesseract lẫn CPython 3.13 |
| Hỗ trợ Syft `1.57.2` & Trivy `0.76.2` | Nguyên bản (`wolfi 20230201`, `pkg:apk/wolfi/...`, Wolfi `security.json`) | Nguyên bản (`azurelinux 3.0`) |

## 3. Quyết định chọn và lưu ý vận hành
- **Chọn Phương án 1 (`docker.io/chainguard/wolfi-base@sha256:1b4dfd90...`)**: giữ nguyên 100% `deploy/app.py`, `deploy/page_ocr.py`, `deploy/coordinate_binder.py`, `deploy/requirements-linux-x86_64-cp313.lock`, `.github/workflows/ocr-runtime-ci.yml`, `ci/audit_and_sbom.sh`, và `ci/package_evidence.sh`.
- **Ghi chú kỹ thuật quan trọng đã xử lý sẵn trong bản vá R05:**
  1. `leptonica-dev` trên Wolfi là thư viện tĩnh (`libleptonica.a`) liên kết động các codec ảnh (`libgif`, `libjpeg`, `libopenjp2`, `libpng16`, `libtiff`, `libwebp`, `libwebpmux`, `libz`) -> đã khai báo đủ `giflib-dev` ở builder và đầy đủ codec runtime ở stage `runtime`.
  2. `wolfi-baselayout` có `lib64 -> usr/lib`, nên `cmake` khóa rõ `-DCMAKE_INSTALL_LIBDIR=lib -DBUILD_SHARED_LIBS=OFF` để bảo đảm `/usr/local/lib/libtesseract.a` khớp tuyệt đối `ci/verify_container_runtime.sh`.
  3. `python-3.13-base` liên kết `openssl-4.0-libssl` (`OpenSSL 4.0.4`) và kéo `py3-pip-wheel` vào `/usr/share/python-wheels` -> Dockerfile cập nhật guard OpenSSL `>= 4.0.4` và xóa sạch `/usr/share/python-wheels` khỏi runtime.
  4. `wolfi-baselayout` không tạo `/etc/fstab` -> `tests/m4_runtime_probe.py` ghi nhận rõ `fstab_present: False` (fail-closed nếu là symlink/tệp bất thường).
  5. Do môi trường Windows không có Docker daemon, kết quả `0 HIGH / 0 CRITICAL` hiện là bằng chứng tiền-CI (`PASS_ISOLATED` trên base image thật + SBOM mô phỏng 50 APK + 16 PyPI); **chưa** tuyên bố Security Gate đạt cho đến khi chạy 1 lượt CI tích hợp thật trên `ubuntu-24.04`.
