# syntax=docker/dockerfile:1
# OCR Sandbox Runtime v0.1.2 — M3 Remediation Candidate (Linux amd64, CPython 3.13, Tesseract 5.5.5, PDFium 5.15.2)
# Remediations: Debian DSA-6657-1 (libzstd1=1.5.7+dfsg-1+deb13u1) and full removal of unused pip/ensurepip from final runtime.
# Only for CI verification; NOT approved for production deployment until all gates pass.

FROM --platform=linux/amd64 python:3.13-slim-trixie@sha256:e123d49d13f666b842ae2b925bf30703910481c67c89edc0a6b42e09d2b2168d AS tesseract-builder

ARG TESSERACT_COMMIT=4292f6890aa86ef64eba32090358f40f69dd6d28
ARG TESSDATA_COMMIT=65727574dfcd264acbb0c3e07860e4e9e9b22185

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        cmake \
        curl \
        git \
        libleptonica-dev \
        pkg-config \
    && rm -rf /var/lib/apt/lists/*

RUN git init /src/tesseract \
    && git -C /src/tesseract remote add origin https://github.com/tesseract-ocr/tesseract.git \
    && git -C /src/tesseract fetch --depth 1 origin "${TESSERACT_COMMIT}" \
    && git -C /src/tesseract checkout --detach FETCH_HEAD \
    && test "$(git -C /src/tesseract rev-parse HEAD)" = "${TESSERACT_COMMIT}"

RUN cmake -S /src/tesseract -B /src/tesseract/build \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/usr/local \
        -DBUILD_TRAINING_TOOLS=OFF \
        -DDISABLE_CURL=ON \
        -DDISABLE_ARCHIVE=ON \
        -DGRAPHICS_DISABLED=ON \
        -DOPENMP_BUILD=ON \
    && cmake --build /src/tesseract/build -j"$(nproc)" \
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

FROM --platform=linux/amd64 python:3.13-slim-trixie@sha256:e123d49d13f666b842ae2b925bf30703910481c67c89edc0a6b42e09d2b2168d AS python-builder

RUN python -m venv /opt/venv

COPY requirements-linux-x86_64-cp313.lock /tmp/requirements-linux-x86_64-cp313.lock

RUN /opt/venv/bin/pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes \
        -r /tmp/requirements-linux-x86_64-cp313.lock \
    && /opt/venv/bin/pip check \
    && /opt/venv/bin/python -c "import importlib.util, pypdfium2 as p; from importlib.metadata import distribution; assert str(p.PYPDFIUM_INFO) == '5.15.2'; assert str(p.PDFIUM_INFO) == '159.0.8149.0@sourcebuild-toolchained'; assert any('/licenses/' in str(f) for f in distribution('pypdfium2').files); assert importlib.util.find_spec('fitz') is None and importlib.util.find_spec('pymupdf') is None; print(p.PYPDFIUM_INFO, p.PDFIUM_INFO)" \
    && rm -rf /opt/venv/lib/python3.13/site-packages/pip \
              /opt/venv/lib/python3.13/site-packages/pip-*.dist-info \
              /opt/venv/bin/pip /opt/venv/bin/pip3 /opt/venv/bin/pip3.13

FROM --platform=linux/amd64 python:3.13-slim-trixie@sha256:e123d49d13f666b842ae2b925bf30703910481c67c89edc0a6b42e09d2b2168d AS runtime

ARG LIBZSTD1_VERSION=1.5.7+dfsg-1+deb13u1
# DSA-6682-1: upgrade the three binary packages together, not the whole OS.
ARG OPENSSL_DEB_VERSION=3.5.10-1~deb13u1

RUN apt-get -o APT::Update::Error-Mode=any update && apt-get install -y --no-install-recommends --no-remove \
        libgomp1 \
        libleptonica6 \
        "libzstd1=${LIBZSTD1_VERSION}" \
    && apt-get install -y --no-install-recommends --no-remove --only-upgrade \
        "libssl3t64=${OPENSSL_DEB_VERSION}" \
        "openssl=${OPENSSL_DEB_VERSION}" \
        "openssl-provider-legacy=${OPENSSL_DEB_VERSION}" \
    && for pkg in libssl3t64 openssl openssl-provider-legacy; do \
        actual="$(dpkg-query -W -f='${Version}' "$pkg")" || exit 1; \
        test "$actual" = "${OPENSSL_DEB_VERSION}" || exit 1; \
    done \
    && mkdir -p /usr/share/licenses \
    && apt-cache policy libssl3t64 openssl openssl-provider-legacy > /usr/share/licenses/openssl-policy.txt \
    && apt-cache policy libzstd1 > /usr/share/licenses/libzstd1-policy.txt \
    && test "$(dpkg-query -W -f='${Version}' libzstd1)" = "${LIBZSTD1_VERSION}" \
    && rm -rf /var/lib/apt/lists/* \
    && rm -rf /usr/local/lib/python3.13/site-packages/pip \
              /usr/local/lib/python3.13/site-packages/pip-*.dist-info \
              /usr/local/bin/pip /usr/local/bin/pip3 /usr/local/bin/pip3.13 \
              /usr/local/lib/python3.13/ensurepip/_bundled

COPY --from=tesseract-builder /stage/usr/local/ /usr/local/
COPY --from=tesseract-builder /stage/usr/share/tesseract-ocr/5/tessdata/ /usr/share/tesseract-ocr/5/tessdata/
COPY --from=tesseract-builder /stage/usr/share/licenses/tesseract/ /usr/share/licenses/tesseract/
COPY --from=python-builder /opt/venv /opt/venv

RUN ldconfig \
    && useradd -r -u 10001 -s /usr/sbin/nologin ocr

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
    && test -z "$(find /usr/local/lib/python3.13/ensurepip -name '*.whl' 2>/dev/null || true)" \
    && /opt/venv/bin/python -c "import importlib.util, pypdfium2 as p; from importlib.metadata import distribution, distributions; assert str(p.PYPDFIUM_INFO) == '5.15.2'; assert str(p.PDFIUM_INFO) == '159.0.8149.0@sourcebuild-toolchained'; assert any('/licenses/' in str(f) for f in distribution('pypdfium2').files); forbidden = ('pip', 'msgpack', 'setuptools', 'urllib3', 'fitz', 'pymupdf'); assert all(importlib.util.find_spec(m) is None for m in forbidden); pkgs = sorted(d.metadata['Name'].lower().replace('-', '_') for d in distributions()); expected = ['annotated_doc','annotated_types','anyio','click','fastapi','h11','idna','opentelemetry_api','pillow','pydantic','pydantic_core','pypdfium2','starlette','typing_extensions','typing_inspection','uvicorn']; assert pkgs == expected, f'Unexpected pkgs: {pkgs}'" \
    && /opt/venv/bin/python -c "import ssl, sys; print('OPENSSL_RUNTIME', ssl.OPENSSL_VERSION, ssl.OPENSSL_VERSION_INFO, hex(ssl.OPENSSL_VERSION_NUMBER), flush=True); (ssl.OPENSSL_VERSION_NUMBER == 0x305000a0 and ssl.OPENSSL_VERSION_INFO == (3, 5, 0, 10, 0) and ssl.OPENSSL_VERSION.split()[:2] == ['OpenSSL', '3.5.10']) or sys.exit('OPENSSL_RUNTIME_VERSION_MISMATCH'); ssl.create_default_context(); print('OPENSSL_SSL_CONTEXT=PASS', flush=True)" \
    && dpkg-query -W -f='${Package}=${Version}\n' > /usr/share/licenses/dpkg-manifest.txt

# M4: remove set-ID executable privilege on the final runtime root filesystem.
# The verification uses a separate command substitution whose exit is checked;
# a failed find must not be mistaken for an empty result.
RUN find / -xdev -type f -perm /6000 -exec chmod a-s {} + \
    && remaining="$(find / -xdev -type f -perm /6000 -print)" \
    && test -z "$remaining" \
    && printf '%s\n' 'BUILD_ROOTFS_SETID_REGULAR_FILES=0' > /usr/share/licenses/m4-setid-check.txt

USER 10001

CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-10000} --workers 1 --no-access-log --limit-concurrency 8"]
