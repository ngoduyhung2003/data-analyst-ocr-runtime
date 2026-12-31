#!/usr/bin/env python3
"""Fail-closed M4 VEX & SBOM Parity Audit Guard (TEST_ONLY / OFFLINE VERIFICATION).

Enforces:
  G1. Exact pinned Trivy tool version (0.76.2).
  G2. Complete artifact content binding (ImageID, DiffIDs, full rootfs manifest SHA-256,
      and per-package hash manifest SHA-256 — explicitly rejects SPDX-only/partial binding
      or any artifact content mutation even when dpkg package identity is unchanged).
  G3. Strict OpenVEX PURL linting (mandatory @version, arch, distro, and epoch when applicable;
      rejects extra statements, missing statements, and wrong version/epoch/arch/distro).
  G4. Post-scan conservation & exact suppression set equality (suppressed_set == expected_set;
      active_set | suppressed_set == baseline_no_vex_set; zero extra or missing suppressions).
  G5. Optional full-set SBOM parity check between image scan and Trivy-native CycloneDX scan.
"""
import argparse
import hashlib
import json
import pathlib
import re
import sys
from urllib.parse import parse_qsl, unquote

HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
SHA256_REF_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def parse_deb_purl(purl_str: str) -> dict:
    if not isinstance(purl_str, str) or not purl_str.startswith("pkg:deb/debian/"):
        return {"valid": False, "error": f"Non-Debian PURL: {purl_str}"}
    base, _, query = purl_str.partition("?")
    pairs = parse_qsl(query, keep_blank_values=True)
    if len(dict(pairs)) != len(pairs):
        return {"valid": False, "error": f"Duplicate qualifier in PURL: {purl_str}"}
    qs = dict(pairs)
    rest = base[len("pkg:deb/debian/") :]
    if "@" not in rest:
        return {"valid": False, "error": f"Missing @version in PURL: {purl_str}", "name": unquote(rest), "version": "", "qualifiers": qs}
    name_enc, ver_enc = rest.split("@", 1)
    name = unquote(name_enc)
    ver_raw = unquote(ver_enc)
    if not name or not ver_raw:
        return {"valid": False, "error": f"Empty name or version in PURL: {purl_str}"}
    epoch = qs.get("epoch")
    ver_no_epoch = ver_raw
    if ":" in ver_raw and ver_raw.split(":", 1)[0].isdigit():
        ep_in_ver, ver_no_epoch = ver_raw.split(":", 1)
        if epoch is None:
            epoch = ep_in_ver
        elif epoch != ep_in_ver:
            return {"valid": False, "error": f"Conflicting epoch in version vs qualifier: {purl_str}"}
    full_deb_ver = f"{epoch}:{ver_no_epoch}" if epoch is not None else ver_no_epoch
    return {
        "valid": True,
        "purl": purl_str,
        "name": name,
        "version_raw": ver_raw,
        "version_no_epoch": ver_no_epoch,
        "full_deb_version": full_deb_ver,
        "epoch": epoch,
        "arch": qs.get("arch"),
        "distro": qs.get("distro"),
        "upstream": qs.get("upstream"),
        "qualifiers": qs,
    }


def extract_vuln_tuples(report: dict, field: str = "Vulnerabilities") -> set[tuple]:
    out = set()
    for res in report.get("Results", []):
        if field == "Vulnerabilities":
            for v in res.get("Vulnerabilities", []) or []:
                purl_str = (v.get("PkgIdentifier") or {}).get("PURL") or ""
                pf = parse_deb_purl(purl_str)
                inst_ver = v.get("InstalledVersion", "")
                epoch = pf.get("epoch") if pf.get("valid") else None
                if epoch is None and ":" in inst_ver and inst_ver.split(":", 1)[0].isdigit():
                    epoch = inst_ver.split(":", 1)[0]
                out.add((
                    v["VulnerabilityID"],
                    v["PkgName"],
                    inst_ver,
                    epoch,
                    pf.get("arch"),
                    pf.get("distro"),
                    v["Severity"],
                    purl_str,
                ))
        else:
            for m in (res.get("ExperimentalModifiedFindings") or res.get("ModifiedFindings") or []):
                v = m.get("Finding", {})
                purl_str = (v.get("PkgIdentifier") or {}).get("PURL") or ""
                pf = parse_deb_purl(purl_str)
                inst_ver = v.get("InstalledVersion", "")
                epoch = pf.get("epoch") if pf.get("valid") else None
                if epoch is None and ":" in inst_ver and inst_ver.split(":", 1)[0].isdigit():
                    epoch = inst_ver.split(":", 1)[0]
                out.add((
                    v["VulnerabilityID"],
                    v["PkgName"],
                    inst_ver,
                    epoch,
                    pf.get("arch"),
                    pf.get("distro"),
                    v["Severity"],
                    purl_str,
                ))
    return out


