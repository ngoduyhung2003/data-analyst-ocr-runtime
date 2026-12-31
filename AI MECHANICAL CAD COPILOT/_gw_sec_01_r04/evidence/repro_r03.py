#!/usr/bin/env python3
"""Reproduction script for R03 failures: GW-SEC-10 (5 HTTP response validation flaws)
and GW-SEC-11 (unknown completion quarantine bypass).
Runs against unmodified R03 code in _gw_sec_01_r04/repo/AI_MECHANICAL_CAD_COPILOT.
"""
import json
import socket
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

REPO = Path(__file__).resolve().parent / "repo" / "AI_MECHANICAL_CAD_COPILOT"
sys.path.insert(0, str(REPO))

import mechcad.local_gateway as gw
import mechcad.ollama_lab as lab


def serve_raw_once(raw_response: bytes):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]

    def worker():
        try:
            srv.settimeout(3.0)
            conn, _ = srv.accept()
            with conn:
                conn.settimeout(2.0)
                try:
                    conn.recv(4096)
                except OSError:
                    pass
                try:
                    conn.sendall(raw_response)
                except OSError:
                    pass
        except OSError:
            pass
        finally:
            srv.close()

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    return port, t


def run_gw_sec_10_repro():
    print("=== GW-SEC-10 REPRODUCTION ON R03 ===")
    cases = [
        (
            "PASS_CONTROL_valid_content_length",
            True,
            b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 13\r\nConnection: close\r\n\r\n{"models":[]}',
        ),
        (
            "PASS_CONTROL_valid_chunked",
            True,
            b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\nd\r\n{"models":[]}\r\n0\r\n\r\n',
        ),
        (
            "PASS_CONTROL_truncated_content_length",
            False,
            b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 50\r\nConnection: close\r\n\r\n{"models":[]}',
        ),
        (
            "FAIL_1_http_304_with_json",
            False,
            b'HTTP/1.1 304 Not Modified\r\nContent-Type: application/json\r\nContent-Length: 13\r\nConnection: close\r\n\r\n{"models":[]}',
        ),
        (
            "FAIL_2_conflicting_content_length",
            False,
            b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100\r\nContent-Length: 13\r\nConnection: close\r\n\r\n{"models":[]}',
        ),
        (
            "FAIL_3_invalid_chunk_terminator",
            False,
            b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\nd\r\n{"models":[]}XX0\r\n\r\n',
        ),
        (
            "FAIL_4_missing_final_chunk_terminator",
            False,
            b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\nd\r\n{"models":[]}\r\n0\r\n',
        ),
        (
            "FAIL_5_te_and_content_length_together",
            False,
            b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\nContent-Length: 13\r\nConnection: close\r\n\r\nd\r\n{"models":[]}\r\n0\r\n\r\n',
        ),
    ]
    for name, should_accept, raw in cases:
        port, t = serve_raw_once(raw)
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{port}"):
                try:
                    res = lab.request("/api/tags", timeout=2.0)
                    accepted = True
                    detail = f"ACCEPTED -> {res}"
                except Exception as exc:
                    accepted = False
                    detail = f"REJECTED ({type(exc).__name__}: {exc})"
        finally:
            t.join(timeout=2.0)
        verdict = "EXPECTED_OK" if accepted == should_accept else "REPRODUCED_BUG"
        print(f"  [{verdict}] {name}: {detail}")


def run_gw_sec_11_repro():
    print("\n=== GW-SEC-11 REPRODUCTION ON R03 ===")
    hits = []

    srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv_sock.bind(("127.0.0.1", 0))
    srv_sock.listen(8)
    up_port = srv_sock.getsockname()[1]
    stop_up = threading.Event()

    def upstream_loop():
        srv_sock.settimeout(0.2)
        while not stop_up.is_set():
            try:
                conn, _ = srv_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2.0)
                try:
                    conn.recv(8192)
                except OSError:
                    pass
                hits.append(len(hits) + 1)
                if len(hits) == 1:
                    body = json.dumps({"done": False, "message": {"content": "partial"}}).encode("utf-8")
                else:
                    body = json.dumps({"done": True, "message": {"content": "second hit"}}).encode("utf-8")
                resp = (
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                    + body
                )
                try:
                    conn.sendall(resp)
                except OSError:
                    pass

    up_thread = threading.Thread(target=upstream_loop, daemon=True)
    up_thread.start()

    token = gw.generate_session_token()
    gw_srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), gw.make_handler(token), max_workers=4)
    gw_port = gw_srv.server_address[1]
    gw_thread = threading.Thread(target=gw_srv.serve_forever, daemon=True)
    gw_thread.start()
    opener = build_opener(ProxyHandler({}))

    def call(path, payload=None):
        hdrs = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = Request(f"http://127.0.0.1:{gw_port}{path}", data=data, headers=hdrs)
        try:
            with opener.open(req, timeout=3) as res:
                return res.status, json.load(res)
        except HTTPError as exc:
            try:
                return exc.code, json.load(exc)
            finally:
                exc.close()

    try:
        with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
            code_a, body_a = call("/ask", {"question": "Request A"})
            code_h, body_h = call("/health")
            code_b, body_b = call("/ask", {"question": "Request B"})
        print(f"  Request A: HTTP {code_a} {body_a}")
        print(f"  GET /health: HTTP {code_h} {body_h}")
        print(f"  Request B: HTTP {code_b} {body_b}")
        print(f"  Total upstream hits: {len(hits)}")
        if body_h.get("quarantined") is False and code_b == 200 and len(hits) == 2:
            print("  [REPRODUCED_BUG] GW-SEC-11 confirmed: done=false did not quarantine gateway; Request B dispatched.")
    finally:
        gw_srv.shutdown()
        gw_srv.server_close()
        gw_thread.join(timeout=2)
        stop_up.set()
        srv_sock.close()
        up_thread.join(timeout=2)


if __name__ == "__main__":
    run_gw_sec_10_repro()
    run_gw_sec_11_repro()
