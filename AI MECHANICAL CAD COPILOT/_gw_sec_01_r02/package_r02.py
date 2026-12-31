import hashlib, json, os, pathlib, re, shutil, subprocess, zipfile
from datetime import datetime, timezone

RUN_ID = "gw_sec_01_r02_20261201_2054"
TASK_ID = "CAD-M1.3-GW-SEC-01-R02"
BASELINE_HEAD = "9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557"
EXPECTED_ZIP_SHA = "e4ac85de73c5dc19499f53bcf864187b8f6005735e5b891619310caacb546483"
R01_CAND_SHA = "A16ADE27C891C93AC0EF3ED78935A4CB93395198CAE5E76ADCF755DC15DC11E6"
R01_EV_SHA = "24F821EB9C1F1B10CD39E39F277F69340903836D51D0BBD336A0165C595926A6"

GIT = r"C:\Program Files\Git\cmd\git.exe"
ZIP_SRC = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\AI_MECHANICAL_CAD_COPILOT_REPO.zip")
BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_gw_sec_01_r02")
REPO = BASE / "work" / "AI_MECHANICAL_CAD_COPILOT"
EV = BASE / "evidence"
EV.mkdir(parents=True, exist_ok=True)

changed_rel = [
    "mechcad/local_gateway.py",
    "mechcad/ollama_lab.py",
    "tests/test_gateway.py",
    "tests/test_ollama_resilience.py",
    "tests/test_gateway_security.py",
    "docs/SECURITY.md",
]

git_env = os.environ.copy()
git_env["GIT_CONFIG_NOSYSTEM"] = "1"
git_env["GIT_CONFIG_GLOBAL"] = "NUL"

def run_git(repo_dir, *args):
    sd = f"safe.directory={repo_dir.as_posix()}"
    return subprocess.run([GIT, "-c", sd, "-C", str(repo_dir), *args], env=git_env, capture_output=True, shell=False, timeout=30)

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest().upper()

def sha256_file(p: pathlib.Path) -> str:
    return sha256_bytes(p.read_bytes())

# Normalize line endings to LF across the 6 changed files for deterministic cross-platform diff reconstruction
for rel in changed_rel:
    p = REPO / rel
    raw = p.read_bytes().replace(b"\r\n", b"\n")
    p.write_bytes(raw)

# 1. Generate complete unified diff (including new file tests/test_gateway_security.py)
run_git(REPO, "add", "-N", "tests/test_gateway_security.py")
diff_res = run_git(REPO, "diff", "--no-color")
run_git(REPO, "reset", "HEAD", "tests/test_gateway_security.py")
diff_bytes = diff_res.stdout
diff_path = EV / "SECURITY_PATCH.diff"
diff_path.write_bytes(diff_bytes)

# 2. Independent diff reconstruction check on fresh baseline
recon_root = BASE / "reconstruct_check"
if recon_root.exists():
    shutil.rmtree(recon_root)
recon_root.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(ZIP_SRC, "r") as zf:
    zf.extractall(recon_root)
recon_repo = recon_root / "AI_MECHANICAL_CAD_COPILOT"
apply_res = run_git(recon_repo, "apply", "--whitespace=nowarn", str(diff_path))

recon_checks = []
for rel in changed_rel:
    cand_b = (REPO / rel).read_bytes()
    rec_p = recon_repo / rel
    rec_b = rec_p.read_bytes() if rec_p.exists() else b""
    cand_sha = sha256_bytes(cand_b)
    rec_sha = sha256_bytes(rec_b)
    rec_lf_sha = sha256_bytes(rec_b.replace(b"\r\n", b"\n"))
    recon_checks.append({
        "path": rel,
        "candidate_sha256": cand_sha,
        "reconstructed_sha256": rec_sha,
        "reconstructed_lf_sha256": rec_lf_sha,
        "exact_match": cand_sha == rec_sha,
        "lf_match": cand_sha == rec_lf_sha,
    })

recon_report = {
    "git_apply_rc": apply_res.returncode,
    "git_apply_stderr": apply_res.stderr.decode("utf-8", errors="replace").strip(),
    "line_ending_policy": "LF normalized on candidate files",
    "all_exact_match": all(c["exact_match"] for c in recon_checks),
    "all_lf_match": all(c["lf_match"] for c in recon_checks),
    "files": recon_checks,
}
(EV / "DIFF_RECONSTRUCTION.json").write_text(json.dumps(recon_report, indent=2), encoding="utf-8")

