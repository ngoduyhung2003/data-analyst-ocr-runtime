#!/usr/bin/env bash
set -euo pipefail

IMAGE_TAG="${1:?Usage: verify_container_runtime.sh <image-tag>}"
EVIDENCE_DIR="${2:-ci_evidence}"
CONTAINER_PORT=10000
# Disposable host-side helper ONLY to download hashed pure-Python test-only wheels into host temp dir as host UID:GID; never enters runtime image.
TESTDEPS_HELPER_IMAGE="python:3.13-slim-trixie@sha256:e123d49d13f666b842ae2b925bf30703910481c67c89edc0a6b42e09d2b2168d"
CONTAINER_NAME="ocr-ci-verify-$$"
SCAN_RECEIPT="${EVIDENCE_DIR}/SECRET_SCAN_RECEIPT.json"
SCAN_MANIFEST="${EVIDENCE_DIR}/SCANNED_FILES_SHA256SUMS.txt"

if [ -L "${EVIDENCE_DIR}" ]; then
  echo "ERROR: Evidence path ${EVIDENCE_DIR} must not be a symlink" >&2
  exit 1
fi
mkdir -p "${EVIDENCE_DIR}"
rm -f "${SCAN_RECEIPT}" "${SCAN_MANIFEST}" \
      "${EVIDENCE_DIR}/EVIDENCE_SUMMARY.md" \
      "${EVIDENCE_DIR}/EVIDENCE_SHA256SUMS.txt"

WORK_TMP="$(mktemp -d)"
TESTDEPS_DIR="${WORK_TMP}/testdeps"
mkdir -p "${TESTDEPS_DIR}"
EPHEMERAL_SECRET=""
CONTAINER_START_ATTEMPTED=0
CONTAINER_STARTED=0

