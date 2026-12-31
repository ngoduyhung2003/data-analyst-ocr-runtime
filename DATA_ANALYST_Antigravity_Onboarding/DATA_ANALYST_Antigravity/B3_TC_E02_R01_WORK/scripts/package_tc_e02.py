import hashlib
import json
import pathlib
import platform
import shutil
import subprocess
import sys
import zipfile

root = pathlib.Path(".").resolve()
work = root / "B3_TC_E02_R01_WORK"
impl = work / "isolated_impl"
ev_dir = impl / "evidence"
ev_dir.mkdir(parents=True, exist_ok=True)
node_exe = root / "TOOLS" / "node-v24.24.0-win-x64" / "node.exe"
zip_out = root / "DATA_ANALYST_B3_TC_E02_ANTIGRAVITY_R01_CANDIDATE.zip"

z1 = pathlib.Path(
    r"C:\Users\Asus-FPT\.gemini\antigravity\brain\928995f6-a5c1-43e6-b2a5-20ede7312cbb\.user_uploaded\media_1798548910608_9e2b5308.zip"
)
z2 = pathlib.Path(
    r"C:\Users\Asus-FPT\.gemini\antigravity\brain\928995f6-a5c1-43e6-b2a5-20ede7312cbb\.user_uploaded\media_1798548910608_dc831a96.zip"
)


