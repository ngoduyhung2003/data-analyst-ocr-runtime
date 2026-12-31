# Nguồn gốc & Xác minh Thành phần (SOURCE PROVENANCE — M2 CI Candidate)

Mọi thông số dưới đây được ghi nhận từ chứng cứ bàn giao trong `B/runtime_baseline/`, `B/python_preflight/`, `B/image_preflight/` hoặc truy vấn metadata công khai chỉ đọc tại thời điểm **`2026-11-29T16:38:32+07:00`**. Không có binary, wheel hay image nào được tải về máy local trong M2.

---

## 1. Base Image Docker chính thức (`linux/amd64`)
- **Nguồn chính thức:** `https://hub.docker.com/v2/repositories/library/python/tags/3.13-slim-trixie`
- **Tên tham chiếu:** `python:3.13-slim-trixie`
- **LastUpdated:** `2026-11-28T02:07:30.822868Z`
- **Multi-arch Index Digest:** `sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7`
- **`linux/amd64` Manifest Digest (dùng trong `deploy/Dockerfile`):** `sha256:e123d49d13f666b842ae2b925bf30703910481c67c89edc0a6b42e09d2b2168d`
- **Thời điểm xác minh:** `2026-11-29T16:38:32+07:00`
- **Phạm vi bằng chứng hỗ trợ:** Xác nhận digest bất biến của base image Debian 13 (Trixie) + CPython 3.13 cho kiến trúc `linux/amd64`. Không tự chứng minh image đã được build hay không có CVE mới phát sinh; việc quét CVE thực tế được giao cho Syft + Trivy tại M3.
- **Tham chiếu Bookworm cũ (`B/image_preflight/base-image-previous.log`):** `python:3.13-slim-bookworm` (`linux/amd64` digest `sha256:1284ed9f6807edb3fb05db99bce501971395b964ea445bc6d19d4eb5712ffeb6`, LastUpdated `2026-11-24T14:08:44.574648Z`) — không sử dụng do Debian Bookworm giữ `tesseract 5.3.0-2` còn CVE mở.

## 2. Tesseract OCR 5.5.5 & Dữ liệu ngôn ngữ (`tessdata_fast` 4.1.0 + `configs/tsv`)
- **Tesseract upstream release:**
  - **URL:** `https://github.com/tesseract-ocr/tesseract/releases/tag/5.5.5`
  - **Phiên bản:** `5.5.5` (Published `2026-11-26T17:23:19Z`)
  - **Commit SHA (xác minh qua GitHub tag API):** `4292f6890aa86ef64eba32090358f40f69dd6d28` (Tag object SHA: `9a4ea5129422277b3bf316e2c29bd57544981aae`)
  - **Thời điểm xác minh:** `2026-11-29T16:38:32+07:00` (khớp với `B/image_preflight/CHECKPOINT.txt`)
  - **Phạm vi bằng chứng hỗ trợ:** Xác minh tag chính thức `5.5.5` trỏ tới đúng commit trên repo `tesseract-ocr/tesseract`. Dockerfile build CMake từ đúng commit này với `-DBUILD_TRAINING_TOOLS=OFF -DDISABLE_CURL=ON -DDISABLE_ARCHIVE=ON -DGRAPHICS_DISABLED=ON -DOPENMP_BUILD=ON` để giảm bề mặt thư viện động (`libcurl`, `libarchive`).
- **Tesseract `tessdata_fast` 4.1.0 (`eng.traineddata`, `vie.traineddata`) & `configs/tsv`:**
  - **URL repo:** `https://github.com/tesseract-ocr/tessdata_fast`
  - **Tag `4.1.0` Commit SHA:** `65727574dfcd264acbb0c3e07860e4e9e9b22185` (xác minh tại `2026-11-29T16:38:32+07:00`)
  - **`eng.traineddata` SHA-256 (bàn giao trong `B/python_preflight/environment.log`):** `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2`
  - **`vie.traineddata` SHA-256 (bàn giao trong `B/python_preflight/environment.log`):** `79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1`
  - **`tessdata/configs/tsv` SHA-256 (bàn giao trong `B/python_preflight/environment.log`):** `59d079bb75d8b3d7c839a3564580cb559e362c93a9d70f234e421c0c3e767e04`
  - **Phạm vi bằng chứng hỗ trợ:** Dockerfile kiểm tra `sha256sum -c` fail-closed cho cả 3 tệp lúc build.