cleanup() {
  local exit_rc=$?
  set +e

  local container_cleanup_failed=0
  # Before the named run there is no container of ours to remove. After an
  # attempted run (including ambiguous failure), removal failure is not PASS.
  if [ "${CONTAINER_START_ATTEMPTED}" -eq 1 ]; then
    docker rm -f "${CONTAINER_NAME}" >/dev/null 2>&1
    local docker_rm_rc=$?
    if [ "${docker_rm_rc}" -ne 0 ]; then
      echo "ERROR: Named container cleanup failed (started=${CONTAINER_STARTED}, rc=${docker_rm_rc})" >&2
      container_cleanup_failed=1
      exit_rc=1
    fi
  fi

  if [ -n "${WORK_TMP:-}" ]; then
    rm -rf "${WORK_TMP}"
    local rm_rc=$?
    if [ "${rm_rc}" -ne 0 ] || [ -e "${WORK_TMP}" ] || [ -L "${WORK_TMP}" ]; then
      echo "ERROR: Failed to remove temporary work directory ${WORK_TMP} (rc=${rm_rc})" >&2
      exit_rc=1
    fi
  else
    echo "ERROR: Temporary work directory path was empty during cleanup" >&2
    exit_rc=1
  fi

  rm -f "${SCAN_RECEIPT}" "${SCAN_MANIFEST}"
  local block_upload=0

  if [ -e "${EVIDENCE_DIR}/UPLOAD_BLOCKED" ] || [ -L "${EVIDENCE_DIR}/UPLOAD_BLOCKED" ]; then
    block_upload=1
  fi

  if [ ! -d "${EVIDENCE_DIR}" ] || [ -L "${EVIDENCE_DIR}" ]; then
    echo "ERROR: Evidence directory ${EVIDENCE_DIR} is missing or is a symlink" >&2
    block_upload=1
  elif ! printf '%s' "${EPHEMERAL_SECRET:-}" | LC_ALL=C grep -Eq '^[0-9a-f]{64}$'; then
    echo "ERROR: Ephemeral secret missing or invalid during cleanup; upload prohibited" >&2
    block_upload=1
  else
    local struct_ok=1
    if ! python3 - "${EVIDENCE_DIR}" <<'PY_STRUCT_PRECHECK'
import os
import re
import stat
import sys
from pathlib import Path

def redact(s: str) -> str:
    return re.sub(r"[0-9A-Fa-f]{16,}", "<REDACTED_HEX>", s)

root = Path(sys.argv[1])
st_root = os.lstat(root)
if stat.S_ISLNK(st_root.st_mode) or not stat.S_ISDIR(st_root.st_mode):
    print("ERROR: Evidence root is not a regular directory", file=sys.stderr)
    sys.exit(1)

def walk_check(cur: Path, prefix: str) -> None:
    with os.scandir(cur) as it:
        entries = sorted(it, key=lambda e: e.name)
    for entry in entries:
        rel = f"{prefix}/{entry.name}" if prefix else entry.name
        st = os.lstat(entry.path)
        is_junc = hasattr(entry, "is_junction") and entry.is_junction()
        if entry.is_symlink() or is_junc or stat.S_ISLNK(st.st_mode):
            print(f"ERROR: Symlink or junction prohibited in evidence: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        if stat.S_ISDIR(st.st_mode):
            walk_check(Path(entry.path), rel)
        elif not stat.S_ISREG(st.st_mode):
            print(f"ERROR: Non-regular file prohibited in evidence: {redact(rel)}", file=sys.stderr)
            sys.exit(1)

walk_check(root, "")
PY_STRUCT_PRECHECK
    then
      struct_ok=0
      block_upload=1
    fi

    if [ "${struct_ok}" -eq 1 ]; then
      LC_ALL=C grep -raFq -- "${EPHEMERAL_SECRET}" "${EVIDENCE_DIR}" >/dev/null 2>&1
      local grep_rc=$?
      if [ "${grep_rc}" -eq 0 ]; then
        echo "ERROR: Ephemeral secret found in evidence; upload prohibited" >&2
        block_upload=1
      elif [ "${grep_rc}" -eq 1 ]; then
        :
      else
        echo "ERROR: Secret scanner failed (exit ${grep_rc}); upload prohibited" >&2
        block_upload=1
      fi
    fi
  fi

  if [ "${block_upload}" -eq 0 ]; then
    M3_EPHEMERAL_SECRET="${EPHEMERAL_SECRET}" python3 - "${EVIDENCE_DIR}" "${IMAGE_TAG}" <<'PY_SCAN_RECEIPT'
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path

evidence_arg, image_tag = sys.argv[1], sys.argv[2]
secret = os.environ.get("M3_EPHEMERAL_SECRET", "")
MAX_BYTES = 10_000_000
RESERVED_POST_SCAN = {"EVIDENCE_SUMMARY.md", "EVIDENCE_SHA256SUMS.txt"}
RECEIPT_FILES = {"SECRET_SCAN_RECEIPT.json", "SCANNED_FILES_SHA256SUMS.txt"}
FORBIDDEN_SUFFIXES = (".pdf", ".tar", ".tar.gz", ".tgz", ".zip", ".env", ".key", ".pem")
NAMED_SECRET_RE = re.compile(
    rb"(?:OCR_SANDBOX_SECRET\s*[:=]\s*[0-9A-Fa-f]{16,}"
    rb"|-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"
    rb"|gh[pousr]_[A-Za-z0-9_]{20,}"
    rb"|github_pat_[A-Za-z0-9_]{20,})"
)

def redact(s: str) -> str:
    return re.sub(r"[0-9A-Fa-f]{16,}", "<REDACTED_HEX>", s)

if not re.fullmatch(r"[0-9a-f]{64}", secret):
    print("ERROR: Invalid ephemeral secret in receipt generator", file=sys.stderr)
    sys.exit(1)

secret_patterns = (
    secret.encode("ascii"),
    secret.upper().encode("ascii"),
    secret.encode("utf-16-le"),
    secret.encode("utf-16-be"),
)

root = Path(evidence_arg)
root_st = os.lstat(root)
if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
    print("ERROR: Evidence root is not a regular directory", file=sys.stderr)
    sys.exit(1)

records = {}
total_bytes = 0

def scan_dir(cur: Path, rel_prefix: str) -> None:
    global total_bytes
    with os.scandir(cur) as it:
        entries = sorted(it, key=lambda e: e.name)
    if rel_prefix and not entries:
        print(f"ERROR: Empty subdirectory prohibited in evidence: {redact(rel_prefix)}", file=sys.stderr)
        sys.exit(1)
    for entry in entries:
        name = entry.name
        rel = f"{rel_prefix}/{name}" if rel_prefix else name
        rel_bytes = rel.encode("utf-8")
        for pat in secret_patterns:
            if pat in rel_bytes:
                print("ERROR: Ephemeral secret detected in evidence filename", file=sys.stderr)
                sys.exit(1)
        if NAMED_SECRET_RE.search(rel_bytes):
            print("ERROR: Secret pattern detected in evidence filename", file=sys.stderr)
            sys.exit(1)
        if name.startswith("."):
            print(f"ERROR: Hidden entry prohibited in evidence: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in (".", ".."):
            print(f"ERROR: Unsafe filename in evidence: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        st = os.lstat(entry.path)
        is_junc = hasattr(entry, "is_junction") and entry.is_junction()
        if entry.is_symlink() or is_junc or stat.S_ISLNK(st.st_mode):
            print(f"ERROR: Symlink or junction prohibited in evidence: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        if stat.S_ISDIR(st.st_mode):
            scan_dir(Path(entry.path), rel)
            continue
        if not stat.S_ISREG(st.st_mode):
            print(f"ERROR: Non-regular file prohibited in evidence: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        if st.st_nlink > 1:
            print(f"ERROR: Hardlinked file prohibited in evidence: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        low = name.lower()
        if (
            rel == "UPLOAD_BLOCKED"
            or name == "UPLOAD_BLOCKED"
            or rel in RESERVED_POST_SCAN
            or rel in RECEIPT_FILES
            or low.endswith(FORBIDDEN_SUFFIXES)
            or low.startswith(".env.")
        ):
            print(f"ERROR: Forbidden or unexpected file in evidence: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        data = Path(entry.path).read_bytes()
        st_after = os.lstat(entry.path)
        if (
            stat.S_ISLNK(st_after.st_mode)
            or not stat.S_ISREG(st_after.st_mode)
            or st_after.st_ino != st.st_ino
            or st_after.st_size != len(data)
        ):
            print(f"ERROR: Concurrent file mutation detected during scan: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        for pat in secret_patterns:
            if pat in data:
                print(f"ERROR: Ephemeral secret byte sequence found in {redact(rel)}", file=sys.stderr)
                sys.exit(1)
        if NAMED_SECRET_RE.search(data):
            print(f"ERROR: Secret pattern found in {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        total_bytes += len(data)
        if total_bytes > MAX_BYTES:
            print(f"ERROR: Evidence size exceeds {MAX_BYTES} bytes during scan", file=sys.stderr)
            sys.exit(1)
        records[rel] = hashlib.sha256(data).hexdigest()

scan_dir(root, "")

manifest_lines = "".join(f"{digest}  {rel}\n" for rel, digest in sorted(records.items()))
manifest_bytes = manifest_lines.encode("utf-8")
manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()

receipt_obj = {
    "schema": "m3-evidence-scan-receipt-v1",
    "scan_status": "CLEAN",
    "exact_token_scan": "CLEAN",
    "binary_safe_scan": True,
    "image_tag": image_tag,
    "scanned_file_count": len(records),
    "scanned_total_bytes": total_bytes,
    "scanned_manifest_sha256": manifest_sha256,
}
receipt_bytes = (json.dumps(receipt_obj, indent=2, sort_keys=True) + "\n").encode("utf-8")

if total_bytes + len(manifest_bytes) + len(receipt_bytes) > MAX_BYTES:
    print(f"ERROR: Evidence + scan receipt exceeds {MAX_BYTES} bytes", file=sys.stderr)
    sys.exit(1)

(root / "SCANNED_FILES_SHA256SUMS.txt").write_bytes(manifest_bytes)
(root / "SECRET_SCAN_RECEIPT.json").write_bytes(receipt_bytes)
PY_SCAN_RECEIPT
    local receipt_rc=$?
    if [ "${receipt_rc}" -ne 0 ]; then
      echo "ERROR: Evidence integrity scan or receipt generation failed (rc=${receipt_rc})" >&2
      block_upload=1
    fi
  fi

  # Complete the scan even if removal failed, but do not publish evidence
  # while a named container may remain active.
  if [ "${container_cleanup_failed}" -ne 0 ]; then
    block_upload=1
  fi

  if [ "${block_upload}" -ne 0 ]; then
    rm -f "${SCAN_RECEIPT}" "${SCAN_MANIFEST}"
    if [ -d "${EVIDENCE_DIR}" ] && [ ! -L "${EVIDENCE_DIR}" ]; then
      touch "${EVIDENCE_DIR}/UPLOAD_BLOCKED" 2>/dev/null || true
    fi
    exit_rc=1
  fi

  exit "${exit_rc}"
}
trap cleanup EXIT

EPHEMERAL_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
if ! printf '%s' "${EPHEMERAL_SECRET}" | LC_ALL=C grep -Eq '^[0-9a-f]{64}$'; then
  echo "ERROR: Failed to generate valid 64-hex ephemeral secret" >&2
  exit 1
fi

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
  echo "=== WOLFI OS & CRYPTO/ZSTD VERSIONS ==="
  cat /etc/os-release
  apk info -v libzstd1 openssl-4.0-libssl openssl-4.0-libcrypto python-3.13 glibc-2.44
  echo "=== PYTHON RUNTIME DISTRIBUTIONS (NO PIP) ==="
  /opt/venv/bin/python -c "import importlib.util; from importlib.metadata import distributions; forbidden = (\"pip\",\"msgpack\",\"setuptools\",\"urllib3\",\"fitz\",\"pymupdf\"); assert all(importlib.util.find_spec(m) is None for m in forbidden); print(\"\n\".join(sorted(f\"{d.metadata[chr(78)+chr(97)+chr(109)+chr(101)]}=={d.version}\" for d in distributions())))"
  echo "=== ABSENCE CHECKS (UNUSED BINARIES/MODULES) ==="
  for b in pip pip3 tiffcrop systemd-homed setfacl; do
    command -v "$b" >/dev/null 2>&1 && echo "PRESENT:$b" || echo "ABSENT:$b"
  done
  test ! -e /usr/share/perl5/Archive/Tar.pm && echo "ABSENT:Archive/Tar.pm"
  echo "=== PROCESS PRIVILEGE BOUNDARY ==="
  grep -E "^(Uid|Gid|NoNewPrivs|CapEff|CapPrm):" /proc/self/status
  echo "=== APK MANIFEST ==="
  cat /usr/share/licenses/apk-manifest.txt
' > "${EVIDENCE_DIR}/container_inventory.log"

# 3. Pre-provision hashed test-only dependencies OUTSIDE final runtime image as host runner UID:GID (prevents root-owned cleanup failure)
docker run --rm \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp \
  -e PIP_DISABLE_PIP_VERSION_CHECK=1 \
  -v "${PWD}/tests:/tests:ro" \
  -v "${TESTDEPS_DIR}:/testdeps" \
  "${TESTDEPS_HELPER_IMAGE}" \
  pip install --no-cache-dir --no-deps --only-binary=:all: --require-hashes \
    --target /testdeps -r /tests/requirements-test.lock \
  > "${EVIDENCE_DIR}/test_deps_install.log" 2>&1
chmod -R u+rwX,go+rX "${TESTDEPS_DIR}"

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

# 5. Start hardened candidate container and run synthetic HTTP + restart verification
CONTAINER_START_ATTEMPTED=1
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
CONTAINER_STARTED=1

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

# 6. Integrated Real Document Acceptance R01 (R05 Wolfi -> R03 -> R16 on FPT Q3/2026 Consolidated,
# <= 9 TOC-guided pages, strictly gated on Security Gate PASS & VEX_APPLIED=0)
if [ -f "${EVIDENCE_DIR}/audit_gate_status.txt" ] \
  && grep -Fxq "TRIVY_TABLE_RC=0" "${EVIDENCE_DIR}/audit_gate_status.txt" \
  && grep -Fxq "TRIVY_IMAGE_GATE_RC=0" "${EVIDENCE_DIR}/audit_gate_status.txt" \
  && grep -Fxq "TRIVY_SBOM_GATE_RC=0" "${EVIDENCE_DIR}/audit_gate_status.txt" \
  && grep -Fxq "TRIVY_CDX_GEN_RC=0" "${EVIDENCE_DIR}/audit_gate_status.txt" \
  && grep -Fxq "TRIVY_NATIVE_SBOM_RC=0" "${EVIDENCE_DIR}/audit_gate_status.txt" \
  && grep -Fxq "TRIVY_META_RC=0" "${EVIDENCE_DIR}/audit_gate_status.txt" \
  && grep -Fxq "SBOM_PARITY_RC=0" "${EVIDENCE_DIR}/audit_gate_status.txt" \
  && grep -Fxq "ROOTFS_INVENTORY_RC=0" "${EVIDENCE_DIR}/audit_gate_status.txt" \
  && grep -Fxq "TRIVY_SECRET_GATE_RC=0" "${EVIDENCE_DIR}/audit_gate_status.txt" \
  && grep -Fxq "VEX_APPLIED=0" "${EVIDENCE_DIR}/audit_gate_status.txt"; then
  set +e
  bash ci/run_integrated_acceptance_r01.sh "${IMAGE_TAG}" "${EVIDENCE_DIR}" \
    "https://fpt.com/api/media/20261028_FPT_BCTC_hop_nhat_Quy_3_nam_2026_5cc2369cdd.pdf" \
    "3,4,5,6,7,10,15"
  INT_ACC_R01_RC=$?
  set -e
  echo "INTEGRATED_ACCEPTANCE_R01_RC=${INT_ACC_R01_RC}" > "${EVIDENCE_DIR}/integrated_acceptance_r01_status.txt"
else
  echo "INTEGRATED_ACCEPTANCE_R01_RC=SKIPPED_SECURITY_GATE_NOT_PASS" > "${EVIDENCE_DIR}/integrated_acceptance_r01_status.txt"
fi
