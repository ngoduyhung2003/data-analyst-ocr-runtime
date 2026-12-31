#!/usr/bin/env python3
"""Reproducible offline test runner for M4 Audit Guard & SBOM Parity (Trivy 0.76.2).

Executes:
  - 2 Positive controls (image scan + Trivy-native CycloneDX SBOM scan with TEST_ONLY 34-candidate VEX)
  - 14 Negative controls covering all required fail-closed boundaries:
      extra unmatched statement, extra suppression (libtiff6/52490), missing statement/suppression,
      stripped epoch, stripped arch, stripped distro, stripped @version, wrong version, wrong epoch,
      wrong arch, mutated artifact content with identical dpkg package identity, SPDX-only incomplete
      binding, corrupted hash evidence, and wrong Trivy tool version.
"""
import copy
import hashlib
import io
import json
import pathlib
import subprocess
import sys
import tarfile

ws = pathlib.Path(r"d:\AI-SYSTEM\DATA_ANALYST_Antigravity_Onboarding\DATA_ANALYST_Antigravity")
scratch = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch")

out_root = ws / "B/m4_audit_guard_sbom_parity"
raw_dir = out_root / "raw_outputs"
fix_dir = out_root / "fixtures"
logs_dir = out_root / "logs"
for d in (raw_dir, fix_dir, logs_dir):
    d.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(out_root / "scripts"))
from m4_vex_guard import extract_vuln_tuples, parse_deb_purl, verify_guard

trivy_exe = scratch / "tools/trivy_0.76.2/trivy.exe"
cache_dir = scratch / "tools/trivy_cache"
local_tar = scratch / "m4_work/trivy_tests/synthetic_local_image.tar"
dossier_path = ws / "B/m4_binary_matcher_verification/dossier/candidates_38_verification.json"
attr_path = scratch / "m4_inputs/m4_applicability_r1/package_file_attribution.json"

trivy_ver_out = subprocess.check_output([str(trivy_exe), "--version"], text=True).strip()
trivy_version = next(ln.split(":", 1)[1].strip() for ln in trivy_ver_out.splitlines() if ln.startswith("Version:"))
assert trivy_version == "0.76.2"


def compute_artifact_binding(tar_path: pathlib.Path, spdx_attr: dict, target_pkgs: set[str]) -> dict:
    """Compute FULL_ARTIFACT_CONTENT_BINDING_V1 over the entire image tar (ImageID, DiffIDs, ALL rootfs files, plus per-pkg SPDX hashes)."""
    with tarfile.open(tar_path, "r") as outer:
        manifest = json.loads(outer.extractfile("manifest.json").read().decode("utf-8"))[0]
        cfg_bytes = outer.extractfile(manifest["Config"]).read()
        cfg_sha = "sha256:" + hashlib.sha256(cfg_bytes).hexdigest()
        cfg_obj = json.loads(cfg_bytes.decode("utf-8"))
        diff_ids = cfg_obj["rootfs"]["diff_ids"]
        rootfs_entries = {}
        for layer_name in manifest["Layers"]:
            l_bytes = outer.extractfile(layer_name).read()
            assert "sha256:" + hashlib.sha256(l_bytes).hexdigest() in diff_ids
            with tarfile.open(fileobj=io.BytesIO(l_bytes), mode="r:") as lt:
                for m in lt.getmembers():
                    if m.isfile():
                        fbytes = lt.extractfile(m).read()
                        rootfs_entries[m.name.lstrip("./")] = hashlib.sha256(fbytes).hexdigest()

    rootfs_manifest = "".join(f"{h}  {p}\n" for p, h in sorted(rootfs_entries.items())).encode("utf-8")
    pkg_lines = []
    for pkg in sorted(target_pkgs):
        for f in sorted(spdx_attr[pkg]["owned_files"], key=lambda x: x["path"]):
            pkg_lines.append(f"{f['sha256']}  {pkg}:{f['path']}\n")
    pkg_manifest = "".join(pkg_lines).encode("utf-8")

    return {
        "binding_mode": "FULL_ARTIFACT_CONTENT_BINDING_V1",
        "image_config_id": cfg_sha,
        "diff_ids": diff_ids,
        "full_rootfs_file_count": len(rootfs_entries),
        "full_rootfs_manifest_sha256": hashlib.sha256(rootfs_manifest).hexdigest(),
        "package_file_hashes_sha256": hashlib.sha256(pkg_manifest).hexdigest(),
    }