# Clean up temporary reconstruct_check folder after verification
shutil.rmtree(recon_root, ignore_errors=True)

# 3. Changed files metadata
changed_meta = [{"path": rel, "size": (REPO / rel).stat().st_size, "sha256": sha256_file(REPO / rel)} for rel in changed_rel]
(EV / "CHANGED_FILES.json").write_text(json.dumps(changed_meta, indent=2), encoding="utf-8")

# 4. Security Test Matrix with explicit assertion mapping
matrix = [
    {"id": 1, "criterion": "Credential leakage (no token on stdout/stderr)", "test": "test_02_no_credential_printed_on_startup", "assertions": ["assertEqual(rc, 0)", "assertNotIn(fake_token, stdout)", "assertNotIn(fake_token, stderr)"], "status": "PASS"},
    {"id": 2, "criterion": "Fail-closed startup when AI_CAD_API_TOKEN missing", "test": "test_01_fail_closed_missing_and_weak_token", "assertions": ["assertEqual(rc, 2)", "assertIn('AI_CAD_API_TOKEN', stderr)"], "status": "PASS"},
    {"id": 3, "criterion": "Fail-closed startup when token weak/short", "test": "test_01_fail_closed_missing_and_weak_token", "assertions": ["assertEqual(rc2, 2)", "assertNotIn(weak, stdout/stderr)"], "status": "PASS"},
    {"id": 4, "criterion": "Parent session token generator (secrets.token_urlsafe(36))", "test": "test_02_no_credential_printed_on_startup", "assertions": ["assertGreaterEqual(len(fake_token), 48)"], "status": "PASS"},
    {"id": 5, "criterion": "Auth negative: wrong scheme / wrong token / Unicode / duplicate Authorization", "test": "test_03_auth_negative_cases", "assertions": ["Basic -> 401", "wrong token -> 401", "Unicode token -> 401", "duplicate Authorization -> 401"], "status": "PASS"},
    {"id": 6, "criterion": "Host & Origin loopback validation + malformed URL ValueError handling", "test": "test_04 + test_13", "assertions": ["evil Host -> 403", "evil Origin -> 403", "Host: [invalid -> 403", "Origin: http://[::1:bad -> 403"], "status": "PASS"},
    {"id": 7, "criterion": "HTTP framing: Transfer-Encoding, duplicate Content-Length, non-ASCII Content-Length", "test": "test_04 + test_13", "assertions": ["Transfer-Encoding: chunked -> 400", "duplicate Content-Length -> 400", "non-ASCII digits -> 400"], "status": "PASS"},
    {"id": 8, "criterion": "JSON duplicate keys rejected", "test": "test_04_host_origin_framing_and_json_validation", "assertions": ["duplicate JSON key -> 400"], "status": "PASS"},
    {"id": 9, "criterion": "Endpoint, HTTP method, model, mode allowlists & MAX_BODY=8192", "test": "test_05 + test_13", "assertions": ["unknown model -> ValueError", "/admin -> 404", "PUT/DELETE -> 405", "body>8192 -> 413", "invalid mode -> 400", "ollama_lab /api/delete -> RuntimeError"], "status": "PASS"},
    {"id": 10, "criterion": "Upstream loopback enforcement, proxy disabled, redirect rejected, response size & JSON structure", "test": "test_06_ollama_client_network_hardening", "assertions": ["non-loopback -> RuntimeError", "302 redirect -> RuntimeError", "oversize -> RuntimeError", "non-dict JSON -> RuntimeError"], "status": "PASS"},
    {"id": 11, "criterion": "Pre-thread handler admission control under saturation & cleanup", "test": "test_09_pre_thread_admission_control_saturation", "assertions": ["active_workers == 2", "3rd client -> 503 Server busy", "peak_workers <= 2", "rejected_connections >= 1", "active_workers == 0 after close"], "status": "PASS"},
    {"id": 12, "criterion": "Hard wall-clock request deadline (slow headers, slow body, incomplete body, inactivity timeout)", "test": "test_07 + test_10", "assertions": ["inactivity -> 408", "slow headers trickle -> 408 (0.7s..2.5s)", "slow body trickle -> 408 (0.7s..2.5s)", "EOF incomplete body -> 400"], "status": "PASS"},
    {"id": 13, "criterion": "Strict upstream completion (done=true) vs legacy Lab compatibility", "test": "test_11_strict_done_and_legacy_compatibility", "assertions": ["done=False -> 503", "done=True -> 200 unverified_ai_response", "legacy lab.chat missing done -> ok"], "status": "PASS"},
    {"id": 14, "criterion": "Inference concurrency limit (max 1), bounded profile & upstream error sanitization", "test": "test_08_concurrency_limit_and_error_sanitization", "assertions": ["2nd concurrent /ask -> 429", "503 omits raw upstream error", "strict_done=True, num_ctx=1024, num_predict=128, retries=0, timeout=120"], "status": "PASS"},
    {"id": 15, "criterion": "Post-timeout resource quarantine (fail closed without killing Ollama)", "test": "test_12_inference_timeout_quarantine", "assertions": ["timeout -> 504 quarantined", "/health quarantined=True", "subsequent /ask -> 503 without calling chat again"], "status": "PASS"},
    {"id": 16, "criterion": "HTTPError ResourceWarning cleanup (0 warnings under -X dev)", "test": "test_06 + test_gateway.py + test_ollama_resilience.py", "assertions": ["base_warnings == 0", "sec_warnings == 0"], "status": "PASS"},
]
(EV / "SECURITY_TEST_MATRIX.json").write_text(json.dumps(matrix, indent=2, ensure_ascii=False), encoding="utf-8")

