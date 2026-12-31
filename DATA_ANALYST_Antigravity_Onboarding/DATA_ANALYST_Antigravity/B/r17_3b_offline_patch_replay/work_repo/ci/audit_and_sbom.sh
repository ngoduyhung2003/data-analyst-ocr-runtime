#!/usr/bin/env bash
set -euo pipefail

IMAGE_TAG="${1:?Usage: audit_and_sbom.sh <image-tag>}"
EVIDENCE_DIR="${2:-ci_evidence}"
TRIVY_CACHE="${RUNNER_TEMP:-/tmp}/trivy-cache"
mkdir -p "${EVIDENCE_DIR}" "${TRIVY_CACHE}"

SECRET_REPORT=""
EXPORT_CONTAINER="ocr-ci-rootfs-export-$$"
cleanup() {
  set +e
  if [ -n "${SECRET_REPORT}" ]; then
    rm -f "${SECRET_REPORT}"
  fi
  docker rm -f "${EXPORT_CONTAINER}" >/dev/null 2>&1 || true
}
trap cleanup EXIT

# 0. Capture authoritative image identity (ImageID & DiffIDs) from local Docker daemon
EXPECTED_IMAGE_ID="$(docker image inspect "${IMAGE_TAG}" --format '{{.Id}}')"
EXPECTED_DIFF_IDS_JSON="$(docker image inspect "${IMAGE_TAG}" --format '{{json .RootFS.Layers}}')"

# 1. Independent Syft SBOM inventory (preserved unchanged as independent inventory)
syft "docker:${IMAGE_TAG}" \
  -o "spdx-json=${EVIDENCE_DIR}/sbom.spdx.json" \
  -o "cyclonedx-json=${EVIDENCE_DIR}/sbom.cdx.json"

set +e
# 2. Authoritative Trivy image scan (no VEX)
trivy image --cache-dir "${TRIVY_CACHE}" \
  --image-src docker --scanners vuln \
  --pkg-types os,library \
  --severity HIGH,CRITICAL \
  --format table \
  --output "${EVIDENCE_DIR}/trivy_image_table.txt" \
  "${IMAGE_TAG}"
TABLE_RC=$?

# Record the vulnerability DB after initialization and before the authoritative JSON scan.
DB_BEFORE_SHA256="$(sha256sum "${TRIVY_CACHE}/db/metadata.json" "${TRIVY_CACHE}/db/trivy.db")"
DB_BEFORE_RC=$?

trivy image --cache-dir "${TRIVY_CACHE}" \
  --image-src docker --scanners vuln \
  --pkg-types os,library \
  --severity HIGH,CRITICAL \
  --format json \
  --exit-code 1 \
  --output "${EVIDENCE_DIR}/trivy_image.json" \
  "${IMAGE_TAG}"
IMAGE_GATE_RC=$?

# 3. Existing Syft CycloneDX SBOM scan (preserved unchanged; note LOWER_BOUND coverage)
trivy sbom --cache-dir "${TRIVY_CACHE}" \
  --severity HIGH,CRITICAL \
  --format table \
  --exit-code 1 \
  --output "${EVIDENCE_DIR}/trivy_sbom_table.txt" \
  "${EVIDENCE_DIR}/sbom.cdx.json"
SBOM_GATE_RC=$?

# 4. Trivy-native CycloneDX SBOM generation + no-VEX scan for full-set SBOM parity
trivy image --cache-dir "${TRIVY_CACHE}" \
  --image-src docker \
  --format cyclonedx \
  --output "${EVIDENCE_DIR}/trivy_native.cdx.json" \
  "${IMAGE_TAG}"
TRIVY_CDX_GEN_RC=$?

trivy sbom --cache-dir "${TRIVY_CACHE}" \
  --severity HIGH,CRITICAL \
  --format json \
  --exit-code 1 \
  --output "${EVIDENCE_DIR}/trivy_native_sbom.json" \
  "${EVIDENCE_DIR}/trivy_native.cdx.json"
TRIVY_NATIVE_SBOM_RC=$?