def build_mutated_content_same_dpkg_tar(src_tar: pathlib.Path, dst_tar: pathlib.Path) -> pathlib.Path:
    """Create a synthetic image with IDENTICAL /var/lib/dpkg/status & /etc/os-release (same 100 packages, same 55 CVEs)
    but 1 extra untracked file /usr/local/bin/untracked_probe outside dpkg/SPDX."""
    with tarfile.open(src_tar, "r") as outer:
        manifest = json.loads(outer.extractfile("manifest.json").read().decode("utf-8"))[0]
        orig_layer = outer.extractfile(manifest["Layers"][0]).read()

    new_layer_buf = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(orig_layer), mode="r:") as lt_in, tarfile.open(fileobj=new_layer_buf, mode="w") as lt_out:
        for m in lt_in.getmembers():
            lt_out.addfile(m, lt_in.extractfile(m) if m.isfile() else None)
        extra_bytes = b"UNTRACKED_BINARY_CONTENT_OUTSIDE_DPKG_NEGATIVE_CONTROL\n"
        ti = tarfile.TarInfo("usr/local/bin/untracked_probe")
        ti.size = len(extra_bytes)
        ti.mode = 0o755
        lt_out.addfile(ti, io.BytesIO(extra_bytes))

    new_layer_raw = new_layer_buf.getvalue()
    new_diff_id = "sha256:" + hashlib.sha256(new_layer_raw).hexdigest()
    new_cfg = {
        "architecture": "amd64",
        "os": "linux",
        "config": {"User": "10001"},
        "rootfs": {"type": "layers", "diff_ids": [new_diff_id]},
        "history": [{"created": "2026-12-04T11:55:00Z", "created_by": "negative-control-mutated-content"}],
    }
    new_cfg_bytes = json.dumps(new_cfg, separators=(",", ":")).encode("utf-8")
    new_cfg_sha = hashlib.sha256(new_cfg_bytes).hexdigest()
    new_manifest = [{"Config": f"{new_cfg_sha}.json", "RepoTags": ["ocr-sandbox:ci-candidate"], "Layers": ["layer.tar"]}]
    new_manifest_bytes = json.dumps(new_manifest).encode("utf-8")

    with tarfile.open(dst_tar, "w") as out_t:
        for name, payload in [
            (f"{new_cfg_sha}.json", new_cfg_bytes),
            ("layer.tar", new_layer_raw),
            ("manifest.json", new_manifest_bytes),
        ]:
            ti = tarfile.TarInfo(name)
            ti.size = len(payload)
            ti.mode = 0o644
            out_t.addfile(ti, io.BytesIO(payload))
    return dst_tar


def run_trivy(mode: str, target: pathlib.Path, vex_path: pathlib.Path | None, out_json: pathlib.Path) -> dict:
    cmd = [
        str(trivy_exe),
        mode,
        "--cache-dir",
        str(cache_dir),
        "--skip-db-update",
        "--offline-scan",
        "--show-suppressed",
        "--severity",
        "HIGH,CRITICAL",
        "--format",
        "json",
        "--output",
        str(out_json),
    ]
    if mode == "image":
        cmd.extend(["--pkg-types", "os", "--scanners", "vuln", "--input", str(target)])
    else:
        cmd.append(str(target))
    if vex_path is not None:
        cmd.extend(["--vex", str(vex_path)])
    subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
    return json.loads(out_json.read_text("utf-8"))


def write_vex(path: pathlib.Path, doc: dict) -> pathlib.Path:
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return path


# 1. Build TEST_ONLY 34-candidate OpenVEX fixture (Claude's 34 conditional candidates: 35 minus libtiff6/CVE-2026-52490)
dossier = json.loads(dossier_path.read_text("utf-8"))
attr = json.loads(attr_path.read_text("utf-8"))

