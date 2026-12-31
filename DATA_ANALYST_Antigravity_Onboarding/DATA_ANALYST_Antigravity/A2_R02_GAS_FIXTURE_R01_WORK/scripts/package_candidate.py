import hashlib
import json
import pathlib
import shutil
import subprocess
import zipfile

root = pathlib.Path(".").resolve()
work = root / "A2_R02_GAS_FIXTURE_R01_WORK"
pkg = work / "package"
r02_src = work / "r02_source"
base_in = work / "inputs" / "baseline"
cand_in = work / "inputs" / "r02_candidate"
node_exe = root / "TOOLS" / "node-v24.24.0-win-x64" / "node.exe"
zip_out = root / "DATA_ANALYST_A2_R02_GAS_FIXTURE_R01_CANDIDATE.zip"

uploaded_base_zip = pathlib.Path(
    r"C:\Users\Asus-FPT\.gemini\antigravity\brain\928995f6-a5c1-43e6-b2a5-20ede7312cbb\.user_uploaded\media_1798291150602_b4a76b87.zip"
)
uploaded_cand_zip = pathlib.Path(
    r"C:\Users\Asus-FPT\.gemini\antigravity\brain\928995f6-a5c1-43e6-b2a5-20ede7312cbb\.user_uploaded\media_1798291150602_6d0e07bc.zip"
)


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def normalize_lf(p: pathlib.Path):
    data = p.read_bytes()
    lf = data.replace(b"\r\n", b"\n")
    if lf != data:
        p.write_bytes(lf)


# 1. Normalize authored files to LF
for name in [
    "DA_A2_R02_GasFixture.gs",
    "test_gas_fixture_r01.cjs",
    "PREFLIGHT_CHECKLIST.md",
    "ACCEPTANCE_PROCEDURE.md",
    "README_FIRST.md",
]:
    normalize_lf(pkg / name)

# 2. Rebuild dependency_map.json against final LF-normalized fixture
subprocess.run(["python", str(work / "scripts" / "build_dep_map.py")], check=True)
normalize_lf(pkg / "dependency_map.json")

# 3. Re-run syntax checks and full test suite to capture verbatim test_execution.log
ver = subprocess.run([str(node_exe), "-v"], capture_output=True, text=True, check=True).stdout.strip()
syn1 = subprocess.run(
    [str(node_exe), "--check"],
    input=(pkg / "DA_A2_R02_GasFixture.gs").read_text("utf-8"),
    capture_output=True,
    text=True,
)
assert syn1.returncode == 0, syn1.stderr
syn2 = subprocess.run(
    [str(node_exe), "--check", str(pkg / "test_gas_fixture_r01.cjs")],
    capture_output=True,
    text=True,
)
assert syn2.returncode == 0, syn2.stderr

test_run = subprocess.run(
    [
        str(node_exe),
        str(pkg / "test_gas_fixture_r01.cjs"),
        str(pkg / "DA_A2_R02_GasFixture.gs"),
        str(r02_src / "Ma.gs"),
        str(r02_src / "SangLocThiTruong.gs"),
    ],
    capture_output=True,
    text=True,
)
assert test_run.returncode == 0, test_run.stdout + test_run.stderr

log_text = (
    f"{ver}\n"
    "DA_A2_R02_GasFixture.gs SYNTAX PASS\n"
    "test_gas_fixture_r01.cjs SYNTAX PASS\n"
    "=== GAS FIXTURE R01 OFFLINE VERIFICATION ===\n"
    + test_run.stdout.replace("\r\n", "\n")
)
(pkg / "test_execution.log").write_bytes(log_text.encode("utf-8"))

# 4. Build MANIFEST.json
content_files = [
    "ACCEPTANCE_PROCEDURE.md",
    "DA_A2_R02_GasFixture.gs",
    "PREFLIGHT_CHECKLIST.md",
    "README_FIRST.md",
    "dependency_map.json",
    "test_execution.log",
    "test_gas_fixture_r01.cjs",
]

file_inventory = {}
for fname in content_files:
    fp = pkg / fname
    file_inventory[fname] = {
        "bytes": fp.stat().st_size,
        "sha256": sha256_file(fp),
    }

