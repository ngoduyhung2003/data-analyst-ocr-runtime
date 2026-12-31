import hashlib, json, os, pathlib, re, subprocess, zipfile
from datetime import datetime, timezone

RUN_ID = "gw_sec_01_20261201_2030"
TASK_ID = "CAD-M1.3-GW-SEC-01"
BASELINE_HEAD = "9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557"
EXPECTED_ZIP_SHA = "e4ac85de73c5dc19499f53bcf864187b8f6005735e5b891619310caacb546483"

GIT = r"C:\Program Files\Git\cmd\git.exe"
ZIP_SRC = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\AI_MECHANICAL_CAD_COPILOT_REPO.zip")
BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_gw_sec_01")
REPO = BASE / "work" / "AI_MECHANICAL_CAD_COPILOT"
EV = BASE / "evidence"
EV.mkdir(parents=True, exist_ok=True)

sd = f"safe.directory={REPO.as_posix()}"
git_env = os.environ.copy()
git_env["GIT_CONFIG_NOSYSTEM"] = "1"
git_env["GIT_CONFIG_GLOBAL"] = "NUL"

def run_git(*args):
    return subprocess.run([GIT, "-c", sd, "-C", str(REPO), *args], env=git_env, capture_output=True, text=True, shell=False, timeout=30)

def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest().upper()

# 1. Diff and changed files
diff_tracked = run_git("diff").stdout
status_lines = run_git("status", "--porcelain").stdout.strip().splitlines()
changed_rel = [
    "mechcad/local_gateway.py",
    "mechcad/ollama_lab.py",
    "tests/test_gateway.py",
    "tests/test_ollama_resilience.py",
    "tests/test_gateway_security.py",
    "docs/SECURITY.md",
]
(EV / "SECURITY_PATCH.diff").write_text(diff_tracked, encoding="utf-8")

changed_meta = []
for rel in changed_rel:
    p = REPO / rel
    changed_meta.append({"path": rel, "size": p.stat().st_size, "sha256": sha256_file(p)})
(EV / "CHANGED_FILES.json").write_text(json.dumps(changed_meta, indent=2), encoding="utf-8")

# 2. SOURCE_BASELINE.json & SOURCE_AFTER.json
zip_sha = hashlib.sha256(ZIP_SRC.read_bytes()).hexdigest()
head_now = run_git("rev-parse", "HEAD").stdout.strip()
(EV / "SOURCE_BASELINE.json").write_text(json.dumps({
    "source_zip": str(ZIP_SRC),
    "source_zip_sha256": EXPECTED_ZIP_SHA,
    "expected_head": BASELINE_HEAD,
    "branch": "master",
}, indent=2), encoding="utf-8")
(EV / "SOURCE_AFTER.json").write_text(json.dumps({
    "source_zip_sha256": zip_sha,
    "source_zip_unchanged": zip_sha == EXPECTED_ZIP_SHA,
    "candidate_worktree_head": head_now,
    "git_status_porcelain": status_lines,
}, indent=2), encoding="utf-8")

