#!/usr/bin/env bash
set -euo pipefail

EVIDENCE_DIR="${1:-ci_evidence}"
IMAGE_TAG="${2:-unknown}"
MAX_BYTES=10000000
ARCHIVE_PATH="${3:-${EVIDENCE_DIR%/}.zip}"

block_and_fail() {
  local msg="$1"
  echo "ERROR: ${msg}" >&2
  if [ -d "${EVIDENCE_DIR}" ] && [ ! -L "${EVIDENCE_DIR}" ]; then
    rm -f "${EVIDENCE_DIR}/EVIDENCE_SUMMARY.md" "${EVIDENCE_DIR}/EVIDENCE_SHA256SUMS.txt"
    touch "${EVIDENCE_DIR}/UPLOAD_BLOCKED" 2>/dev/null || true
  fi
  exit 1
}

if [ ! -d "${EVIDENCE_DIR}" ] || [ -L "${EVIDENCE_DIR}" ]; then
  echo "ERROR: Evidence directory ${EVIDENCE_DIR} is missing or is a symlink" >&2
  exit 1
fi

if [ -e "${EVIDENCE_DIR}/UPLOAD_BLOCKED" ] || [ -L "${EVIDENCE_DIR}/UPLOAD_BLOCKED" ]; then
  block_and_fail "UPLOAD_BLOCKED marker present in ${EVIDENCE_DIR}"
fi

# 1. Verify directory structure, non-symlink regular files, forbidden types, named secrets,
#    single-use content-bound runtime scan receipt, and generate final manifest/summary.
if ! python3 - "${EVIDENCE_DIR}" "${IMAGE_TAG}" "${MAX_BYTES}" "${ARCHIVE_PATH}" <<'PY_PACKAGE_VERIFY'
import hashlib
import json
import os
import platform
import re
import stat
import sys
import subprocess
import tempfile
import zipfile
from pathlib import Path

evidence_arg, image_tag, max_bytes = sys.argv[1], sys.argv[2], int(sys.argv[3])
root = Path(evidence_arg)
archive = Path(sys.argv[4])
# Only an adjacent, previously absent regular archive may be published.
# The workflow uses a fixed sibling path. Never overwrite an existing target.
if archive.parent.resolve() != root.parent.resolve() or archive.suffix != ".zip" or os.path.lexists(archive):
    sys.exit("ERROR: Archive destination must be a new sibling ZIP")

RESERVED_GENERATED = {"EVIDENCE_SUMMARY.md", "EVIDENCE_SHA256SUMS.txt"}
RECEIPT_FILES = {"SECRET_SCAN_RECEIPT.json", "SCANNED_FILES_SHA256SUMS.txt"}
FORBIDDEN_SUFFIXES = (".pdf", ".tar", ".tar.gz", ".tgz", ".zip", ".env", ".key", ".pem")
NAMED_SECRET_RE = re.compile(
    rb"(?:OCR_SANDBOX_SECRET\s*[:=]\s*[0-9A-Fa-f]{16,}"
    rb"|-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"
    rb"|gh[pousr]_[A-Za-z0-9_]{20,}"
    rb"|github_pat_[A-Za-z0-9_]{20,})"
)
MANIFEST_LINE_RE = re.compile(r"^([0-9a-f]{64})  (.+)$")

def redact(s: str) -> str:
    return re.sub(r"[0-9A-Fa-f]{16,}", "<REDACTED_HEX>", s)

root_st = os.lstat(root)
if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
    print("ERROR: Evidence root is not a regular directory", file=sys.stderr)
    sys.exit(1)

found_bytes = {}
found_hashes = {}
found_sizes = {}
running_bytes = 0

