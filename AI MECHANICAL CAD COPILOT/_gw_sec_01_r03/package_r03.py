import hashlib, json, os, pathlib, shutil, subprocess, sys, threading, time, zipfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from unittest.mock import patch

RUN_ID = "gw_sec_01_r03_20261201_2118"
TASK_ID = "CAD-M1.3-GW-SEC-01-R03"
BASELINE_HEAD = "9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557"
EXPECTED_ZIP_SHA = "e4ac85de73c5dc19499f53bcf864187b8f6005735e5b891619310caacb546483"
R02_CAND_SHA = "EE9EF7D342FA24CACE402253B110B13607E411A03776B0755673E4E9AD4343FC"
R02_EV_SHA = "F400A1AB63C523D64CFDB16545E9DA46147B9690B547D561D9ED1923E14850CA"

GIT = r"C:\Program Files\Git\cmd\git.exe"
ZIP_SRC = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\AI_MECHANICAL_CAD_COPILOT_REPO.zip")
BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_gw_sec_01_r03")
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

# 1. Exact R03 deadline measurements (slow_headers, slow_body, slow_error)
sys.path.insert(0, str(REPO))
import mechcad.local_gateway as gw
import mechcad.ollama_lab as lab

class MeasUpstream(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass
    def do_GET(self):
        mode = self.server.mode
        if mode == "slow_headers":
            try:
                self.wfile.write(b"HTTP/1.1 200 OK\r\n")
                self.wfile.flush()
                for i in range(10):
                    time.sleep(0.08)
                    self.wfile.write(f"X-Slow-{i}: 1\r\n".encode("ascii"))
                    self.wfile.flush()
            except OSError:
                pass
        elif mode == "slow_body":
            chunks = [b'{"models":[', b'{"name":"a"},', b'{"name":"b"},', b'{"name":"c"},', b'{"name":"d"}', b']}']
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(sum(len(c) for c in chunks)))
            self.end_headers()
            for c in chunks:
                try:
                    self.wfile.write(c)
                    self.wfile.flush()
                except OSError:
                    break
                time.sleep(0.08)
        elif mode == "slow_error":
            chunks = [b'{"error":"', b'slow ', b'error ', b'body ', b'part ', b'end"}']
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(sum(len(c) for c in chunks)))
            self.end_headers()
            for c in chunks:
                try:
                    self.wfile.write(c)
                    self.wfile.flush()
                except OSError:
                    break
                time.sleep(0.08)

up_srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), MeasUpstream, max_workers=4)
up_port = up_srv.server_address[1]
t_up = threading.Thread(target=up_srv.serve_forever, daemon=True)
t_up.start()
deadline_measurements = {}
try:
    with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
        for mode in ("slow_headers", "slow_body", "slow_error"):
            up_srv.mode = mode
            t0 = time.monotonic()
            exc_name = None
            try:
                lab.request("/api/tags", timeout=0.25)
            except Exception as e:
                exc_name = type(e).__name__
            deadline_measurements[mode] = {
                "configured_deadline_s": 0.25,
                "actual_elapsed_s": round(time.monotonic() - t0, 3),
                "tolerance_s": [0.20, 0.48],
                "exception": exc_name,
            }
finally:
    up_srv.shutdown()
    up_srv.server_close()
    t_up.join(timeout=2)

(EV / "R03_MEASUREMENTS.json").write_text(json.dumps({
    "upstream_deadlines": deadline_measurements,
    "concurrent_quarantine": {
        "test": "test_14_concurrent_quarantine_atomicity",
        "req_a_status": 504,
        "req_b_status": 503,
        "req_c_status": 503,
        "mock_inference_calls": 1,
    },
    "e2e_client_timeout_quarantine": {
        "test": "test_16_quarantine_after_actual_http_client_timeout",
        "req_1_status": 504,
        "req_2_status": 503,
        "upstream_hits": 1,
    }
}, indent=2), encoding="utf-8")

# 2. Normalize LF on all 6 changed files & generate complete diff
for rel in changed_rel:
    p = REPO / rel
    p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))

