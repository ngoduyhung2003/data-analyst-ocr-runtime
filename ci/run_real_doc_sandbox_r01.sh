#!/usr/bin/env bash
set -euo pipefail

# Host-side runner for B REAL DOCUMENT SANDBOX R01.
# - Exactly ONE GET of the verified official HNX PDF URL (0 retry) into RUNNER_TEMP.
# - Verifies exact size (7868701 bytes) and SHA-256 (d1ad7df8...). Fail-closed on any mismatch.
# - Runs hardened container (--network none --read-only --cap-drop=ALL --security-opt=no-new-privileges:true --memory=512m --cpus=1).
# - Streams JSON/TSV evidence on stdout and unpacks as host runner UID:GID (zero UID-10001 files, zero .pdf in evidence).
# - Deletes temporary PDF unconditionally in EXIT trap before returning.

IMAGE_TAG="${1:?Usage: run_real_doc_sandbox_r01.sh <image-tag> <evidence-dir> <ceo-pdf-url>}"
EVIDENCE_DIR="${2:-ci_evidence}"
CEO_PDF_URL="${3:-}"
EXPECTED_BYTES="7868701"
EXPECTED_SHA256="d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601"

SANDBOX_OUT="${EVIDENCE_DIR}/real_doc_sandbox_r01"
mkdir -p "${SANDBOX_OUT}"

PDF_TMP_DIR="$(mktemp -d "${RUNNER_TEMP:-/tmp}/ceo-pdf-r01-XXXXXX")"
PDF_FILE="${PDF_TMP_DIR}/ceo.pdf"
BUNDLE_TMP="$(mktemp "${RUNNER_TEMP:-/tmp}/rds-bundle-XXXXXX.json")"

cleanup() {
  set +e
  rm -rf "${PDF_TMP_DIR}" "${BUNDLE_TMP}"
}
trap cleanup EXIT

write_blocked() {
  local reason="$1"
  python3 - "${SANDBOX_OUT}/sandbox_metrics_summary.json" "${reason}" <<'PY_BLK'
import json, pathlib, sys
out_p, reason = pathlib.Path(sys.argv[1]), sys.argv[2]
out_p.write_text(json.dumps({
    "schema": "b-real-doc-sandbox-r01-v1",
    "status": "BLOCKED",
    "verification_status": "NOT_PERFORMED",
    "1_DOCUMENT_ACCESS": {"status": "BLOCKED", "reason": reason},
}, indent=2) + "\n", encoding="utf-8")
PY_BLK
  echo "ERROR: Real Document Sandbox R01 BLOCKED: ${reason}" >&2
  exit 1
}

if [ -z "${CEO_PDF_URL}" ]; then
  write_blocked "MISSING_CEO_PDF_URL"
fi
if ! printf '%s' "${CEO_PDF_URL}" | LC_ALL=C grep -Eq '^https://'; then
  write_blocked "INVALID_NON_HTTPS_PDF_URL"
fi

# Exactly ONE GET, 0 retry, strict timeout & size cap
if ! curl -fsSL --retry 0 --connect-timeout 20 --max-time 90 --max-filesize 12000000 \
  -o "${PDF_FILE}" "${CEO_PDF_URL}"; then
  write_blocked "HNX_PDF_TRANSPORT_ERROR"
fi

ACTUAL_BYTES="$(wc -c < "${PDF_FILE}" | tr -d '[:space:]')"
ACTUAL_SHA256="$(sha256sum "${PDF_FILE}" | awk '{print $1}')"
if [ "${ACTUAL_BYTES}" != "${EXPECTED_BYTES}" ] || [ "${ACTUAL_SHA256}" != "${EXPECTED_SHA256}" ]; then
  rm -f "${PDF_FILE}"
  write_blocked "PDF_HASH_OR_SIZE_MISMATCH:bytes=${ACTUAL_BYTES},sha256=${ACTUAL_SHA256}"
fi

# Make temp dir/file readable by non-root container UID 10001 (read-only mount)
chmod 0755 "${PDF_TMP_DIR}"
chmod 0444 "${PDF_FILE}"

# Execute hardened --network none container, streaming JSON/TSV bundle to stdout (no host writable bind mount)
if ! docker run --rm \
  --network none \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=128m \
  --cap-drop=ALL \
  --security-opt=no-new-privileges:true \
  --memory=512m --memory-swap=512m \
  --cpus=1 \
  -v "${PWD}/tests:/tests:ro" \
  -v "${PDF_TMP_DIR}:/input:ro" \
  --entrypoint /opt/venv/bin/python \
  "${IMAGE_TAG}" /tests/real_doc_sandbox_adapter.py \
    --pdf /input/ceo.pdf \
    --expected-sha256 "${EXPECTED_SHA256}" \
    --expected-bytes "${EXPECTED_BYTES}" \
    --max-pages 9 --batch-size 3 --max-batches 3 \
    --emit-bundle-stdout > "${BUNDLE_TMP}"; then
  rm -f "${PDF_FILE}"
  write_blocked "SANDBOX_CONTAINER_EXECUTION_FAILED"
fi

# Delete temporary PDF immediately BEFORE unpacking evidence
rm -rf "${PDF_TMP_DIR}"
if [ -e "${PDF_FILE}" ] || [ -d "${PDF_TMP_DIR}" ]; then
  write_blocked "TEMP_PDF_CLEANUP_FAILED"
fi

# Unpack clean JSON/TSV files as host runner UID:GID, strictly forbidding .pdf or unsafe names
python3 - "${BUNDLE_TMP}" "${SANDBOX_OUT}" <<'PY_UNPACK'
import json, pathlib, re, sys
bundle_p, out_dir = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
obj = json.loads(bundle_p.read_text("utf-8"))
files = obj.get("files") or {}
if not files:
    sys.exit("ERROR: Empty adapter output bundle")
for name, content in sorted(files.items()):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name.lower().endswith(".pdf"):
        sys.exit(f"ERROR: Forbidden adapter output filename: {name}")
    (out_dir / name).write_text(content, encoding="utf-8")
print(f"REAL_DOC_SANDBOX_UNPACKED_FILES={len(files)}")
PY_UNPACK

rm -f "${BUNDLE_TMP}"
echo "REAL_DOC_SANDBOX_R01=COMPLETE"