# 5. Record Trivy version & DB identity
DB_AFTER_SHA256="$(sha256sum "${TRIVY_CACHE}/db/metadata.json" "${TRIVY_CACHE}/db/trivy.db")"
DB_AFTER_RC=$?
TRIVY_VER_RAW="$(trivy --version 2>&1)"
TRIVY_VERSION_RC=$?
python3 - "${TRIVY_VER_RAW}" "${TRIVY_CACHE}/db/metadata.json" "${EVIDENCE_DIR}/trivy_tool_and_db_identity.json" \
  "${DB_BEFORE_SHA256}" "${DB_AFTER_SHA256}" "${DB_BEFORE_RC}" "${DB_AFTER_RC}" "${TRIVY_VERSION_RC}" <<'PY_TRIVY_META'
import json, pathlib, re, sys
ver_raw, db_meta_path, out_path = sys.argv[1], pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
before, after = sys.argv[4], sys.argv[5]
before_rc, after_rc, version_rc = map(int, sys.argv[6:9])
failures = []
try:
    db_meta = json.loads(db_meta_path.read_text("utf-8"))
    if not isinstance(db_meta, dict) or db_meta.get("Version") != 2 or not db_meta.get("UpdatedAt"):
        failures.append("INVALID_TRIVY_DB_METADATA")
except (OSError, UnicodeError, ValueError):
    db_meta = None
    failures.append("MISSING_OR_MALFORMED_TRIVY_DB_METADATA")

def digests(raw):
    lines = raw.splitlines()
    if len(lines) != 2:
        return None
    hashes = [line.split()[0] if line.split() else "" for line in lines]
    return hashes if all(re.fullmatch(r"[0-9a-f]{64}", h) for h in hashes) else None

b, a = digests(before), digests(after)
if before_rc or after_rc or b is None or a is None or b != a:
    failures.append("TRIVY_VULN_DB_SNAPSHOT_MISSING_OR_CHANGED")
if version_rc or not re.search(r"(?m)^Version:\s*0\.76\.2\s*$", ver_raw):
    failures.append("TRIVY_VERSION_UNVERIFIED")
out = {
    "status": "FAIL" if failures else "PASS",
    "failures": failures,
    "trivy_version_output": ver_raw.strip(),
    "trivy_db_metadata": db_meta,
    "vulnerability_db_hash_order": ["metadata.json", "trivy.db"],
    "vulnerability_db_sha256_before": b,
    "vulnerability_db_sha256_after": a,
    "vex_applied": False,
}
out_path.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
sys.exit(1 if failures else 0)
PY_TRIVY_META
TRIVY_META_RC=$?

# 6. Fail-closed SBOM_PARITY guard (no hardcoded finding count; checks schema, artifact binding, full identity set)
python3 - \
  "${EXPECTED_IMAGE_ID}" \
  "${EXPECTED_DIFF_IDS_JSON}" \
  "${EVIDENCE_DIR}/trivy_image.json" \
  "${EVIDENCE_DIR}/trivy_native.cdx.json" \
  "${EVIDENCE_DIR}/trivy_native_sbom.json" \
  "${EVIDENCE_DIR}/sbom_parity_report.json" <<'PY_SBOM_PARITY'
import hashlib
import json
import pathlib
import re
import sys
from urllib.parse import parse_qsl, unquote

exp_image_id = sys.argv[1].strip()
exp_diff_ids_raw = sys.argv[2].strip()
img_json_p = pathlib.Path(sys.argv[3])
cdx_json_p = pathlib.Path(sys.argv[4])
sbom_json_p = pathlib.Path(sys.argv[5])
out_report_p = pathlib.Path(sys.argv[6])

SHA256_REF_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
failures: list[str] = []


def load_json(p: pathlib.Path, label: str):
    if not p.is_file():
        failures.append(f"MISSING_FILE:{label}")
        return None, None
    raw = p.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        failures.append(f"MALFORMED_JSON:{label}:{type(exc).__name__}")
        return None, sha
    if not isinstance(obj, dict):
        failures.append(f"INVALID_ROOT_TYPE:{label}")
        return None, sha
    return obj, sha


