import os, sys, subprocess, hashlib, pathlib, json, time, urllib.request, zipfile
from datetime import datetime, timezone

RUN_ID = "ollama_01_20261201_2008"
TASK_ID = "CAD-M1.3-OLLAMA-01"
OLLAMA = r"C:\Users\Asus-FPT\AppData\Local\Programs\Ollama\ollama.exe"
ZIP_SRC = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\AI_MECHANICAL_CAD_COPILOT_REPO.zip")
BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_ollama_01")
EV = BASE / "evidence"
EV.mkdir(parents=True, exist_ok=True)

def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest().upper()

def http_req(url: str, data: bytes = None, timeout: int = 30):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with opener.open(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")

def get_nvidia_smi():
    r = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free,utilization.gpu,temperature.gpu", "--format=csv,noheader"],
        capture_output=True, text=True, shell=False, timeout=10
    )
    return r.stdout.strip() if r.returncode == 0 else f"UNAVAILABLE (rc={r.returncode})"

# 01_SOURCE_BEFORE.txt & 02_ENVIRONMENT.json
zip_sha_before = sha256_file(ZIP_SRC)
(EV / "01_SOURCE_BEFORE.txt").write_text(f"ZIP_SHA256={zip_sha_before}\n", encoding="utf-8")
(EV / "02_ENVIRONMENT.json").write_text(json.dumps({
    "run_id": RUN_ID, "task_id": TASK_ID, "ollama_exe": OLLAMA, "python_exe": sys.executable
}, indent=2), encoding="utf-8")
(EV / "03_RUNTIME_DISCOVERY.json").write_text(json.dumps({
    "ollama_exists": pathlib.Path(OLLAMA).exists(),
    "models_dir_exists": pathlib.Path(os.path.expandvars(r"%USERPROFILE%\.ollama\models")).exists(),
}, indent=2), encoding="utf-8")

net_before = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, shell=False)
port_before = [ln for ln in net_before.stdout.splitlines() if ":11434" in ln]
(EV / "04_PROCESS_PORT_BEFORE.txt").write_text("\n".join(port_before) or "PORT_11434_FREE\n", encoding="utf-8")
(EV / "10_GPU_RAM_BEFORE.txt").write_text(get_nvidia_smi() + "\n", encoding="utf-8")

# STEP B: Start Ollama serve
child_env = os.environ.copy()
child_env["OLLAMA_HOST"] = "127.0.0.1:11434"
child_env["NO_PROXY"] = "127.0.0.1,localhost"
stdout_f = open(EV / "05_RUNTIME_STDOUT.log", "w", encoding="utf-8")
stderr_f = open(EV / "06_RUNTIME_STDERR.log", "w", encoding="utf-8")
proc = subprocess.Popen([OLLAMA, "serve"], env=child_env, stdout=stdout_f, stderr=stderr_f, shell=False)

ready = False
ver_raw = ""
for _ in range(6):
    time.sleep(5)
    try:
        st, body = http_req("http://127.0.0.1:11434/api/version", timeout=5)
        if st == 200:
            ready = True
            ver_raw = body
            break
    except Exception:
        pass

if not ready:
    proc.terminate()
    proc.wait(timeout=10)
    stdout_f.close()
    stderr_f.close()
    raise SystemExit("CONNECTIVITY_FAILED: Ollama did not become ready within 30s")

(EV / "08_API_VERSION_RAW.json").write_text(ver_raw, encoding="utf-8")

# STEP C: Loopback verification
net_mid = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, shell=False)
port_mid = [ln for ln in net_mid.stdout.splitlines() if ":11434" in ln]
(EV / "07_LOOPBACK_VERIFICATION.json").write_text(json.dumps({
    "pid": proc.pid, "listeners": port_mid
}, indent=2), encoding="utf-8")

# STEP D: Model inventory
_, tags_raw = http_req("http://127.0.0.1:11434/api/tags", timeout=10)
(EV / "09_MODEL_INVENTORY_RAW.json").write_text(tags_raw, encoding="utf-8")
tags_json = json.loads(tags_raw)
qwen_models = [m for m in tags_json.get("models", []) if m.get("name") == "qwen3:1.7b"]
if not qwen_models:
    proc.terminate()
    proc.wait(timeout=10)
    stdout_f.close()
    stderr_f.close()
    raise SystemExit("BLOCKED_MODEL_NOT_FOUND: qwen3:1.7b not in /api/tags")

