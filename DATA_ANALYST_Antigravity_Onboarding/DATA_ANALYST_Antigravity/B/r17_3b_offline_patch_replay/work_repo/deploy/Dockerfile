# syntax=docker/dockerfile:1
# OCR Sandbox Runtime v0.1.2 — R05 Recovery Candidate (Linux amd64, Wolfi glibc 2.44, CPython 3.13, Tesseract 5.5.5 static, PDFium 5.15.2)
# Replaces Debian 13 (trixie) base image (48 HIGH / 12 CVE with NO_ACTIONABLE_DELTA) with Chainguard Wolfi (glibc-based, 0 HIGH/CRITICAL in pre-CI simulation).
# Preserves app.py, page_ocr.py, coordinate_binder.py, requirements-linux-x86_64-cp313.lock, and all M3/M4 security gates.
# Only for CI verification; NOT approved for production deployment until all gates pass.

FROM --platform=linux/amd64 docker.io/chainguard/wolfi-base@sha256:1b4dfd90f611a62cff61d230aa6d9ced17626bae9f3364ea9eacd68768cd5ec6 AS tesseract-builder

ARG TESSERACT_COMMIT=4292f6890aa86ef64eba32090358f40f69dd6d28
ARG TESSDATA_COMMIT=65727574dfcd264acbb0c3e07860e4e9e9b22185

RUN apk upgrade --no-cache \
    && apk add --no-cache \
        build-base \
        cmake \
        curl \
        giflib-dev \
        git \
        leptonica-dev \
        pkgconf

RUN git init /src/tesseract \
    && git -C /src/tesseract remote add origin https://github.com/tesseract-ocr/tesseract.git \
    && git -C /src/tesseract fetch --depth 1 origin "${TESSERACT_COMMIT}" \
    && git -C /src/tesseract checkout --detach FETCH_HEAD \
    && test "$(git -C /src/tesseract rev-parse HEAD)" = "${TESSERACT_COMMIT}"

RUN cmake -S /src/tesseract -B /src/tesseract/build \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/usr/local \
        -DCMAKE_INSTALL_LIBDIR=lib \
        -DBUILD_SHARED_LIBS=OFF \
        -DBUILD_TRAINING_TOOLS=OFF \
        -DDISABLE_CURL=ON \
        -DDISABLE_ARCHIVE=ON \
        -DGRAPHICS_DISABLED=ON \
        -DOPENMP_BUILD=ON \
    && cmake --build /src/tesseract/build -j"$(nproc 2>/dev/null || echo 2)" \
    && DESTDIR=/stage cmake --install /src/tesseract/build

RUN mkdir -p /stage/usr/share/tesseract-ocr/5/tessdata/configs /stage/usr/share/licenses/tesseract \
    && cp /src/tesseract/tessdata/configs/tsv /stage/usr/share/tesseract-ocr/5/tessdata/configs/tsv \
    && cp /src/tesseract/LICENSE /stage/usr/share/licenses/tesseract/LICENSE \
    && curl -fsSL "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/${TESSDATA_COMMIT}/LICENSE" \
        -o /stage/usr/share/licenses/tesseract/tessdata_fast-LICENSE \
    && curl -fsSL "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/${TESSDATA_COMMIT}/eng.traineddata" \
        -o /stage/usr/share/tesseract-ocr/5/tessdata/eng.traineddata \
    && curl -fsSL "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/${TESSDATA_COMMIT}/vie.traineddata" \
        -o /stage/usr/share/tesseract-ocr/5/tessdata/vie.traineddata \
    && printf '%s\n' \
        '7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2  /stage/usr/share/tesseract-ocr/5/tessdata/eng.traineddata' \
        '79df64caf7bcfb2a27df5042ecb6121e196eada34da774956995747636d5bfa1  /stage/usr/share/tesseract-ocr/5/tessdata/vie.traineddata' \
        '59d079bb75d8b3d7c839a3564580cb559e362c93a9d70f234e421c0c3e767e04  /stage/usr/share/tesseract-ocr/5/tessdata/configs/tsv' \
        | sha256sum -c -