def inspect_dir(cur: Path, rel_prefix: str) -> None:
    global running_bytes
    with os.scandir(cur) as it:
        entries = sorted(it, key=lambda e: e.name)
    if rel_prefix and not entries:
        print(f"ERROR: Empty subdirectory prohibited in evidence: {redact(rel_prefix)}", file=sys.stderr)
        sys.exit(1)
    for entry in entries:
        name = entry.name
        rel = f"{rel_prefix}/{name}" if rel_prefix else name
        rel_bytes = rel.encode("utf-8")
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
            inspect_dir(Path(entry.path), rel)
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
            or low.endswith(FORBIDDEN_SUFFIXES)
            or low.startswith(".env.")
        ):
            print(f"ERROR: Forbidden file type or blocker found in evidence: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        if rel in RESERVED_GENERATED:
            print(f"ERROR: Stale generated packaging file already exists (single-use receipt policy): {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        data = Path(entry.path).read_bytes()
        st_after = os.lstat(entry.path)
        if (
            stat.S_ISLNK(st_after.st_mode)
            or not stat.S_ISREG(st_after.st_mode)
            or st_after.st_ino != st.st_ino
            or st_after.st_size != len(data)
        ):
            print(f"ERROR: Concurrent file mutation detected while packaging: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        if NAMED_SECRET_RE.search(data):
            print(f"ERROR: Potential secret pattern detected in {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        running_bytes += len(data)
        if running_bytes > max_bytes:
            print(f"ERROR: Evidence directory exceeds {max_bytes} bytes ceiling", file=sys.stderr)
            sys.exit(1)
        found_bytes[rel] = data
        found_hashes[rel] = hashlib.sha256(data).hexdigest()
        found_sizes[rel] = len(data)

inspect_dir(root, "")

if not RECEIPT_FILES <= set(found_hashes):
    print("ERROR: Missing affirmative runtime secret scan receipt; refusing to package unverified evidence", file=sys.stderr)
    sys.exit(1)

try:
    receipt = json.loads(found_bytes["SECRET_SCAN_RECEIPT.json"].decode("utf-8"))
except (UnicodeDecodeError, json.JSONDecodeError) as exc:
    print(f"ERROR: Malformed SECRET_SCAN_RECEIPT.json ({type(exc).__name__})", file=sys.stderr)
    sys.exit(1)

expected_keys = {
    "schema",
    "scan_status",
    "exact_token_scan",
    "binary_safe_scan",
    "image_tag",
    "scanned_file_count",
    "scanned_total_bytes",
    "scanned_manifest_sha256",
}
if not isinstance(receipt, dict) or set(receipt.keys()) != expected_keys:
    print("ERROR: SECRET_SCAN_RECEIPT.json key set mismatch", file=sys.stderr)
    sys.exit(1)

if (
    receipt.get("schema") != "m3-evidence-scan-receipt-v1"
    or receipt.get("scan_status") != "CLEAN"
    or receipt.get("exact_token_scan") != "CLEAN"
    or receipt.get("binary_safe_scan") is not True
    or receipt.get("image_tag") != image_tag
    or not isinstance(receipt.get("scanned_file_count"), int)
    or isinstance(receipt.get("scanned_file_count"), bool)
    or not isinstance(receipt.get("scanned_total_bytes"), int)
    or isinstance(receipt.get("scanned_total_bytes"), bool)
):
    print("ERROR: SECRET_SCAN_RECEIPT.json validation failed", file=sys.stderr)
    sys.exit(1)

if receipt["scanned_manifest_sha256"] != found_hashes["SCANNED_FILES_SHA256SUMS.txt"]:
    print("ERROR: SCANNED_FILES_SHA256SUMS.txt hash does not match SECRET_SCAN_RECEIPT.json", file=sys.stderr)
    sys.exit(1)

try:
    manifest_text = found_bytes["SCANNED_FILES_SHA256SUMS.txt"].decode("utf-8")
except UnicodeDecodeError:
    print("ERROR: SCANNED_FILES_SHA256SUMS.txt is not valid UTF-8", file=sys.stderr)
    sys.exit(1)

manifest_entries = {}
for line in manifest_text.splitlines():
    m = MANIFEST_LINE_RE.fullmatch(line)
    if not m:
        print("ERROR: Malformed line in SCANNED_FILES_SHA256SUMS.txt", file=sys.stderr)
        sys.exit(1)
    digest, rel = m.groups()
    if rel in manifest_entries or rel in RECEIPT_FILES or rel in RESERVED_GENERATED:
        print("ERROR: Invalid or duplicate entry in SCANNED_FILES_SHA256SUMS.txt", file=sys.stderr)
        sys.exit(1)
    manifest_entries[rel] = digest

evidence_hashes = {k: v for k, v in found_hashes.items() if k not in RECEIPT_FILES}
if len(manifest_entries) != receipt["scanned_file_count"]:
    print("ERROR: Scanned file count mismatch against receipt", file=sys.stderr)
    sys.exit(1)

if set(manifest_entries.keys()) != set(evidence_hashes.keys()):
    added = sorted(redact(x) for x in (set(evidence_hashes) - set(manifest_entries)))
    removed = sorted(redact(x) for x in (set(manifest_entries) - set(evidence_hashes)))
    print(f"ERROR: Evidence file set changed after secret scan (added={added}, removed={removed})", file=sys.stderr)
    sys.exit(1)

for rel, expected_digest in manifest_entries.items():
    if evidence_hashes[rel] != expected_digest:
        print(f"ERROR: Evidence file modified after secret scan: {redact(rel)}", file=sys.stderr)
        sys.exit(1)

actual_scanned_bytes = sum(found_sizes[k] for k in evidence_hashes)
if actual_scanned_bytes != receipt["scanned_total_bytes"]:
    print("ERROR: Scanned total byte count mismatch against receipt", file=sys.stderr)
    sys.exit(1)

def extract_summary(rel_name: str) -> str:
    raw = found_bytes.get(rel_name)
    if raw is None:
        return "NOT_RUN"
    matches = [
        ln for ln in raw.decode("utf-8", errors="replace").splitlines()
        if ln.startswith("SUMMARY ")
    ]
    return "\n".join(matches) if matches else "NOT_RUN"

summary_lines = [
    "# CI Evidence Summary",
    f"- Image tag: `{image_tag}`",
    f"- Runner arch: `{platform.machine()}`",
    f"- Security suite: {extract_summary('security_tests.log')}",
    f"- Synthetic HTTP suite: {extract_summary('http_synthetic_tests.log')}",
    "- AAN real PDF OCR regression: NOT_RUN (BLOCKED_FIXTURE)",
    "- Financial verification: synthetic test only; no VERIFIED financial data; real AAN NOT_RUN",
    f"- Evidence secret scan receipt: VERIFIED_CLEAN (m3-evidence-scan-receipt-v1; files={len(evidence_hashes)}; bytes={actual_scanned_bytes})",
]
if "audit_gate_status.txt" in found_bytes:
    summary_lines.append("- Audit gate:")
    for ln in found_bytes["audit_gate_status.txt"].decode("utf-8", errors="replace").splitlines():
        summary_lines.append(f"  - {ln}")

summary_bytes = ("\n".join(summary_lines) + "\n").encode("utf-8")
if NAMED_SECRET_RE.search(summary_bytes):
    print("ERROR: Generated EVIDENCE_SUMMARY.md failed secret pattern check", file=sys.stderr)
    sys.exit(1)

summary_path = root / "EVIDENCE_SUMMARY.md"
summary_path.write_bytes(summary_bytes)

all_hashes_for_manifest = dict(found_hashes)
all_hashes_for_manifest["EVIDENCE_SUMMARY.md"] = hashlib.sha256(summary_bytes).hexdigest()

final_manifest_text = "".join(
    f"{digest}  {rel}\n" for rel, digest in sorted(all_hashes_for_manifest.items())
)
final_manifest_bytes = final_manifest_text.encode("utf-8")
if NAMED_SECRET_RE.search(final_manifest_bytes):
    print("ERROR: Generated EVIDENCE_SHA256SUMS.txt failed secret pattern check", file=sys.stderr)
    sys.exit(1)

final_manifest_path = root / "EVIDENCE_SHA256SUMS.txt"
final_manifest_path.write_bytes(final_manifest_bytes)

# Keep the independent binary-safe grep before the final directory readback.
# A failure or mutation in this step must not produce a published archive.
scan = subprocess.run(
    ["grep", "-raqE", r"OCR_SANDBOX_SECRET[[:space:]]*[:=][[:space:]]*[0-9A-Fa-f]{16,}", str(root)],
    env=dict(os.environ, LC_ALL="C"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
if scan.returncode != 1:
    sys.exit("ERROR: Final named-secret grep detected a match or failed")

# Post-write readback verification of entire artifact directory
verify_hashes = {}
verify_total_bytes = 0

def verify_dir(cur: Path, rel_prefix: str) -> None:
    global verify_total_bytes
    with os.scandir(cur) as it:
        entries = sorted(it, key=lambda e: e.name)
    for entry in entries:
        rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
        st = os.lstat(entry.path)
        is_junc = hasattr(entry, "is_junction") and entry.is_junction()
        if entry.is_symlink() or is_junc or stat.S_ISLNK(st.st_mode):
            print(f"ERROR: Post-write symlink detected: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        if stat.S_ISDIR(st.st_mode):
            verify_dir(Path(entry.path), rel)
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            print(f"ERROR: Post-write invalid file detected: {redact(rel)}", file=sys.stderr)
            sys.exit(1)
        raw = Path(entry.path).read_bytes()
        verify_total_bytes += len(raw)
        verify_hashes[rel] = hashlib.sha256(raw).hexdigest()

verify_dir(root, "")

expected_final_set = set(all_hashes_for_manifest.keys()) | {"EVIDENCE_SHA256SUMS.txt"}
if set(verify_hashes.keys()) != expected_final_set:
    print("ERROR: Post-write file set mismatch", file=sys.stderr)
    sys.exit(1)
for rel, digest in all_hashes_for_manifest.items():
    if verify_hashes[rel] != digest:
        print(f"ERROR: Post-write readback hash mismatch for {redact(rel)}", file=sys.stderr)
        sys.exit(1)
if verify_hashes["EVIDENCE_SHA256SUMS.txt"] != hashlib.sha256(final_manifest_bytes).hexdigest():
    print("ERROR: Post-write readback hash mismatch for EVIDENCE_SHA256SUMS.txt", file=sys.stderr)
    sys.exit(1)
if verify_total_bytes > max_bytes:
    print(f"ERROR: Final evidence byte sum ({verify_total_bytes}) exceeds {max_bytes}", file=sys.stderr)
    sys.exit(1)
# Freeze exactly the approved bytes, not a second read of the mutable directory.
# The archive is built and verified before exclusive publication. This is not
# a defense against a compromised runner or same-UID tampering with the ZIP.
sealed = dict(found_bytes)
sealed["EVIDENCE_SUMMARY.md"] = summary_bytes
sealed["EVIDENCE_SHA256SUMS.txt"] = final_manifest_bytes
fd, tmp_name = tempfile.mkstemp(prefix=".m3-seal-", dir=archive.parent)
try:
    with os.fdopen(fd, "wb") as stream:
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for rel, raw in sorted(sealed.items()):
                z.writestr(rel, raw)
        stream.flush()
        os.fsync(stream.fileno())
    if os.stat(tmp_name).st_size > max_bytes:
        sys.exit("ERROR: Sealed archive exceeds byte ceiling")
    with zipfile.ZipFile(tmp_name, "r") as z:
        if sorted(z.namelist()) != sorted(sealed) or z.testzip() is not None:
            sys.exit("ERROR: Sealed archive structure/readback mismatch")
        for rel, raw in sealed.items():
            if z.read(rel) != raw:
                sys.exit("ERROR: Sealed archive byte mismatch")
    os.chmod(tmp_name, 0o400)
    # link is atomic and refuses replacement (including a symlink destination).
    os.link(tmp_name, archive)
finally:
    os.unlink(tmp_name)
print(f"EVIDENCE_TOTAL_BYTES={verify_total_bytes}")
print("SEALED_ARCHIVE_READBACK=PASS")
PY_PACKAGE_VERIFY
then
  block_and_fail "Evidence verification or manifest packaging failed for ${EVIDENCE_DIR}"
fi

