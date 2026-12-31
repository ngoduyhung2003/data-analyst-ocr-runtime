#!/usr/bin/env python3
"""Extended Linux/Bash acceptance suite (22 scenarios) for M3 Cleanup & Evidence Safety.
Preserves all 11 scenarios from ChatGPT's independent check_cleanup.py and adds 11 boundary scenarios.
Run on Linux: python3 handoff_tests/check_cleanup_extended.py PATH_TO_SOURCE_ROOT
No Docker, no network, no real credentials. Synthetic ephemeral hex token only.
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(sys.argv[1]).resolve()
RUNTIME = ROOT / "ci/verify_container_runtime.sh"
PACKAGE = ROOT / "ci/package_evidence.sh"
TOKEN = "0123456789abcdef" * 4

DOCKER = r"""#!/bin/bash
set -eu
case "$1" in
rm) exit 0;;
port) exit 0;;
stats) echo 'MOCK STATS';;
inspect) if [[ "$*" == *NetworkMode* ]]; then echo none; else echo 'MOCK INSPECT'; fi;;
run)
 if [[ "$*" == *'--entrypoint id'* ]]; then echo 10001
 elif [[ "$*" == *'app.load_config()'* ]]; then echo SECRET_CONFIG_INVALID; exit 1
 elif [[ "$*" == *'=== TESSERACT VERSION ==='* ]]; then echo 'MOCK INVENTORY'
 elif [[ "$*" == *'pip install'* ]]; then echo 'MOCK DEPS'
 elif [[ "$*" == *'runpy.run_path'* ]]; then echo 'SUMMARY 46 PASS'
 elif [[ "$*" == *'--generate-synthetic-pdf'* ]]; then printf '%%PDF-MOCK'
 elif [[ "$*" == *' -d '* ]]; then echo MOCK_CONTAINER
 else echo 'unhandled mock docker command' >&2; exit 88; fi;;
*) exit 89;;
esac
"""

PYMOCK = r"""#!/bin/bash
set -eu
if [[ "$*" == *'secrets.token_hex'* ]]; then printf '%s\n' "$MOCK_TOKEN"
elif [[ "$1" == 'tests/test_container_http_synthetic.py' ]]; then
  case "$MOCK_CASE" in
    runtime_fail_clean_diagnostics)
      echo 'FAIL synthetic assertion'
      exit 1;;
    runtime_fail_with_leak)
      printf '%s\n' "$MOCK_TOKEN" > "$MOCK_EVIDENCE/raw_fail.log"
      exit 1;;
    filename_leak)
      echo 'SUMMARY 29 PASS'
      : > "$MOCK_EVIDENCE/prefix_${MOCK_TOKEN}.log";;
    oversize_ceiling)
      echo 'SUMMARY 29 PASS'
      /usr/bin/python3 -c 'import pathlib, sys; pathlib.Path(sys.argv[1]).write_bytes(b"A"*10000010)' "$MOCK_EVIDENCE/big.log";;
    *)
      echo 'SUMMARY 29 PASS'
      case "$MOCK_CASE" in
        leak|cleanup_leak|scan_error_leak) printf '%s\n' "$MOCK_TOKEN" > "$MOCK_EVIDENCE/raw.log";;
        binary_leak) printf '\000%s\000' "$MOCK_TOKEN" > "$MOCK_EVIDENCE/raw.bin";;
      esac;;
  esac
else exec /usr/bin/python3 "$@"; fi
"""

RM = r"""#!/bin/bash
if [[ "$MOCK_CASE" == cleanup* && "$*" == *"$MOCK_WORK"* && "$1" == -rf ]]; then echo 'injected cleanup failure' >&2; exit 1; fi
exec /bin/rm "$@"
"""

GREP = r"""#!/bin/bash
if [[ "$*" == *"$MOCK_TOKEN"* ]]; then
  echo exact_scan >> "$MOCK_TRACE"
  if [[ "$MOCK_CASE" == scan_error* ]]; then exit 2; fi
fi
if [[ "$MOCK_CASE" == "package_grep_error" && "${MOCK_STAGE:-}" == "package" ]]; then
  exit 2
