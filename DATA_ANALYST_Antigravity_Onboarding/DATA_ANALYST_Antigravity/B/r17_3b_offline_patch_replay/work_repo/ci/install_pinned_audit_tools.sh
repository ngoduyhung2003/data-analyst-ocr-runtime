#!/usr/bin/env bash
set -euo pipefail

TOOL_DIR="${RUNNER_TEMP:-/tmp}/ci-tools"
mkdir -p "${TOOL_DIR}/bin"

SYFT_VER="1.57.2"
SYFT_URL="https://github.com/anchore/syft/releases/download/v${SYFT_VER}/syft_${SYFT_VER}_linux_amd64.tar.gz"
SYFT_SHA="ad92bd3ec1b94a3df01d4d0aec199afa9c42b72e86da436ff5f837914d32706b"

TRIVY_VER="0.76.2"
TRIVY_URL="https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VER}/trivy_${TRIVY_VER}_Linux-64bit.tar.gz"
TRIVY_SHA="bc0fc726e017b8927a62b2d3531d7a84ee01769daf5c99ed866dced54089fdbf"

curl -fsSL "${SYFT_URL}" -o "${TOOL_DIR}/syft.tar.gz"
echo "${SYFT_SHA}  ${TOOL_DIR}/syft.tar.gz" | sha256sum -c -
tar -xzf "${TOOL_DIR}/syft.tar.gz" -C "${TOOL_DIR}/bin" syft
chmod +x "${TOOL_DIR}/bin/syft"

curl -fsSL "${TRIVY_URL}" -o "${TOOL_DIR}/trivy.tar.gz"
echo "${TRIVY_SHA}  ${TOOL_DIR}/trivy.tar.gz" | sha256sum -c -
tar -xzf "${TOOL_DIR}/trivy.tar.gz" -C "${TOOL_DIR}/bin" trivy
chmod +x "${TOOL_DIR}/bin/trivy"

rm -f "${TOOL_DIR}/syft.tar.gz" "${TOOL_DIR}/trivy.tar.gz"

"${TOOL_DIR}/bin/syft" version
"${TOOL_DIR}/bin/trivy" --version

if [ -n "${GITHUB_PATH:-}" ]; then
  echo "${TOOL_DIR}/bin" >> "${GITHUB_PATH}"
fi
