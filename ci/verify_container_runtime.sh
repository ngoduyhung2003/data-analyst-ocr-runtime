#!/usr/bin/env bash
set -euo pipefail

IMAGE_TAG="${1:?Usage: verify_container_runtime.sh <image-tag>}"
EVIDENCE_DIR="${2:-ci_evidence}"
CONTAINER_PORT=10000
BASE_PYTHON_IMAGE="python:3.13-slim-trixie@sha256:e123d49d13f666b842ae2b925bf30703910481c67c89edc0a6b42e09d2b2168d"
CONTAINER_NAME="ocr-ci-verify-$$"
WORK_TMP="$(mktemp -d)"
TESTDEPS_DIR="${WORK_TMP}/testdeps"
mkdir -p "${EVIDENCE_DIR}" "${TESTDEPS_DIR}"

cleanup() {
  rc=$?
  docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1 || true
  rm -rf "${WORK_TMP}"
  if [ -n "${EPHEMERAL_SECRET:-}" ] && grep -rFq -- "${EPHEMERAL_SECRET}" "${EVIDENCE_DIR}"; then
    echo "ERROR: Ephemeral secret found in evidence; upload prohibited" >&2
    touch "${EVIDENCE_DIR}/UPLOAD_BLOCKED"
    rc=1
  fi
  exit "$rc"
}
trap cleanup EXIT

# 1. Verify non-root user and fail-closed startup without secret
RUNTIME_UID="$(docker run --rm --network none --read-only --cap-drop=ALL --security-opt=no-new-privileges:true --entrypoint id "${IMAGE_TAG}" -u)"
echo "RUNTIME_UID=${RUNTIME_UID}" | tee "${EVIDENCE_DIR}/container_identity.txt"
test "${RUNTIME_UID}" = "10001"

set +e
docker run --rm --network none --read-only --cap-drop=ALL --security-opt=no-new-privileges:true --memory=256m --cpus=1 "${IMAGE_TAG}" \
  /opt/venv/bin/python -c "import app; app.load_config()" \
  >"${EVIDENCE_DIR}/fail_closed_startup.log" 2>&1
FAIL_CLOSED_RC=$?
set -e
if [ "${FAIL_CLOSED_RC}" -eq 0 ] || ! grep -Fq "SECRET_CONFIG_INVALID" "${EVIDENCE_DIR}/fail_closed_startup.log"; then
  echo "ERROR: Runtime failed to reject missing OCR_SANDBOX_SECRET" >&2
  exit 1
fi
echo "FAIL_CLOSED_MISSING_SECRET_RC=${FAIL_CLOSED_RC}" >> "${EVIDENCE_DIR}/container_identity.txt"

# 2. Capture container package, binary, traineddata, library and security-posture inventory (no pip in final image)
docker run --rm --network none \
  --read-only \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  --entrypoint /bin/sh "${IMAGE_TAG}" -c '
  set -eu
  echo "=== TESSERACT VERSION ==="
  tesseract --version
  echo "=== TESSERACT LANGS ==="
  tesseract --list-langs
  echo "=== LDD TESSERACT ==="
  LDD_OUTPUT="$(ldd /usr/local/bin/tesseract)"
  printf "%s\n" "$LDD_OUTPUT"
  if printf "%s\n" "$LDD_OUTPUT" | grep -Eq "=>[[:space:]]+not found([[:space:]]|$)"; then
    echo "ERROR: Tesseract has unresolved dynamic dependencies" >&2
    exit 1
  fi
  # Run 46377044063 built and installed libtesseract.a, not a shared library.
  # Require the observed static archive; never silently skip native evidence.
  TESS_ARCHIVE=/usr/local/lib/libtesseract.a
  if [ ! -f "$TESS_ARCHIVE" ] || [ ! -s "$TESS_ARCHIVE" ] || [ ! -r "$TESS_ARCHIVE" ]; then
    echo "ERROR: Expected Tesseract static archive missing, empty or unreadable: $TESS_ARCHIVE" >&2
    exit 1
  fi
  echo "TESSERACT_LIBRARY_LAYOUT=STATIC_ARCHIVE"
  echo "=== NATIVE BINARIES & TESSDATA SHA256 ==="
  sha256sum /usr/local/bin/tesseract \
    "$TESS_ARCHIVE" \
    /opt/venv/lib/python3.13/site-packages/pypdfium2_raw/libpdfium.so \
    /usr/share/tesseract-ocr/5/tessdata/eng.traineddata \
    /usr/share/tesseract-ocr/5/tessdata/vie.traineddata \
    /usr/share/tesseract-ocr/5/tessdata/configs/tsv
  echo "=== LIBZSTD1 POLICY & VERSION (DSA-6657-1) ==="
  dpkg-query -W -f="\${Package}=\${Version}\n" libzstd1
  cat /usr/share/licenses/libzstd1-policy.txt
  echo "=== PYTHON RUNTIME DISTRIBUTIONS (NO PIP) ==="
  /opt/venv/bin/python -c "import importlib.util; from importlib.metadata import distributions; forbidden = (\"pip\",\"msgpack\",\"setuptools\",\"urllib3\",\"fitz\",\"pymupdf\"); assert all(importlib.util.find_spec(m) is None for m in forbidden); print(\"\n\".join(sorted(f\"{d.metadata[chr(78)+chr(97)+chr(109)+chr(101)]}=={d.version}\" for d in distributions())))"
  echo "=== ABSENCE CHECKS (UNUSED BINARIES/MODULES) ==="
  for b in pip pip3 tiffcrop systemd-homed setfacl; do
    command -v "$b" >/dev/null 2>&1 && echo "PRESENT:$b" || echo "ABSENT:$b"
  done
  test ! -e /usr/share/perl5/Archive/Tar.pm && echo "ABSENT:Archive/Tar.pm"
  echo "=== PROCESS PRIVILEGE BOUNDARY ==="
  grep -E "^(Uid|Gid|NoNewPrivs|CapEff|CapPrm):" /proc/self/status
  echo "=== DPKG MANIFEST ==="
  cat /usr/share/licenses/dpkg-manifest.txt