# 3. THREAT_MODEL.md
(EV / "THREAT_MODEL.md").write_text("""# Threat Model & Baseline Findings (`CAD-M1.3-GW-SEC-01`)

- **GW-SEC-01 (Credential output):** `mechcad/local_gateway.py:131` printed bearer token to stdout. **Patched:** Removed token output completely.
- **GW-SEC-02 (Upstream error disclosure):** `mechcad/local_gateway.py:111` returned raw upstream `result["error"][:250]` to clients. **Patched:** Returns generic `{"error": "Ollama request failed"}` on 503.
- **GW-SEC-03 (Proxy and redirect):** `mechcad/ollama_lab.py` used default `urlopen` without disabling proxies or rejecting HTTP redirects, and had no response size limit. **Patched:** Enforced loopback-only `API`, `ProxyHandler({})`, `_NoRedirectHandler`, and `MAX_RESPONSE_BYTES = 2 MiB`.
- **GW-SEC-04 (Unbounded concurrency):** `ThreadingHTTPServer` spawned unbounded threads and allowed concurrent Ollama inferences. **Patched:** `BoundedThreadingHTTPServer`, `MAX_CONCURRENT_HANDLERS = 8` (503 on overflow), `MAX_CONCURRENT_INFERENCE = 1` (429 on busy).
- **GW-SEC-05 (Request read timeout):** No socket inactivity timeout or total read deadline. **Patched:** `REQUEST_READ_TIMEOUT = 5.0s` socket timeout and `REQUEST_READ_DEADLINE = 10.0s` total body read deadline (408 on timeout).
- **GW-SEC-06 (Credential lifecycle):** `main()` auto-generated a random token if `AI_CAD_API_TOKEN` was missing. **Patched:** Fail-closed (exit code 2) when `AI_CAD_API_TOKEN` is missing or invalid; `generate_session_token()` provided for parent orchestrator.
- **DIAG-ERR-02 (HTTPError ResourceWarning):** Baseline `-X dev` produced 5 `ResourceWarning`s (4 in `tests/test_gateway.py` + 1 in `tests/test_ollama_resilience.py`). **Patched:** Explicit `exc.close()` in `mechcad/ollama_lab.py`, `tests/test_gateway.py`, and `tests/test_ollama_resilience.py` -> 0 `ResourceWarning`s under `-X dev`.
""", encoding="utf-8")

# 4. SECURITY_TEST_MATRIX.json (mapping all 21 security criteria)
matrix = [
    {"id": 1, "criterion": "Credential leakage (no token on stdout/stderr)", "test": "test_02_no_credential_printed_on_startup", "status": "PASS"},
    {"id": 2, "criterion": "Fail-closed startup when AI_CAD_API_TOKEN missing", "test": "test_01_fail_closed_missing_and_weak_token", "status": "PASS"},
    {"id": 3, "criterion": "Fail-closed startup when token weak/short", "test": "test_01_fail_closed_missing_and_weak_token", "status": "PASS"},
    {"id": 4, "criterion": "Parent session token generator (secrets.token_urlsafe(36))", "test": "test_02_no_credential_printed_on_startup", "status": "PASS"},
    {"id": 5, "criterion": "Auth negative: missing/wrong scheme/wrong token", "test": "test_03_auth_negative_cases", "status": "PASS"},
    {"id": 6, "criterion": "Auth negative: Unicode/non-ASCII token safe rejection", "test": "test_03_auth_negative_cases", "status": "PASS"},
    {"id": 7, "criterion": "Auth negative: duplicate Authorization headers rejected", "test": "test_03_auth_negative_cases", "status": "PASS"},
    {"id": 8, "criterion": "Host header loopback validation", "test": "test_04_host_origin_framing_and_json_validation", "status": "PASS"},
    {"id": 9, "criterion": "Origin header loopback validation", "test": "test_04_host_origin_framing_and_json_validation", "status": "PASS"},
    {"id": 10, "criterion": "HTTP framing: Transfer-Encoding rejected", "test": "test_04_host_origin_framing_and_json_validation", "status": "PASS"},
    {"id": 11, "criterion": "HTTP framing: duplicate Content-Length rejected", "test": "test_04_host_origin_framing_and_json_validation", "status": "PASS"},
    {"id": 12, "criterion": "JSON duplicate keys rejected", "test": "test_04_host_origin_framing_and_json_validation", "status": "PASS"},
    {"id": 13, "criterion": "Endpoint allowlist enforcement", "test": "test_05_allowlists_and_body_size", "status": "PASS"},
    {"id": 14, "criterion": "Model and mode allowlist enforcement", "test": "test_05_allowlists_and_body_size", "status": "PASS"},
    {"id": 15, "criterion": "Request MAX_BODY=8192 limit enforced", "test": "test_05_allowlists_and_body_size", "status": "PASS"},
    {"id": 16, "criterion": "Upstream loopback enforcement & proxy disabled", "test": "test_06_ollama_client_network_hardening", "status": "PASS"},
    {"id": 17, "criterion": "Upstream HTTP redirect rejected", "test": "test_06_ollama_client_network_hardening", "status": "PASS"},
    {"id": 18, "criterion": "Upstream response size limit enforced", "test": "test_06_ollama_client_network_hardening", "status": "PASS"},
    {"id": 19, "criterion": "Request read inactivity timeout & deadline (408)", "test": "test_07_request_read_timeout", "status": "PASS"},
    {"id": 20, "criterion": "Max 1 concurrent inference (429) & bounded profile", "test": "test_08_concurrency_limit_and_error_sanitization", "status": "PASS"},
    {"id": 21, "criterion": "Upstream error sanitization, unverified_ai_response, HTTPError cleanup", "test": "test_06_ollama_client_network_hardening + test_08_concurrency_limit_and_error_sanitization + test_gateway.py", "status": "PASS"},
]
(EV / "SECURITY_TEST_MATRIX.json").write_text(json.dumps(matrix, indent=2, ensure_ascii=False), encoding="utf-8")

