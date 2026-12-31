#!/usr/bin/env bash
set -euo pipefail

# Host-side CI runner for INTEGRATED REAL DOCUMENT ACCEPTANCE R01 (R05 Wolfi -> R03 -> R16).
# - Runs ONLY after R05 Wolfi rebuild & Security Gate PASS (0 HIGH/CRITICAL, VEX_APPLIED=0).
# - Locks the newly built R05 Wolfi ImageID from local Docker daemon.
# - Performs exactly ONE pinned HTTPS GET (0 retry) of FPT Q3/2026 Consolidated PDF into RUNNER_TEMP.
# - Verifies exact size (3210883 bytes) and SHA-256 (e32a7edba4e40fd08af58587abaf8b95c9c7b70cd120c14e5f33b6153b1c9e14).
# - Runs R03+R16 offline unit tests + live two-phase TOC-guided R05 Wolfi OCR (<= 9 pages) + R16 extraction.
# - Unconditionally deletes temp PDF in EXIT trap BEFORE secret-scan receipt and packaging.

IMAGE_TAG="${1:?Usage: run_integrated_acceptance_r01.sh <image-tag> <evidence-dir> <fpt-pdf-url> [target-pages]}"
EVIDENCE_DIR="${2:-ci_evidence}"
FPT_PDF_URL="${3:-}"
TARGET_PAGES="${4:-${INTEGRATED_ACCEPTANCE_PAGES:-}}"
EXPECTED_BYTES="3210883"
EXPECTED_SHA256="e32a7edba4e40fd08af58587abaf8b95c9c7b70cd120c14e5f33b6153b1c9e14"

ACC_OUT="${EVIDENCE_DIR}/integrated_acceptance_r01"
mkdir -p "${ACC_OUT}"

PDF_TMP_DIR="$(mktemp -d "${RUNNER_TEMP:-/tmp}/fpt-pdf-r01-XXXXXX")"
PDF_FILE="${PDF_TMP_DIR}/fpt.pdf"

cleanup() {
  set +e
  rm -rf "${PDF_TMP_DIR}"
}
trap cleanup EXIT

write_blocked() {
  local reason="$1"
  python3 - "${ACC_OUT}/integrated_acceptance_r01_result.json" "${reason}" <<'PY_BLK'
import json, pathlib, sys
out_p, reason = pathlib.Path(sys.argv[1]), sys.argv[2]
out_p.write_text(json.dumps({
    "schema": "b-integrated-acceptance-r01-v1",
    "status": "BLOCKED",
    "verification": "NOT_PERFORMED",
    "verified_count": 0,
    "reason": reason,
}, indent=2) + "\n", encoding="utf-8")
PY_BLK
  echo "ERROR: Integrated Real Document Acceptance R01 BLOCKED: ${reason}" >&2
  exit 1
}

# 1. Run host-side R03+R16 and R17.1 unit tests first (zero PDF, zero network)
python3 -m unittest tests/test_integrated_r03_r16.py tests/test_r17_generalized_doc_understanding.py -v \
  > "${ACC_OUT}/host_r03_r16_unit_tests.log" 2>&1 || write_blocked "HOST_R03_R16_UNIT_TESTS_FAILED"

# 2. Lock newly built R05 Wolfi ImageID
NEW_IMAGE_ID="$(docker image inspect "${IMAGE_TAG}" --format '{{.Id}}')"
if ! printf '%s' "${NEW_IMAGE_ID}" | LC_ALL=C grep -Eq '^sha256:[0-9a-f]{64}$'; then
  write_blocked "INVALID_BUILT_IMAGE_ID"
fi
echo "LOCKED_R05_WOLFI_IMAGE_ID=${NEW_IMAGE_ID}" > "${ACC_OUT}/locked_r05_image_id.txt"

# 2b. Attest R05 Wolfi Tesseract 5.5.5 + pypdfium2 + REAL 0/90/180/270 rotation contract inside hardened container
docker run --rm --pull never \
  --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges:true --user 10001:10001 \
  --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m \
  --memory 256m --memory-swap 256m --cpus 1 --pids-limit 32 \
  --entrypoint /bin/sh "${NEW_IMAGE_ID}" -c '
    set -eu
    tesseract --version
    /opt/venv/bin/python -I -B -c "from importlib.metadata import version; import pypdfium2, PIL; print(\"pypdfium2==\" + version(\"pypdfium2\")); print(\"Pillow==\" + version(\"Pillow\"))"
  ' > "${ACC_OUT}/r05_runtime_versions.txt" 2>&1 || write_blocked "R05_RUNTIME_VERSION_CHECK_FAILED"