FROM --platform=linux/amd64 docker.io/chainguard/wolfi-base@sha256:1b4dfd90f611a62cff61d230aa6d9ced17626bae9f3364ea9eacd68768cd5ec6 AS python-builder

RUN apk upgrade --no-cache \
    && apk add --no-cache \
        "python-3.13>=3.13.18_git20261215-r0" \
        "py3.13-pip>=26.3.1-r0" \
    && python3.13 -m venv --without-pip /opt/venv

COPY requirements-linux-x86_64-cp313.lock /tmp/requirements-linux-x86_64-cp313.lock

RUN python3.13 -m pip --python /opt/venv/bin/python install \
        --no-cache-dir --no-deps --only-binary=:all: --require-hashes \
        -r /tmp/requirements-linux-x86_64-cp313.lock \
    && python3.13 -m pip --python /opt/venv/bin/python check \
    && /opt/venv/bin/python -c "import importlib.util, pypdfium2 as p; from importlib.metadata import distribution; assert str(p.PYPDFIUM_INFO) == '5.15.2'; assert str(p.PDFIUM_INFO) == '159.0.8149.0@sourcebuild-toolchained'; assert any('/licenses/' in str(f) for f in distribution('pypdfium2').files); assert importlib.util.find_spec('fitz') is None and importlib.util.find_spec('pymupdf') is None; print(p.PYPDFIUM_INFO, p.PDFIUM_INFO)" \
    && rm -rf /opt/venv/lib/python3.13/site-packages/pip \
              /opt/venv/lib/python3.13/site-packages/pip-*.dist-info \
              /opt/venv/bin/pip /opt/venv/bin/pip3 /opt/venv/bin/pip3.13

FROM --platform=linux/amd64 docker.io/chainguard/wolfi-base@sha256:1b4dfd90f611a62cff61d230aa6d9ced17626bae9f3364ea9eacd68768cd5ec6 AS runtime

# Minimum security-verified Wolfi package floors (2026-12-19); exact versions recorded in apk-manifest.txt.
RUN apk upgrade --no-cache \
    && apk add --no-cache \
        "giflib>=6.1.3-r5" \
        "libgomp>=16.2.0-r5" \
        "libjpeg-turbo>=3.2.2-r0" \
        "libpng16-16>=1.6.59-r3" \
        "libstdc++>=16.2.0-r5" \
        "libwebp>=1.6.0-r8" \
        "openjpeg>=2.5.4-r5" \
        "posix-libc-utils-2.44>=2.44-r38" \
        "python-3.13>=3.13.18_git20261215-r0" \
        "tiff>=4.7.2-r6" \
    && mkdir -p /usr/share/licenses \
    && rm -rf /usr/share/python-wheels \
              /usr/lib/python3.13/ensurepip/_bundled \
              /usr/lib/python3.13/site-packages/pip \
              /usr/lib/python3.13/site-packages/pip-*.dist-info \
              /usr/bin/pip /usr/bin/pip3 /usr/bin/pip3.13

COPY --from=tesseract-builder /stage/usr/local/ /usr/local/
COPY --from=tesseract-builder /stage/usr/share/tesseract-ocr/5/tessdata/ /usr/share/tesseract-ocr/5/tessdata/
COPY --from=tesseract-builder /stage/usr/share/licenses/tesseract/ /usr/share/licenses/tesseract/
COPY --from=python-builder /opt/venv /opt/venv

RUN ldconfig \
    && printf 'ocr:x:10001:\n' >> /etc/group \
    && printf 'ocr:x:10001:10001:ocr:/nonexistent:/sbin/nologin\n' >> /etc/passwd \
    && printf 'ocr:!:19000:0:99999:7:::\n' >> /etc/shadow \
    && test "$(id -u ocr)" = "10001" \
    && test "$(id -g ocr)" = "10001"