def sha(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def normalize_lf(p: pathlib.Path):
    b = p.read_bytes()
    lf = b.replace(b"\r\n", b"\n")
    if lf != b:
        p.write_bytes(lf)


# 1. Normalize ONLY newly authored files to LF (never touch copied baseline files!)
new_files = [
    "src/gas_handoff_boundary.js",
    "src/trusted_capture_runtime.js",
    "src/trusted_capture_verifier.js",
    "test/trusted_capture_authority.test.js",
    "TRUST_BOUNDARY_AND_THREAT_MODEL.md",
    "ARCHITECTURE_DECISION.md",
    "ROLLBACK.md",
    "README.md",
]
for rel in new_files:
    normalize_lf(impl / rel)

# 2. Write factual capability_inventory.json (no secrets)
cap_inv = {
    "task_id": "DA-B3-TC-E02-ANTIGRAVITY-R01",
    "observed_at": "2026-12-29T20:03:00+07:00",
    "os": {"platform": platform.platform(), "arch": platform.machine()},
    "windows_principal": {
        "account": "laptop-tc7cenai\\asus-fpt",
        "sid": "S-1-5-21-4289134530-110986745-2926543397-1001",
        "is_admin": False,
        "auth_type": "NTLM",
        "enabled_privileges": ["SeChangeNotifyPrivilege"],
        "separation_of_duties": False,
    },
    "runtimes": {
        "python": {
            "version": sys.version.split()[0],
            "python3_spawn_ok": True,
            "stdlib_crypto": ["ssl", "hmac", "hashlib", "sqlite3"],
            "third_party_crypto": [],
        },
        "node": {
            "version": subprocess.check_output([str(node_exe), "-v"], text=True).strip(),
            "ed25519_verified": True,
            "node_sqlite_verified": True,
            "webcrypto_available": True,
        },
    },
    "os_key_management": {
        "dpapi_loaded": True,
        "cng_software_ksp": "Microsoft Software Key Storage Provider",
        "tpm_present": True,
        "tpm_version": "2.0",
        "tpm_manufacturer": "AMD",
        "tpm_initialized": True,
        "real_root_eligible_on_single_user_host": False,
        "reason": "Single standard user principal shares signing and file-edit boundary; hardware/DPAPI prevents export but not same-user signing oracle or collector/verifier modification.",
    },
    "sandbox_gas_from_evidence": {
        "script_id": "1kX633dtTQOEwzwTE1nvrCFZD49u1x0N14sXjyDFBdBgoYy4dCHmrH4PP",
        "spreadsheet_id": "1awaIB8ksA-qCaTaMO3zOoFFoSlmSLnl23peRPLsdZ24",
        "deployment_state": "MUTABLE_HEAD_0_DEPLOYMENTS_0_ARCHIVED_VERSIONS",
        "operator_role": "Owner_only_same_as_workbook_and_drive_sample_ACL",
        "real_root": None,
    },
}
(ev_dir / "capability_inventory.json").write_bytes((json.dumps(cap_inv, indent=2) + "\n").encode("utf-8"))

# 3. Run syntax checks and full adversarial suite, capture verbatim log
node_ver = subprocess.check_output([str(node_exe), "-v"], text=True).strip()
py_ver = subprocess.check_output(["python3", "--version"], text=True).strip()
for rel in new_files[:4]:
    chk = subprocess.run([str(node_exe), "--check", str(impl / rel)], capture_output=True, text=True)
    assert chk.returncode == 0, f"Syntax fail {rel}: {chk.stderr}"

run = subprocess.run(
    [str(node_exe), str(impl / "test" / "trusted_capture_authority.test.js")],
    capture_output=True,
    text=True,
)
assert run.returncode == 0, run.stdout + run.stderr

log_text = (
    f"node={node_ver} python3={py_ver}\n"
    "SYNTAX PASS: src/gas_handoff_boundary.js, src/trusted_capture_runtime.js, src/trusted_capture_verifier.js, test/trusted_capture_authority.test.js\n"
    "=== DA-B3-TC-E02-ANTIGRAVITY-R01 ADVERSARIAL & INTEGRATION VERIFICATION ===\n"
    + run.stdout.replace("\r\n", "\n")
)
(ev_dir / "tc_e02_adversarial_test.log").write_bytes(log_text.encode("utf-8"))

# 4. Compute runtimeCodePin directly from node module
rc_pin = subprocess.check_output(
    [
        str(node_exe),
        "-e",
        "const {computeRuntimeCodePin}=require('./B3_TC_E02_R01_WORK/isolated_impl/src/trusted_capture_runtime'); console.log(computeRuntimeCodePin().pin);",
    ],
    text=True,
).strip()

# 5. Build MANIFEST.json
all_files_pre = sorted(
    [
        p.relative_to(impl).as_posix()
        for p in impl.rglob("*")
        if p.is_file() and p.name not in ("MANIFEST.json", "SHA256SUMS.txt") and "__pycache__" not in p.parts
    ]
)

file_inv = {rel: {"bytes": (impl / rel).stat().st_size, "sha256": sha(impl / rel)} for rel in all_files_pre}

manifest = {
    "schema_version": 1,
    "task_id": "DA-B3-TC-E02-ANTIGRAVITY-R01",
    "generated_at": "2026-12-29T20:04:00+07:00",
    "authorization": "LOCAL_READ_ONLY_DISCOVERY_PLUS_ISOLATED_IMPLEMENTATION_AND_TESTING",
    "production_authorized": False,
    "real_root": None,
    "status_by_scope": {
        "isolated_tc_e02_capture_sign_verify_and_custody_policy": "PASS_ISOLATED",
        "historical_r17_63_r01_46_range206_54": "PRESERVED_UNCHANGED_NOT_RERUN",
        "tc01_tc02_sandbox_runtime": "PARTIAL",
        "tc03_tc_e02_real_custody_independence": "BLOCKED",
        "provider_and_queue_admission": "BLOCKED",
        "production": "HOLD",
    },
    "runtime_code_pin_sha256": rc_pin,
    "input_provenance": {
        "DA_B3_EXCHANGE_DOCUMENT_AUTHORITY_R01_RANGE_206_ISOLATED.zip": {
            "sha256": sha(z1),
            "manifest_verified": "36/36",
        },
        "DA_B3_TRUSTED_CAPTURE_RUNTIME_R01_EVIDENCE.zip": {
            "sha256": sha(z2),
            "manifest_verified": "5/5",
        },
        "MASTER_HANDOVER_V1.3": "NOT_PRESENT_IN_LOCAL_WORKSPACE",
        "DATA_ANALYST_CAPABILITY_REGISTRY_V1.3.md": "NOT_PRESENT_IN_LOCAL_WORKSPACE",
    },
    "test_summary": {
        "suite": "test/trusted_capture_authority.test.js",
        "runtime": f"Node {node_ver} + {py_ver}",
        "passed": 16,
        "total": 16,
        "failed": 0,
        "e2e_16part_range206_bytes": 7868701,
        "adversarial_classes_verified": 8,
        "red_team_checks_verified": 4,
        "live_network_calls": 0,
        "real_keys_created": 0,
    },
    "new_additive_files": new_files + ["evidence/capability_inventory.json", "evidence/tc_e02_adversarial_test.log"],
    "deliverable_files": file_inv,
    "minimum_missing_conditions_for_one_real_bctc": [
        "Provision an independently governed capture runtime principal separated from SANDBOX Apps Script mutable HEAD, workbook/queue Owner mutability, and local single-user Windows edits, executing a reviewed SHA-256-pinned code image.",
        "Provision the real Ed25519 keypair strictly inside that independent custody boundary (never synthetic, never single-user DPAPI/CNG/TPM, never blind-signing) and pin REAL_ROOT out-of-band with explicit Owner approval.",
        "Execute one bounded fresh official HNX/VSDC/profile/article/PDF capture (<=24h) under honest HTTP 200 or HTTP 206 Range 524,288B strong ETag + If-Match with immutable readback.",
        "After real Exchange Document Authority PASS, separately review and approve a scoped admission bridge preserving Worker lease, row identity, and R17 binding without bypassing provider.js or Issuer Authority.",
    ],
}
(impl / "MANIFEST.json").write_bytes((json.dumps(manifest, indent=2) + "\n").encode("utf-8"))

# 6. Write SHA256SUMS.txt
sum_files = sorted(all_files_pre + ["MANIFEST.json"])
sums_txt = "\n".join(f"{sha(impl / rel)}  {rel}" for rel in sum_files) + "\n"
(impl / "SHA256SUMS.txt").write_bytes(sums_txt.encode("utf-8"))

# 7. Package deterministic ZIP
zip_files = sorted(sum_files + ["SHA256SUMS.txt"])
with zipfile.ZipFile(zip_out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
    for rel in zip_files:
        info = zipfile.ZipInfo(rel, date_time=(2026, 12, 29, 20, 4, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(info, (impl / rel).read_bytes())

print(f"PACKAGED: {zip_out.name} ({zip_out.stat().st_size} bytes)")
print(f"ZIP_SHA256: {sha(zip_out)}")
print(f"RUNTIME_CODE_PIN: {rc_pin}")

# 8. Clean unpack verification & replay from unpacked archive
verify_dir = work / "verify_unpack"
if verify_dir.exists():
    shutil.rmtree(verify_dir)
verify_dir.mkdir(parents=True)
with zipfile.ZipFile(zip_out, "r") as zf:
    zf.extractall(verify_dir)

sum_lines = [l.strip() for l in (verify_dir / "SHA256SUMS.txt").read_text("utf-8").splitlines() if l.strip()]
for l in sum_lines:
    exp, rel = l.split(None, 1)
    act = sha(verify_dir / rel)
    assert act == exp, f"Unpack SHA256 mismatch: {rel}"
print(f"UNPACK SHA256SUMS: {len(sum_lines)}/{len(sum_lines)} MATCH")

replay = subprocess.run(
    [str(node_exe), str(verify_dir / "test" / "trusted_capture_authority.test.js")],
    capture_output=True,
    text=True,
    check=True,
)
assert "TOTAL 16/16" in replay.stdout
print("UNPACK REPLAY: PASS 16/16")

print("\n=== NEW / KEY DELIVERABLE SHA256 ===")
for rel in [
    "src/gas_handoff_boundary.js",
    "src/trusted_capture_runtime.js",
    "src/trusted_capture_verifier.js",
    "test/trusted_capture_authority.test.js",
    "evidence/tc_e02_adversarial_test.log",
    "evidence/capability_inventory.json",
    "TRUST_BOUNDARY_AND_THREAT_MODEL.md",
    "ARCHITECTURE_DECISION.md",
    "ROLLBACK.md",
    "README.md",
    "MANIFEST.json",
    "SHA256SUMS.txt",
]:
    fp = verify_dir / rel
    print(f"{sha(fp)}  {rel} ({fp.stat().st_size} B)")