## 3. Dependency Python Runtime (`deploy/requirements-linux-x86_64-cp313.lock`)
- **Nguồn bàn giao:** Bản sao nguyên vẹn từ `B/image_preflight/requirements-linux-x86_64-cp313.lock`
- **SHA-256 tệp lock:** `0ccd3c8953cb2d216b8515fa0213b7e0687ec91ff272d586a99b28d4ed743419`
- **Số lượng gói:** 16 gói khóa hash cho Linux `x86_64` / CPython 3.13 (`fastapi==0.163.2`, `starlette==1.10.0`, `uvicorn==0.48.0`, `pillow==13.0.0`, `pypdfium2==5.15.2` + 11 transitive deps), không có `PyMuPDF`/`fitz`.
- **Điểm mở bắt buộc giữ nguyên về PDFium:**
  - Wheel release chính thức: `https://github.com/pypdfium2-team/pypdfium2/releases/download/5.15.2/pypdfium2-5.15.2-py3-none-manylinux_2_17_x86_64.manylinux2014_x86_64.whl` (SHA-256 `dc31aea5b0fb9fefc9b537a65f4113980b2c40798445736a7e6565bc85161e37`, `B/image_preflight/wheel-release.json`).
  - Native `159.0.8149.0@sourcebuild-toolchained` có `hash: null` trong `B/image_preflight/wheel-native-version.json`. Dù 3 commit vá `CVE-2026-121113/121166/121179` có source ancestry trên `refs/heads/chromium/8149` (`B/image_preflight/source-ancestry.json`), điều đó **không** chứng minh binary-to-commit hoàn chỉnh; tiếp tục giữ nguyên điểm mở và giới hạn trong sandbox pin đúng PDF.

## 4. Dependency Test-Only (`tests/requirements-test.lock`)
- **Nguồn chính thức:** PyPI JSON API (xác minh tại `2026-11-29T16:38:32+07:00`, khớp phiên bản trong `B/python_preflight/test-install.log`):
  - `httpcore2==2.16.2` — `https://pypi.org/project/httpcore2/2.16.2/` — SHA-256 `16051ae2a42f776007543f32de9349a317b23d2cbb4e1456b4bac0e88b87419a`
  - `httpx2==2.16.2` — `https://pypi.org/project/httpx2/2.16.2/` — SHA-256 `f05c13aade4c45dbf1c9060647a1058f0acad62398fad96e741269edb33d46f5`
  - `truststore==0.10.5` — `https://pypi.org/project/truststore/0.10.5/` — SHA-256 `9aaaedaefaf06d8b206278cf8b5012bc897f485a874503501e12d776df78951c`
- **Phạm vi sử dụng:** Chỉ cài vào thư mục tạm `/tmp/testdeps` trong container tạm thời để chạy `tests/test_security.py`; tuyệt đối không cài vào runtime image.

## 5. GitHub Actions chính thức (Full Commit SHA)
- **`actions/checkout`:**
  - **URL:** `https://github.com/actions/checkout/releases/tag/v7.0.1`
  - **Phiên bản:** `v7.0.1` (Published `2026-07-20T15:10:05Z`)
  - **Commit SHA:** `3d3c42e5aac5ba805825da76410c181273ba90b1`
  - **Thời điểm xác minh:** `2026-11-29T16:38:32+07:00`
