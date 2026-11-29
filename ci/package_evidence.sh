#!/usr/bin/env bash
set -euo pipefail

EVIDENCE_DIR="${1:-ci_evidence}"
IMAGE_TAG="${2:-unknown}"
MAX_BYTES=10000000

mkdir -p "${EVIDENCE_DIR}"
test ! -e "${EVIDENCE_DIR}/UPLOAD_BLOCKED"

# 1. Reject forbidden artifact types before packaging
if find "${EVIDENCE_DIR}" -type f \( -iname '*.pdf' -o -iname '*.tar' -o -iname '*.tar.gz' -o -iname '*.env' -o -iname '*.key' -o -iname '*.pem' \) | grep -q .; then
  echo "ERROR: Forbidden file type found in ${EVIDENCE_DIR}" >&2
  find "${EVIDENCE_DIR}" -type f >&2
  exit 1
fi

if grep -RIlE 'OCR_SANDBOX_SECRET=[0-9a-f]{64}' "${EVIDENCE_DIR}" >/dev/null 2>&1; then
  echo "ERROR: Potential OCR_SANDBOX_SECRET leak detected in ${EVIDENCE_DIR}" >&2
  exit 1
fi

# 2. Build concise human-readable evidence summary
{
  echo "# CI Evidence Summary"
  echo "- Image tag: \`${IMAGE_TAG}\`"
  echo "- Runner arch: \`$(uname -m)\`"
  echo "- Security suite: $(grep -E '^SUMMARY ' "${EVIDENCE_DIR}/security_tests.log" 2>/dev/null || echo 'NOT_RUN')"
  echo "- Synthetic HTTP suite: $(grep -E '^SUMMARY ' "${EVIDENCE_DIR}/http_synthetic_tests.log" 2>/dev/null || echo 'NOT_RUN')"
  echo "- AAN real PDF OCR regression: NOT_RUN (BLOCKED_FIXTURE)"
  echo "- Financial verification: synthetic test only; no VERIFIED financial data; real AAN NOT_RUN"
  if [ -f "${EVIDENCE_DIR}/audit_gate_status.txt" ]; then
    echo "- Audit gate:"
    sed 's/^/  - /' "${EVIDENCE_DIR}/audit_gate_status.txt"
  fi
} > "${EVIDENCE_DIR}/EVIDENCE_SUMMARY.md"

# 3. Generate SHA-256 manifest for evidence files (excluding itself)
rm -f "${EVIDENCE_DIR}/EVIDENCE_SHA256SUMS.txt"
(
  cd "${EVIDENCE_DIR}"
  find . -type f ! -name 'EVIDENCE_SHA256SUMS.txt' | sed 's|^\./||' | sort | xargs -r sha256sum > EVIDENCE_SHA256SUMS.txt
)

# 4. Enforce strict 10 MB artifact ceiling without silent truncation
TOTAL_BYTES="$(du -sb "${EVIDENCE_DIR}" | awk '{print $1}')"
echo "EVIDENCE_TOTAL_BYTES=${TOTAL_BYTES}"
ls -la "${EVIDENCE_DIR}"

if [ "${TOTAL_BYTES}" -gt "${MAX_BYTES}" ]; then
  echo "ERROR: Artifact directory ${EVIDENCE_DIR} (${TOTAL_BYTES} bytes) exceeds 10 MB limit (${MAX_BYTES} bytes). Refusing to silently drop evidence." >&2
  exit 1
fi