ENV PATH="/opt/venv/bin:/usr/local/bin:/usr/bin:/bin" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    OMP_THREAD_LIMIT=1 \
    TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata

WORKDIR /app

COPY --chmod=0444 app.py page_ocr.py coordinate_binder.py ./

RUN tesseract --version | grep -q '^tesseract 5\.5\.5' \
    && tesseract --list-langs | grep -qx 'eng' \
    && tesseract --list-langs | grep -qx 'vie' \
    && test -f /usr/share/tesseract-ocr/5/tessdata/configs/tsv \
    && test -z "$(find /usr/share/python-wheels /usr/lib/python3.13/ensurepip -name '*.whl' 2>/dev/null || true)" \
    && /opt/venv/bin/python -c "import importlib.util, pypdfium2 as p; from importlib.metadata import distribution, distributions; assert str(p.PYPDFIUM_INFO) == '5.15.2'; assert str(p.PDFIUM_INFO) == '159.0.8149.0@sourcebuild-toolchained'; assert any('/licenses/' in str(f) for f in distribution('pypdfium2').files); forbidden = ('pip', 'msgpack', 'setuptools', 'urllib3', 'fitz', 'pymupdf'); assert all(importlib.util.find_spec(m) is None for m in forbidden); pkgs = sorted(d.metadata['Name'].lower().replace('-', '_') for d in distributions()); expected = ['annotated_doc','annotated_types','anyio','click','fastapi','h11','idna','opentelemetry_api','pillow','pydantic','pydantic_core','pypdfium2','starlette','typing_extensions','typing_inspection','uvicorn']; assert pkgs == expected, f'Unexpected pkgs: {pkgs}'" \
    && /opt/venv/bin/python -c "import ssl, sys; print('OPENSSL_RUNTIME', ssl.OPENSSL_VERSION, ssl.OPENSSL_VERSION_INFO, hex(ssl.OPENSSL_VERSION_NUMBER), flush=True); (ssl.OPENSSL_VERSION.startswith('OpenSSL 4.0.') and ssl.OPENSSL_VERSION_INFO[:2] == (4, 0) and ssl.OPENSSL_VERSION_INFO >= (4, 0, 0, 4, 0)) or sys.exit('OPENSSL_RUNTIME_VERSION_MISMATCH'); ssl.create_default_context(); print('OPENSSL_SSL_CONTEXT=PASS', flush=True)" \
    && apk info -vv | sort > /usr/share/licenses/apk-manifest.txt

# M4: remove set-ID executable privilege on the final runtime root filesystem (Python os.lstat, BusyBox-independent).
RUN /opt/venv/bin/python -c "import os, stat; rdev = os.lstat('/').st_dev; exec('def scan(cl):\n hits = []\n for dp, dn, fn in os.walk(\"/\"):\n  dn[:] = [d for d in dn if not os.path.islink(os.path.join(dp, d)) and os.lstat(os.path.join(dp, d)).st_dev == rdev]\n  for f in fn:\n   p = os.path.join(dp, f)\n   st = os.lstat(p)\n   if stat.S_ISREG(st.st_mode) and (st.st_mode & 0o6000):\n    if cl: os.chmod(p, st.st_mode & ~0o6000)\n    hits.append(p)\n return hits\ncleared = scan(True)\nrem = scan(False)\nassert not rem, f\"Remaining setid: {rem}\"\nprint(f\"CLEARED_SETID_REGULAR_FILES={len(cleared)}\")')" \
    && printf '%s\n' 'BUILD_ROOTFS_SETID_REGULAR_FILES=0' > /usr/share/licenses/m4-setid-check.txt

USER 10001

CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-10000} --workers 1 --no-access-log --limit-concurrency 8"]
