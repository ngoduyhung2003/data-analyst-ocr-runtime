#!/usr/bin/env bash
set -euo pipefail

ALLOWLIST="UPLOAD_ALLOWLIST.txt"
MANIFEST="SHA256SUMS.txt"

test -f "${ALLOWLIST}"
test -f "${MANIFEST}"

mapfile -t allowed_files < <(grep -v '^[[:space:]]*#' "${ALLOWLIST}" | grep -v '^[[:space:]]*$')
if [ "${#allowed_files[@]}" -eq 0 ]; then
  echo "ERROR: UPLOAD_ALLOWLIST.txt is empty" >&2
  exit 1
fi

mapfile -t repo_files < <(find . -path './.git' -prune -o -type f -print | sed 's|^\./||' | sort)

for f in "${repo_files[@]}"; do
  case "${f}" in
    *.pdf|*.PDF|*.env|*.env.*|*.pem|*.key|*secret*|ci_evidence/*)
      echo "ERROR: Forbidden file detected in repository: ${f}" >&2
      exit 1
      ;;
  esac
  found=0
  for a in "${allowed_files[@]}"; do
    if [ "${f}" = "${a}" ]; then
      found=1
      break
    fi
  done
  if [ "${found}" -ne 1 ]; then
    echo "ERROR: File not listed in UPLOAD_ALLOWLIST.txt: ${f}" >&2
    exit 1
  fi
done

for a in "${allowed_files[@]}"; do
  if [ ! -f "${a}" ]; then
    echo "ERROR: Allowlisted file missing: ${a}" >&2
    exit 1
  fi
done

mkdir -p ci_evidence
grep -E '^[0-9a-f]{64}  ' "${MANIFEST}" > ci_evidence/checked_source_hashes.txt
for a in "${allowed_files[@]}"; do
  if [ "${a}" = "${MANIFEST}" ]; then
    continue
  fi
  if ! grep -Fq "  ${a}" ci_evidence/checked_source_hashes.txt; then
    echo "ERROR: Allowlisted file missing from ${MANIFEST}: ${a}" >&2
    exit 1
  fi
done

sha256sum -c ci_evidence/checked_source_hashes.txt | tee ci_evidence/source_integrity.log
echo "SOURCE_INTEGRITY: PASS (${#allowed_files[@]} allowlisted files verified)"