def verify_guard(
    trivy_version: str,
    expected_policy: dict,
    observed_binding: dict | None,
    vex_doc: dict,
    baseline_report: dict | None,
    with_vex_report: dict | None,
    parity_other_baseline: dict | None = None,
) -> dict:
    failures: list[str] = []

    # G1: Exact Trivy tool version
    req_ver = expected_policy.get("required_trivy_version", "0.76.2")
    if trivy_version.strip() != req_ver:
        failures.append(f"G1_TOOL_VERSION_MISMATCH: observed={trivy_version!r}, expected={req_ver!r}")

    # G2: Complete artifact content binding (rejects SPDX-only / missing / corrupted / mutated rootfs)
    exp_bind = expected_policy.get("expected_artifact_binding") or {}
    if not isinstance(observed_binding, dict):
        failures.append("G2_MISSING_OBSERVED_ARTIFACT_BINDING")
    else:
        if observed_binding.get("binding_mode") != "FULL_ARTIFACT_CONTENT_BINDING_V1":
            failures.append(
                f"G2_INSUFFICIENT_BINDING_MODE: observed={observed_binding.get('binding_mode')!r} "
                "(SPDX-only or partial inventory is insufficient to claim artifact content binding)"
            )
        for req_k, pat in [
            ("image_config_id", SHA256_REF_RE),
            ("full_rootfs_manifest_sha256", HEX64_RE),
            ("package_file_hashes_sha256", HEX64_RE),
        ]:
            ov = observed_binding.get(req_k)
            ev = exp_bind.get(req_k)
            if not isinstance(ov, str) or not pat.match(ov):
                failures.append(f"G2_INVALID_OR_MISSING_HASH_FIELD: {req_k}")
            elif ov != ev:
                failures.append(f"G2_ARTIFACT_CONTENT_MISMATCH: {req_k} observed={ov} != expected={ev}")
        obs_diffs = observed_binding.get("diff_ids")
        exp_diffs = exp_bind.get("diff_ids")
        if not isinstance(obs_diffs, list) or not obs_diffs or not all(isinstance(d, str) and SHA256_REF_RE.match(d) for d in obs_diffs):
            failures.append("G2_INVALID_OR_MISSING_DIFF_IDS")
        elif obs_diffs != exp_diffs:
            failures.append(f"G2_LAYER_DIFF_IDS_MISMATCH: observed={obs_diffs} != expected={exp_diffs}")
        # Verify reported baseline/with_vex metadata matches observed artifact binding when container_image
        for rep_name, rep in [("baseline_no_vex", baseline_report), ("with_vex", with_vex_report)]:
            if not isinstance(rep, dict):
                failures.append(f"G2_MISSING_REPORT: {rep_name}")
                continue
            meta = rep.get("Metadata") or {}
            if rep.get("ArtifactType") == "container_image":
                if meta.get("ImageID") != exp_bind.get("image_config_id"):
                    failures.append(f"G2_REPORT_IMAGE_ID_MISMATCH ({rep_name}): {meta.get('ImageID')} != {exp_bind.get('image_config_id')}")
                if meta.get("DiffIDs") != exp_bind.get("diff_ids"):
                    failures.append(f"G2_REPORT_DIFF_IDS_MISMATCH ({rep_name})")

    # G3: Strict OpenVEX PURL & statement linter
    expected_entries = expected_policy.get("expected_entries") or []
    expected_by_key = {
        (e["cve"], e["package"]): e for e in expected_entries
    }
    expected_tuples = {
        (e["cve"], e["package"], e["installed_version"], e["epoch"], e["arch"], e["distro"], e["severity"], e["image_purl"])
        for e in expected_entries
    }

    stmts = vex_doc.get("statements") if isinstance(vex_doc, dict) else None
    if not isinstance(stmts, list) or not stmts:
        failures.append("G3_EMPTY_OR_INVALID_VEX_STATEMENTS")
        stmts = []

    seen_stmt_keys = set()
    for idx, st in enumerate(stmts):
        cve = ((st.get("vulnerability") or {}).get("name") or "").strip()
        status = st.get("status")
        just = st.get("justification")
        prods = st.get("products") or []
        if status != "not_affected" or just != "vulnerable_code_not_present":
            failures.append(f"G3_INVALID_STATUS_OR_JUSTIFICATION stmt[{idx}]: status={status}, justification={just}")
        if not prods:
            failures.append(f"G3_EMPTY_PRODUCTS stmt[{idx}]")
            continue
        stmt_pkg = None
        for p_obj in prods:
            pid = p_obj.get("@id", "")
            parsed = parse_deb_purl(pid)
            if not parsed["valid"]:
                failures.append(f"G3_INVALID_PURL stmt[{idx}]: {parsed.get('error')}")
                continue
            if not parsed["arch"]:
                failures.append(f"G3_MISSING_MANDATORY_QUALIFIER_ARCH stmt[{idx}]: {pid}")
            if not parsed["distro"]:
                failures.append(f"G3_MISSING_MANDATORY_QUALIFIER_DISTRO stmt[{idx}]: {pid}")
            stmt_pkg = parsed["name"]
            key = (cve, stmt_pkg)
            if key not in expected_by_key:
                failures.append(f"G3_UNAPPROVED_EXTRA_STATEMENT stmt[{idx}]: {key}")
                continue
            exp_e = expected_by_key[key]
            # Mandatory epoch check: if expected entry has an epoch, PURL MUST explicitly carry it!
            if exp_e["epoch"] is not None:
                if parsed["epoch"] is None:
                    failures.append(f"G3_MISSING_MANDATORY_EPOCH stmt[{idx}]: {pid}")
                elif parsed["epoch"] != exp_e["epoch"]:
                    failures.append(f"G3_WRONG_EPOCH stmt[{idx}]: observed={parsed['epoch']} != expected={exp_e['epoch']}")
            elif parsed["epoch"] is not None:
                failures.append(f"G3_UNEXPECTED_EPOCH stmt[{idx}]: {pid}")
            if parsed["full_deb_version"] != exp_e["installed_version"]:
                failures.append(
                    f"G3_WRONG_VERSION stmt[{idx}]: observed={parsed['full_deb_version']} != expected={exp_e['installed_version']}"
                )
            if parsed["arch"] != exp_e["arch"]:
                failures.append(f"G3_WRONG_ARCH stmt[{idx}]: observed={parsed['arch']} != expected={exp_e['arch']}")
            if parsed["distro"] != exp_e["distro"]:
                failures.append(f"G3_WRONG_DISTRO stmt[{idx}]: observed={parsed['distro']} != expected={exp_e['distro']}")
        if stmt_pkg is not None:
            key = (cve, stmt_pkg)
            if key in seen_stmt_keys:
                failures.append(f"G3_DUPLICATE_STATEMENT: {key}")
            seen_stmt_keys.add(key)

    missing_stmts = sorted(set(expected_by_key.keys()) - seen_stmt_keys)
    extra_stmts = sorted(seen_stmt_keys - set(expected_by_key.keys()))
    if missing_stmts:
        failures.append(f"G3_MISSING_EXPECTED_STATEMENTS: count={len(missing_stmts)} sample={missing_stmts[:3]}")
    if extra_stmts:
        failures.append(f"G3_EXTRA_UNAPPROVED_STATEMENTS: count={len(extra_stmts)} sample={extra_stmts[:3]}")

    # G4: Conservation & exact suppression set check
    baseline_set = set()
    active_set = set()
    suppressed_set = set()
    if isinstance(baseline_report, dict) and isinstance(with_vex_report, dict):
        baseline_set = extract_vuln_tuples(baseline_report, "Vulnerabilities")
        active_set = extract_vuln_tuples(with_vex_report, "Vulnerabilities")
        suppressed_set = extract_vuln_tuples(with_vex_report, "ExperimentalModifiedFindings")

        if (active_set | suppressed_set) != baseline_set:
            failures.append(
                f"G4_CONSERVATION_VIOLATION: |active U suppressed|={len(active_set | suppressed_set)} != |baseline|={len(baseline_set)}"
            )
        if active_set & suppressed_set:
            failures.append(f"G4_OVERLAP_ACTIVE_AND_SUPPRESSED: count={len(active_set & suppressed_set)}")

        extra_sup = sorted(suppressed_set - expected_tuples)
        missing_sup = sorted(expected_tuples - suppressed_set)
        if extra_sup:
            failures.append(f"G4_EXTRA_UNAPPROVED_SUPPRESSION: count={len(extra_sup)} sample={[(x[0], x[1]) for x in extra_sup[:3]]}")
        if missing_sup:
            failures.append(f"G4_MISSING_EXPECTED_SUPPRESSION: count={len(missing_sup)} sample={[(x[0], x[1]) for x in missing_sup[:3]]}")

    # G5: Optional cross-path SBOM parity verification
    if isinstance(parity_other_baseline, dict) and isinstance(baseline_report, dict):
        other_set = extract_vuln_tuples(parity_other_baseline, "Vulnerabilities")
        if other_set != baseline_set:
            failures.append(
                f"G5_SBOM_PARITY_MISMATCH: only_primary={len(baseline_set - other_set)}, only_other={len(other_set - baseline_set)}"
            )

    return {
        "guard_verdict": "PASS" if not failures else "FAIL",
        "failure_count": len(failures),
        "failures": failures,
        "counts": {
            "baseline_no_vex": len(baseline_set),
            "active_with_vex": len(active_set),
            "suppressed_with_vex": len(suppressed_set),
            "expected_suppressed": len(expected_tuples),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Fail-closed M4 VEX & SBOM Parity Guard")
    ap.add_argument("--trivy-version", required=True)
    ap.add_argument("--expected-policy", required=True, type=pathlib.Path)
    ap.add_argument("--observed-binding", type=pathlib.Path)
    ap.add_argument("--vex-file", required=True, type=pathlib.Path)
    ap.add_argument("--baseline-no-vex", type=pathlib.Path)
    ap.add_argument("--with-vex", type=pathlib.Path)
    ap.add_argument("--parity-other-baseline", type=pathlib.Path)
    args = ap.parse_args()

    exp_pol = json.loads(args.expected_policy.read_text("utf-8"))
    obs_bind = json.loads(args.observed_binding.read_text("utf-8")) if args.observed_binding and args.observed_binding.exists() else None
    vex_doc = json.loads(args.vex_file.read_text("utf-8"))
    base_rep = json.loads(args.baseline_no_vex.read_text("utf-8")) if args.baseline_no_vex and args.baseline_no_vex.exists() else None
    vex_rep = json.loads(args.with_vex.read_text("utf-8")) if args.with_vex and args.with_vex.exists() else None
    other_rep = json.loads(args.parity_other_baseline.read_text("utf-8")) if args.parity_other_baseline and args.parity_other_baseline.exists() else None

    res = verify_guard(args.trivy_version, exp_pol, obs_bind, vex_doc, base_rep, vex_rep, other_rep)
    print(json.dumps(res, indent=2))
    return 0 if res["guard_verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
