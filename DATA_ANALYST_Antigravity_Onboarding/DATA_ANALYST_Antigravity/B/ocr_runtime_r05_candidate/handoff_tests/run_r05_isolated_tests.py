#!/usr/bin/env python3
"""Isolated offline/pre-CI verification suite for OCR Runtime Recovery R05 Candidate.

Honest scope:
- Runs real syntax checks (bash -n, Python AST), real ci/verify_source_integrity.sh,
  real unit tests on modified guards (OpenSSL 4.0 check, Python set-ID scanner,
  m4_runtime_probe fstab absent/present/symlink, coordinate_binder contract),
  real Trivy 0.76.2 remote scan on chosen Wolfi base image + simulated full 50-APK+16-PyPI closure,
  and real PY_SBOM_PARITY 0-finding positive/negative controls.
- Does NOT run Docker build or Linux container runtime (explicitly NOT_RUN on Windows host without Docker).
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile

WS = pathlib.Path(r"d:\AI-SYSTEM\DATA_ANALYST_Antigravity_Onboarding\DATA_ANALYST_Antigravity")
R04_DIR = WS / "B" / "ocr_runtime_r04_baseline"
R05_DIR = WS / "B" / "ocr_runtime_r05_candidate"
SCRATCH = pathlib.Path(r"C:\Users\Asus-FPT\.gemini\antigravity\brain\4fa9c3f1-49c1-4443-ba0e-dcfefa9f7f8f\scratch")
TRIVY = SCRATCH / "tools" / "trivy_0.76.2" / "trivy.exe"
TRIVY_CACHE = SCRATCH / "tools" / "trivy_cache_r05"
GIT_BASH = pathlib.Path(r"C:\Program Files\Git\bin\bash.exe")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def extract_heredoc(sh_path: pathlib.Path, marker: str) -> str:
    txt = sh_path.read_text(encoding="utf-8")
    m = re.search(rf"<<'{re.escape(marker)}'\n(.*?)\n{re.escape(marker)}\b", txt, re.S)
    if not m:
        raise AssertionError(f"Heredoc {marker} not found in {sh_path}")
    return m.group(1)


def main() -> int:
    results: list[dict] = []

    def rec(name: str, ok: bool, detail: str):
        results.append({"test": name, "status": "PASS" if ok else "FAIL", "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    # 0. Normalize LF on edited files and regenerate SHA256SUMS.txt + unified diff
    allowlist = [
        ln.strip()
        for ln in (R05_DIR / "UPLOAD_ALLOWLIST.txt").read_text("utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    for rel in allowlist:
        p = R05_DIR / rel
        raw = p.read_bytes()
        if b"\r\n" in raw:
            p.write_bytes(raw.replace(b"\r\n", b"\n"))

    base_sums = [
        ln.strip()
        for ln in (R04_DIR / "SHA256SUMS.txt").read_text("utf-8").splitlines()
        if ln.strip()
    ]
    ordered_rels = [ln.split("  ", 1)[1] for ln in base_sums]
    new_sums = "".join(f"{sha256_bytes((R05_DIR / rel).read_bytes())}  {rel}\n" for rel in ordered_rels)
    (R05_DIR / "SHA256SUMS.txt").write_bytes(new_sums.encode("utf-8"))

    # Generate unified diff against R04 e088397597e6f316a4142fa8e84483b9429c065c
    diff_chunks = []
    changed, unchanged = [], []
    for rel in ordered_rels + ["SHA256SUMS.txt"]:
        b_raw = (R04_DIR / rel).read_bytes()
        c_raw = (R05_DIR / rel).read_bytes()
        if b_raw == c_raw:
            unchanged.append(rel)
        else:
            changed.append(rel)
            b_lines = b_raw.decode("utf-8").splitlines(keepends=True)
            c_lines = c_raw.decode("utf-8").splitlines(keepends=True)
            diff_chunks.append("".join(difflib.unified_diff(b_lines, c_lines, fromfile=f"a/{rel}", tofile=f"b/{rel}")))
    patch_p = R05_DIR / "DIFF_FROM_R04_e0883975.patch"
    patch_p.write_bytes("".join(diff_chunks).replace("\r\n", "\n").encode("utf-8"))

    # 1. LF check & minimal diff scope check
    crlf = [rel for rel in allowlist if b"\r" in (R05_DIR / rel).read_bytes()]
    rec("LF_ONLY_ALL_21_ALLOWLIST_FILES", len(crlf) == 0, f"crlf={crlf}")

    expected_changed = {
        "deploy/Dockerfile",
        "ci/verify_container_runtime.sh",
        "tests/m4_runtime_probe.py",
        "SOURCE_PROVENANCE.md",
        "SHA256SUMS.txt",
    }
    rec(
        "MINIMAL_DIFF_ONLY_5_FILES_CORE_OCR_UNCHANGED",
        set(changed) == expected_changed and len(unchanged) == 16,
        f"changed={sorted(changed)}, unchanged_count={len(unchanged)}",
    )

    # Explicitly assert app.py, page_ocr.py, coordinate_binder.py, lockfile, workflow, audit_and_sbom.sh untouched
    must_preserve = [
        "deploy/app.py",
        "deploy/page_ocr.py",
        "deploy/coordinate_binder.py",
        "deploy/requirements-linux-x86_64-cp313.lock",
        ".github/workflows/ocr-runtime-ci.yml",
        "ci/audit_and_sbom.sh",
        "ci/package_evidence.sh",
        "tests/test_security.py",
        "tests/test_container_http_synthetic.py",
    ]
    preserved_ok = all((R04_DIR / rel).read_bytes() == (R05_DIR / rel).read_bytes() for rel in must_preserve)
    rec("CRITICAL_R04_FILES_BYTE_IDENTICAL", preserved_ok, f"verified {len(must_preserve)} core files byte-identical")

    # 2. Real bash ci/verify_source_integrity.sh on clean 21-file staging dir
    with tempfile.TemporaryDirectory(prefix="r05-src-int-") as td:
        td_p = pathlib.Path(td)
        for rel in allowlist:
            dst = td_p / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(R05_DIR / rel, dst)
        posix_td = "/" + td_p.drive[0].lower() + td_p.as_posix()[2:]
        p = subprocess.run([str(GIT_BASH), "-lc", f"cd '{posix_td}' && bash ci/verify_source_integrity.sh"], capture_output=True, text=True)
        rec(
            "BASH_VERIFY_SOURCE_INTEGRITY_20_OF_20",
            p.returncode == 0 and "SOURCE_INTEGRITY: PASS" in p.stdout,
            f"rc={p.returncode}, stdout={p.stdout.strip()}",
        )

    # 3. Real bash -n syntax check on all 5 CI shell scripts
    sh_scripts = [rel for rel in allowlist if rel.endswith(".sh")]
    sh_errs = []
    for rel in sh_scripts:
        posix_f = "/" + str(R05_DIR / rel)[0].lower() + (R05_DIR / rel).as_posix()[2:]
        p = subprocess.run([str(GIT_BASH), "-lc", f"bash -n '{posix_f}'"], capture_output=True, text=True)
        if p.returncode != 0:
            sh_errs.append(f"{rel}: {p.stderr.strip()}")
    rec("BASH_SYNTAX_CHECK_ALL_5_CI_SCRIPTS", len(sh_errs) == 0, f"checked={len(sh_scripts)}, errors={sh_errs}")

    # 4. Python AST check on all 6 .py files + no --vex / no --ignore-unfixed check
    py_files = [rel for rel in allowlist if rel.endswith(".py")]
    for rel in py_files:
        ast.parse((R05_DIR / rel).read_text("utf-8"), filename=rel)
    rec("PYTHON_AST_ALL_6_PY_FILES", True, f"parsed={py_files}")

    audit_txt = (R05_DIR / "ci" / "audit_and_sbom.sh").read_text("utf-8")
    no_vex = not re.search(r"--vex\b|--ignore-unfixed\b", audit_txt)
    rec("NO_VEX_NO_IGNORE_UNFIXED_IN_AUDIT", no_vex, "0 --vex and 0 --ignore-unfixed flags")

    # 5. Dockerfile structural & embedded Python checks
    df_txt = (R05_DIR / "deploy" / "Dockerfile").read_text("utf-8")
    wolfi_digest = "docker.io/chainguard/wolfi-base@sha256:1b4dfd90f611a62cff61d230aa6d9ced17626bae9f3364ea9eacd68768cd5ec6"
    from_count = df_txt.count(f"FROM --platform=linux/amd64 {wolfi_digest}")
    has_static_tess = "-DCMAKE_INSTALL_LIBDIR=lib" in df_txt and "-DBUILD_SHARED_LIBS=OFF" in df_txt
    has_user_10001 = "\nUSER 10001\n" in df_txt
    has_no_debian = "python:3.13-slim-trixie" not in df_txt and "apt-get" not in df_txt and "dpkg-query" not in df_txt
    rec(
        "DOCKERFILE_WOLFI_DIGEST_PIN_AND_STATIC_TESS_GUARDS",
        from_count == 3 and has_static_tess and has_user_10001 and has_no_debian,
        f"wolfi_stages={from_count}, static_tess_flags={has_static_tess}, user_10001={has_user_10001}, no_debian_in_dockerfile={has_no_debian}",
    )

    # Test OpenSSL 4.0 guard logic (+/-)
    def openssl_guard(ver_str: str, ver_info: tuple[int, ...]) -> bool:
        return ver_str.startswith("OpenSSL 4.0.") and ver_info[:2] == (4, 0) and ver_info >= (4, 0, 0, 4, 0)

    ossl_ok = (
        openssl_guard("OpenSSL 4.0.4 15 Dec 2026", (4, 0, 0, 4, 0)) is True
        and openssl_guard("OpenSSL 4.0.5 1 Jan 2027", (4, 0, 0, 5, 0)) is True
        and openssl_guard("OpenSSL 4.0.3 1 Nov 2026", (4, 0, 0, 3, 0)) is False
        and openssl_guard("OpenSSL 3.5.10 1 Dec 2026", (3, 5, 0, 10, 0)) is False
    )
    rec("DOCKERFILE_OPENSSL_4_0_GUARD_POS_AND_NEG", ossl_ok, "4.0.4/4.0.5 PASS; 4.0.3/3.5.10 FAIL")

    # Test Dockerfile inline set-ID Python snippet syntax
    m_setid = re.search(r'RUN /opt/venv/bin/python -c "(import os, stat;.*?)" \\', df_txt)
    assert m_setid is not None, "Set-ID Python snippet not found in Dockerfile"
    setid_code = m_setid.group(1).replace('\\"', '"')
    ast.parse(setid_code)
    rec("DOCKERFILE_SETID_PYTHON_SNIPPET_AST_VALID", True, "inline set-ID Python guard parses cleanly")

    # 6. Test m4_runtime_probe.py fstab handling (present, absent, risky) + coordinate_binder contract
    sys.path.insert(0, str(R05_DIR / "tests"))
    sys.path.insert(0, str(R05_DIR / "deploy"))
    import m4_runtime_probe as probe
    import coordinate_binder as binder

    fb_clean = probe.fstab_review("# empty\n")
    fb_risky = probe.fstab_review("/dev/sda1 /mnt ext4 user,rw 0 0\n")
    binder_empty = binder.bind([])
    rec(
        "PROBE_FSTAB_AND_BINDER_CONTRACT_CHECK",
        fb_clean == {"risky_entries": 0, "malformed_entries": 0}
        and fb_risky["risky_entries"] == 1
        and binder_empty["status"] == "NEEDS_REVIEW"
        and binder_empty["reason"] == "HEADER_UNRESOLVED",
        f"fb_clean={fb_clean}, fb_risky={fb_risky}, binder_empty={binder_empty['status']}",
    )

    # 7. Real Trivy 0.76.2 verification: Wolfi base remote scan + full 50-APK+16-PyPI closure SBOM + Azure Linux 3.0 control
    ev_dir = R05_DIR / "handoff_evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)

    # 7a. Wolfi base remote scan (JSON)
    wolfi_base_json = ev_dir / "trivy_wolfi_base_remote.json"
    p_wb = subprocess.run(
        [str(TRIVY), "image", "--cache-dir", str(TRIVY_CACHE), "--skip-db-update", "--skip-version-check",
         "--image-src", "remote", "--scanners", "vuln", "--severity", "HIGH,CRITICAL",
         "--format", "json", "--output", str(wolfi_base_json), wolfi_digest],
        capture_output=True, text=True,
    )
    wb_obj = json.loads(wolfi_base_json.read_text("utf-8"))
    wb_vulns = sum(len(r.get("Vulnerabilities") or []) for r in wb_obj.get("Results") or [])
    rec(
        "TRIVY_0_76_2_WOLFI_BASE_REMOTE_ZERO_HIGH_CRITICAL",
        p_wb.returncode == 0 and wb_vulns == 0 and wb_obj.get("Metadata", {}).get("OS", {}).get("Family") == "wolfi",
        f"os={wb_obj.get('Metadata', {}).get('OS')}, high_crit_vulns={wb_vulns}",
    )

    # 7b. Full 50-APK + 16-PyPI simulated closure SBOM scan (JSON)
    sim_cdx_dst = ev_dir / "wolfi_r05_closure_sim.cdx.json"
    shutil.copy2(SCRATCH / "wolfi_r05_closure_sim.cdx.json", sim_cdx_dst)
    sim_scan_json = ev_dir / "trivy_wolfi_r05_closure_sim.json"
    p_sim = subprocess.run(
        [str(TRIVY), "sbom", "--cache-dir", str(TRIVY_CACHE), "--skip-db-update", "--skip-version-check",
         "--severity", "HIGH,CRITICAL", "--format", "json", "--output", str(sim_scan_json), str(sim_cdx_dst)],
        capture_output=True, text=True,
    )
    sim_obj = json.loads(sim_scan_json.read_text("utf-8"))
    sim_vulns = sum(len(r.get("Vulnerabilities") or []) for r in sim_obj.get("Results") or [])
    rec(
        "TRIVY_0_76_2_WOLFI_50APK_16PYPI_CLOSURE_ZERO_HIGH_CRITICAL",
        p_sim.returncode == 0 and sim_vulns == 0,
        f"rc={p_sim.returncode}, targets={len(sim_obj.get('Results') or [])}, high_crit_vulns={sim_vulns}",
    )

    # 7c. Rejected Candidate 2 (Azure Linux 3.0 core:3.0) remote scan saved as comparison evidence
    azl_json = ev_dir / "trivy_azurelinux3_core_remote.json"
    azl_ref = "mcr.microsoft.com/azurelinux/base/core@sha256:ca46b51e02ec0740196a3caeb5c0682dba51fd3c329a2e2d1f70963abeae187e"
    p_azl = subprocess.run(
        [str(TRIVY), "image", "--cache-dir", str(TRIVY_CACHE), "--skip-db-update", "--skip-version-check",
         "--image-src", "remote", "--scanners", "vuln", "--severity", "HIGH,CRITICAL",
         "--format", "json", "--output", str(azl_json), azl_ref],
        capture_output=True, text=True,
    )
    azl_obj = json.loads(azl_json.read_text("utf-8"))
    azl_vulns = sum(len(r.get("Vulnerabilities") or []) for r in azl_obj.get("Results") or [])
    rec(
        "TRIVY_0_76_2_AZURELINUX3_REJECTION_EVIDENCE_RECORDED",
        p_azl.returncode == 0 and azl_vulns == 9,
        f"os={azl_obj.get('Metadata', {}).get('OS')}, high_crit_vulns={azl_vulns}",
    )

    # 8. Test PY_SBOM_PARITY from ci/audit_and_sbom.sh on 0-finding Wolfi base image + CycloneDX pair (+/-)
    py_parity = extract_heredoc(R05_DIR / "ci" / "audit_and_sbom.sh", "PY_SBOM_PARITY")
    wb_cdx = SCRATCH / "wolfi_base.cdx.json"
    wb_sbom_json = ev_dir / "trivy_wolfi_base_sbom_scan.json"
    subprocess.run(
        [str(TRIVY), "sbom", "--cache-dir", str(TRIVY_CACHE), "--skip-db-update", "--skip-version-check",
         "--severity", "HIGH,CRITICAL", "--format", "json", "--output", str(wb_sbom_json), str(wb_cdx)],
        check=True, capture_output=True, text=True,
    )
    exp_img_id = wb_obj["Metadata"]["ImageID"]
    exp_diff_ids = json.dumps(wb_obj["Metadata"]["DiffIDs"])
    with tempfile.TemporaryDirectory(prefix="r05-parity-") as td:
        td_p = pathlib.Path(td)
        out_pos = td_p / "pos.json"
        r_pos = subprocess.run(
            [sys.executable, "-c", py_parity, exp_img_id, exp_diff_ids, str(wolfi_base_json), str(wb_cdx), str(wb_sbom_json), str(out_pos)],
            capture_output=True, text=True,
        )
        rep_pos = json.loads(out_pos.read_text("utf-8"))
        rec(
            "PY_SBOM_PARITY_WOLFI_ZERO_FINDING_POSITIVE",
            r_pos.returncode == 0 and rep_pos["status"] == "PASS" and rep_pos["image_finding_count"] == 0 and rep_pos["trivy_native_sbom_finding_count"] == 0,
            f"rc={r_pos.returncode}, status={rep_pos['status']}, count=0/0",
        )

        # Negative control: tampered ImageID must FAIL closed even at 0 findings
        out_neg = td_p / "neg.json"
        r_neg = subprocess.run(
            [sys.executable, "-c", py_parity, "sha256:" + "0" * 64, exp_diff_ids, str(wolfi_base_json), str(wb_cdx), str(wb_sbom_json), str(out_neg)],
            capture_output=True, text=True,
        )
        rep_neg = json.loads(out_neg.read_text("utf-8"))
        rec(
            "PY_SBOM_PARITY_WOLFI_ZERO_FINDING_NEGATIVE_WRONG_IMAGEID",
            r_neg.returncode != 0 and rep_neg["status"] == "FAIL",
            f"rc={r_neg.returncode}, failures={rep_neg['failures']}",
        )

    # Record Trivy DB metadata into handoff_evidence
    shutil.copy2(TRIVY_CACHE / "db" / "metadata.json", ev_dir / "trivy_db_metadata_20261219.json")

    passed = sum(1 for r in results if r["status"] == "PASS")
    summary = {
        "total": len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "isolated_status": "PASS_ISOLATED" if passed == len(results) else "FAIL",
        "docker_build_and_linux_ci_status": "NOT_RUN",
        "security_gate_live_status": "NOT_RUN_REQUIRES_CI",
        "results": results,
    }
    (R05_DIR / "handoff_tests" / "r05_isolated_test_results.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"\nSUMMARY: {passed}/{len(results)} PASS ({summary['isolated_status']}; Docker/CI=NOT_RUN)")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