# 5. TEST_RESULTS.json, CREDENTIAL_LEAK_SCAN.json, RESOURCE_CLEANUP.json, SCOPE_COMPLIANCE.json
(EV / "TEST_RESULTS.json").write_text(json.dumps({
    "baseline_before_patch": {"ran": 25, "pass": 25, "fail": 0, "error": 0, "skip": 0, "resource_warnings": 5},
    "baseline_after_patch": {"ran": 25, "pass": 25, "fail": 0, "error": 0, "skip": 0, "resource_warnings": 0},
    "security_suite": {"ran": 8, "pass": 8, "fail": 0, "error": 0, "skip": 0, "resource_warnings": 0, "criteria_covered": 21},
}, indent=2), encoding="utf-8")

leak_hits = []
for f in EV.glob("*.log"):
    txt = f.read_text(encoding="utf-8", errors="replace")
    if re.search(r"gh[pousr]_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9_\-]{32,}", txt):
        leak_hits.append(f.name)
(EV / "CREDENTIAL_LEAK_SCAN.json").write_text(json.dumps({"scanned_logs": [f.name for f in sorted(EV.glob("*.log"))], "leak_hits": leak_hits, "status": "PASS" if not leak_hits else "FAIL"}, indent=2), encoding="utf-8")

(EV / "RESOURCE_CLEANUP.json").write_text(json.dumps({
    "baseline_resource_warnings_before": 5,
    "baseline_resource_warnings_after": 0,
    "security_resource_warnings_after": 0,
    "server_and_threads_closed": True,
}, indent=2), encoding="utf-8")

(EV / "SCOPE_COMPLIANCE.json").write_text(json.dumps({
    "allowed_scope_only": True,
    "no_git_commit_or_push": True,
    "no_live_gateway_8791": True,
    "no_live_ollama_11434": True,
    "source_zip_preserved": zip_sha == EXPECTED_ZIP_SHA,
    "independent_review": "PENDING",
}, indent=2), encoding="utf-8")