cand_34 = [
    c
    for c in dossier["candidates"]
    if c["eligible_for_vex_not_affected"] and not (c["package"] == "libtiff6" and c["cve"] == "CVE-2026-52490")
]
assert len(cand_34) == 34, f"Expected 34 conditional candidates, got {len(cand_34)}"
assert not any(c["package"] == "libtiff6" and c["cve"] == "CVE-2026-52490" for c in cand_34)

expected_entries_34 = []
vex_34_statements = []
for c in cand_34:
    pf = parse_deb_purl(c["image_purl"])
    expected_entries_34.append({
        "cve": c["cve"],
        "package": c["package"],
        "installed_version": c["installed_version"],
        "epoch": pf["epoch"],
        "arch": c["architecture"],
        "distro": pf["distro"],
        "severity": "HIGH",
        "image_purl": c["image_purl"],
        "sbom_purl": c["sbom_purl"],
    })
    prods = [{"@id": c["image_purl"]}] if c["image_purl"] == c["sbom_purl"] else [{"@id": c["image_purl"]}, {"@id": c["sbom_purl"]}]
    vex_34_statements.append({
        "vulnerability": {"name": c["cve"]},
        "products": prods,
        "status": "not_affected",
        "justification": "vulnerable_code_not_present",
        "impact_statement": "TEST_ONLY_NOT_APPROVED_VEX: Offline guard verification fixture only.",
    })

vex_34_doc = {
    "@context": "https://openvex.dev/ns/v0.2.0",
    "@id": "https://example.invalid/openvex/TEST_ONLY_34_candidates_NOT_APPROVED",
    "author": "TEST_ONLY_NOT_APPROVED_VEX_GUARD_EXPERIMENT",
    "timestamp": "2026-12-04T11:55:00Z",
    "version": 1,
    "statements": vex_34_statements,
}
vex_34_path = write_vex(fix_dir / "TEST_ONLY_34_candidates_NOT_APPROVED.openvex.json", vex_34_doc)

# 2. Compute expected FULL_ARTIFACT_CONTENT_BINDING_V1 for synthetic_local_image.tar
target_pkgs_34 = {e["package"] for e in expected_entries_34}
good_binding = compute_artifact_binding(local_tar, attr, target_pkgs_34)
(fix_dir / "observed_artifact_binding_good.json").write_text(json.dumps(good_binding, indent=2) + "\n", encoding="utf-8")

expected_policy = {
    "policy_status": "TEST_ONLY_NOT_APPROVED_VEX",
    "required_trivy_version": "0.76.2",
    "expected_artifact_binding": good_binding,
    "expected_entries": expected_entries_34,
}
(fix_dir / "TEST_ONLY_34_expected_policy.json").write_text(json.dumps(expected_policy, indent=2) + "\n", encoding="utf-8")

# Load no-VEX baselines generated in Step 2
trivy_cdx_path = raw_dir / "trivy_native.cdx.json"
base_img_json = json.loads((raw_dir / "baseline_image_no_vex.json").read_text("utf-8"))
base_sbom_json = json.loads((raw_dir / "baseline_trivy_native_cdx_no_vex.json").read_text("utf-8"))

# 3. Positive Controls: Run Trivy 0.76.2 with TEST_ONLY_34 on BOTH image and Trivy-native CycloneDX SBOM
img_with_vex34 = run_trivy("image", local_tar, vex_34_path, raw_dir / "image_with_TEST_ONLY_34_vex.json")
sbom_with_vex34 = run_trivy("sbom", trivy_cdx_path, vex_34_path, raw_dir / "trivy_native_cdx_with_TEST_ONLY_34_vex.json")

# Save explicit suppressed & active sets for full transparency
sup_img = sorted(extract_vuln_tuples(img_with_vex34, "ExperimentalModifiedFindings"))
act_img = sorted(extract_vuln_tuples(img_with_vex34, "Vulnerabilities"))
sup_sbom = sorted(extract_vuln_tuples(sbom_with_vex34, "ExperimentalModifiedFindings"))
act_sbom = sorted(extract_vuln_tuples(sbom_with_vex34, "Vulnerabilities"))
assert sup_img == sup_sbom and act_img == act_sbom and len(sup_img) == 34 and len(act_img) == 21
assert any(x[0] == "CVE-2026-52490" and x[1] == "libtiff6" for x in act_img), "libtiff6/CVE-2026-52490 must remain ACTIVE!"

