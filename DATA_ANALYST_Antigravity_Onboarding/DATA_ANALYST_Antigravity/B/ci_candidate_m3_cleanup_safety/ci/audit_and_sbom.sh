#!/usr/bin/env bash
set -euo pipefail

IMAGE_TAG="${1:?Usage: audit_and_sbom.sh <image-tag>}"
EVIDENCE_DIR="${2:-ci_evidence}"
TRIVY_CACHE="${RUNNER_TEMP:-/tmp}/trivy-cache"
mkdir -p "${EVIDENCE_DIR}" "${TRIVY_CACHE}"

syft "docker:${IMAGE_TAG}" \
  -o "spdx-json=${EVIDENCE_DIR}/sbom.spdx.json" \
  -o "cyclonedx-json=${EVIDENCE_DIR}/sbom.cdx.json"

set +e
trivy image --cache-dir "${TRIVY_CACHE}" \
  --image-src docker --scanners vuln \
  --pkg-types os,library \
  --severity HIGH,CRITICAL \
  --format table \
  --output "${EVIDENCE_DIR}/trivy_image_table.txt" \
  "${IMAGE_TAG}"
TABLE_RC=$?

trivy image --cache-dir "${TRIVY_CACHE}" \
  --image-src docker --scanners vuln \
  --pkg-types os,library \
  --severity HIGH,CRITICAL \
  --format json \
  --exit-code 1 \
  --output "${EVIDENCE_DIR}/trivy_image.json" \
  "${IMAGE_TAG}"
IMAGE_GATE_RC=$?

trivy sbom --cache-dir "${TRIVY_CACHE}" \
  --severity HIGH,CRITICAL \
  --format table \
  --exit-code 1 \
  --output "${EVIDENCE_DIR}/trivy_sbom_table.txt" \
  "${EVIDENCE_DIR}/sbom.cdx.json"
SBOM_GATE_RC=$?
SECRET_REPORT="$(mktemp)"
trap 'rm -f "${SECRET_REPORT}"' EXIT
trivy image --cache-dir "${TRIVY_CACHE}" --image-src docker --scanners secret \
  --format json --exit-code 1 --output "${SECRET_REPORT}" "${IMAGE_TAG}" >/dev/null 2>&1
SECRET_GATE_RC=$?
rm -f "${SECRET_REPORT}"
set -e

{
  echo "IMAGE_TAG=${IMAGE_TAG}"
  echo "SYFT_SPDX=${EVIDENCE_DIR}/sbom.spdx.json"
  echo "SYFT_CDX=${EVIDENCE_DIR}/sbom.cdx.json"
  echo "TRIVY_TABLE_RC=${TABLE_RC}"
  echo "TRIVY_IMAGE_GATE_RC=${IMAGE_GATE_RC}"
  echo "TRIVY_SBOM_GATE_RC=${SBOM_GATE_RC}"
  echo "TRIVY_SECRET_GATE_RC=${SECRET_GATE_RC}"
  echo "NATIVE_AUDIT_LIMIT=Scanner coverage is not proof of all CVEs in source-built or bundled libraries; review inventory/provenance."
  echo "OPEN_NOTE=pypdfium2 wheel native version.json hash=null; source ancestry does not prove binary-to-commit identity"
} > "${EVIDENCE_DIR}/audit_gate_status.txt"

cat "${EVIDENCE_DIR}/audit_gate_status.txt"

if [ "${TABLE_RC}" -ne 0 ] || [ "${IMAGE_GATE_RC}" -ne 0 ] || [ "${SBOM_GATE_RC}" -ne 0 ] || [ "${SECRET_GATE_RC}" -ne 0 ]; then
  echo "ERROR: Trivy security/SBOM gate failed (table=${TABLE_RC}, image=${IMAGE_GATE_RC}, sbom=${SBOM_GATE_RC})" >&2
  exit 1
fi