def parse_purl(purl_str: str) -> dict:
    if not isinstance(purl_str, str) or not purl_str.startswith("pkg:"):
        return {"valid": False}
    base, _, query = purl_str.partition("?")
    pairs = parse_qsl(query, keep_blank_values=True)
    if len(dict(pairs)) != len(pairs):
        return {"valid": False}
    qs = dict(pairs)
    ver_part = unquote(base.split("@", 1)[1]) if "@" in base else ""
    epoch = qs.get("epoch")
    if epoch is None and ":" in ver_part and ver_part.split(":", 1)[0].isdigit():
        epoch = ver_part.split(":", 1)[0]
    return {"valid": True, "epoch": epoch, "arch": qs.get("arch"), "distro": qs.get("distro")}


def extract_identity_set(report: dict, label: str) -> set[tuple]:
    results = report.get("Results")
    if not isinstance(results, list):
        failures.append(f"INVALID_RESULTS_FIELD:{label}")
        return set()
    seen = set()
    for res in results:
        if not isinstance(res, dict):
            failures.append(f"INVALID_RESULT_ITEM:{label}")
            continue
        # Trivy may omit the field for targets without vulnerabilities; an explicit
        # non-list value is malformed and must never be normalized to an empty list.
        vulnerabilities = res.get("Vulnerabilities", [])
        if not isinstance(vulnerabilities, list):
            failures.append(f"INVALID_VULNERABILITIES_FIELD:{label}")
            continue
        for v in vulnerabilities:
            if not isinstance(v, dict):
                failures.append(f"INVALID_VULN_ITEM:{label}")
                continue
            vid = v.get("VulnerabilityID")
            pkg = v.get("PkgName")
            ver = v.get("InstalledVersion")
            sev = v.get("Severity")
            purl_str = (v.get("PkgIdentifier") or {}).get("PURL")
            if not all(isinstance(x, str) and x for x in (vid, pkg, ver, sev, purl_str)):
                failures.append(f"MISSING_VULN_IDENTITY_FIELD:{label}:{vid}:{pkg}")
                continue
            pf = parse_purl(purl_str)
            if not pf["valid"]:
                failures.append(f"INVALID_PURL:{label}:{purl_str}")
                continue
            epoch = pf["epoch"]
            if epoch is None and ":" in ver and ver.split(":", 1)[0].isdigit():
                epoch = ver.split(":", 1)[0]
            key = (vid, pkg, ver, epoch, pf["arch"], pf["distro"], sev, purl_str)
            if key in seen:
                failures.append(f"DUPLICATE_FINDING_KEY:{label}:{vid}:{pkg}")
            seen.add(key)
    return seen


if not SHA256_REF_RE.match(exp_image_id):
    failures.append(f"INVALID_EXPECTED_IMAGE_ID:{exp_image_id}")

try:
    exp_diff_ids = json.loads(exp_diff_ids_raw)
    if not isinstance(exp_diff_ids, list) or not exp_diff_ids or not all(isinstance(d, str) and SHA256_REF_RE.match(d) for d in exp_diff_ids):
        failures.append("INVALID_EXPECTED_DIFF_IDS")
        exp_diff_ids = []
except json.JSONDecodeError:
    failures.append("MALFORMED_EXPECTED_DIFF_IDS_JSON")
    exp_diff_ids = []

img_obj, img_sha = load_json(img_json_p, "trivy_image.json")
cdx_obj, cdx_sha = load_json(cdx_json_p, "trivy_native.cdx.json")
sbom_obj, sbom_sha = load_json(sbom_json_p, "trivy_native_sbom.json")

img_set: set[tuple] = set()
sbom_set: set[tuple] = set()

if img_obj is not None:
    if img_obj.get("SchemaVersion") != 2 or img_obj.get("ArtifactType") != "container_image":
        failures.append(f"INVALID_IMAGE_SCHEMA:{img_obj.get('SchemaVersion')}:{img_obj.get('ArtifactType')}")
    imeta = img_obj.get("Metadata") or {}
    if imeta.get("ImageID") != exp_image_id:
        failures.append(f"IMAGE_ID_MISMATCH_IN_IMAGE_SCAN:{imeta.get('ImageID')}!={exp_image_id}")
    if imeta.get("DiffIDs") != exp_diff_ids:
        failures.append("DIFF_IDS_MISMATCH_IN_IMAGE_SCAN")
    img_set = extract_identity_set(img_obj, "trivy_image.json")