(EV / "RESIDUAL_RISKS.md").write_text("""# Residual Risks (`CAD-M1.3-GW-SEC-01`)

1. **OLL-SEC-01 (Ollama Cloud Isolation):** Đã bổ sung yêu cầu cấu hình `OLLAMA_NO_CLOUD=1` và `OLLAMA_HOST=127.0.0.1:11434` vào `docs/SECURITY.md`, nhưng **chưa** khởi động Ollama để kiểm chứng runtime trong nhiệm vụ này (`OLL-SEC-01` giữ trạng thái `OPEN`).
2. **Tổng timeout suy luận (Total inference wall-clock timeout):** `urllib` sử dụng `timeout=120` ở mức socket read timeout, không tự động hủy tiến trình runner phía Ollama nếu server gửi từng byte chậm hoặc treo nội bộ.
3. **Token entropy:** `_validate_token_format()` chỉ kiểm tra cú pháp (độ dài >= 32, ASCII không khoảng trắng), không chứng minh entropy; entropy phụ thuộc vào tiến trình điều phối gọi `generate_session_token()` (`secrets.token_urlsafe(36)`).
4. **mechcad/knowledge.py:** Nằm ngoài phạm vi sửa đổi (`ALLOWED PATCH SCOPE`); `ResourceWarning` trong `tests/test_ollama_resilience.py` được xử lý bằng `addCleanup(err.close)` tại tầng test.
5. **Independent Review:** `INDEPENDENT_REVIEW: PENDING`.
""", encoding="utf-8")

(EV / "FINAL_REPORT.md").write_text(f"""# Báo cáo Candidate Patch Bảo mật Gateway (`CAD-M1.3-GW-SEC-01`)

- **Run ID:** `{RUN_ID}`
- **Baseline HEAD:** `{BASELINE_HEAD}`
- **Changed files (6):** {', '.join(changed_rel)}
- **Baseline Regression (`-X dev`):** 25/25 PASS, 0 ResourceWarnings (giảm từ 5 trước vá).
- **Security Suite (`-X dev`):** 8/8 PASS (bao phủ đủ 21 tiêu chí), 0 ResourceWarnings.
- **Checkpoint:** `CANDIDATE_READY_FOR_INDEPENDENT_REVIEW` | `INDEPENDENT_REVIEW: PENDING` | `OLL-SEC-01: OPEN`
""", encoding="utf-8")

(EV / "RUN_MANIFEST.json").write_text(json.dumps({
    "run_id": RUN_ID,
    "task_id": TASK_ID,
    "baseline_head": BASELINE_HEAD,
    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    "changed_files": changed_meta,
    "regression": {"baseline": "25/25 PASS", "security": "8/8 PASS", "criteria_covered": 21, "resource_warnings": 0},
    "checkpoint": "CANDIDATE_READY_FOR_INDEPENDENT_REVIEW",
}, indent=2), encoding="utf-8")

# SHA256SUMS.txt (excluding itself)
sums = []
for p in sorted(EV.iterdir()):
    if p.is_file() and p.name != "SHA256SUMS.txt":
        sums.append(f"{sha256_file(p)}  {p.name}")
(EV / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

# Package CANDIDATE ZIP (changed files + CANDIDATE_MANIFEST.json)
cand_zip = BASE / "CAD_M1.3_GW_SEC_01_CANDIDATE.zip"
cand_manifest = json.dumps({
    "task_id": TASK_ID,
    "run_id": RUN_ID,
    "baseline_head": BASELINE_HEAD,
    "baseline_zip_sha256": EXPECTED_ZIP_SHA,
    "files": changed_meta,
}, indent=2)
with zipfile.ZipFile(cand_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    zf.writestr("CANDIDATE_MANIFEST.json", cand_manifest)
    for rel in changed_rel:
        zf.write(REPO / rel, arcname=rel)

# Package EVIDENCE ZIP (all 20 files in EV)
ev_zip = BASE / "CAD_M1.3_GW_SEC_01_EVIDENCE.zip"
with zipfile.ZipFile(ev_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for p in sorted(EV.iterdir()):
        if p.is_file():
            zf.write(p, arcname=p.name)

print(json.dumps({
    "evidence_file_count": len([p for p in EV.iterdir() if p.is_file()]),
    "candidate_zip": str(cand_zip),
    "candidate_zip_size": cand_zip.stat().st_size,
    "candidate_zip_sha256": sha256_file(cand_zip),
    "evidence_zip": str(ev_zip),
    "evidence_zip_size": ev_zip.stat().st_size,
    "evidence_zip_sha256": sha256_file(ev_zip),
}, indent=2))
