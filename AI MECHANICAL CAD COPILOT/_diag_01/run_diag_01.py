import os, sys, subprocess, hashlib, pathlib, json, time, shutil, zipfile, re
from datetime import datetime, timezone

RUN_ID = "diag_01_20261201_1949"
TASK_ID = "CAD-M1.3-DIAG-01"
PY = r"C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe"
GIT = r"C:\Program Files\Git\cmd\git.exe"
ZIP_SRC = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\AI_MECHANICAL_CAD_COPILOT_REPO.zip")
BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_diag_01")
WORK = BASE / "work" / "AI_MECHANICAL_CAD_COPILOT"
EV = BASE / "evidence"
EV.mkdir(parents=True, exist_ok=True)

sd = f"safe.directory={WORK.as_posix()}"
git_env = os.environ.copy()
git_env["GIT_CONFIG_NOSYSTEM"] = "1"
git_env["GIT_CONFIG_GLOBAL"] = "NUL"

def run_git(*args):
    return subprocess.run([GIT, "-c", sd, "-C", str(WORK), *args], env=git_env, capture_output=True, text=True, shell=False, timeout=30)

def file_sha256(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest().upper()

# 01_ENVIRONMENT.json
env_info = {
    "run_id": RUN_ID,
    "task_id": TASK_ID,
    "python_executable": PY,
    "python_version": sys.version,
    "git_executable": GIT,
    "work_dir": str(WORK),
    "evidence_dir": str(EV),
}
(EV / "01_ENVIRONMENT.json").write_text(json.dumps(env_info, indent=2), encoding="utf-8")

# 02_SOURCE_BEFORE.txt
zip_sha_before = file_sha256(ZIP_SRC)
head_before = run_git("rev-parse", "HEAD").stdout.strip()
branch_before = run_git("symbolic-ref", "--short", "HEAD").stdout.strip()
status_before = run_git("status", "--porcelain").stdout.strip()
fsck_before = run_git("fsck", "--full", "--strict")
(EV / "02_SOURCE_BEFORE.txt").write_text(
    f"ZIP_SHA256={zip_sha_before}\nHEAD={head_before}\nBRANCH={branch_before}\nSTATUS={status_before!r}\nFSCK_RC={fsck_before.returncode}\n",
    encoding="utf-8"
)

# 03_DEPENDENCY_CHECK.txt
import ezdxf
(EV / "03_DEPENDENCY_CHECK.txt").write_text(
    f"ezdxf_version={ezdxf.__version__}\npython={PY}\n",
    encoding="utf-8"
)

# STEP 2: WINDOWS REGRESSION
t0 = time.monotonic()
reg_start = datetime.now(timezone.utc).isoformat()
reg_res = subprocess.run(
    [PY, "-m", "unittest", "discover", "-s", "tests", "-v"],
    cwd=str(WORK),
    capture_output=True,
    text=True,
    shell=False,
    timeout=180
)
reg_end = datetime.now(timezone.utc).isoformat()
reg_dur = round(time.monotonic() - t0, 3)

(EV / "04_REGRESSION_STDOUT.log").write_text(reg_res.stdout or "", encoding="utf-8")
(EV / "05_REGRESSION_STDERR.log").write_text(reg_res.stderr or "", encoding="utf-8")

m_ran = re.search(r"Ran (\d+) tests? in", reg_res.stderr or "")
ran_count = int(m_ran.group(1)) if m_ran else 0
reg_passed = (reg_res.returncode == 0 and ran_count == 25 and "OK" in (reg_res.stderr or ""))

# STEP 3: WINDOWS DIAGNOSTICS
diag_res = None
diag_start = None
diag_end = None
diag_dur = 0.0
latest_md_copied = False
latest_json_copied = False

if reg_passed:
    t1 = time.monotonic()
    diag_start = datetime.now(timezone.utc).isoformat()
    diag_res = subprocess.run(
        [PY, "diagnostics.py"],
        cwd=str(WORK),
        capture_output=True,
        text=True,
        shell=False,
        timeout=180
    )
    diag_end = datetime.now(timezone.utc).isoformat()
    diag_dur = round(time.monotonic() - t1, 3)
    (EV / "06_DIAGNOSTICS_STDOUT.log").write_text(diag_res.stdout or "", encoding="utf-8")
    (EV / "07_DIAGNOSTICS_STDERR.log").write_text(diag_res.stderr or "", encoding="utf-8")

    md_src = WORK / "reports" / "diagnostics" / "latest.md"
    json_src = WORK / "reports" / "diagnostics" / "latest.json"
    if md_src.exists():
        shutil.copy2(md_src, EV / "latest.md")
        latest_md_copied = True
    if json_src.exists():
        shutil.copy2(json_src, EV / "latest.json")
        latest_json_copied = True
else:
    (EV / "06_DIAGNOSTICS_STDOUT.log").write_text("NOT_RUN\n", encoding="utf-8")
    (EV / "07_DIAGNOSTICS_STDERR.log").write_text("NOT_RUN\n", encoding="utf-8")

# STEP 4: SOURCE PRESERVATION
zip_sha_after = file_sha256(ZIP_SRC)
head_after = run_git("rev-parse", "HEAD").stdout.strip()
diff_tracked = run_git("diff", "--name-only").stdout.strip()
(EV / "09_SOURCE_AFTER.txt").write_text(
    f"ZIP_SHA256={zip_sha_after}\nHEAD={head_after}\nDIFF_TRACKED={diff_tracked!r}\n",
    encoding="utf-8"
)
scope_ok = {
    "zip_unchanged": zip_sha_before == zip_sha_after,
    "head_unchanged": head_before == head_after,
    "tracked_files_unchanged": diff_tracked == "",
}
(EV / "10_SCOPE_COMPLIANCE.json").write_text(json.dumps(scope_ok, indent=2), encoding="utf-8")

exec_results = {
    "regression": {
        "rc": reg_res.returncode,
        "ran_count": ran_count,
        "passed": reg_passed,
        "start": reg_start,
        "end": reg_end,
        "duration_s": reg_dur,
    },
    "diagnostics": {
        "ran": diag_res is not None,
        "rc": diag_res.returncode if diag_res else None,
        "start": diag_start,
        "end": diag_end,
        "duration_s": diag_dur,
        "latest_md_copied": latest_md_copied,
        "latest_json_copied": latest_json_copied,
    }
}
(EV / "08_EXECUTION_RESULTS.json").write_text(json.dumps(exec_results, indent=2), encoding="utf-8")

manifest = {
    "run_id": RUN_ID,
    "task_id": TASK_ID,
    "head": head_after,
    "regression_rc": reg_res.returncode,
    "regression_count": ran_count,
    "diagnostics_rc": diag_res.returncode if diag_res else None,
    "scope_compliance": scope_ok,
}
(EV / "00_RUN_MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

# SHA256SUMS.txt (excluding itself)
sums_lines = []
for p in sorted(EV.iterdir()):
    if p.is_file() and p.name != "SHA256SUMS.txt":
        sums_lines.append(f"{file_sha256(p)}  {p.name}")
(EV / "SHA256SUMS.txt").write_text("\n".join(sums_lines) + "\n", encoding="utf-8")

# Package CAD_M1.3_DIAG_01_EVIDENCE.zip
ev_zip = BASE / "CAD_M1.3_DIAG_01_EVIDENCE.zip"
with zipfile.ZipFile(ev_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for p in sorted(EV.iterdir()):
        if p.is_file():
            zf.write(p, arcname=p.name)

print(json.dumps({
    "exec_results": exec_results,
    "scope_ok": scope_ok,
    "evidence_zip": str(ev_zip),
    "evidence_zip_size": ev_zip.stat().st_size,
    "evidence_zip_sha256": file_sha256(ev_zip),
}, indent=2))