(out_root / "sets_suppressed_and_active_TEST_ONLY_34.json").write_text(
    json.dumps(
        {
            "note": "TEST_ONLY hypothetical 34-candidate result; approved_vex remains 0",
            "image_vs_sbom_suppressed_exact_equal": sup_img == sup_sbom,
            "image_vs_sbom_active_exact_equal": act_img == act_sbom,
            "suppressed_count": len(sup_img),
            "active_count": len(act_img),
            "libtiff6_cve_2026_52490_active": any(x[0] == "CVE-2026-52490" and x[1] == "libtiff6" for x in act_img),
            "suppressed_34": [list(x) for x in sup_img],
            "active_21": [list(x) for x in act_img],
        },
        indent=2,
    )
    + "\n",
    encoding="utf-8",
)

# 4. Build mutated-content same-dpkg image tar for NEG_11
mut_tar = scratch / "m4_work/trivy_tests/mutated_content_same_dpkg.tar"
build_mutated_content_same_dpkg_tar(local_tar, mut_tar)
mut_binding = compute_artifact_binding(mut_tar, attr, target_pkgs_34)
mut_base_img = run_trivy("image", mut_tar, None, scratch / "m4_work/trivy_tests/mut_base_img.json")
mut_vex_img = run_trivy("image", mut_tar, vex_34_path, scratch / "m4_work/trivy_tests/mut_vex_img.json")
# Confirm Trivy alone STILL produced the exact same 55 findings & 34 suppressions on the mutated image!
assert extract_vuln_tuples(mut_base_img, "Vulnerabilities") == extract_vuln_tuples(base_img_json, "Vulnerabilities")
assert len(extract_vuln_tuples(mut_vex_img, "ExperimentalModifiedFindings")) == 34

# 5. Execute all Positive (2) + Negative (14) Guard Controls!
guard_results = []


def run_control(case_id: str, expected_verdict: str, desc: str, res_dict: dict) -> None:
    passed = res_dict["guard_verdict"] == expected_verdict
    guard_results.append({
        "case_id": case_id,
        "expected_verdict": expected_verdict,
        "observed_verdict": res_dict["guard_verdict"],
        "control_passed": passed,
        "description": desc,
        "counts": res_dict["counts"],
        "failures": res_dict["failures"],
    })
    print(f"  [{'OK' if passed else 'BAD'}] {case_id:<42} expected={expected_verdict:<4} got={res_dict['guard_verdict']:<4} fails={res_dict['failures'][:2]}")


print("=== EXECUTING VEX GUARD POSITIVE & NEGATIVE CONTROLS ===")

# POS_01 & POS_02
run_control(
    "POS_01_image_scan_vex34_with_parity",
    "PASS",
    "Image scan + TEST_ONLY 34 VEX + full artifact binding + SBOM parity check",
    verify_guard(trivy_version, expected_policy, good_binding, vex_34_doc, base_img_json, img_with_vex34, base_sbom_json),
)
run_control(
    "POS_02_trivy_native_cdx_vex34_with_parity",
    "PASS",
    "Trivy-native CycloneDX SBOM scan + TEST_ONLY 34 VEX + full artifact binding + SBOM parity check",
    verify_guard(trivy_version, expected_policy, good_binding, vex_34_doc, base_sbom_json, sbom_with_vex34, base_img_json),
)

# NEG_01: Extra statement (unmatched CVE-2026-99999)
v_neg1 = copy.deepcopy(vex_34_doc)
v_neg1["statements"].append({
    "vulnerability": {"name": "CVE-2026-99999"},
    "products": [{"@id": "pkg:deb/debian/libtiff6@4.7.0-3%2Bdeb13u3?arch=amd64&distro=debian-13.8"}],
    "status": "not_affected",
    "justification": "vulnerable_code_not_present",
})
p_neg1 = write_vex(fix_dir / "NEG_01_extra_unmatched_statement.openvex.json", v_neg1)
r_neg1 = run_trivy("image", local_tar, p_neg1, scratch / "m4_work/trivy_tests/neg1.json")
run_control(
    "NEG_01_extra_unmatched_statement",
    "FAIL",
    "Extra unapproved VEX statement (even though it causes 0 extra suppressions in Trivy)",
    verify_guard(trivy_version, expected_policy, good_binding, v_neg1, base_img_json, r_neg1),
)

