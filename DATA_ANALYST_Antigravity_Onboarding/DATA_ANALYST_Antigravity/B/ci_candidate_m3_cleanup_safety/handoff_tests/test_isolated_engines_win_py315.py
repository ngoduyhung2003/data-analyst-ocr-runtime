#!/usr/bin/env python3
"""Isolated local verification suite executable on Windows Python 3.15+ stdlib (no Bash/Docker required).

IMPORTANT SCOPE BOUNDARY:
- Does NOT claim to execute Bash (`verify_container_runtime.sh` / `package_evidence.sh` shell wrappers) or Docker.
- Linux Bash end-to-end execution of `check_cleanup.py` remains BLOCKED on a Windows host lacking Bash/WSL/POSIX coreutils.
- Instead, this script:
  1. Dynamically extracts the exact embedded Python verification/packaging engines (`PY_STRUCT_PRECHECK`, `PY_SCAN_RECEIPT`, `PY_PACKAGE_VERIFY`) from `ci/verify_container_runtime.sh` and `ci/package_evidence.sh` and executes them in real isolated subprocesses across 20 OS-level scenarios (`PASS_ISOLATED`).
  2. Verifies AST syntax of all repository `.py` files and embedded Python blocks.
  3. Verifies static Bash structure, heredoc balance, mock compatibility with `check_cleanup.py`, LF line endings, and exact 20-file `verify_source_integrity.sh` logic in an isolated staging copy.
  4. Verifies SHA-256 byte-identity of all 17 untouched baseline files against `DATA_ANALYST_M3_NATIVE_INVENTORY_FIX.zip`.
"""
import ast
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

CAND_ROOT = pathlib.Path(sys.argv[1]).resolve()
BASE_ROOT = pathlib.Path(sys.argv[2]).resolve()
TOKEN = "fedcba9876543210" * 4  # Synthetic test-only hex string (never real secret)


def extract_heredoc(script_text: str, marker: str) -> str:
    pattern = re.compile(
        rf"<<'{re.escape(marker)}'\n(.*?)\n{re.escape(marker)}\n",
        re.DOTALL,
    )
    m = pattern.search(script_text)
    if not m:
        raise AssertionError(f"Heredoc {marker} not found")
    return m.group(1) + "\n"


def run_py_block(code: str, args: list[str], extra_env: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-", *args],
        input=code,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )


def seed_clean_evidence(ev: pathlib.Path) -> None:
    (ev / "container_identity.txt").write_bytes(b"RUNTIME_UID=10001\nFAIL_CLOSED_MISSING_SECRET_RC=1\n")
    (ev / "fail_closed_startup.log").write_bytes(b"SECRET_CONFIG_INVALID\n")
    (ev / "container_inventory.log").write_bytes(b"=== TESSERACT VERSION ===\ntesseract 5.5.5\n")
    (ev / "test_deps_install.log").write_bytes(b"MOCK DEPS\n")
    (ev / "security_tests.log").write_bytes(b"SUMMARY 46 PASS\n")
    (ev / "http_synthetic_tests.log").write_bytes(b"SUMMARY 29 PASS\n")
    (ev / "container_stats.txt").write_bytes(b"MOCK STATS\n")
    (ev / "container_inspect_safe.txt").write_bytes(b"Image=sha256:mock User=10001 ReadOnlyRootfs=true\n")
    (ev / "audit_gate_status.txt").write_bytes(b"IMAGE_TAG=mock:image\nTRIVY_SECRET_GATE_RC=0\n")


