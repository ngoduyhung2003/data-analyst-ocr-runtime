#!/usr/bin/env bash
set -euo pipefail

IMAGE_TAG="${1:?Usage: verify_container_runtime.sh <image-tag>}"
EVIDENCE_DIR="${2:-ci_evidence}"
HOST_PORT="${3:-18080}"
CONTAINER_NAME="ocr-ci-verify-$$"
WORK_TMP="$(mktemp -d)"
mkdir -p "${EVIDENCE_DIR}"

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
RUNTIME_UID="$(docker run --rm --entrypoint id "${IMAGE_TAG}" -u)"
echo "RUNTIME_UID=${RUNTIME_UID}" | tee "${EVIDENCE_DIR}/container_identity.txt"
test "${RUNTIME_UID}" = "10001"

set +e
docker run --rm --memory=256m --cpus=1 "${IMAGE_TAG}" \
  /opt/venv/bin/python -c "import app; app.load_config()" \
  >"${EVIDENCE_DIR}/fail_closed_startup.log" 2>&1
FAIL_CLOSED_RC=$?
set -e
if [ "${FAIL_CLOSED_RC}" -eq 0 ] || ! grep -Fq "SECRET_CONFIG_INVALID" "${EVIDENCE_DIR}/fail_closed_startup.log"; then
  echo "ERROR: Runtime failed to reject missing OCR_SANDBOX_SECRET" >&2
  exit 1
fi
echo "FAIL_CLOSED_MISSING_SECRET_RC=${FAIL_CLOSED_RC}" >> "${EVIDENCE_DIR}/container_identity.txt"

# 2. Capture container package, binary, traineddata and library inventory
docker run --rm --entrypoint /bin/sh "${IMAGE_TAG}" -c '
  set -eu
  echo "=== TESSERACT VERSION ==="
  tesseract --version
  echo "=== TESSERACT LANGS ==="
  tesseract --list-langs
  echo "=== LDD TESSERACT ==="
  ldd /usr/local/bin/tesseract
  echo "=== NATIVE BINARIES & TESSDATA SHA256 ==="
  sha256sum /usr/local/bin/tesseract \
    /usr/local/lib/libtesseract.so* \
    /opt/venv/lib/python3.13/site-packages/pypdfium2_raw/libpdfium.so \
    /usr/share/tesseract-ocr/5/tessdata/eng.traineddata \
    /usr/share/tesseract-ocr/5/tessdata/vie.traineddata \
    /usr/share/tesseract-ocr/5/tessdata/configs/tsv
  echo "=== PIP FREEZE ==="
  /opt/venv/bin/pip list --format=freeze
  echo "=== PIP CHECK ==="
  /opt/venv/bin/pip check
  echo "=== DPKG MANIFEST ==="
  cat /usr/share/licenses/dpkg-manifest.txt
' > "${EVIDENCE_DIR}/container_inventory.log"

# 3. Run API security regression (tests/test_security.py) inside an isolated temporary container
docker run --rm \
  --read-only \
  --tmpfs /tmp:rw,exec,nosuid,size=128m \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  --memory=512m \
  --cpus=1 \
  -v "${PWD}:/work:ro" \
  --entrypoint /bin/sh \
  "${IMAGE_TAG}" -c '
    set -eu
    /opt/venv/bin/pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes \
      --target /tmp/testdeps -r /work/tests/requirements-test.lock
    PYTHONPATH=/tmp/testdeps /opt/venv/bin/python /work/tests/test_security.py
  ' | tee "${EVIDENCE_DIR}/security_tests.log"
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
if [ "${GITHUB_ACTIONS:-}" = true ]; then echo "::add-mask::${EPHEMERAL_SECRET}"; fi

# 5. Start hardened candidate container and run synthetic HTTP + restart verification
docker run -d \
  --name "${CONTAINER_NAME}" \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=128m \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  --memory=512m --memory-swap=512m \
  --cpus=1 \
  -p "127.0.0.1:${HOST_PORT}:10000" \
  -e "OCR_SANDBOX_SECRET=${EPHEMERAL_SECRET}" \
  -e "OCR_SANDBOX_PDF_SHA256=${SYNTH_SHA}" \
  -e "OCR_SANDBOX_PAGES=1" \
  "${IMAGE_TAG}" >/dev/null

python3 tests/test_container_http_synthetic.py \
  --base-url "http://127.0.0.1:${HOST_PORT}" \
  --secret "${EPHEMERAL_SECRET}" \
  --pdf "${WORK_TMP}/synthetic.pdf" \
  --container-name "${CONTAINER_NAME}" \
  --out-dir "${EVIDENCE_DIR}" | tee "${EVIDENCE_DIR}/http_synthetic_tests.log"

docker stats --no-stream "${CONTAINER_NAME}" > "${EVIDENCE_DIR}/container_stats.txt"
docker inspect --format 'Image={{.Image}} User={{.Config.User}} ReadOnlyRootfs={{.HostConfig.ReadonlyRootfs}} MemoryLimit={{.HostConfig.Memory}} NanoCpus={{.HostConfig.NanoCpus}} RestartCount={{.RestartCount}}' "${CONTAINER_NAME}" \
  > "${EVIDENCE_DIR}/container_inspect_safe.txt"

rm -f "${WORK_TMP}/synthetic.pdf"

