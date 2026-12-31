#!/usr/bin/env python3
"""Phase B: Knowledge-Assisted CAD Pilot (1x Ollama, 1x Gateway R05, 1x POST /ask mode=rag)."""
import json
import os
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT_WS = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT")
REPO = ROOT_WS / "_m2_01" / "AI_MECHANICAL_CAD_COPILOT"
R04A_DIR = ROOT_WS / "_oll_sec_01_r04a"
sys.path.insert(0, str(R04A_DIR))
sys.path.insert(0, str(REPO))

import run_oll_sec_01_r04a as r04a
from mechcad.local_gateway import generate_session_token
from mechcad.ollama_lab import cards_for, evidence

OUT_DIR = ROOT_WS / "_m2_01" / "pilot_output"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def main():
    # Compact geometric summary from MAU_KIEM_TRA.dxf (fits well within MAX_QUESTION=1500 & num_ctx=1024)
    question = (
        "Dữ liệu DXF MAU_KIEM_TRA (layout Model, đơn vị mm): 9 đối tượng "
        "(LINE 4: handles 8C=100, 8D=100, 8E=40, 8F=100; CIRCLE 1; ARC 1; LWPOLYLINE 1; INSERT 1; TEXT 1). "
        "Quan hệ LINE: PARALLEL=2, PERPENDICULAR=3, SHARED_ENDPOINT=4, COLLINEAR=1. "
        "Nét vẽ: layer NET_THAY và NET_KHUAT đều dùng lineweight BYLAYER (-1). "
        "Hãy đánh giá ngắn gọn: có đủ dữ liệu để kết luận tỷ lệ nét đậm/nét mảnh và chức năng cơ khí của các nét không?"
    )
    selected_cards = cards_for(question)
    ev_text = evidence(question)

    token = generate_session_token()
    ollama_proc = gw_proc = None
    o_out = o_err = g_out = g_err = None
    result = {}

    try:
        res_pre = r04a.get_ram_gpu()
        assert res_pre["ram_free_bytes"] >= r04a.MIN_RAM_BYTES, f"Low RAM: {res_pre['ram_free_bytes']}"
        p_ok, procs_pre, _ = r04a.get_ollama_procs()
        assert p_ok and len(procs_pre) == 0, f"Existing procs: {procs_pre}"
        ports_ok, ports_pre, _ = r04a.get_ports()
        assert r04a.classify_port_11434_state(ports_pre, query_ok=ports_ok) == "READY"
        assert r04a.classify_port_8791_state(ports_pre, query_ok=ports_ok) == "READY"

        o_env = os.environ.copy()
        o_env["OLLAMA_HOST"] = "127.0.0.1:11434"
        o_env["OLLAMA_NO_CLOUD"] = "1"
        o_out = open(OUT_DIR / "OLLAMA_STDOUT.log", "wb")
        o_err = open(OUT_DIR / "OLLAMA_STDERR.log", "wb")
        o_dead = time.monotonic() + 60.0
        ollama_proc = subprocess.Popen(
            [r04a.EXPECTED_EXE, "serve"], env=o_env, stdout=o_out, stderr=o_err,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        api_ready, r_reason, _ = r04a.wait_for_api_ready(ollama_proc, absolute_deadline=o_dead)
        assert api_ready, f"Ollama not ready: {r_reason}"

        g_env = os.environ.copy()
        g_env["AI_CAD_API_TOKEN"] = token
        g_out = open(OUT_DIR / "GATEWAY_STDOUT.log", "wb")
        g_err = open(OUT_DIR / "GATEWAY_STDERR.log", "wb")
        gw_proc = subprocess.Popen(
            [sys.executable, "-m", "mechcad.local_gateway", "--port", "8791"],
            cwd=str(REPO), env=g_env, stdout=g_out, stderr=g_err,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        gw_ready = False
        t_gw = time.monotonic() + 15.0
        while time.monotonic() < t_gw:
            ok_p, p_list, _ = r04a.get_ports()
            if ok_p and any(p["LocalPort"] == 8791 and p["State"] == 2 and p["OwningProcess"] == gw_proc.pid for p in p_list):
                gw_ready = True
                break
            time.sleep(0.25)
        assert gw_ready, "Gateway failed to bind 127.0.0.1:8791"

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(
            "http://127.0.0.1:8791/ask",
            data=json.dumps({"question": question, "mode": "rag"}, ensure_ascii=False).encode("utf-8"),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.monotonic()
        with opener.open(req, timeout=135.0) as res:
            status = res.status
            body = json.loads(res.read().decode("utf-8"))
        dur = round(time.monotonic() - t0, 3)

        result = {
            "question": question,
            "selected_card_ids": [c["id"] for c in selected_cards],
            "evidence_sent": ev_text,
            "http_status": status,
            "duration_s": dur,
            "response": body,
        }
    finally:
        r04a.graceful_shutdown_process(gw_proc, timeout_s=10.0)
        r04a.graceful_shutdown_process(ollama_proc, timeout_s=10.0)
        for fh in (g_out, g_err, o_out, o_err):
            if fh is not None:
                fh.close()

    (OUT_DIR / "PILOT_RESULT.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