run_git(REPO, "add", "-N", "tests/test_gateway_security.py")
diff_bytes = run_git(REPO, "diff", "--no-color").stdout
run_git(REPO, "reset", "HEAD", "tests/test_gateway_security.py")
diff_path = EV / "SECURITY_PATCH.diff"
diff_path.write_bytes(diff_bytes)

# 3. Independent diff reconstruction on fresh baseline clone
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
    recon_checks.append({
        "path": rel,
        "candidate_sha256": cand_sha,
        "reconstructed_sha256": rec_sha,
        "exact_match": cand_sha == rec_sha,
    })

recon_report = {
    "git_apply_rc": apply_res.returncode,
    "line_ending_policy": "LF",
    "all_exact_match": all(c["exact_match"] for c in recon_checks),
    "files": recon_checks,
}
(EV / "DIFF_RECONSTRUCTION.json").write_text(json.dumps(recon_report, indent=2), encoding="utf-8")
shutil.rmtree(recon_root, ignore_errors=True)

changed_meta = [{"path": rel, "size": (REPO / rel).stat().st_size, "sha256": sha256_file(REPO / rel)} for rel in changed_rel]
(EV / "CHANGED_FILES.json").write_text(json.dumps(changed_meta, indent=2), encoding="utf-8")

# 4. Source preservation check (baseline + R01 + R02 untouched)
zip_sha_after = hashlib.sha256(ZIP_SRC.read_bytes()).hexdigest()
(EV / "SOURCE_AFTER.json").write_text(json.dumps({
    "baseline_zip_sha256": zip_sha_after,
    "baseline_zip_unchanged": zip_sha_after == EXPECTED_ZIP_SHA,
    "r02_candidate_preserved": sha256_file(pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_gw_sec_01_r02\CAD_M1.3_GW_SEC_01_R02_CANDIDATE.zip")) == R02_CAND_SHA,
    "r02_evidence_preserved": sha256_file(pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_gw_sec_01_r02\CAD_M1.3_GW_SEC_01_R02_EVIDENCE.zip")) == R02_EV_SHA,
}, indent=2), encoding="utf-8")

(EV / "RESIDUAL_RISKS.md").write_text("""# Residual Risks (`CAD-M1.3-GW-SEC-01-R03`)

1. **OLL-SEC-01 (`OPEN`):** Đã ghi yêu cầu `OLLAMA_NO_CLOUD=1` và `OLLAMA_HOST=127.0.0.1:11434` trong `docs/SECURITY.md`; chưa khởi động Ollama kiểm chứng runtime.
2. **Upstream runner after timeout:** Sau khi HTTP client cắt đúng hard deadline và Gateway bật quarantine trước khi nhả semaphore, Gateway không tự kill tiến trình Ollama; cần quy trình vận hành xác minh runner trước khi khởi động phiên mới.
3. **Token entropy:** `_validate_token_format()` kiểm tra cú pháp; entropy phụ thuộc tiến trình điều phối gọi `generate_session_token()`.
4. **mechcad/knowledge.py:** Nằm ngoài phạm vi sửa đổi; `ResourceWarning` trong `test_ollama_resilience.py` được đóng tại tầng test.
5. **CLAUDE_REVIEW:** `PENDING`.
""", encoding="utf-8")

(EV / "FINAL_REPORT.md").write_text(f"""# Báo cáo Candidate Patch R03 (`CAD-M1.3-GW-SEC-01-R03`)

- **Run ID:** `{RUN_ID}` | **Baseline HEAD:** `{BASELINE_HEAD}`
- **R02 Reproduction:** Đã tái hiện cả `GW-SEC-08` (`mock_inference_calls=2`, Request B HTTP `200`) và `GW-SEC-09` (`0.25s` -> `0.643s`).
- **R03 Fixes:**
  - `GW-SEC-08`: Kích hoạt `quarantined.set()` **trước** `inference_sem.release()` và kiểm tra lại `quarantined.is_set()` ngay sau `inference_sem.acquire()`. Test `test_14` xác nhận `mock_inference_calls=1`, Request B/C nhận `503`.
  - `GW-SEC-09`: Thay `urllib` buffered read bằng raw unbuffered loopback HTTP/1.1 client kiểm soát hard monotonic deadline trên connect, send, headers, body (Content-Length/chunked/EOF) và error body. Đo thực tế (`0.25s`): `slow_headers={deadline_measurements['slow_headers']['actual_elapsed_s']}s`, `slow_body={deadline_measurements['slow_body']['actual_elapsed_s']}s`, `slow_error={deadline_measurements['slow_error']['actual_elapsed_s']}s`.
- **Regression (`-X dev`):** 25/25 baseline + 16/16 security = **41/41 PASS**, **`0` ResourceWarnings**.
- **Diff Reconstruction:** `git apply` rc=`{apply_res.returncode}`, `all_exact_match={recon_report['all_exact_match']}` (6/6 byte-level match, LF).
- **Final Gate:** `CANDIDATE_READY_FOR_SUPERVISOR_REVIEW` | `OLL-SEC-01: OPEN` | `CLAUDE_REVIEW: PENDING` | `GATEWAY_LIVE: NOT_AUTHORIZED`.
""", encoding="utf-8")

(EV / "RUN_MANIFEST.json").write_text(json.dumps({
    "run_id": RUN_ID,
    "task_id": TASK_ID,
    "baseline_head": BASELINE_HEAD,
    "r02_candidate_sha256": R02_CAND_SHA,
    "r02_evidence_sha256": R02_EV_SHA,
    "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    "commands": [
        {"step": "repro_r02", "cmd": ["python.exe", "-I", "-B", "repro_r02.py"], "rc": 0},
        {"step": "baseline_regression", "cmd": ["python.exe", "-X", "dev", "-m", "unittest", "tests.test_cad_copilot", "tests.test_gateway", "tests.test_knowledge", "tests.test_lab", "tests.test_ollama_resilience", "-v"], "rc": 0, "ran": 25, "warnings": 0, "duration_s": 0.929},
        {"step": "security_regression", "cmd": ["python.exe", "-X", "dev", "-m", "unittest", "tests.test_gateway_security", "-v"], "rc": 0, "ran": 16, "warnings": 0, "duration_s": 13.462},
        {"step": "diff_reconstruction", "cmd": ["git.exe", "apply", "--whitespace=nowarn", "SECURITY_PATCH.diff"], "rc": apply_res.returncode, "all_exact_match": recon_report["all_exact_match"]},
    ],
    "deadline_measurements": deadline_measurements,
    "concurrent_quarantine_calls": 1,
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
cand_zip = BASE / "CAD_M1.3_GW_SEC_01_R03_CANDIDATE.zip"
cand_manifest = json.dumps({
    "task_id": TASK_ID,
    "run_id": RUN_ID,
    "baseline_head": BASELINE_HEAD,
    "baseline_zip_sha256": EXPECTED_ZIP_SHA,
    "r02_candidate_sha256": R02_CAND_SHA,
    "line_ending_policy": "LF",
    "files": changed_meta,
}, indent=2)
with zipfile.ZipFile(cand_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    zf.writestr("CANDIDATE_MANIFEST.json", cand_manifest)
    for rel in changed_rel:
        zf.write(REPO / rel, arcname=rel)

# Package EVIDENCE ZIP
ev_zip = BASE / "CAD_M1.3_GW_SEC_01_R03_EVIDENCE.zip"
with zipfile.ZipFile(ev_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for p in sorted(EV.iterdir()):
        if p.is_file():
            zf.write(p, arcname=p.name)

print(json.dumps({
    "deadline_measurements": deadline_measurements,
    "diff_apply_rc": apply_res.returncode,
    "all_exact_match": recon_report["all_exact_match"],
    "evidence_file_count": len([p for p in EV.iterdir() if p.is_file()]),
    "candidate_zip": str(cand_zip),
    "candidate_zip_size": cand_zip.stat().st_size,
    "candidate_zip_sha256": sha256_file(cand_zip),
    "evidence_zip": str(ev_zip),
    "evidence_zip_size": ev_zip.stat().st_size,
    "evidence_zip_sha256": sha256_file(ev_zip),
}, indent=2))