manifest = {
    "schema_version": 1,
    "task_id": "DA-A2-R02-GAS-FIXTURE-R01",
    "authorization": "OFFLINE_ONLY",
    "generated_at": "2026-12-26T20:47:00+07:00",
    "status": "PASS_ISOLATED",
    "production_patch_created": False,
    "historical_35_tests_rerun": False,
    "historical_checkpoint": {
        "baseline_provenance": "PASS_ISOLATED",
        "r02_patch_binding": "PASS_ISOLATED",
        "candidate_integrity": "SUPERVISOR_VERIFIED_9_OF_9",
        "historical_tests": "PASS_35_OF_35",
    },
    "gate_status": {
        "B01_properties_namespace_isolation": "CLOSED_OFFLINE_PASS_ISOLATED",
        "B02_network_ssi_gemini_block_synthetic_transport": "CLOSED_OFFLINE_PASS_ISOLATED",
        "B03_sheets_bounded_scratch_no_insert": "CLOSED_OFFLINE_PASS_ISOLATED",
        "G1_executable_gas_fixture": "PASS_ISOLATED_PENDING_SANDBOX_EXECUTION",
        "G2_rollback_ownership_guard_readback": "PASS_ISOLATED_PENDING_SANDBOX_EXECUTION",
        "SANDBOX_ACCEPTANCE": "NOT_STARTED_REQUIRES_WORK_A2_EXECUTION",
        "PRODUCTION": "UNTOUCHED_BLOCKED",
    },
    "input_provenance": {
        "baseline_zip_sha256": sha256_file(uploaded_base_zip),
        "r02_candidate_zip_sha256": sha256_file(uploaded_cand_zip),
        "baseline_ma_raw_sha256": sha256_file(base_in / "Mã.gs"),
        "baseline_sangloc_raw_sha256": sha256_file(base_in / "SangLocThiTruong.gs"),
        "patch_from_owner_source_sha256": sha256_file(cand_in / "PATCH_FROM_OWNER_SOURCE.patch"),
        "normalized_ma_unchanged_sha256": sha256_file(r02_src / "Ma.gs"),
        "r02_normalized_sangloc_sha256": sha256_file(r02_src / "SangLocThiTruong.gs"),
    },
    "offline_test_summary": {
        "runtime": f"Node {ver}",
        "total_tests": 15,
        "passed_tests": 15,
        "failed_tests": 0,
        "measured": {
            "directory_records": 2269,
            "directory_chunks": 5,
            "directory_bytes": 29679,
            "invocation_1_ohlc_requests": 2,
            "invocation_2_ohlc_requests": 6,
            "total_simulated_ohlc_requests": 8,
            "finished_symbols": 7,
            "fresh_candidates": 7,
            "checkpoint_bytes": 3603,
            "ohlc_run_rows": 2,
            "summary_rows": 1,
            "network_calls": 0,
            "ssi_auth_calls": 0,
            "gemini_calls": 0,
            "sheets_created": 0,
            "rows_inserted": 0,
        },
        "fail_closed_verified": [
            "missing_chunk",
            "wrong_hash",
            "wrong_day",
            "namespace_collision",
            "scratch_range_collision",
            "insufficient_capacity_properties_and_sheets",
            "unexpected_network_ssi_gemini_external",
            "rollback_ownership_guard_denied",
            "rollback_readback_failure_detected",
        ],
    },
    "deliverable_files": file_inventory,
    "remaining_conditions_for_ready_for_approval": [
        "Supervisor verification of DATA_ANALYST_A2_R02_GAS_FIXTURE_R01_CANDIDATE.zip SHA-256 and MANIFEST.json.",
        "Independent provenance match of live SANDBOX Ma.gs and SangLocThiTruong.gs HEAD (owner-supplied source not independently matched offline).",
        "Work A2 execution of PREFLIGHT_CHECKLIST.md and ACCEPTANCE_PROCEDURE.md (Preflight -> Persist -> independent Resume -> Rollback) on real SANDBOX GAS runtime with real Script Properties capacity and real Google Sheets Date/JSON + rollback readback evidence.",
    ],
}

manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
(pkg / "MANIFEST.json").write_bytes(manifest_bytes)

# 5. Generate SHA256SUMS.txt (all files except SHA256SUMS.txt)
sum_files = sorted(content_files + ["MANIFEST.json"])
sums_lines = [f"{sha256_file(pkg / f)}  {f}" for f in sum_files]
(pkg / "SHA256SUMS.txt").write_bytes(("\n".join(sums_lines) + "\n").encode("utf-8"))

# 6. Create deterministic zip in workspace root
all_zip_files = sorted(sum_files + ["SHA256SUMS.txt"])
with zipfile.ZipFile(zip_out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
    for fname in all_zip_files:
        info = zipfile.ZipInfo(fname, date_time=(2026, 12, 26, 20, 47, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(info, (pkg / fname).read_bytes())

zip_hash = sha256_file(zip_out)
print(f"PACKAGED: {zip_out.name} ({zip_out.stat().st_size} bytes)")
print(f"ZIP_SHA256: {zip_hash}")

# 7. Clean unpack verification
verify_dir = work / "verify_unpack"
if verify_dir.exists():
    shutil.rmtree(verify_dir)
verify_dir.mkdir(parents=True)
with zipfile.ZipFile(zip_out, "r") as zf:
    zf.extractall(verify_dir)

# Verify SHA256SUMS.txt inside unpacked zip
unpacked_sums = [
    l.strip()
    for l in (verify_dir / "SHA256SUMS.txt").read_text("utf-8").splitlines()
    if l.strip()
]
for line in unpacked_sums:
    exp, fn = line.split()
    act = sha256_file(verify_dir / fn)
    assert act == exp, f"Unpack SHA256 mismatch for {fn}: {act} != {exp}"
print(f"UNPACK SHA256SUMS CHECK: {len(unpacked_sums)}/{len(unpacked_sums)} PASS")

# Verify test replay directly from unpacked zip (co-loaded AND standalone)
replay_co = subprocess.run(
    [
        str(node_exe),
        str(verify_dir / "test_gas_fixture_r01.cjs"),
        str(verify_dir / "DA_A2_R02_GasFixture.gs"),
        str(r02_src / "Ma.gs"),
        str(r02_src / "SangLocThiTruong.gs"),
    ],
    capture_output=True,
    text=True,
    check=True,
)
assert "TOTAL 15/15" in replay_co.stdout

replay_sa = subprocess.run(
    [
        str(node_exe),
        str(verify_dir / "test_gas_fixture_r01.cjs"),
        str(verify_dir / "DA_A2_R02_GasFixture.gs"),
    ],
    capture_output=True,
    text=True,
    check=True,
)
assert "TOTAL 14/14" in replay_sa.stdout

print("UNPACK REPLAY (co-loaded with Ma.gs + R02 SangLocThiTruong.gs): PASS 15/15")
print("UNPACK REPLAY (standalone without Ma.gs / SangLocThiTruong.gs): PASS 14/14")
print("=== DELIVERABLE SHA256SUMS ===")
for fn in all_zip_files:
    fp = verify_dir / fn
    print(f"{sha256_file(fp)}  {fn} ({fp.stat().st_size} bytes)")