fi
exec /bin/grep "$@"
"""

MKTEMP = r"""#!/bin/bash
if [[ "$*" == '-d' ]]; then mkdir -p "$MOCK_WORK"; echo "$MOCK_WORK"; else exec /usr/bin/mktemp "$@"; fi
"""


def run_case(case: str) -> dict:
    do_runtime = case not in ("no_runtime", "forbidden_type", "named_secret")
    with tempfile.TemporaryDirectory(prefix="m3_ext_") as d:
        p = pathlib.Path(d)
        b = p / "bin"
        b.mkdir()
        e = p / "evidence"
        e.mkdir()
        w = p / "work"
        trace = p / "trace"
        for name, body in [
            ("docker", DOCKER),
            ("python3", PYMOCK),
            ("rm", RM),
            ("grep", GREP),
            ("mktemp", MKTEMP),
        ]:
            f = b / name
            f.write_text(body)
            f.chmod(0o755)
        base_env = dict(
            os.environ,
            PATH=str(b) + ":/usr/bin:/bin",
            MOCK_TOKEN=TOKEN,
            MOCK_CASE=case,
            MOCK_EVIDENCE=str(e),
            MOCK_WORK=str(w),
            MOCK_TRACE=str(trace),
        )

        def call_runtime():
            env = dict(base_env, MOCK_STAGE="runtime")
            return subprocess.run(
                ["bash", str(RUNTIME), "mock:image", str(e)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=25,
            )

        def call_package(img="mock:image"):
            env = dict(base_env, MOCK_STAGE="package")
            return subprocess.run(
                ["bash", str(PACKAGE), str(e), img],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=25,
            )

        r = call_runtime() if do_runtime else None
        if case == "post_scan_leak":
            (e / "late.log").write_text(TOKEN)
        elif case == "post_scan_modify_existing":
            (e / "container_identity.txt").write_text("RUNTIME_UID=10001\nTAMPERED=1\n")
        elif case == "post_scan_delete_file":
            (e / "container_stats.txt").unlink()
        elif case == "forged_receipt":
            (e / "SECRET_SCAN_RECEIPT.json").write_text('{"schema":"m3-evidence-scan-receipt-v1","scan_status":"CLEAN"}\n')
        elif case == "forbidden_type":
            (e / "synthetic.pdf").write_text("fixture")
        elif case == "named_secret":
            (e / "named.log").write_text("OCR_SANDBOX_SECRET=" + TOKEN)
        elif case == "symlink":
            (p / "outside").write_text(TOKEN)
            (e / "link.log").symlink_to(p / "outside")

        pkg_img = "other:image" if case == "wrong_image_tag_receipt" else "mock:image"
        q1 = call_package(pkg_img)
        q2 = call_package(pkg_img) if case == "replay_double_package" else None

        combined_out = q1.stdout + q1.stderr + (r.stdout + r.stderr if r else "") + (q2.stdout + q2.stderr if q2 else "")
        emitted = TOKEN in combined_out or TOKEN.upper() in combined_out

        runtime_rc = r.returncode if r else None
        package_rc = q1.returncode
        second_package_rc = q2.returncode if q2 else None
        exact_scan = trace.exists()

        if case == "clean":
            ok = runtime_rc == 0 and package_rc == 0 and exact_scan
        elif case == "cleanup_clean":
            ok = runtime_rc != 0 and package_rc == 0 and exact_scan
        elif case == "runtime_fail_clean_diagnostics":
            ok = runtime_rc != 0 and package_rc == 0 and exact_scan
        elif case == "replay_double_package":
            ok = runtime_rc == 0 and package_rc == 0 and second_package_rc != 0 and exact_scan
        else:
            ok = package_rc != 0 and (not do_runtime or exact_scan)
            if case in ("leak", "binary_leak", "cleanup_leak", "scan_error_leak", "scan_error_clean", "runtime_fail_with_leak", "filename_leak", "oversize_ceiling"):
                ok = ok and runtime_rc != 0

        return {
            "case": case,
            "runtime_rc": runtime_rc,
            "package_rc": package_rc,
            "second_package_rc": second_package_rc,
            "exact_scan": exact_scan,
            "blocked": (e / "UPLOAD_BLOCKED").exists(),
            "token_in_output": emitted,
            "acceptance": "PASS" if (ok and not emitted) else "FAIL",
        }


CASES = [
    # Original 11 baseline scenarios
    "clean",
    "leak",
    "binary_leak",
    "cleanup_leak",
    "scan_error_leak",
    "scan_error_clean",
    "post_scan_leak",
    "no_runtime",
    "forbidden_type",
    "named_secret",
    "symlink",
    # 11 extended boundary scenarios
    "cleanup_clean",
    "runtime_fail_clean_diagnostics",
    "runtime_fail_with_leak",
    "post_scan_modify_existing",
    "post_scan_delete_file",
    "forged_receipt",
    "wrong_image_tag_receipt",
    "replay_double_package",
    "package_grep_error",
    "filename_leak",
    "oversize_ceiling",
]

rows = [run_case(c) for c in CASES]
print(json.dumps(rows, indent=2))
print("SUMMARY", sum(r["acceptance"] == "PASS" for r in rows), "/", len(rows), "extended acceptance cases passed")
sys.exit(0 if all(r["acceptance"] == "PASS" for r in rows) else 1)