# NEG_02: Extra suppression (adding libtiff6 / CVE-2026-52490 -> suppresses 35 instead of 34)
v_neg2 = copy.deepcopy(vex_34_doc)
v_neg2["statements"].append({
    "vulnerability": {"name": "CVE-2026-52490"},
    "products": [{"@id": "pkg:deb/debian/libtiff6@4.7.0-3%2Bdeb13u3?arch=amd64&distro=debian-13.8"}],
    "status": "not_affected",
    "justification": "vulnerable_code_not_present",
})
p_neg2 = write_vex(fix_dir / "NEG_02_extra_suppression_libtiff6.openvex.json", v_neg2)
r_neg2 = run_trivy("image", local_tar, p_neg2, scratch / "m4_work/trivy_tests/neg2.json")
run_control(
    "NEG_02_extra_suppression_libtiff6_52490",
    "FAIL",
    "Extra suppression outside approved 34 set (suppresses libtiff6/CVE-2026-52490 -> 35 suppressed)",
    verify_guard(trivy_version, expected_policy, good_binding, v_neg2, base_img_json, r_neg2),
)

# NEG_03: Missing statement & missing suppression (33 instead of 34)
v_neg3 = copy.deepcopy(vex_34_doc)
v_neg3["statements"].pop(0)
p_neg3 = write_vex(fix_dir / "NEG_03_missing_statement.openvex.json", v_neg3)
r_neg3 = run_trivy("image", local_tar, p_neg3, scratch / "m4_work/trivy_tests/neg3.json")
run_control(
    "NEG_03_missing_statement_and_suppression",
    "FAIL",
    "Missing 1 statement from expected 34 (only 33 suppressed)",
    verify_guard(trivy_version, expected_policy, good_binding, v_neg3, base_img_json, r_neg3),
)

# NEG_04: Stripped mandatory epoch qualifier on bsdutils (even though Trivy OpenVEX still suppresses 34!)
v_neg4 = copy.deepcopy(vex_34_doc)
for st in v_neg4["statements"]:
    if st["vulnerability"]["name"] == "CVE-2026-76642" and "bsdutils" in st["products"][0]["@id"]:
        st["products"] = [{"@id": "pkg:deb/debian/bsdutils@2.41.5-0%2Bdeb13u1?arch=amd64&distro=debian-13.8"}]
p_neg4 = write_vex(fix_dir / "NEG_04_stripped_epoch_qualifier.openvex.json", v_neg4)
r_neg4 = run_trivy("image", local_tar, p_neg4, scratch / "m4_work/trivy_tests/neg4.json")
assert len(extract_vuln_tuples(r_neg4, "ExperimentalModifiedFindings")) == 34  # Trivy itself allows it, guard MUST reject!
run_control(
    "NEG_04_stripped_mandatory_epoch",
    "FAIL",
    "Stripped &epoch=1 on bsdutils (Trivy OpenVEX still suppresses 34, guard MUST fail closed)",
    verify_guard(trivy_version, expected_policy, good_binding, v_neg4, base_img_json, r_neg4),
)

# NEG_05: Stripped mandatory arch qualifier
v_neg5 = copy.deepcopy(vex_34_doc)
v_neg5["statements"][0]["products"] = [{"@id": v_neg5["statements"][0]["products"][0]["@id"].replace("arch=amd64&", "")}]
p_neg5 = write_vex(fix_dir / "NEG_05_stripped_arch_qualifier.openvex.json", v_neg5)
r_neg5 = run_trivy("image", local_tar, p_neg5, scratch / "m4_work/trivy_tests/neg5.json")
run_control(
    "NEG_05_stripped_mandatory_arch",
    "FAIL",
    "Stripped arch qualifier from PURL (Trivy matches broadly, guard MUST fail closed)",
    verify_guard(trivy_version, expected_policy, good_binding, v_neg5, base_img_json, r_neg5),
)

