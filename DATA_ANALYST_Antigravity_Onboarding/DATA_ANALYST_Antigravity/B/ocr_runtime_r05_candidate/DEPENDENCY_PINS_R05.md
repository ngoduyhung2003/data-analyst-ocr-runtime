# DEPENDENCY PINS — OCR RUNTIME RECOVERY R05

## 1. Base Image (Immutable SHA-256 Digest)
- **Image:** `docker.io/chainguard/wolfi-base@sha256:1b4dfd90f611a62cff61d230aa6d9ced17626bae9f3364ea9eacd68768cd5ec6`
- **Multi-arch Index Digest:** `sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5`
- **Publisher / Updated:** `chainguardian` (Docker Hub official), `2026-12-19T05:12:26Z`
- **Ghi chú:** Dùng cho cả 3 stage (`tesseract-builder`, `python-builder`, `runtime`) trên `linux/amd64`.

## 2. Wolfi Runtime Package Floors (`deploy/Dockerfile`)
Wolfi là kho rolling được rebuild hàng ngày cho 0 CVE; Dockerfile ghim sàn phiên bản tối thiểu (`>=`) đã được kiểm chứng `0 HIGH / 0 CRITICAL` ngày `2026-12-19`, đồng thời xuất danh sách phiên bản thực tế lúc build vào `/usr/share/licenses/apk-manifest.txt`:
- `python-3.13>=3.13.18_git20261215-r0` (kéo `python-3.13-base`, `sqlite-libs>=3.55.0-r0`, `openssl-4.0-libssl>=4.0.4-r6`, `openssl-4.0-libcrypto>=4.0.4-r6`)
- `posix-libc-utils-2.44>=2.44-r38` (cung cấp glibc `ldd` tương thích `glibc-2.44`)
- `libgomp>=16.2.0-r5`, `libstdc++>=16.2.0-r5`
- `giflib>=6.1.3-r5`, `libjpeg-turbo>=3.2.2-r0`, `libpng16-16>=1.6.59-r3`, `libwebp>=1.6.0-r8`, `openjpeg>=2.5.4-r5`, `tiff>=4.7.2-r6`
- **Builder-only (`python-builder`):** `py3.13-pip>=26.3.1-r0` (không cài vào stage `runtime`)
- **Builder-only (`tesseract-builder`):** `build-base`, `cmake`, `curl`, `giflib-dev`, `git`, `leptonica-dev` (`1.87.0-r3`), `pkgconf`

## 3. Tesseract & Tessdata (Giữ nguyên 100% từ R04)
- **Tesseract `5.5.5` commit:** `4292f6890aa86ef64eba32090358f40f69dd6d28` (static `libtesseract.a`, `-DCMAKE_INSTALL_LIBDIR=lib -DBUILD_SHARED_LIBS=OFF -DDISABLE_CURL=ON -DDISABLE_ARCHIVE=ON -DGRAPHICS_DISABLED=ON -DOPENMP_BUILD=ON`)
- **`tessdata_fast` commit:** `65727574dfcd264acbb0c3e07860e4e9e9b22185`
  - `eng.traineddata`: `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2`
  - `vie.traineddata`: `79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1`
  - `configs/tsv`: `59d079bb75d8b3d7c839a3564580cb559e362c93a9d70f234e421c0c3e767e04`

## 4. Python Runtime & Test Locks (Giữ nguyên 100% byte-for-byte từ R04)
- `deploy/requirements-linux-x86_64-cp313.lock` (16 gói khóa hash, gồm `pypdfium2==5.15.2`, `pillow==13.0.0`, `fastapi==0.163.2`, `uvicorn==0.48.0`, ...) — SHA-256 `0ccd3c8953cb2d216b8515fa0213b7e6087ec91ff272d586a99b28d4ed743419` (UNCHANGED).
- `tests/requirements-test.lock` (3 gói pure-Python test-only: `httpcore2==2.16.2`, `httpx2==2.16.2`, `truststore==0.10.5`, không bao giờ cài vào runtime image) — UNCHANGED.
- Công cụ CI (`ci/install_pinned_audit_tools.sh`): Syft `v1.57.2` & Trivy `v0.76.2` — UNCHANGED.