' > "${EVIDENCE_DIR}/container_inventory.log"

# 3. Pre-provision hashed test-only dependencies OUTSIDE final runtime image, then test ACTUAL final image offline
docker run --rm \
  -v "${PWD}/tests:/tests:ro" \
  -v "${TESTDEPS_DIR}:/testdeps" \
  "${BASE_PYTHON_IMAGE}" \
  pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes \
    --target /testdeps -r /tests/requirements-test.lock \
  > "${EVIDENCE_DIR}/test_deps_install.log" 2>&1

docker run --rm \
  --network none \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=128m \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  --memory=512m --memory-swap=512m \
  --cpus=1 \
  -v "${PWD}/tests:/work/tests:ro" \
  -v "${TESTDEPS_DIR}:/testdeps:ro" \
  --entrypoint /opt/venv/bin/python \
  -e PYTHONPATH=/app:/testdeps \
  "${IMAGE_TAG}" -c 'import app, runpy; from pathlib import Path; assert Path(app.__file__).resolve() == Path("/app/app.py"); assert not Path("/work/deploy").exists(); runpy.run_path("/work/tests/test_security.py", run_name="__main__")' | tee "${EVIDENCE_DIR}/security_tests.log"
grep -Fx "SUMMARY 46 PASS" "${EVIDENCE_DIR}/security_tests.log"

# 4. Generate synthetic image-only PDF in temporary folder (deleted on exit, never uploaded)
docker run --rm --network none --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=32m \
  --cap-drop=ALL --security-opt=no-new-privileges:true \
  -v "${PWD}/tests:/tests:ro" \
  --entrypoint /bin/sh "${IMAGE_TAG}" -c '
    set -eu
    /opt/venv/bin/python /tests/test_container_http_synthetic.py --generate-synthetic-pdf /tmp/synthetic.pdf
    cat /tmp/synthetic.pdf
  ' > "${WORK_TMP}/synthetic.pdf"
test -s "${WORK_TMP}/synthetic.pdf"

SYNTH_SHA="$(sha256sum "${WORK_TMP}/synthetic.pdf" | awk '{print $1}')"
EPHEMERAL_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"

# 5. Start hardened candidate container and run synthetic HTTP + restart verification
docker run -d --network none \
  --name "${CONTAINER_NAME}" \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=128m \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  --memory=512m --memory-swap=512m \
  --cpus=1 \
  -e "OCR_SANDBOX_SECRET=${EPHEMERAL_SECRET}" \
  -e "OCR_SANDBOX_PDF_SHA256=${SYNTH_SHA}" \
  -e "OCR_SANDBOX_PAGES=1" \
  "${IMAGE_TAG}" >/dev/null

python3 tests/test_container_http_synthetic.py \
  --container-port "${CONTAINER_PORT}" \
  --secret "${EPHEMERAL_SECRET}" \
  --pdf "${WORK_TMP}/synthetic.pdf" \
  --container-name "${CONTAINER_NAME}" \
  --out-dir "${EVIDENCE_DIR}" | tee "${EVIDENCE_DIR}/http_synthetic_tests.log"

docker inspect --format '{{.HostConfig.NetworkMode}}' "${CONTAINER_NAME}" | grep -Fx none
test -z "$(docker port "${CONTAINER_NAME}")"
docker stats --no-stream "${CONTAINER_NAME}" > "${EVIDENCE_DIR}/container_stats.txt"
docker inspect --format 'Image={{.Image}} User={{.Config.User}} ReadOnlyRootfs={{.HostConfig.ReadonlyRootfs}} MemoryLimit={{.HostConfig.Memory}} NanoCpus={{.HostConfig.NanoCpus}} RestartCount={{.RestartCount}}' "${CONTAINER_NAME}" \
  > "${EVIDENCE_DIR}/container_inspect_safe.txt"

rm -f "${WORK_TMP}/synthetic.pdf"
