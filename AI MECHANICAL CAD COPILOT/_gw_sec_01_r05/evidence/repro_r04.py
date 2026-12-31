#!/usr/bin/env python3
"""Synthetic probes reproducing residual R04 defects (and verifying R05 contract after patch).
Includes the 6 Supervisor R04 probes plus targeted missing-state, contradictory-state,
NaN/BOM JSON, and partial-send probes.
"""
import json
import socket
import sys
import threading
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

REPO = Path(__file__).resolve().parent / "repo" / "AI_MECHANICAL_CAD_COPILOT"
sys.path.insert(0, str(REPO))

import mechcad.local_gateway as gw
import mechcad.ollama_lab as lab


def run_e2e_probe(responses):
    srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv_sock.bind(("127.0.0.1", 0))
    srv_sock.listen(8)
    up_port = srv_sock.getsockname()[1]
    hits = []
    stop_ev = threading.Event()

    def upstream():
        srv_sock.settimeout(0.15)
        while not stop_ev.is_set():
            try:
                conn, _ = srv_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(1.5)
                try:
                    conn.recv(8192)
                except OSError:
                    pass
                idx = len(hits)
                hits.append(idx + 1)
                raw = responses[idx] if idx < len(responses) else responses[-1]
                if raw:
                    try:
                        conn.sendall(raw)
                    except OSError:
                        pass

    tu = threading.Thread(target=upstream, daemon=True)
    tu.start()

    tok = gw.generate_session_token()
    gs = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), gw.make_handler(tok), max_workers=4)
    gp = gs.server_address[1]
    tg = threading.Thread(target=gs.serve_forever, daemon=True)
    tg.start()
    opener = build_opener(ProxyHandler({}))

    def call(path, payload=None):
        hdrs = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = Request(f"http://127.0.0.1:{gp}{path}", data=data, headers=hdrs)
        try:
            with opener.open(req, timeout=3) as r:
                return r.status, json.load(r)
        except HTTPError as e:
            try:
                return e.code, json.load(e)
            finally:
                e.close()

    try:
        with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
            ca, ba = call("/ask", {"question": "Probe A"})
            _, bh = call("/health")
            cb, bb = call("/ask", {"question": "Probe B"})
    finally:
        gs.shutdown()
        gs.server_close()
        tg.join(timeout=2)
        stop_ev.set()
        srv_sock.close()
        tu.join(timeout=2)
    return {"req_a": ca, "quarantined": bh.get("quarantined"), "req_b": cb, "hits": len(hits), "body_a": ba}


def run_mock_chat_probe(mock_return):
    tok = gw.generate_session_token()
    gs = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), gw.make_handler(tok), max_workers=4)
    gp = gs.server_address[1]
    tg = threading.Thread(target=gs.serve_forever, daemon=True)
    tg.start()
    opener = build_opener(ProxyHandler({}))
    calls = 0

    def fake_chat(*args, **kwargs):
        nonlocal calls
        calls += 1
        return mock_return

    def call(path, payload=None):
        hdrs = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = Request(f"http://127.0.0.1:{gp}{path}", data=data, headers=hdrs)
        try:
            with opener.open(req, timeout=3) as r:
                return r.status, json.load(r)
        except HTTPError as e:
            try:
                return e.code, json.load(e)
            finally:
                e.close()

    try:
        with patch.object(gw, "chat", side_effect=fake_chat):
            ca, ba = call("/ask", {"question": "Probe A"})
            _, bh = call("/health")
            cb, bb = call("/ask", {"question": "Probe B"})
    finally:
        gs.shutdown()
        gs.server_close()
        tg.join(timeout=2)
    return {"req_a": ca, "quarantined": bh.get("quarantined"), "req_b": cb, "calls": calls, "body_a": ba}


def main():
    ok_body = json.dumps({"done": True, "message": {"content": "ok"}}).encode("utf-8")
    ok_raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(ok_body)).encode() + b"\r\n\r\n" + ok_body

    dup_done_body = b'{"done":false,"done":true,"message":{"content":"ok"}}'
    dup_done_raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(dup_done_body)).encode() + b"\r\n\r\n" + dup_done_body

    nan_body = b'{"done":true,"score":NaN,"message":{"content":"ok"}}'
    nan_raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(nan_body)).encode() + b"\r\n\r\n" + nan_body

    bom_body = b'\xef\xbb\xbf{"done":true,"message":{"content":"ok"}}'
    bom_raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(bom_body)).encode() + b"\r\n\r\n" + bom_body

    probes = [
        ("P1_complete_http_500", b'HTTP/1.1 500 Internal Server Error\r\nContent-Length: 18\r\n\r\n{"error":"failed"}'),
        ("P2_truncated_500_cl_below_600", b'HTTP/1.1 500 Internal Server Error\r\nContent-Length: 100\r\n\r\n{"error":"'),
        ("P3_truncated_500_cl_above_600", b'HTTP/1.1 500 Internal Server Error\r\nContent-Length: 1000\r\n\r\n' + b"x" * 700),
        ("P4_truncated_500_chunked", b'HTTP/1.1 500 Internal Server Error\r\nTransfer-Encoding: chunked\r\n\r\n10\r\nshort'),
        ("P5_duplicate_done_json", dup_done_raw),
        ("P6_normal_done_true_control", ok_raw),
        ("P7_nan_in_upstream_json", nan_raw),
        ("P8_utf8_bom_in_upstream_json", bom_raw),
    ]
    print("=== E2E PROBES ===")
    for name, first_raw in probes:
        res = run_e2e_probe([first_raw, ok_raw])
        print(f"  {name}: A={res['req_a']} Q={res['quarantined']} B={res['req_b']} hits={res['hits']}")

    print("\n=== GATEWAY RESULT CONTRACT PROBES ===")
    m1 = run_mock_chat_probe({"answer": "", "error": "HTTP 500"})
    print(f"  M1_missing_completion_state_error: A={m1['req_a']} Q={m1['quarantined']} B={m1['req_b']} calls={m1['calls']}")
    m2 = run_mock_chat_probe({"answer": "ok", "error": None})
    print(f"  M2_missing_completion_state_ok: A={m2['req_a']} Q={m2['quarantined']} B={m2['req_b']} calls={m2['calls']}")
    m3 = run_mock_chat_probe({"answer": "ok", "error": "boom", "timed_out": False, "completion_state": "completed"})
    print(f"  M3_contradictory_completed_with_error: A={m3['req_a']} Q={m3['quarantined']} B={m3['req_b']} calls={m3['calls']}")


if __name__ == "__main__":
    main()