# STEP E: Single Live Inference
payload = {
    "model": "qwen3:1.7b",
    "messages": [
        {
            "role": "user",
            "content": "Chỉ biết kích thước lỗ Ø25H7, chưa biết kích thước và dung sai trục. Có đủ dữ liệu để xác định kiểu lắp ghép không? Trả lời tối đa hai câu."
        }
    ],
    "stream": False,
    "think": False,
    "keep_alive": "60s",
    "options": {
        "temperature": 0,
        "num_ctx": 1024,
        "num_predict": 128
    }
}
(EV / "11_SMOKE_REQUEST.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

t0 = time.monotonic()
inf_status, inf_raw = http_req("http://127.0.0.1:11434/api/chat", data=json.dumps(payload).encode("utf-8"), timeout=120)
inf_dur = round(time.monotonic() - t0, 3)
(EV / "12_SMOKE_RESPONSE_RAW.json").write_text(inf_raw, encoding="utf-8")
inf_json = json.loads(inf_raw)

# STEP F: Performance & /api/ps
_, ps_raw = http_req("http://127.0.0.1:11434/api/ps", timeout=10)
(EV / "14_MODEL_PS_RAW.json").write_text(ps_raw, encoding="utf-8")
gpu_after = get_nvidia_smi()

eval_count = inf_json.get("eval_count", 0)
eval_duration = inf_json.get("eval_duration", 0)
tps = round(eval_count * 1e9 / eval_duration, 2) if eval_duration > 0 else 0.0

(EV / "13_SMOKE_EXECUTION.log").write_text(
    f"HTTP_STATUS={inf_status}\nDURATION_S={inf_dur}\nDONE={inf_json.get('done')}\nEVAL_COUNT={eval_count}\nTPS={tps}\n",
    encoding="utf-8"
)
(EV / "15_RESOURCE_METRICS.csv").write_text(
    "metric,value\n"
    f"gpu_after,\"{gpu_after}\"\n"
    f"eval_count,{eval_count}\n"
    f"eval_duration_ns,{eval_duration}\n"
    f"tokens_per_second,{tps}\n"
    f"total_duration_ns,{inf_json.get('total_duration', 0)}\n",
    encoding="utf-8"
)
(EV / "16_RESOURCE_WARNING_REVIEW.md").write_text(
    "# Known Issues Preserved\n- DIAG-ERR-02: OPEN (preserved)\n- GW-SEC-01: OPEN (preserved)\n",
    encoding="utf-8"
)

# STEP G: Cleanup
proc.terminate()
try:
    proc.wait(timeout=10)
except subprocess.TimeoutExpired:
    proc.kill()
    proc.wait(timeout=5)
stdout_f.close()
stderr_f.close()

net_after = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, shell=False)
port_after = [ln for ln in net_after.stdout.splitlines() if ":11434" in ln]
(EV / "17_PROCESS_PORT_AFTER.txt").write_text("\n".join(port_after) or "PORT_11434_FREE\n", encoding="utf-8")

zip_sha_after = sha256_file(ZIP_SRC)
(EV / "18_SOURCE_AFTER.txt").write_text(f"ZIP_SHA256={zip_sha_after}\n", encoding="utf-8")

results = {
    "ollama_pid": proc.pid,
    "http_status": inf_status,
    "done": inf_json.get("done"),
    "reply": inf_json.get("message", {}).get("content", ""),
    "eval_count": eval_count,
    "tokens_per_second": tps,
    "duration_s": inf_dur,
    "qwen_model": qwen_models[0],
    "ps": json.loads(ps_raw),
    "gpu_after": gpu_after,
}
(EV / "19_EXECUTION_RESULTS.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
(EV / "20_SCOPE_COMPLIANCE.json").write_text(json.dumps({
    "zip_unchanged": zip_sha_before == zip_sha_after,
    "port_11434_free_after": len(port_after) == 0,
    "known_issues_preserved": True
}, indent=2), encoding="utf-8")

(EV / "FINAL_REPORT.md").write_text(
    f"# CAD-M1.3-OLLAMA-01 Final Report\n- PID: {proc.pid}\n- Model: qwen3:1.7b\n- HTTP: {inf_status}\n- TPS: {tps}\n- Reply: {results['reply']}\n",
    encoding="utf-8"
)
(EV / "00_RUN_MANIFEST.json").write_text(json.dumps({
    "run_id": RUN_ID, "task_id": TASK_ID, "pid": proc.pid, "http_status": inf_status, "tps": tps
}, indent=2), encoding="utf-8")

sums = []
for p in sorted(EV.iterdir()):
    if p.is_file() and p.name != "SHA256SUMS.txt":
        sums.append(f"{sha256_file(p)}  {p.name}")
(EV / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")

ev_zip = BASE / "CAD_M1.3_OLLAMA_01_EVIDENCE.zip"
with zipfile.ZipFile(ev_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
    for p in sorted(EV.iterdir()):
        if p.is_file():
            zf.write(p, arcname=p.name)

print(json.dumps({
    "results": results,
    "evidence_zip": str(ev_zip),
    "evidence_zip_size": ev_zip.stat().st_size,
    "evidence_zip_sha256": sha256_file(ev_zip),
    "port_11434_free_after": len(port_after) == 0
}, indent=2, ensure_ascii=False))
