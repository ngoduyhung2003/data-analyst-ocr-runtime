#!/usr/bin/env python3
"""Offline verification suite for M4 Audit Integration Candidate.

Tests:
1. LF line-ending check (0 CRLF) & 18/20 byte-identical check vs HEAD 50446498 baseline.
2. Source integrity check using the exact PYVERIFY block extracted from ci/verify_source_integrity.sh.
3. Static AST check of all Python files + embedded Python blocks in ci/audit_and_sbom.sh + zero --vex check.
4. Extracted PY_SBOM_PARITY tests on real Trivy 0.76.2 outputs (2 positive controls incl. non-hardcoded count + 6 negative controls).
5. Extracted PY_MERGED_ROOTFS_INVENTORY tests on synthetic merged tar streams (1 positive + 4 negative controls).
6. Pure helper checks for tests/m4_runtime_probe.py (status_fields, sqlite_maps, fstab_review, pdfium_dist_provenance).
"""

from __future__ import annotations

import ast
import base64
import hashlib
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import types

WS = pathlib.Path(r"d:\AI-SYSTEM\DATA_ANALYST_Antigravity_Onboarding\DATA_ANALYST_Antigravity")
BASE_DIR = WS / "B" / "m4_head_5044649_baseline"
CAND_DIR = WS / "B" / "m4_audit_integration_candidate"
PARITY_RAW = WS / "B" / "m4_audit_guard_sbom_parity" / "raw_outputs"