if ! head -n 1 "${ACC_OUT}/r05_runtime_versions.txt" | LC_ALL=C grep -Eq '^tesseract 5\.5\.5'; then
  write_blocked "R05_TESSERACT_VERSION_NOT_5_5_5"
fi

docker run --rm --pull never \
  --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges:true --user 10001:10001 \
  --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m \
  --memory 256m --memory-swap 256m --cpus 1 --pids-limit 32 \
  -v "${PWD}/tests:/work/tests:ro" \
  -v "${PWD}/r03_r16:/work/r03_r16:ro" \
  --entrypoint /opt/venv/bin/python "${NEW_IMAGE_ID}" \
  -I -B -m unittest discover -s /work/tests -p test_integrated_r03_r16.py -k test_09_live_pdfium_real_pdf_rotations_0_90_180_270 -v \
  > "${ACC_OUT}/live_pdfium_rotation_contract.log" 2>&1 || write_blocked "LIVE_PDFIUM_ROTATION_CONTRACT_FAILED"

# 3. Validate URL and perform exactly ONE pinned HTTPS GET (0 retry)
if [ -z "${FPT_PDF_URL}" ] || ! printf '%s' "${FPT_PDF_URL}" | LC_ALL=C grep -Eq '^https://'; then
  write_blocked "INVALID_OR_MISSING_FPT_PDF_URL"
fi

if ! curl -fsSL --retry 0 --connect-timeout 20 --max-time 90 --max-filesize 12000000 \
  -o "${PDF_FILE}" "${FPT_PDF_URL}"; then
  write_blocked "FPT_PDF_TRANSPORT_ERROR"
fi

ACTUAL_BYTES="$(wc -c < "${PDF_FILE}" | tr -d '[:space:]')"
ACTUAL_SHA256="$(sha256sum "${PDF_FILE}" | awk '{print $1}')"
if [ "${ACTUAL_BYTES}" != "${EXPECTED_BYTES}" ] || [ "${ACTUAL_SHA256}" != "${EXPECTED_SHA256}" ]; then
  rm -f "${PDF_FILE}"
  write_blocked "FPT_PDF_HASH_OR_SIZE_MISMATCH:bytes=${ACTUAL_BYTES},sha256=${ACTUAL_SHA256}"
fi

# 4. Run host-side R05 Wolfi -> R03 -> R17.1 orchestrator (max 9 full pages + <= 12 bounded regional crops)
ORCH_EXTRA_ARGS=()
if [ -n "${TARGET_PAGES}" ]; then
  if ! printf '%s' "${TARGET_PAGES}" | LC_ALL=C grep -Eq '^[0-9]+(,[0-9]+)*$'; then
    rm -rf "${PDF_TMP_DIR}"
    write_blocked "INVALID_TARGET_PAGES_FORMAT"
  fi
  ORCH_EXTRA_ARGS+=(--pages "${TARGET_PAGES}")
fi

if ! python3 r03_r16/src/run_integrated_acceptance_r01.py \
  --pdf "${PDF_FILE}" \
  --sha256 "${EXPECTED_SHA256}" \
  --expected-bytes "${EXPECTED_BYTES}" \
  --image-id "${NEW_IMAGE_ID}" \
  --issuer "FPT" \
  --source-url "${FPT_PDF_URL}" \
  --expected-scope "CONSOLIDATED" \
  --expected-period-end "2026-09-30" \
  --max-pages 9 \
  --max-regional-calls 12 \
  ${ORCH_EXTRA_ARGS[@]+"${ORCH_EXTRA_ARGS[@]}"} \
  --out-dir "${ACC_OUT}" \
  > "${ACC_OUT}/orchestrator_stdout.json" 2> "${ACC_OUT}/orchestrator_stderr.log"; then
  rm -rf "${PDF_TMP_DIR}"
  write_blocked "INTEGRATED_ACCEPTANCE_ORCHESTRATOR_FAILED"
fi

# 5. Delete temporary PDF immediately BEFORE returning to secret-scan & packaging
rm -rf "${PDF_TMP_DIR}"
if [ -e "${PDF_FILE}" ] || [ -d "${PDF_TMP_DIR}" ]; then
  write_blocked "TEMP_PDF_CLEANUP_FAILED"
fi

echo "INTEGRATED_ACCEPTANCE_R01=COMPLETE"