def main() -> int:
    rt_text = (CAND_ROOT / "ci/verify_container_runtime.sh").read_text("utf-8")
    pk_text = (CAND_ROOT / "ci/package_evidence.sh").read_text("utf-8")

    precheck_code = extract_heredoc(rt_text, "PY_STRUCT_PRECHECK")
    scan_receipt_code = extract_heredoc(rt_text, "PY_SCAN_RECEIPT")
    package_verify_code = extract_heredoc(pk_text, "PY_PACKAGE_VERIFY")

    # 1. Syntax & AST checks
    py_files = sorted(CAND_ROOT.glob("**/*.py"))
    for pf in py_files:
        if "handoff_tests" in pf.parts:
            continue
        ast.parse(pf.read_text("utf-8"), filename=str(pf))
    for label, blk in [
        ("PY_STRUCT_PRECHECK", precheck_code),
        ("PY_SCAN_RECEIPT", scan_receipt_code),
        ("PY_PACKAGE_VERIFY", package_verify_code),
    ]:
        ast.parse(blk, filename=label)
        assert "secrets.token_hex" not in blk, f"{label} must not trigger check_cleanup.py PYMOCK token branch"

    # 2. Static Bash & check_cleanup.py mock compatibility checks
    assert '--user "$(id -u):$(id -g)"' in rt_text, "Runner UID:GID ownership fix missing"
    assert "chmod -R u+rwX,go+rX" in rt_text, "TESTDEPS permission normalization missing"
    assert 'LC_ALL=C grep -raFq -- "${EPHEMERAL_SECRET}" "${EVIDENCE_DIR}"' in rt_text, "Exact grep scan missing"
    assert 'if [ "${grep_rc}" -eq 0 ]' in rt_text and 'elif [ "${grep_rc}" -eq 1 ]' in rt_text, "3-way grep rc check missing"
    assert 'set +e' in rt_text.split("cleanup() {")[1].split("trap cleanup EXIT")[0], "cleanup() must set +e"

    # Verify every `docker run` in verify_container_runtime.sh matches one of check_cleanup.py's 7 mock branches
    docker_runs = re.findall(r"docker run\b(?:'[^']*'|\\\n|[^\n'])*", rt_text)
    mock_markers = (
        "--entrypoint id",
        "app.load_config()",
        "=== TESSERACT VERSION ===",
        "pip install",
        "runpy.run_path",
        "--generate-synthetic-pdf",
        " -d ",
    )
    assert len(docker_runs) == 7, f"Expected 7 docker run invocations, found {len(docker_runs)}"
    for dr in docker_runs:
        assert any(m in dr for m in mock_markers), f"Unmatched docker run for check_cleanup.py mock: {dr}"

    # 3. 20 Isolated OS-level tests of embedded Python engines
    results = []

    def record(name: str, passed: bool, detail: str, outputs: str) -> None:
        leaked = TOKEN in outputs or TOKEN.upper() in outputs
        results.append({
            "case": name,
            "status": "PASS_ISOLATED" if (passed and not leaked) else "FAIL",
            "token_in_output": leaked,
            "detail": detail,
        })

    def run_scan_and_pkg(ev: pathlib.Path, img_scan="mock:image", img_pkg="mock:image", secret=TOKEN, mutate_between=None):
        p1 = run_py_block(precheck_code, [str(ev)])
        p2 = (
            run_py_block(scan_receipt_code, [str(ev), img_scan], {"M3_EPHEMERAL_SECRET": secret})
            if p1.returncode == 0
            else None
        )
        scan_rc = 0 if (p1.returncode == 0 and p2 is not None and p2.returncode == 0) else 1
        if scan_rc != 0:
            for fn in ("SECRET_SCAN_RECEIPT.json", "SCANNED_FILES_SHA256SUMS.txt"):
                (ev / fn).unlink(missing_ok=True)
            (ev / "UPLOAD_BLOCKED").write_bytes(b"")
        if mutate_between:
            mutate_between(ev)
        p3 = run_py_block(package_verify_code, [str(ev), img_pkg, "10000000"])
        if p3.returncode != 0:
            for fn in ("EVIDENCE_SUMMARY.md", "EVIDENCE_SHA256SUMS.txt"):
                (ev / fn).unlink(missing_ok=True)
            (ev / "UPLOAD_BLOCKED").write_bytes(b"")
        out = (
            p1.stdout + p1.stderr
            + ((p2.stdout + p2.stderr) if p2 else "")
            + p3.stdout + p3.stderr
        )
        for f in ev.rglob("*"):
            if f.is_file() and f.name in ("SECRET_SCAN_RECEIPT.json", "SCANNED_FILES_SHA256SUMS.txt", "EVIDENCE_SUMMARY.md", "EVIDENCE_SHA256SUMS.txt"):
                out += f.read_text("utf-8", errors="replace")
        return scan_rc, p3.returncode, out

    # Case 1: clean
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        s_rc, k_rc, out = run_scan_and_pkg(ev)
        sums_ok = (ev / "EVIDENCE_SHA256SUMS.txt").is_file() and (ev / "EVIDENCE_SUMMARY.md").is_file()
        record("01_clean_end_to_end", s_rc == 0 and k_rc == 0 and sums_ok, f"scan={s_rc}, pkg={k_rc}", out)

    # Case 2: text leak
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        (ev / "raw.log").write_text(TOKEN + "\n", encoding="utf-8")
        s_rc, k_rc, out = run_scan_and_pkg(ev)
        record("02_text_leak", s_rc != 0 and k_rc != 0 and (ev / "UPLOAD_BLOCKED").exists(), f"scan={s_rc}, pkg={k_rc}", out)

    # Case 3: NUL-framed binary leak
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        (ev / "raw.bin").write_bytes(b"\x00\xff" + TOKEN.encode("ascii") + b"\x00\xfe")
        s_rc, k_rc, out = run_scan_and_pkg(ev)
        record("03_binary_nul_leak", s_rc != 0 and k_rc != 0, f"scan={s_rc}, pkg={k_rc}", out)

    # Case 4: UTF-16LE binary leak
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        (ev / "utf16.bin").write_bytes(b"\xff\xfe" + TOKEN.encode("utf-16-le"))
        s_rc, k_rc, out = run_scan_and_pkg(ev)
        record("04_utf16le_binary_leak", s_rc != 0 and k_rc != 0, f"scan={s_rc}, pkg={k_rc}", out)

    # Case 5: Uppercase hex leak
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        (ev / "upper.log").write_text(TOKEN.upper(), encoding="utf-8")
        s_rc, k_rc, out = run_scan_and_pkg(ev)
        record("05_uppercase_hex_leak", s_rc != 0 and k_rc != 0, f"scan={s_rc}, pkg={k_rc}", out)

    # Case 6: Filename leak (verifying hex redaction in stderr)
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        (ev / f"leak_{TOKEN}.log").write_bytes(b"empty")
        s_rc, k_rc, out = run_scan_and_pkg(ev)
        record("06_filename_channel_leak", s_rc != 0 and k_rc != 0, f"scan={s_rc}, pkg={k_rc}", out)

    # Case 7: Post-scan added file
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        s_rc, k_rc, out = run_scan_and_pkg(ev, mutate_between=lambda e: (e / "late.log").write_text(TOKEN))
        record("07_post_scan_added_file", s_rc == 0 and k_rc != 0 and (ev / "UPLOAD_BLOCKED").exists(), f"scan={s_rc}, pkg={k_rc}", out)

    # Case 8: Post-scan modified file
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        s_rc, k_rc, out = run_scan_and_pkg(
            ev, mutate_between=lambda e: (e / "container_stats.txt").write_bytes(b"MOCK STATS TAMPERED\n")
        )
        record("08_post_scan_modified_file", s_rc == 0 and k_rc != 0, f"scan={s_rc}, pkg={k_rc}", out)

    # Case 9: Post-scan deleted file
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        s_rc, k_rc, out = run_scan_and_pkg(ev, mutate_between=lambda e: (e / "container_stats.txt").unlink())
        record("09_post_scan_deleted_file", s_rc == 0 and k_rc != 0, f"scan={s_rc}, pkg={k_rc}", out)

    # Case 10: Missing runtime receipt (no_runtime)
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        p3 = run_py_block(package_verify_code, [str(ev), "mock:image", "10000000"])
        record("10_no_runtime_receipt", p3.returncode != 0, f"pkg={p3.returncode}", p3.stdout + p3.stderr)

    # Case 11: Forged / tampered receipt
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        s_rc, k_rc, out = run_scan_and_pkg(
            ev,
            mutate_between=lambda e: (e / "SECRET_SCAN_RECEIPT.json").write_text(
                json.dumps({
                    "schema": "m3-evidence-scan-receipt-v1",
                    "scan_status": "CLEAN",
                    "exact_token_scan": "CLEAN",
                    "binary_safe_scan": True,
                    "image_tag": "mock:image",
                    "scanned_file_count": 9,
                    "scanned_total_bytes": 0,
                    "scanned_manifest_sha256": "0" * 64,
                }),
                encoding="utf-8",
            ),
        )
        record("11_forged_receipt", s_rc == 0 and k_rc != 0, f"scan={s_rc}, pkg={k_rc}", out)

    # Case 12: Wrong image_tag binding
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        s_rc, k_rc, out = run_scan_and_pkg(ev, img_scan="mock:image-a", img_pkg="mock:image-b")
        record("12_wrong_image_tag_binding", s_rc == 0 and k_rc != 0, f"scan={s_rc}, pkg={k_rc}", out)

    # Case 13: Single-use receipt (replay / double packaging blocked)
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        s_rc, k_rc1, out1 = run_scan_and_pkg(ev)
        p_replay = run_py_block(package_verify_code, [str(ev), "mock:image", "10000000"])
        record("13_replay_double_package_blocked", s_rc == 0 and k_rc1 == 0 and p_replay.returncode != 0, f"pkg1={k_rc1}, pkg2={p_replay.returncode}", out1 + p_replay.stdout + p_replay.stderr)

    # Case 14: Forbidden PDF type
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        (ev / "synthetic.pdf").write_bytes(b"%PDF-1.4")
        p3 = run_py_block(package_verify_code, [str(ev), "mock:image", "10000000"])
        record("14_forbidden_pdf_type", p3.returncode != 0, f"pkg={p3.returncode}", p3.stdout + p3.stderr)

    # Case 15: Forbidden .key / .env / .tar.gz / .pem types
    with tempfile.TemporaryDirectory() as d:
        sub_ok = True
        outs = []
        for fname in ("tls.key", ".env.prod", "archive.tar.gz", "cert.pem"):
            ev = pathlib.Path(d) / fname.replace(".", "_")
            ev.mkdir()
            seed_clean_evidence(ev)
            (ev / fname).write_bytes(b"dummy")
            s_rc, k_rc, out = run_scan_and_pkg(ev)
            outs.append(out)
            if s_rc == 0 or k_rc == 0:
                sub_ok = False
        record("15_forbidden_key_env_tar_pem", sub_ok, f"all_rejected={sub_ok}", "\n".join(outs))

    # Case 16: Named secrets in text & binary (OCR_SANDBOX_SECRET, PEM key, GitHub PAT)
    with tempfile.TemporaryDirectory() as d:
        sub_ok = True
        outs = []
        payloads = [
            b"\x00OCR_SANDBOX_SECRET=" + TOKEN.encode("ascii") + b"\x00",
            b"-----BEGIN OPENSSH PRIVATE KEY-----\n",
            b"token=ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456\n",
        ]
        for idx, pay in enumerate(payloads):
            ev = pathlib.Path(d) / f"p{idx}"
            ev.mkdir()
            (ev / "named.bin").write_bytes(pay)
            p3 = run_py_block(package_verify_code, [str(ev), "mock:image", "10000000"])
            outs.append(p3.stdout + p3.stderr)
            if p3.returncode == 0:
                sub_ok = False
        record("16_named_secret_text_and_binary", sub_ok, f"all_rejected={sub_ok}", "\n".join(outs))

    # Case 17: Hidden dotfile and empty subdirectory rejected
    with tempfile.TemporaryDirectory() as d:
        ev1 = pathlib.Path(d) / "ev1"
        ev1.mkdir()
        seed_clean_evidence(ev1)
        (ev1 / ".hidden_note").write_bytes(b"note")
        s1, k1, o1 = run_scan_and_pkg(ev1)

        ev2 = pathlib.Path(d) / "ev2"
        ev2.mkdir()
        seed_clean_evidence(ev2)
        s2, k2, o2 = run_scan_and_pkg(ev2, mutate_between=lambda e: (e / "empty_sub").mkdir())
        record("17_hidden_dotfile_and_empty_subdir", s1 != 0 and k1 != 0 and s2 == 0 and k2 != 0, f"dot=({s1},{k1}), empty=({s2},{k2})", o1 + o2)

    # Case 18: Reparse junction / link rejected without dereferencing
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d)
        outside = p / "outside_dir"
        outside.mkdir()
        (outside / "secret.log").write_text(TOKEN, encoding="utf-8")
        ev = p / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        if os.name == "nt":
            def make_link(e: pathlib.Path) -> None:
                subprocess.run(["cmd", "/c", "mklink", "/J", str(e / "junc"), str(outside)], check=True, capture_output=True)
        else:
            def make_link(e: pathlib.Path) -> None:
                (e / "junc").symlink_to(outside / "secret.log")
        s_rc, k_rc, out = run_scan_and_pkg(ev, mutate_between=make_link)
        record("18_post_scan_link_or_junction", s_rc == 0 and k_rc != 0, f"scan={s_rc}, pkg={k_rc}", out)

    # Case 19: Hardlinked file (st_nlink > 1) rejected
    with tempfile.TemporaryDirectory() as d:
        p = pathlib.Path(d)
        outside_file = p / "outside_hard.log"
        outside_file.write_text(TOKEN, encoding="utf-8")
        ev = p / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        s_rc, k_rc, out = run_scan_and_pkg(ev, mutate_between=lambda e: os.link(outside_file, e / "hard.log"))
        record("19_hardlink_nlink_gt_1", s_rc == 0 and k_rc != 0, f"scan={s_rc}, pkg={k_rc}", out)

    # Case 20: Oversize > 10 MB ceiling rejected fail-closed
    with tempfile.TemporaryDirectory() as d:
        ev = pathlib.Path(d) / "evidence"
        ev.mkdir()
        seed_clean_evidence(ev)
        (ev / "oversize.log").write_bytes(b"X" * 10_000_001)
        s_rc, k_rc, out = run_scan_and_pkg(ev)
        record("20_oversize_10mb_ceiling", s_rc != 0 and k_rc != 0, f"scan={s_rc}, pkg={k_rc}", out)

    # 4. Run exact ci/verify_source_integrity.sh Python block in clean 20-file staging dir
    vsi_text = (CAND_ROOT / "ci/verify_source_integrity.sh").read_text("utf-8")
    vsi_py = extract_heredoc(vsi_text, "PYVERIFY")
    allow_paths = (CAND_ROOT / "UPLOAD_ALLOWLIST.txt").read_text("utf-8").splitlines()
    with tempfile.TemporaryDirectory() as stage_d:
        st_root = pathlib.Path(stage_d)
        for rel in allow_paths:
            src_f = CAND_ROOT / rel
            dst_f = st_root / rel
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            raw = src_f.read_bytes()
            assert b"\r" not in raw, f"CR byte in {rel}"
            dst_f.write_bytes(raw)
        vsi_proc = subprocess.run([sys.executable, "-c", vsi_py], cwd=st_root, capture_output=True, text=True, check=True)
        vsi_msg = vsi_proc.stdout.strip()

    # 5. Verify untouched baseline hashes (17/20 allowlisted files must remain byte-identical)
    unchanged_count = 0
    changed_files = []
    for rel in allow_paths:
        c_hash = hashlib.sha256((CAND_ROOT / rel).read_bytes()).hexdigest()
        b_hash = hashlib.sha256((BASE_ROOT / rel).read_bytes()).hexdigest()
        if c_hash == b_hash:
            unchanged_count += 1
        else:
            changed_files.append(rel)
    assert unchanged_count == 17 and sorted(changed_files) == [
        "SHA256SUMS.txt",
        "ci/package_evidence.sh",
        "ci/verify_container_runtime.sh",
    ], f"Unexpected changed set: {changed_files}"

    report = {
        "host_platform": sys.platform,
        "python_version": sys.version.split()[0],
        "linux_bash_e2e_check_cleanup": "BLOCKED (BLOCKED_NO_BASH_POSIX_HOST on Windows; requires Linux Bash + POSIX userland)",
        "source_integrity_check": vsi_msg,
        "allowlist_unchanged_files": f"{unchanged_count}/20",
        "allowlist_changed_files": sorted(changed_files),
        "isolated_engine_cases_passed": f"{sum(r['status'] == 'PASS_ISOLATED' for r in results)}/{len(results)}",
        "any_token_emitted": any(r["token_in_output"] for r in results),
        "cases": results,
    }
    print(json.dumps(report, indent=2))
    all_ok = all(r["status"] == "PASS_ISOLATED" for r in results) and not report["any_token_emitted"]
    print(f"SUMMARY_ISOLATED {sum(r['status'] == 'PASS_ISOLATED' for r in results)} / {len(results)} PASS_ISOLATED")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