# NEG_06: Stripped mandatory distro qualifier
v_neg6 = copy.deepcopy(vex_34_doc)
v_neg6["statements"][0]["products"] = [{"@id": v_neg6["statements"][0]["products"][0]["@id"].replace("&distro=debian-13.8", "")}]
p_neg6 = write_vex(fix_dir / "NEG_06_stripped_distro_qualifier.openvex.json", v_neg6)
r_neg6 = run_trivy("image", local_tar, p_neg6, scratch / "m4_work/trivy_tests/neg6.json")
run_control(
    "NEG_06_stripped_mandatory_distro",
    "FAIL",
    "Stripped distro qualifier from PURL (Trivy matches broadly, guard MUST fail closed)",
    verify_guard(trivy_version, expected_policy, good_binding, v_neg6, base_img_json, r_neg6),
)

# NEG_07: Stripped @version
v_neg7 = copy.deepcopy(vex_34_doc)
orig_p = v_neg7["statements"][0]["products"][0]["@id"]
v_neg7["statements"][0]["products"] = [{"@id": orig_p.split("@")[0] + "?" + orig_p.split("?", 1)[1]}]
p_neg7 = write_vex(fix_dir / "NEG_07_stripped_version.openvex.json", v_neg7)
r_neg7 = run_trivy("image", local_tar, p_neg7, scratch / "m4_work/trivy_tests/neg7.json")
run_control(
    "NEG_07_stripped_mandatory_version",
    "FAIL",
    "Stripped @version from PURL (Trivy matches any version, guard MUST fail closed)",
    verify_guard(trivy_version, expected_policy, good_binding, v_neg7, base_img_json, r_neg7),
)

# NEG_08: Wrong version
v_neg8 = copy.deepcopy(vex_34_doc)
for st in v_neg8["statements"]:
    if st["vulnerability"]["name"] == "CVE-2026-9538":
        st["products"] = [{"@id": "pkg:deb/debian/perl-base@5.40.1-6%2Bdeb13u2?arch=amd64&distro=debian-13.8"}]
p_neg8 = write_vex(fix_dir / "NEG_08_wrong_version.openvex.json", v_neg8)
r_neg8 = run_trivy("image", local_tar, p_neg8, scratch / "m4_work/trivy_tests/neg8.json")
run_control(
    "NEG_08_wrong_version",
    "FAIL",
    "Wrong package version on perl-base (5.40.1-6+deb13u2 != 5.40.1-6+deb13u1)",
    verify_guard(trivy_version, expected_policy, good_binding, v_neg8, base_img_json, r_neg8),
)

# NEG_09: Wrong epoch (epoch=2 on bsdutils)
v_neg9 = copy.deepcopy(vex_34_doc)
for st in v_neg9["statements"]:
    if st["vulnerability"]["name"] == "CVE-2026-76642" and "bsdutils" in st["products"][0]["@id"]:
        st["products"] = [{"@id": "pkg:deb/debian/bsdutils@2.41.5-0%2Bdeb13u1?arch=amd64&distro=debian-13.8&epoch=2"}]
p_neg9 = write_vex(fix_dir / "NEG_09_wrong_epoch.openvex.json", v_neg9)
r_neg9 = run_trivy("image", local_tar, p_neg9, scratch / "m4_work/trivy_tests/neg9.json")
run_control(
    "NEG_09_wrong_epoch",
    "FAIL",
    "Wrong epoch=2 on bsdutils (expected epoch=1)",
    verify_guard(trivy_version, expected_policy, good_binding, v_neg9, base_img_json, r_neg9),
)

# NEG_10: Wrong architecture (arch=arm64 on perl-base)
v_neg10 = copy.deepcopy(vex_34_doc)
for st in v_neg10["statements"]:
    if st["vulnerability"]["name"] == "CVE-2026-9538":
        st["products"] = [{"@id": "pkg:deb/debian/perl-base@5.40.1-6%2Bdeb13u1?arch=arm64&distro=debian-13.8"}]