if cdx_obj is not None:
    if cdx_obj.get("bomFormat") != "CycloneDX" or not isinstance(cdx_obj.get("components"), list):
        failures.append("INVALID_CDX_SCHEMA")
    props = ((cdx_obj.get("metadata") or {}).get("component") or {}).get("properties") or []
    cdx_img_ids = [p.get("value") for p in props if isinstance(p, dict) and p.get("name") == "aquasecurity:trivy:ImageID"]
    cdx_diff_ids = [p.get("value") for p in props if isinstance(p, dict) and p.get("name") == "aquasecurity:trivy:DiffID"]
    if cdx_img_ids != [exp_image_id]:
        failures.append(f"IMAGE_ID_MISMATCH_IN_TRIVY_CDX:{cdx_img_ids}")
    # Trivy 0.76.2 CycloneDX serializes properties sorted by (name, value).
    # Compare the canonical list, preserving multiplicity; keep Docker order for image scan.
    if cdx_diff_ids != sorted(exp_diff_ids):
        failures.append("DIFF_IDS_MISMATCH_IN_TRIVY_CDX")

if sbom_obj is not None:
    if sbom_obj.get("SchemaVersion") != 2 or sbom_obj.get("ArtifactType") != "cyclonedx":
        failures.append(f"INVALID_SBOM_SCAN_SCHEMA:{sbom_obj.get('SchemaVersion')}:{sbom_obj.get('ArtifactType')}")
    smeta = sbom_obj.get("Metadata") or {}
    if smeta.get("ImageID") != exp_image_id:
        failures.append(f"IMAGE_ID_MISMATCH_IN_SBOM_SCAN:{smeta.get('ImageID')}!={exp_image_id}")
    # SBOM scan round-trips the sorted CycloneDX properties, not layer order.
    if smeta.get("DiffIDs") != sorted(exp_diff_ids):
        failures.append("DIFF_IDS_MISMATCH_IN_SBOM_SCAN")
    sbom_set = extract_identity_set(sbom_obj, "trivy_native_sbom.json")

only_in_image = sorted([list(x) for x in (img_set - sbom_set)])
only_in_sbom = sorted([list(x) for x in (sbom_set - img_set)])
if only_in_image or only_in_sbom:
    failures.append(f"FINDING_SET_MISMATCH:only_in_image={len(only_in_image)},only_in_sbom={len(only_in_sbom)}")