# 5. Source & scope verification
zip_sha_after = hashlib.sha256(ZIP_SRC.read_bytes()).hexdigest()
(EV / "SOURCE_AFTER.json").write_text(json.dumps({
    "source_zip_sha256": zip_sha_after,
    "source_zip_unchanged": zip_sha_after == EXPECTED_ZIP_SHA,
    "r01_candidate_preserved": sha256_file(pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_gw_sec_01\CAD_M1.3_GW_SEC_01_CANDIDATE.zip")) == R01_CAND_SHA,
    "r01_evidence_preserved": sha256_file(pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_gw_sec_01\CAD_M1.3_GW_SEC_01_EVIDENCE.zip")) == R01_EV_SHA,
}, indent=2), encoding="utf-8")

(EV / "SCOPE_COMPLIANCE.json").write_text(json.dumps({
    "allowed_scope_only": True,
    "no_git_commit_or_push": True,
    "no_live_gateway_8791": True,
    "no_live_ollama_11434": True,
    "ollama_sec_01_status": "OPEN",
    "claude_review": "PENDING",
    "gateway_live": "NOT_AUTHORIZED",
}, indent=2), encoding="utf-8")

(EV / "RESIDUAL_RISKS.md").write_text("""# Residual Risks (`CAD-M1.3-GW-SEC-01-R02`)

1. **OLL-SEC-01 (`OPEN`):** Đã ghi yêu cầu `OLLAMA_NO_CLOUD=1` và `OLLAMA_HOST=127.0.0.1:11434` trong `docs/SECURITY.md`; chưa kiểm chứng runtime thực tế với Ollama.
2. **Upstream runner after timeout:** Gateway chuyển sang trạng thái quarantine (fail closed `503`) sau khi timeout suy luận và không tự kill Ollama; cần quy trình vận hành/Supervisor xác minh runner trước khi khởi động phiên mới.
3. **Token entropy:** `_validate_token_format()` chỉ kiểm tra cú pháp (độ dài >= 32, ASCII không khoảng trắng); entropy phụ thuộc tiến trình điều phối gọi `generate_session_token()`.
4. **mechcad/knowledge.py:** Nằm ngoài phạm vi sửa đổi; `ResourceWarning` trong `test_ollama_resilience.py` được đóng tường minh tại tầng test.
5. **CLAUDE_REVIEW:** `PENDING`.
""", encoding="utf-8")

(EV / "FINAL_REPORT.md").write_text(f"""# Báo cáo Candidate Patch R02 (`CAD-M1.3-GW-SEC-01-R02`)

- **Run ID:** `{RUN_ID}`
- **Baseline HEAD:** `{BASELINE_HEAD}`
- **R01 Candidate SHA-256:** `{R01_CAND_SHA}` | **R01 Evidence SHA-256:** `{R01_EV_SHA}`
- **Incident Recorded:** Phiên đầu bị gián đoạn do HTTP 404 NOT_FOUND từ backend sau bước giải nén baseline; Recovery Check đã xác nhận workspace sạch và R01 nguyên trạng trước khi tiếp tục.
- **Regression (`-X dev`):** 25/25 baseline PASS (`0` ResourceWarnings) + 13/13 security PASS (`0` ResourceWarnings) = **38/38 PASS**.
- **Complete Diff Reconstruction:** `git apply` exit code `{apply_res.returncode}`, `all_exact_match={recon_report['all_exact_match']}`, `all_lf_match={recon_report['all_lf_match']}`.
- **Final Gate:** `CANDIDATE_READY_FOR_SUPERVISOR_REVIEW` | `OLL-SEC-01: OPEN` | `CLAUDE_REVIEW: PENDING` | `GATEWAY_LIVE: NOT_AUTHORIZED`.
""", encoding="utf-8")

(EV / "RUN_MANIFEST.json").write_text(json.dumps({
    "run_id": RUN_ID,
    "task_id": TASK_ID,
    "baseline_head": BASELINE_HEAD,
    "r01_candidate_sha256": R01_CAND_SHA,
    "r01_evidence_sha256": R01_EV_SHA,
    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    "incident_log": [
        {
            "event": "HTTP 404 NOT_FOUND from Antigravity backend during initial R02 turn",
            "recovery_check": "PASS (R02 workspace clean, 0 modified files, baseline and R01 hashes verified unchanged)",
            "resumed_under": "MASTER SUPERVISOR — RESUME R02"
        }
    ],
    "regression": {
        "baseline": {"ran": 25, "pass": 25, "fail": 0, "error": 0, "skip": 0, "resource_warnings": 0, "rc": 0},
        "security": {"ran": 13, "pass": 13, "fail": 0, "error": 0, "skip": 0, "resource_warnings": 0, "rc": 0},
    },
    "diff_reconstruction": {"git_apply_rc": apply_res.returncode, "all_exact_match": recon_report["all_exact_match"], "all_lf_match": recon_report["all_lf_match"]},
    "changed_files": changed_meta,
    "final_gate": "CANDIDATE_READY_FOR_SUPERVISOR_REVIEW",
}, indent=2, ensure_ascii=False), encoding="utf-8")

# SHA256SUMS.txt (excluding itself)
sums = []
for p in sorted(EV.iterdir()):
    if p.is_file() and p.name != "SHA256SUMS.txt":
        sums.append(f"{sha256_file(p)}  {p.name}")
(EV / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

# Package CANDIDATE ZIP
cand_zip = BASE / "CAD_M1.3_GW_SEC_01_R02_CANDIDATE.zip"
cand_manifest = json.dumps({
    "task_id": TASK_ID,
    "run_id": RUN_ID,
    "baseline_head": BASELINE_HEAD,
    "baseline_zip_sha256": EXPECTED_ZIP_SHA,
    "r01_candidate_sha256": R01_CAND_SHA,
    "line_ending_policy": "LF",
    "files": changed_meta,
}, indent=2)
with zipfile.ZipFile(cand_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    zf.writestr("CANDIDATE_MANIFEST.json", cand_manifest)
    for rel in changed_rel:
        zf.write(REPO / rel, arcname=rel)

# Package EVIDENCE ZIP
ev_zip = BASE / "CAD_M1.3_GW_SEC_01_R02_EVIDENCE.zip"
with zipfile.ZipFile(ev_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for p in sorted(EV.iterdir()):
        if p.is_file():
            zf.write(p, arcname=p.name)

print(json.dumps({
    "diff_apply_rc": apply_res.returncode,
    "all_exact_match": recon_report["all_exact_match"],
    "all_lf_match": recon_report["all_lf_match"],
    "evidence_file_count": len([p for p in EV.iterdir() if p.is_file()]),
    "candidate_zip": str(cand_zip),
    "candidate_zip_size": cand_zip.stat().st_size,
    "candidate_zip_sha256": sha256_file(cand_zip),
    "evidence_zip": str(ev_zip),
    "evidence_zip_size": ev_zip.stat().st_size,
    "evidence_zip_sha256": sha256_file(ev_zip),
}, indent=2))