- **`actions/upload-artifact`:**
  - **URL:** `https://github.com/actions/upload-artifact/releases/tag/v7.0.2`
  - **Phiên bản:** `v7.0.2` (Published `2026-10-07T10:08:14Z`)
  - **Commit SHA:** `cf430e030ddbb5b0abf93d22962f4752f3646cd9`
  - **Thời điểm xác minh:** `2026-11-29T16:38:32+07:00`

## 6. Công cụ SBOM & Security Audit (tải có kiểm chứng SHA-256 trong CI)
- **Syft `v1.57.2`:**
  - **URL:** `https://github.com/anchore/syft/releases/tag/v1.57.2`
  - **Asset:** `https://github.com/anchore/syft/releases/download/v1.57.2/syft_1.57.2_linux_amd64.tar.gz` (Published `2026-11-16T20:05:41Z`)
  - **Commit SHA tag:** `1a72047fd46c72e0a12ee77e24b23d2316753d08`
  - **SHA-256 asset:** `ad92bd3ec1b94a3df01d4d0aec199afa9c42b72e86da436ff5f837914d32706b`
  - **Thời điểm xác minh:** `2026-11-29T16:38:32+07:00`
- **Trivy `v0.76.2`:**
  - **URL:** `https://github.com/aquasecurity/trivy/releases/tag/v0.76.2`
  - **Asset:** `https://github.com/aquasecurity/trivy/releases/download/v0.76.2/trivy_0.76.2_Linux-64bit.tar.gz` (Published `2026-11-05T12:50:25Z`)
  - **Commit SHA tag:** `3f6334d223b52188324af3b9923b4249cd206652`
  - **SHA-256 asset:** `bc0fc726e017b8927a62b2d3531d7a84ee01769daf5c99ed866dced54089fdbf`
  - **Thời điểm xác minh:** `2026-11-29T16:38:32+07:00`

## 7. Gói Debian OS tại runtime (`libleptonica6`, `libgomp1`, `libzstd1`) và loại bỏ `pip`
- **Bản vá bảo mật `libzstd1` (Debian DSA-6657-1 / `CVE-2026-124851`):**
  - **Nguồn chính thức:** Debian 13 `trixie-security` (`https://security-tracker.debian.org/tracker/CVE-2026-124851`).
  - **Phiên bản khóa trong `deploy/Dockerfile`:** `libzstd1=1.5.7+dfsg-1+deb13u1` (tăng từ `1.5.7+dfsg-1` trong base image). Dockerfile lưu `apt-cache policy libzstd1` vào `/usr/share/licenses/libzstd1-policy.txt` và assert fail-closed `dpkg-query -W` khớp chính xác `1.5.7+dfsg-1+deb13u1`. Không dùng `unstable` và không chạy `apt-get dist-upgrade` mù quáng.
- **Loại bỏ `pip` & `ensurepip/_bundled` khỏi final runtime:**
  - 5 cảnh báo Python trong Run `46253943044` (`msgpack 1.1.2`, `setuptools 70.3.0`, `urllib3 2.7.0`) xuất phát từ mã nhúng của `pip 26.2.2` và `ensurepip/_bundled`. Dockerfile xóa sạch toàn bộ mã nguồn, `_vendor`, `dist-info`, binary `pip*` và `ensurepip/_bundled` khỏi cả `/opt/venv` lẫn `/usr/local` sau khi cài đặt 16 gói khóa hash xong; chỉ giữ nguyên 16 gói runtime + giấy phép.
  - Test-only dependencies (`tests/requirements-test.lock`) được pre-provision bên ngoài final runtime image trong `ci/verify_container_runtime.sh` bằng container helper tạm `python:3.13-slim-trixie@sha256:e123...`, sau đó mount `:ro` vào final runtime image với `--network none`.
- **Gói `libleptonica6`, `libgomp1` & 15 advisory Debian OS chưa có bản vá:**
  - Dockerfile ghi toàn bộ `dpkg-query -W` vào `/usr/share/licenses/dpkg-manifest.txt`. Không dùng `--ignore-unfixed`, không hạ severity, và không tự áp dụng VEX khi chưa có phê duyệt của Master Supervisor.