p_neg10 = write_vex(fix_dir / "NEG_10_wrong_arch.openvex.json", v_neg10)
r_neg10 = run_trivy("image", local_tar, p_neg10, scratch / "m4_work/trivy_tests/neg10.json")
run_control(
    "NEG_10_wrong_architecture",
    "FAIL",
    "Wrong arch=arm64 on perl-base (expected arch=amd64)",
    verify_guard(trivy_version, expected_policy, good_binding, v_neg10, base_img_json, r_neg10),
)

# NEG_11: Mutated artifact content while keeping IDENTICAL package identity (dpkg/SPDX unchanged!)
run_control(
    "NEG_11_mutated_artifact_same_pkg_identity",
    "FAIL",
    "Extra untracked file /usr/local/bin/untracked_probe added to rootfs while keeping identical /var/lib/dpkg/status (Trivy still suppresses 34, guard MUST fail on DiffIDs/ImageID/full_rootfs_manifest)",
    verify_guard(trivy_version, expected_policy, mut_binding, vex_34_doc, mut_base_img, mut_vex_img),
)

# NEG_12: Incomplete hash evidence (SPDX-only binding without full rootfs/DiffIDs!)
spdx_only_binding = {
    "binding_mode": "SPDX_ONLY",
    "package_file_hashes_sha256": good_binding["package_file_hashes_sha256"],
}
run_control(
    "NEG_12_spdx_only_incomplete_binding",
    "FAIL",
    "SPDX-only package hashes provided without complete rootfs/DiffIDs/ImageID evidence (guard MUST fail closed)",
    verify_guard(trivy_version, expected_policy, spdx_only_binding, vex_34_doc, base_img_json, img_with_vex34),
)

# NEG_13: Missing or corrupted hash evidence
corrupt_binding = copy.deepcopy(good_binding)
corrupt_binding["full_rootfs_manifest_sha256"] = "0" * 64
run_control(
    "NEG_13_corrupted_hash_evidence",
    "FAIL",
    "Corrupted full_rootfs_manifest_sha256 in observed artifact binding",
    verify_guard(trivy_version, expected_policy, corrupt_binding, vex_34_doc, base_img_json, img_with_vex34),
)

# NEG_14: Missing observed binding or wrong Trivy version
run_control(
    "NEG_14_missing_binding_and_wrong_tool_ver",
    "FAIL",
    "Missing observed artifact binding AND wrong Trivy version (0.76.1 != 0.76.2)",
    verify_guard("0.76.1", expected_policy, None, vex_34_doc, base_img_json, img_with_vex34),
)

all_passed = all(r["control_passed"] for r in guard_results)
assert all_passed, "One or more guard controls did not behave as expected!"

summary = {
    "VEX_GUARD_STATUS": "PASS_ISOLATED" if all_passed else "FAIL",
    "total_controls": len(guard_results),
    "positive_controls_passed": sum(1 for r in guard_results if r["expected_verdict"] == "PASS" and r["control_passed"]),
    "negative_controls_passed": sum(1 for r in guard_results if r["expected_verdict"] == "FAIL" and r["control_passed"]),
    "mutated_image_binding_observed": mut_binding,
    "controls": guard_results,
}
(out_root / "vex_guard_control_results.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
(logs_dir / "guard_suite_execution.log").write_text(
    "\n".join(
        [
            f"VEX_GUARD_STATUS={summary['VEX_GUARD_STATUS']}",
            f"CONTROLS_PASSED={summary['positive_controls_passed']}+{summary['negative_controls_passed']}/{summary['total_controls']}",
        ]
        + [
            f"  [{r['case_id']}] expected={r['expected_verdict']} observed={r['observed_verdict']} ok={r['control_passed']} counts={r['counts']}"
            for r in guard_results
        ]
    )
    + "\n",
    encoding="utf-8",
)
print(f"\nSUMMARY: VEX_GUARD_STATUS={summary['VEX_GUARD_STATUS']} ({summary['positive_controls_passed']} POS + {summary['negative_controls_passed']} NEG = {summary['total_controls']}/{summary['total_controls']} passed)")