def extract_heredoc(sh_path: pathlib.Path, marker: str) -> str:
    txt = sh_path.read_text(encoding="utf-8")
    m = re.search(rf"<<'{re.escape(marker)}'\n(.*?)\n{re.escape(marker)}\b", txt, re.S)
    if not m:
        raise AssertionError(f"Heredoc {marker} not found in {sh_path}")
    return m.group(1)


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run_suite() -> dict:
    results: list[dict] = []

    def record(name: str, passed: bool, detail: str = ""):
        results.append({"test": name, "status": "PASS" if passed else "FAIL", "detail": detail})
        print(f"[{'PASS' if passed else 'FAIL'}] {name}: {detail}")

    # 1. Baseline diff & LF check
    allowlist = [
        ln.strip()
        for ln in (CAND_DIR / "UPLOAD_ALLOWLIST.txt").read_text("utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    crlf_files = [rel for rel in allowlist if b"\r" in (CAND_DIR / rel).read_bytes()]
    record("LF_ONLY_ALL_21_ALLOWLIST_FILES", len(crlf_files) == 0, f"crlf_files={crlf_files}")

    changed = []
    unchanged = []
    for rel in allowlist:
        if (CAND_DIR / rel).read_bytes() == (BASE_DIR / rel).read_bytes():
            unchanged.append(rel)
        else:
            changed.append(rel)
    expected_changed = {"SHA256SUMS.txt", "ci/audit_and_sbom.sh", "tests/m4_runtime_probe.py"}
    record(
        "MINIMAL_DIFF_SCOPE_ONLY_3_FILES",
        set(changed) == expected_changed and len(unchanged) == 18,
        f"changed={sorted(changed)}, unchanged_count={len(unchanged)}",
    )

    # 2. Source integrity PYVERIFY in clean 21-file staging dir
    pyverify_src = extract_heredoc(CAND_DIR / "ci" / "verify_source_integrity.sh", "PYVERIFY")
    ast.parse(pyverify_src)
    with tempfile.TemporaryDirectory(prefix="m4-cand-verify-") as td:
        td_p = pathlib.Path(td)
        for rel in allowlist:
            dst = td_p / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(CAND_DIR / rel, dst)
        proc = subprocess.run([sys.executable, "-c", pyverify_src], cwd=td_p, capture_output=True, text=True)
        record(
            "SOURCE_INTEGRITY_PYVERIFY_20_OF_20",
            proc.returncode == 0 and "SOURCE_INTEGRITY: PASS" in proc.stdout,
            f"rc={proc.returncode}, stdout={proc.stdout.strip()}",
        )

    # 3. AST syntax & zero --vex check
    audit_sh = CAND_DIR / "ci" / "audit_and_sbom.sh"
    audit_txt = audit_sh.read_text("utf-8")
    has_vex_flag = bool(re.search(r"--vex\b", audit_txt))
    record("ZERO_VEX_FLAGS_IN_AUDIT_SH", not has_vex_flag, f"has_vex_flag={has_vex_flag}")

    py_trivy_meta = extract_heredoc(audit_sh, "PY_TRIVY_META")
    py_sbom_parity = extract_heredoc(audit_sh, "PY_SBOM_PARITY")
    py_rootfs_inv = extract_heredoc(audit_sh, "PY_MERGED_ROOTFS_INVENTORY")
    for label, src in [
        ("PY_TRIVY_META", py_trivy_meta),
        ("PY_SBOM_PARITY", py_sbom_parity),
        ("PY_MERGED_ROOTFS_INVENTORY", py_rootfs_inv),
        ("m4_runtime_probe.py", (CAND_DIR / "tests" / "m4_runtime_probe.py").read_text("utf-8")),
    ]:
        ast.parse(src)
    record("PYTHON_AST_SYNTAX_ALL_BLOCKS", True, "4/4 Python sources parsed cleanly")

    # 4. PY_SBOM_PARITY positive + negative controls on real Trivy 0.76.2 outputs
    img_raw = PARITY_RAW / "baseline_image_no_vex.json"
    cdx_raw = PARITY_RAW / "trivy_native.cdx.json"
    sbom_raw = PARITY_RAW / "baseline_trivy_native_cdx_no_vex.json"
    img_obj = json.loads(img_raw.read_text("utf-8"))
    exp_image_id = img_obj["Metadata"]["ImageID"]
    exp_diff_ids = json.dumps(img_obj["Metadata"]["DiffIDs"])

    def run_parity(img_p, cdx_p, sbom_p, out_p, e_id=exp_image_id, e_diffs=exp_diff_ids):
        return subprocess.run(
            [sys.executable, "-c", py_sbom_parity, e_id, e_diffs, str(img_p), str(cdx_p), str(sbom_p), str(out_p)],
            capture_output=True,
            text=True,
        )

    with tempfile.TemporaryDirectory(prefix="m4-parity-test-") as td:
        td_p = pathlib.Path(td)

        # POS_1: Exact real Trivy 0.76.2 outputs (55/55)
        out1 = td_p / "pos1.json"
        r = run_parity(img_raw, cdx_raw, sbom_raw, out1)
        rep1 = json.loads(out1.read_text("utf-8"))
        record(
            "PARITY_POS1_REAL_TRIVY_0_76_2_EXACT_SET",
            r.returncode == 0 and rep1["status"] == "PASS" and rep1["image_finding_count"] == 55 and rep1["trivy_native_sbom_finding_count"] == 55,
            f"rc={r.returncode}, status={rep1['status']}, count={rep1['image_finding_count']}/{rep1['trivy_native_sbom_finding_count']}",
        )

        # POS_2: Non-hardcoded count proof (2-finding matching subset)
        img_sub = json.loads(img_raw.read_text("utf-8"))
        sbom_sub = json.loads(sbom_raw.read_text("utf-8"))
        img_sub["Results"][0]["Vulnerabilities"] = img_sub["Results"][0]["Vulnerabilities"][:2]
        sbom_sub["Results"][0]["Vulnerabilities"] = sbom_sub["Results"][0]["Vulnerabilities"][:2]
        p_img_sub = td_p / "img_sub.json"
        p_sbom_sub = td_p / "sbom_sub.json"
        p_img_sub.write_text(json.dumps(img_sub), "utf-8")
        p_sbom_sub.write_text(json.dumps(sbom_sub), "utf-8")
        out2 = td_p / "pos2.json"
        r = run_parity(p_img_sub, cdx_raw, p_sbom_sub, out2)
        rep2 = json.loads(out2.read_text("utf-8"))
        record(
            "PARITY_POS2_NON_HARDCODED_COUNT_2_OF_2",
            r.returncode == 0 and rep2["status"] == "PASS" and rep2["image_finding_count"] == 2,
            f"rc={r.returncode}, status={rep2['status']}, count={rep2['image_finding_count']}",
        )

        # NEG_1: Missing trivy_native_sbom.json
        out_n1 = td_p / "neg1.json"
        r = run_parity(img_raw, cdx_raw, td_p / "missing.json", out_n1)
        rep_n1 = json.loads(out_n1.read_text("utf-8"))
        record(
            "PARITY_NEG1_MISSING_SBOM_REPORT_FAILS",
            r.returncode != 0 and rep_n1["status"] == "FAIL" and any("MISSING_FILE" in f for f in rep_n1["failures"]),
            f"rc={r.returncode}, failures={rep_n1['failures']}",
        )

        # NEG_2: Invalid ArtifactType in SBOM scan
        bad_art = json.loads(sbom_raw.read_text("utf-8"))
        bad_art["ArtifactType"] = "filesystem"
        p_bad_art = td_p / "bad_art.json"
        p_bad_art.write_text(json.dumps(bad_art), "utf-8")
        out_n2 = td_p / "neg2.json"
        r = run_parity(img_raw, cdx_raw, p_bad_art, out_n2)
        rep_n2 = json.loads(out_n2.read_text("utf-8"))
        record(
            "PARITY_NEG2_INVALID_ARTIFACT_TYPE_FAILS",
            r.returncode != 0 and rep_n2["status"] == "FAIL" and any("INVALID_SBOM_SCAN_SCHEMA" in f for f in rep_n2["failures"]),
            f"rc={r.returncode}, failures={rep_n2['failures']}",
        )

        # NEG_3: Wrong ImageID in SBOM scan
        bad_id = json.loads(sbom_raw.read_text("utf-8"))
        bad_id["Metadata"]["ImageID"] = "sha256:" + "0" * 64
        p_bad_id = td_p / "bad_id.json"
        p_bad_id.write_text(json.dumps(bad_id), "utf-8")
        out_n3 = td_p / "neg3.json"
        r = run_parity(img_raw, cdx_raw, p_bad_id, out_n3)
        rep_n3 = json.loads(out_n3.read_text("utf-8"))
        record(
            "PARITY_NEG3_WRONG_SBOM_IMAGE_ID_FAILS",
            r.returncode != 0 and rep_n3["status"] == "FAIL" and any("IMAGE_ID_MISMATCH_IN_SBOM_SCAN" in f for f in rep_n3["failures"]),
            f"rc={r.returncode}, failures={rep_n3['failures']}",
        )

        # NEG_4: Wrong DiffIDs in CycloneDX SBOM
        bad_cdx = json.loads(cdx_raw.read_text("utf-8"))
        for prop in bad_cdx["metadata"]["component"]["properties"]:
            if prop.get("name") == "aquasecurity:trivy:DiffID":
                prop["value"] = "sha256:" + "f" * 64
                break
        p_bad_cdx = td_p / "bad_cdx.json"
        p_bad_cdx.write_text(json.dumps(bad_cdx), "utf-8")
        out_n4 = td_p / "neg4.json"
        r = run_parity(img_raw, p_bad_cdx, sbom_raw, out_n4)
        rep_n4 = json.loads(out_n4.read_text("utf-8"))
        record(
            "PARITY_NEG4_WRONG_CDX_DIFF_IDS_FAILS",
            r.returncode != 0 and rep_n4["status"] == "FAIL" and any("DIFF_IDS_MISMATCH_IN_TRIVY_CDX" in f for f in rep_n4["failures"]),
            f"rc={r.returncode}, failures={rep_n4['failures']}",
        )

        # NEG_5: 1 finding dropped from SBOM scan
        dropped = json.loads(sbom_raw.read_text("utf-8"))
        dropped["Results"][0]["Vulnerabilities"] = dropped["Results"][0]["Vulnerabilities"][1:]
        p_dropped = td_p / "dropped.json"
        p_dropped.write_text(json.dumps(dropped), "utf-8")
        out_n5 = td_p / "neg5.json"
        r = run_parity(img_raw, cdx_raw, p_dropped, out_n5)
        rep_n5 = json.loads(out_n5.read_text("utf-8"))
        record(
            "PARITY_NEG5_DROPPED_FINDING_FAILS",
            r.returncode != 0 and rep_n5["status"] == "FAIL" and len(rep_n5["only_in_image"]) == 1,
            f"rc={r.returncode}, only_in_image={len(rep_n5['only_in_image'])}",
        )

        # NEG_6: Altered PURL qualifier on 1 finding (same count 55, different identity set)
        mut_purl = json.loads(sbom_raw.read_text("utf-8"))
        mut_purl["Results"][0]["Vulnerabilities"][0]["PkgIdentifier"]["PURL"] += "&upstream=tampered"
        p_mut_purl = td_p / "mut_purl.json"
        p_mut_purl.write_text(json.dumps(mut_purl), "utf-8")
        out_n6 = td_p / "neg6.json"
        r = run_parity(img_raw, cdx_raw, p_mut_purl, out_n6)
        rep_n6 = json.loads(out_n6.read_text("utf-8"))
        record(
            "PARITY_NEG6_SAME_COUNT_PURL_DRIFT_FAILS",
            r.returncode != 0 and rep_n6["status"] == "FAIL" and len(rep_n6["only_in_image"]) == 1 and len(rep_n6["only_in_sbom"]) == 1,
            f"rc={r.returncode}, only_in_image={len(rep_n6['only_in_image'])}, only_in_sbom={len(rep_n6['only_in_sbom'])}",
        )

    # 5. PY_MERGED_ROOTFS_INVENTORY positive + negative controls on synthetic merged tar streams
    def make_tar_bytes(entries: list[tuple]) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for item in entries:
                kind = item[0]
                if kind == "dir":
                    ti = tarfile.TarInfo(item[1])
                    ti.type = tarfile.DIRTYPE
                    ti.mode = 0o755
                    tf.addfile(ti)
                elif kind == "file":
                    _, name, data, mode = item
                    ti = tarfile.TarInfo(name)
                    ti.size = len(data)
                    ti.mode = mode
                    tf.addfile(ti, io.BytesIO(data))
                elif kind == "hardlink":
                    _, name, target = item
                    ti = tarfile.TarInfo(name)
                    ti.type = tarfile.LNKTYPE
                    ti.linkname = target
                    tf.addfile(ti)
                elif kind == "symlink":
                    _, name, target = item
                    ti = tarfile.TarInfo(name)
                    ti.type = tarfile.SYMTYPE
                    ti.linkname = target
                    tf.addfile(ti)
                elif kind == "fifo":
                    _, name = item
                    ti = tarfile.TarInfo(name)
                    ti.type = tarfile.FIFOTYPE
                    ti.mode = 0o644
                    tf.addfile(ti)
        return buf.getvalue()

    def run_rootfs(tar_bytes: bytes, td_p: pathlib.Path, tag: str):
        sum_p = td_p / f"{tag}_summary.json"
        man_p = td_p / f"{tag}_manifest.txt"
        proc = subprocess.run(
            [sys.executable, "-c", py_rootfs_inv, exp_image_id, exp_diff_ids, str(sum_p), str(man_p)],
            input=tar_bytes,
            capture_output=True,
        )
        return proc, sum_p, man_p

    with tempfile.TemporaryDirectory(prefix="m4-rootfs-test-") as td:
        td_p = pathlib.Path(td)

        # POS: regular files (incl. root dotfile .dockerenv), hardlink, symlink, dir, fifo
        pos_tar = make_tar_bytes([
            ("dir", "app"),
            ("file", "./.dockerenv", b"", 0o755),
            ("file", "app/main.py", b"print('ok')\n", 0o644),
            ("hardlink", "app/main_hard.py", "./app/main.py"),
            ("symlink", "app/main_sym.py", "main.py"),
            ("fifo", "tmp/pipe0"),
        ])
        r, sum_p, man_p = run_rootfs(pos_tar, td_p, "pos")
        s = json.loads(sum_p.read_text("utf-8"))
        man_txt = man_p.read_text("utf-8")
        record(
            "ROOTFS_POS_MERGED_TAR_WITH_DOTFILE_LINKS_SPECIAL",
            r.returncode == 0
            and s["full_rootfs_file_count"] == 2
            and s["hardlink_count"] == 1
            and s["symlink_count"] == 1
            and s["special_file_count"] == 1
            and s["setid_regular_files_count"] == 0
            and " .dockerenv\n" in man_txt,
            f"rc={r.returncode}, reg={s['full_rootfs_file_count']}, hard={s['hardlink_count']}, sym={s['symlink_count']}, special={s['special_file_count']}",
        )

        # NEG_1: Whiteout leak
        wh_tar = make_tar_bytes([
            ("file", "app/a.txt", b"a", 0o644),
            ("file", "app/.wh.deleted", b"", 0o644),
        ])
        r, _, _ = run_rootfs(wh_tar, td_p, "neg_wh")
        record(
            "ROOTFS_NEG1_WHITEOUT_LEAK_FAILS",
            r.returncode != 0 and b"whiteout" in r.stderr.lower(),
            f"rc={r.returncode}, stderr={r.stderr.decode('utf-8', 'replace').strip()}",
        )

        # NEG_2: Unresolved hardlink
        hl_tar = make_tar_bytes([
            ("file", "app/a.txt", b"a", 0o644),
            ("hardlink", "app/bad_hard", "app/nonexistent"),
        ])
        r, _, _ = run_rootfs(hl_tar, td_p, "neg_hl")
        record(
            "ROOTFS_NEG2_UNRESOLVED_HARDLINK_FAILS",
            r.returncode != 0 and b"hardlink" in r.stderr.lower(),
            f"rc={r.returncode}, stderr={r.stderr.decode('utf-8', 'replace').strip()}",
        )

        # NEG_3: Setuid regular file
        suid_tar = make_tar_bytes([
            ("file", "usr/bin/su", b"elf", 0o4755),
        ])
        r, sum_p3, _ = run_rootfs(suid_tar, td_p, "neg_suid")
        s3 = json.loads(sum_p3.read_text("utf-8"))
        record(
            "ROOTFS_NEG3_SETUID_REGULAR_FILE_FAILS",
            r.returncode != 0 and s3["setid_regular_files_count"] == 1,
            f"rc={r.returncode}, setid={s3['setid_regular_files']}",
        )

        # NEG_4: Empty export (0 regular files)
        empty_tar = make_tar_bytes([("dir", "app")])
        r, _, _ = run_rootfs(empty_tar, td_p, "neg_empty")
        record(
            "ROOTFS_NEG4_EMPTY_EXPORT_FAILS",
            r.returncode != 0 and b"Empty merged rootfs" in r.stderr,
            f"rc={r.returncode}, stderr={r.stderr.decode('utf-8', 'replace').strip()}",
        )

    # 6. Pure helper checks on tests/m4_runtime_probe.py
    sys.path.insert(0, str(CAND_DIR / "tests"))
    import m4_runtime_probe as probe

    sf = probe.status_fields("Uid:\t10001\t10001\t10001\t10001\nNoNewPrivs:\t1\n")
    sm_pos = probe.sqlite_maps("7f0000-7f1000 r-xp 0000 00:00 0 /usr/lib/x86_64-linux-gnu/libsqlite3.so.0.8.6\n")
    sm_neg = probe.sqlite_maps("7f0000-7f1000 r-xp 0000 00:00 0 /usr/lib/x86_64-linux-gnu/libc.so.6\n")
    fb = probe.fstab_review("# UNCONFIGURED FSTAB FOR BASE SYSTEM\n")

    # Mock distribution for pdfium_dist_provenance
    fake_bytes = b"fake-libpdfium-binary-content"
    fake_sha_hex = hashlib.sha256(fake_bytes).hexdigest()
    fake_sha_b64 = base64.urlsafe_b64encode(bytes.fromhex(fake_sha_hex)).decode("ascii").rstrip("=")

    class FakePath:
        def __init__(self, rel: str, hval: str):
            self._rel = rel
            self.hash = types.SimpleNamespace(mode="sha256", value=hval)
        def as_posix(self):
            return self._rel

    class FakeDist:
        version = "5.15.2"
        files = [FakePath("pypdfium2_raw/libpdfium.so", fake_sha_b64)]

    orig_dist = probe.distribution
    try:
        probe.distribution = lambda name: FakeDist() if name == "pypdfium2" else (_ for _ in ()).throw(KeyError(name))
        prov_ok = probe.pdfium_dist_provenance(fake_sha_hex)
        prov_bad = probe.pdfium_dist_provenance("0" * 64)
    finally:
        probe.distribution = orig_dist

    record(
        "M4_PROBE_PURE_HELPERS_AND_PDFIUM_PROVENANCE",
        sf == {"uid": [10001] * 4, "nnp": 1}
        and sm_pos == ["libsqlite3.so.0.8.6"]
        and sm_neg == []
        and fb == {"risky_entries": 0, "malformed_entries": 0}
        and prov_ok["pypdfium2"]["record_libpdfium_sha256_matches_disk"] is True
        and prov_ok["pypdfium2_raw"]["present"] is False
        and prov_bad["pypdfium2"]["record_libpdfium_sha256_matches_disk"] is False,
        f"sqlite_pos={sm_pos}, prov_ok={prov_ok['pypdfium2']['record_libpdfium_sha256_matches_disk']}, prov_bad={prov_bad['pypdfium2']['record_libpdfium_sha256_matches_disk']}",
    )

    passed_count = sum(1 for r in results if r["status"] == "PASS")
    summary = {
        "total": len(results),
        "passed": passed_count,
        "failed": len(results) - passed_count,
        "status": "PASS_ISOLATED" if passed_count == len(results) else "FAIL",
        "environment": {
            "python": sys.version.split()[0],
            "platform": sys.platform,
            "bash_docker_ci_executed": False,
        },
        "results": results,
    }
    out_log = CAND_DIR / "handoff_tests" / "offline_verification_results.json"
    out_log.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"\nSUMMARY: {passed_count}/{len(results)} PASS ({summary['status']})")
    return summary


if __name__ == "__main__":
    res = run_suite()
    sys.exit(0 if res["failed"] == 0 else 1)