report_out = {
    "schema": "m4-sbom-parity-report-v1",
    "status": "PASS" if not failures else "FAIL",
    "vex_applied": False,
    "expected_image_id": exp_image_id,
    "expected_diff_ids": exp_diff_ids,
    "input_sha256": {
        "trivy_image.json": img_sha,
        "trivy_native.cdx.json": cdx_sha,
        "trivy_native_sbom.json": sbom_sha,
    },
    "image_finding_count": len(img_set),
    "trivy_native_sbom_finding_count": len(sbom_set),
    "only_in_image": only_in_image,
    "only_in_sbom": only_in_sbom,
    "failures": failures,
}
out_report_p.write_text(json.dumps(report_out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
sys.exit(0 if not failures else 1)
PY_SBOM_PARITY
SBOM_PARITY_RC=$?

# 7. Merged container rootfs inventory via `docker create` + `docker export` (true merged OverlayFS semantics:
#    resolves multi-layer overrides, OCI whiteouts, opaque dirs, symlinks, hardlinks, and setid bits without executing container binaries)
ROOTFS_INVENTORY_RC=0
if docker create --name "${EXPORT_CONTAINER}" "${EXPECTED_IMAGE_ID}" >/dev/null 2>&1; then
  # Keep fd 0 for the tar stream; the Python program is supplied on fd 3.
  docker export "${EXPORT_CONTAINER}" | python3 /dev/fd/3 \
    "${EXPECTED_IMAGE_ID}" \
    "${EXPECTED_DIFF_IDS_JSON}" \
    "${EVIDENCE_DIR}/rootfs_inventory_summary.json" \
    "${EVIDENCE_DIR}/rootfs_inventory_sha256sums.txt" 3<<'PY_MERGED_ROOTFS_INVENTORY'
import hashlib
import json
import pathlib
import re
import sys
import tarfile

image_id = sys.argv[1].strip()
diff_ids = json.loads(sys.argv[2])
summary_p = pathlib.Path(sys.argv[3])
manifest_p = pathlib.Path(sys.argv[4])

SHA256_REF_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
if not SHA256_REF_RE.match(image_id) or not isinstance(diff_ids, list) or not diff_ids:
    sys.exit("ERROR: Invalid image_id or diff_ids for merged rootfs inventory")

regular_files: dict[str, tuple[str, int, int]] = {}
hardlinks: dict[str, str] = {}
symlinks: dict[str, str] = {}
special_files: dict[str, str] = {}
setid_regular: list[str] = []
whiteout_leaks: list[str] = []
dir_count = 0
total_reg_bytes = 0

def norm_tar_path(name: str) -> str:
    while name.startswith("./"):
        name = name[2:]
    return name.lstrip("/")


with tarfile.open(fileobj=sys.stdin.buffer, mode="r|*") as tf:
    for m in tf:
        norm = norm_tar_path(m.name)
        if not norm:
            continue
        base = norm.rsplit("/", 1)[-1]
        if base.startswith(".wh."):
            whiteout_leaks.append(norm)
            continue
        if m.isdir():
            dir_count += 1
        elif m.isfile():
            fobj = tf.extractfile(m)
            if fobj is None:
                sys.exit(f"ERROR: Could not stream regular file {norm}")
            h = hashlib.sha256()
            sz = 0
            while True:
                chunk = fobj.read(65536)
                if not chunk:
                    break
                h.update(chunk)
                sz += len(chunk)
            regular_files[norm] = (h.hexdigest(), m.mode & 0o7777, sz)
            total_reg_bytes += sz
            if (m.mode & 0o6000) != 0:
                setid_regular.append(norm)
        elif m.islnk():
            hardlinks[norm] = norm_tar_path(m.linkname)
        elif m.issym():
            symlinks[norm] = m.linkname
        else:
            kind = "fifo" if m.isfifo() else "chr" if m.ischr() else "blk" if m.isblk() else f"other:{m.type!r}"
            special_files[norm] = kind

if whiteout_leaks:
    sys.exit(f"ERROR: Unresolved whiteout entries present in merged export: {whiteout_leaks[:5]}")
if not regular_files:
    sys.exit("ERROR: Empty merged rootfs export (0 regular files)")

manifest_lines: list[str] = []
for p, (sha, mode, sz) in sorted(regular_files.items()):
    manifest_lines.append(f"R {sha} {mode:04o} {sz} {p}\n")
unresolved_hardlinks: list[str] = []
for p, tgt in sorted(hardlinks.items()):
    if tgt not in regular_files:
        unresolved_hardlinks.append(f"{p}->{tgt}")
    else:
        manifest_lines.append(f"H {regular_files[tgt][0]} {p} -> {tgt}\n")
for p, tgt in sorted(symlinks.items()):
    manifest_lines.append(f"L {p} -> {tgt}\n")
for p, kind in sorted(special_files.items()):
    manifest_lines.append(f"S {kind} {p}\n")

if unresolved_hardlinks:
    sys.exit(f"ERROR: Unresolved hardlink targets in merged export: {unresolved_hardlinks[:5]}")

manifest_bytes = "".join(manifest_lines).encode("utf-8")
manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
manifest_p.write_bytes(manifest_bytes)

summary = {
    "binding_mode": "FULL_ARTIFACT_CONTENT_BINDING_V1",
    "source": "docker_export_merged_container_rootfs",
    "image_config_id": image_id,
    "diff_ids": diff_ids,
    "full_rootfs_file_count": len(regular_files),
    "hardlink_count": len(hardlinks),
    "symlink_count": len(symlinks),
    "directory_count": dir_count,
    "special_file_count": len(special_files),
    "total_regular_bytes": total_reg_bytes,
    "setid_regular_files_count": len(setid_regular),
    "setid_regular_files": sorted(setid_regular),
    "full_rootfs_manifest_sha256": manifest_sha,
    "full_rootfs_manifest_bytes": len(manifest_bytes),
}
summary_p.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
if setid_regular:
    sys.exit(f"ERROR: Unexpected setuid/setgid regular files in merged rootfs: {setid_regular[:5]}")
PY_MERGED_ROOTFS_INVENTORY
  ROOTFS_INVENTORY_RC=$?
  docker rm -f "${EXPORT_CONTAINER}" >/dev/null 2>&1 || ROOTFS_INVENTORY_RC=1
else
  ROOTFS_INVENTORY_RC=1
fi

# 8. Secret scan gate (preserved unchanged)
SECRET_REPORT="$(mktemp)"
trivy image --cache-dir "${TRIVY_CACHE}" --image-src docker --scanners secret \
  --format json --exit-code 1 --output "${SECRET_REPORT}" "${IMAGE_TAG}" >/dev/null 2>&1
SECRET_GATE_RC=$?
rm -f "${SECRET_REPORT}"
SECRET_REPORT=""
set -e

{
  echo "IMAGE_TAG=${IMAGE_TAG}"
  echo "IMAGE_CONFIG_ID=${EXPECTED_IMAGE_ID}"
  echo "SYFT_SPDX=${EVIDENCE_DIR}/sbom.spdx.json"
  echo "SYFT_CDX=${EVIDENCE_DIR}/sbom.cdx.json"
  echo "SYFT_SBOM_GATE_SCOPE=LOWER_BOUND"
  echo "TRIVY_NATIVE_CDX=${EVIDENCE_DIR}/trivy_native.cdx.json"
  echo "TRIVY_TABLE_RC=${TABLE_RC}"
  echo "TRIVY_IMAGE_GATE_RC=${IMAGE_GATE_RC}"
  echo "TRIVY_SBOM_GATE_RC=${SBOM_GATE_RC}"
  echo "TRIVY_CDX_GEN_RC=${TRIVY_CDX_GEN_RC}"
  echo "TRIVY_NATIVE_SBOM_RC=${TRIVY_NATIVE_SBOM_RC}"
  echo "TRIVY_META_RC=${TRIVY_META_RC}"
  echo "SBOM_PARITY_RC=${SBOM_PARITY_RC}"
  echo "ROOTFS_INVENTORY_RC=${ROOTFS_INVENTORY_RC}"
  echo "TRIVY_SECRET_GATE_RC=${SECRET_GATE_RC}"
  echo "VEX_APPLIED=0"
  echo "NATIVE_AUDIT_LIMIT=Scanner coverage is not proof of all CVEs in source-built or bundled libraries; review inventory/provenance."
  echo "OPEN_NOTE=pypdfium2 wheel native version.json hash=null; source ancestry does not prove binary-to-commit identity"
} > "${EVIDENCE_DIR}/audit_gate_status.txt"

cat "${EVIDENCE_DIR}/audit_gate_status.txt"

if [ "${TABLE_RC}" -ne 0 ] \
  || [ "${IMAGE_GATE_RC}" -ne 0 ] \
  || [ "${SBOM_GATE_RC}" -ne 0 ] \
  || [ "${TRIVY_CDX_GEN_RC}" -ne 0 ] \
  || [ "${TRIVY_NATIVE_SBOM_RC}" -ne 0 ] \
  || [ "${TRIVY_META_RC}" -ne 0 ] \
  || [ "${SBOM_PARITY_RC}" -ne 0 ] \
  || [ "${ROOTFS_INVENTORY_RC}" -ne 0 ] \
  || [ "${SECRET_GATE_RC}" -ne 0 ]; then
  echo "ERROR: Trivy security/SBOM/parity/rootfs gate failed (table=${TABLE_RC}, image=${IMAGE_GATE_RC}, syft_sbom=${SBOM_GATE_RC}, trivy_cdx=${TRIVY_CDX_GEN_RC}, trivy_sbom=${TRIVY_NATIVE_SBOM_RC}, db_identity=${TRIVY_META_RC}, parity=${SBOM_PARITY_RC}, rootfs=${ROOTFS_INVENTORY_RC}, secret=${SECRET_GATE_RC})" >&2
  exit 1
fi
