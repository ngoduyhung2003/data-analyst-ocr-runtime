import json, sys, threading, time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

REPO = Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_gw_sec_01_r03\work\AI_MECHANICAL_CAD_COPILOT")
sys.path.insert(0, str(REPO))
import mechcad.local_gateway as gw
import mechcad.ollama_lab as lab

# --- Repro 1: GW-SEC-08 (Quarantine Atomicity Race in R02) ---
token = gw.generate_session_token()
real_bsem = threading.BoundedSemaphore
sem_released = threading.Event()
allow_a_continue = threading.Event()

class HookedSem:
    def __init__(self, value=1):
        self._s = real_bsem(value)
        self._is_inf = (value == 1)
        self._count = 0
    def acquire(self, blocking=True):
        return self._s.acquire(blocking=blocking)
    def release(self):
        self._s.release()
        if self._is_inf:
            self._count += 1
            if self._count == 1:
                sem_released.set()
                allow_a_continue.wait(timeout=3)

with patch.object(gw.threading, "BoundedSemaphore", HookedSem):
    srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), gw.make_handler(token), max_workers=4)
port = srv.server_address[1]
t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
t_srv.start()
opener = build_opener(ProxyHandler({}))

def call_ask(q):
    req = Request(
        f"http://127.0.0.1:{port}/ask",
        data=json.dumps({"question": q}).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with opener.open(req, timeout=5) as r:
            return r.status, json.load(r)
    except HTTPError as e:
        try:
            return e.code, json.load(e)
        finally:
            e.close()

call_num = 0
def mock_chat(*args, **kwargs):
    global call_num
    call_num += 1
    if call_num == 1:
        return {"answer": "", "error": "timeout", "timed_out": True}
    return {"answer": "leaked second inference", "error": None, "timed_out": False}

res_a = {}
with patch.object(gw, "chat", side_effect=mock_chat):
    ta = threading.Thread(target=lambda: res_a.update({"r": call_ask("req A")}))
    ta.start()
    sem_released.wait(timeout=3)
    code_b, body_b = call_ask("req B")
    allow_a_continue.set()
    ta.join(timeout=3)
    code_c, body_c = call_ask("req C")

srv.shutdown()
srv.server_close()
t_srv.join(timeout=2)

# --- Repro 2: GW-SEC-09 (Buffered read exceeding 0.250s deadline in R02) ---
class SlowUpstream(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass
    def do_GET(self):
        chunks = [b'{"models":[', b'{"name":"a"},', b'{"name":"b"},', b'{"name":"c"},', b'{"name":"d"},', b'{"name":"e"}', b']}']
        total_len = sum(len(c) for c in chunks)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(total_len))
        self.end_headers()
        for c in chunks:
            try:
                self.wfile.write(c)
                self.wfile.flush()
            except OSError:
                break
            time.sleep(0.10)

up_srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), SlowUpstream, max_workers=4)
up_port = up_srv.server_address[1]
t_up = threading.Thread(target=up_srv.serve_forever, daemon=True)
t_up.start()

t0 = time.monotonic()
err_name = None
with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
    try:
        lab.request("/api/tags", timeout=0.25)
    except Exception as e:
        err_name = type(e).__name__
elapsed = round(time.monotonic() - t0, 3)

up_srv.shutdown()
up_srv.server_close()
t_up.join(timeout=2)

print(json.dumps({
    "repro_gw_sec_08": {
        "req_a": res_a.get("r"),
        "req_b": [code_b, body_b],
        "req_c": [code_c, body_c],
        "mock_inference_calls": call_num,
        "bug_reproduced": (call_num == 2 and code_b == 200),
    },
    "repro_gw_sec_09": {
        "configured_timeout_s": 0.25,
        "actual_elapsed_s": elapsed,
        "exception": err_name,
        "bug_reproduced": (elapsed > 0.50),
    }
}, indent=2))
