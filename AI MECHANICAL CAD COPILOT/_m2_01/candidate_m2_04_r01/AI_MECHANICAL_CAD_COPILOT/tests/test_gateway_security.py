import io
import json
import os
import select
import socket
import threading
import time
import unittest
import warnings
from http.server import BaseHTTPRequestHandler
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import mechcad.local_gateway as gw
import mechcad.ollama_lab as lab


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _raw_http_request(port: int, raw_bytes: bytes, timeout: float = 3.0) -> tuple[int, str]:
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sock.sendall(raw_bytes)
        chunks = []
        while True:
            try:
                data = sock.recv(4096)
                if not data:
                    break
                chunks.append(data)
                if b"\r\n\r\n" in b"".join(chunks):
                    raw = b"".join(chunks)
                    head, body = raw.split(b"\r\n\r\n", 1)
                    cl = 0
                    for line in head.split(b"\r\n")[1:]:
                        if line.lower().startswith(b"content-length:"):
                            cl = int(line.split(b":", 1)[1].strip())
                    if len(body) >= cl:
                        break
            except (socket.timeout, ConnectionError):
                break
    raw = b"".join(chunks).decode("utf-8", errors="replace")
    status_line = raw.split("\r\n", 1)[0] if raw else ""
    parts = status_line.split(" ")
    code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
    return code, raw


class TestGatewaySecurity(unittest.TestCase):
    def setUp(self):
        self.token = gw.generate_session_token()
        self.server = gw.BoundedThreadingHTTPServer(
            ("127.0.0.1", 0),
            gw.make_handler(self.token, max_handlers=2, read_timeout=0.5, read_deadline=0.9),
            max_workers=2,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = build_opener(ProxyHandler({}))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.assertEqual(self.server.active_workers, 0)

    def _call(self, path, payload=None, headers=None, method=None):
        hdrs = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        if headers:
            hdrs.update(headers)
        data = None if payload is None else (payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8"))
        req = Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=hdrs, method=method)
        try:
            with self.opener.open(req, timeout=3) as res:
                return res.status, json.load(res)
        except HTTPError as exc:
            try:
                return exc.code, json.load(exc)
            finally:
                exc.close()

    # R01 tests 1-8 (preserved, with dynamic port in test_02)
    def test_01_fail_closed_missing_and_weak_token(self):
        dyn_port = str(_free_loopback_port())
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {}, clear=True), patch("sys.stdout", buf_out), patch("sys.stderr", buf_err):
            rc = gw.main(["--port", dyn_port])
        self.assertEqual(rc, 2)
        self.assertIn("AI_CAD_API_TOKEN", buf_err.getvalue())

        weak = "short-token"
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {"AI_CAD_API_TOKEN": weak}, clear=True), patch("sys.stdout", buf_out), patch("sys.stderr", buf_err):
            rc2 = gw.main(["--port", dyn_port])
        self.assertEqual(rc2, 2)
        self.assertNotIn(weak, buf_out.getvalue())
        self.assertNotIn(weak, buf_err.getvalue())

    def test_02_no_credential_printed_on_startup(self):
        dyn_port = str(_free_loopback_port())
        fake_token = gw.generate_session_token()
        self.assertGreaterEqual(len(fake_token), 48)
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with (
            patch.dict(os.environ, {"AI_CAD_API_TOKEN": fake_token}, clear=True),
            patch("sys.stdout", buf_out),
            patch("sys.stderr", buf_err),
            patch.object(gw.BoundedThreadingHTTPServer, "serve_forever", side_effect=KeyboardInterrupt),
        ):
            rc = gw.main(["--port", dyn_port])
        self.assertEqual(rc, 0)
        self.assertNotIn(fake_token, buf_out.getvalue())
        self.assertNotIn(fake_token, buf_err.getvalue())

    def test_03_auth_negative_cases(self):
        code, _ = self._call("/health", headers={"Authorization": "Basic dXNlcjpwYXNz"})
        self.assertEqual(code, 401)
        code, _ = self._call("/health", headers={"Authorization": "Bearer wrong-token-value"})
        self.assertEqual(code, 401)
        raw_uni = (
            f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer mật-khẩu-không-hợp-lệ\r\nConnection: close\r\n\r\n"
        ).encode("utf-8")
        self.assertEqual(_raw_http_request(self.port, raw_uni)[0], 401)
        raw_dup = (
            f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {self.token}\r\nAuthorization: Bearer {self.token}\r\nConnection: close\r\n\r\n"
        ).encode("ascii")
        self.assertEqual(_raw_http_request(self.port, raw_dup)[0], 401)

    def test_04_host_origin_framing_and_json_validation(self):
        raw_host = (
            f"GET /health HTTP/1.1\r\nHost: evil.example.com\r\n"
            f"Authorization: Bearer {self.token}\r\nConnection: close\r\n\r\n"
        ).encode("ascii")
        self.assertEqual(_raw_http_request(self.port, raw_host)[0], 403)
        code, _ = self._call("/health", headers={"Origin": "https://evil.example.com"})
        self.assertEqual(code, 403)
        raw_te = (
            f"POST /ask HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {self.token}\r\nContent-Type: application/json\r\n"
            f"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n0\r\n\r\n"
        ).encode("ascii")
        self.assertEqual(_raw_http_request(self.port, raw_te)[0], 400)
        body = b'{"question":"ok"}'
        raw_cl = (
            f"POST /ask HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {self.token}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode("ascii") + body
        self.assertEqual(_raw_http_request(self.port, raw_cl)[0], 400)
        dup_json = b'{"question":"a","question":"b"}'
        code, _ = self._call("/ask", payload=dup_json)
        self.assertEqual(code, 400)

    def test_05_allowlists_and_body_size(self):
        with self.assertRaises(ValueError):
            gw.make_handler(self.token, model_name="llama3:8b")
        self.assertEqual(self._call("/admin")[0], 404)
        self.assertEqual(self._call("/ask", payload=b'{"question":"' + b"a" * 8200 + b'"}')[0], 413)
        self.assertEqual(self._call("/ask", {"question": "ok", "mode": "invalid"})[0], 400)

    def test_06_ollama_client_network_hardening(self):
        with patch.object(lab, "API", "http://example.com:11434"):
            with self.assertRaises(RuntimeError):
                lab.request("/api/tags")

        class MockUpstream(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                if self.path == "/api/tags":
                    mode = self.server.mode
                    if mode == "redirect":
                        self.send_response(302)
                        self.send_header("Location", "http://127.0.0.1/other")
                        self.end_headers()
                    elif mode == "oversize":
                        data = b'{"x":"' + b"a" * (lab.MAX_RESPONSE_BYTES + 100) + b'"}'
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        try:
                            self.wfile.write(data)
                        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                            # Expected when client closes socket upon rejecting oversized Content-Length.
                            pass
                    elif mode == "err500":
                        data = b'{"error":"internal secret detail"}'
                        self.send_response(500)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                    elif mode == "badjson":
                        data = b'["not-an-object"]'
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)

        up_srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), MockUpstream, max_workers=4)
        up_srv.mode = "redirect"
        up_port = up_srv.server_address[1]
        up_thread = threading.Thread(target=up_srv.serve_forever, daemon=True)
        up_thread.start()
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"), patch.dict(
                os.environ, {"HTTP_PROXY": "http://192.0.2.1:9999", "HTTPS_PROXY": "http://192.0.2.1:9999"}
            ):
                with self.assertRaisesRegex(RuntimeError, "redirect"):
                    lab.request("/api/tags", timeout=2)
                up_srv.mode = "oversize"
                with self.assertRaisesRegex(RuntimeError, "giới hạn kích thước"):
                    lab.request("/api/tags", timeout=2)
                up_srv.mode = "badjson"
                with self.assertRaisesRegex(RuntimeError, "Cấu trúc JSON"):
                    lab.request("/api/tags", timeout=2)
                up_srv.mode = "err500"
                with warnings.catch_warnings(record=True) as wlist:
                    warnings.simplefilter("always", ResourceWarning)
                    with self.assertRaisesRegex(RuntimeError, "HTTP 500"):
                        lab.request("/api/tags", timeout=2)
                    self.assertEqual([w for w in wlist if issubclass(w.category, ResourceWarning)], [])
        finally:
            up_srv.shutdown()
            up_srv.server_close()
            up_thread.join(timeout=2)

    def test_07_request_read_timeout(self):
        raw_partial = (
            f"POST /ask HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {self.token}\r\nContent-Type: application/json\r\n"
            f"Content-Length: 50\r\nConnection: close\r\n\r\n" + '{"question":'
        ).encode("ascii")
        code, _ = _raw_http_request(self.port, raw_partial, timeout=2.5)
        self.assertEqual(code, 408)

    def test_08_concurrency_limit_and_error_sanitization(self):
        started = threading.Event()
        release = threading.Event()

        def slow_chat(*args, **kwargs):
            started.set()
            release.wait(timeout=3)
            return {
                "answer": "",
                "error": "SENSITIVE_UPSTREAM_STACK_TRACE",
                "timed_out": False,
                "completion_state": "not_dispatched",
            }

        results = {}

        def worker1():
            results["first"] = self._call("/ask", {"question": "câu 1"})

        with patch("mechcad.local_gateway.chat", side_effect=slow_chat) as mock_chat:
            t1 = threading.Thread(target=worker1)
            t1.start()
            self.assertTrue(started.wait(timeout=2))
            code2, _ = self._call("/ask", {"question": "câu 2"})
            self.assertEqual(code2, 429)
            release.set()
            t1.join(timeout=3)

            code1, body1 = results["first"]
            self.assertEqual(code1, 503)
            self.assertEqual(body1, {"error": "Ollama request failed"})
            self.assertNotIn("SENSITIVE_UPSTREAM_STACK_TRACE", json.dumps(body1))
            kw = mock_chat.call_args.kwargs
            self.assertEqual(kw["num_ctx"], 1024)
            self.assertEqual(kw["num_predict"], 128)
            self.assertEqual(kw["keep_alive"], "60s")
            self.assertEqual(kw["retries"], 0)
            self.assertEqual(kw["timeout"], 120)
            self.assertIs(kw["strict_done"], True)

    # R02 NEW TESTS 9-13
    def test_09_pre_thread_admission_control_saturation(self):
        # Hold 2 incomplete connections to saturate max_workers=2 BEFORE headers finish
        held = []
        try:
            for _ in range(2):
                s = socket.create_connection(("127.0.0.1", self.port), timeout=2)
                s.sendall(b"GET /health HTTP/1.1\r\n")
                held.append(s)
            time.sleep(0.15)
            self.assertEqual(self.server.active_workers, 2)
            # 3rd connection must be rejected with 503 BEFORE creating a worker thread
            code3, raw3 = _raw_http_request(
                self.port,
                f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\nAuthorization: Bearer {self.token}\r\nConnection: close\r\n\r\n".encode("ascii"),
                timeout=2.0,
            )
            self.assertEqual(code3, 503)
            self.assertIn("Server busy", raw3)
            self.assertLessEqual(self.server.peak_workers, 2)
            self.assertGreaterEqual(self.server.rejected_connections, 1)
        finally:
            for s in held:
                s.close()
            deadline = time.monotonic() + 2.0
            while self.server.active_workers > 0 and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(self.server.active_workers, 0)

    def test_10_hard_deadline_slow_headers_slow_body_and_incomplete(self):
        # 1. Slow headers: trickle 1 header line every 0.15s (< read_timeout=0.5s) past read_deadline=0.9s
        t0 = time.monotonic()
        resp = b""
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as s:
            s.settimeout(2.0)
            s.sendall(f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n".encode("ascii"))
            for i in range(12):
                rlist, _, _ = select.select([s], [], [], 0.15)
                if rlist:
                    try:
                        chunk = s.recv(4096)
                        if chunk:
                            resp += chunk
                    except OSError:
                        pass
                    break
                try:
                    s.sendall(f"X-Pad-{i}: a\r\n".encode("ascii"))
                except OSError:
                    break
            while b"408" not in resp:
                try:
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    resp += chunk
                except (socket.timeout, OSError):
                    break
        elapsed_hdr = time.monotonic() - t0
        self.assertIn(b"408", resp)
        self.assertGreaterEqual(elapsed_hdr, 0.7)
        self.assertLessEqual(elapsed_hdr, 2.5)

        # 2. Slow body: send valid headers, then trickle body bytes every 0.15s past read_deadline=0.9s
        t1 = time.monotonic()
        resp2 = b""
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as s:
            s.settimeout(2.0)
            hdr = (
                f"POST /ask HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                f"Authorization: Bearer {self.token}\r\nContent-Type: application/json\r\n"
                f"Content-Length: 40\r\nConnection: close\r\n\r\n"
            ).encode("ascii")
            s.sendall(hdr)
            for _ in range(12):
                rlist, _, _ = select.select([s], [], [], 0.15)
                if rlist:
                    try:
                        chunk = s.recv(4096)
                        if chunk:
                            resp2 += chunk
                    except OSError:
                        pass
                    break
                try:
                    s.sendall(b"a")
                except OSError:
                    break
            while b"408" not in resp2:
                try:
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    resp2 += chunk
                except (socket.timeout, OSError):
                    break
        elapsed_body = time.monotonic() - t1
        self.assertIn(b"408", resp2)
        self.assertGreaterEqual(elapsed_body, 0.7)
        self.assertLessEqual(elapsed_body, 2.5)

        # 3. Incomplete body (EOF before Content-Length) -> 400
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as s:
            s.settimeout(2.0)
            s.sendall(
                f"POST /ask HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                f"Authorization: Bearer {self.token}\r\nContent-Type: application/json\r\n"
                f"Content-Length: 50\r\nConnection: close\r\n\r\n".encode("ascii") + b'{"question":"hi"}'
            )
            s.shutdown(socket.SHUT_WR)
            resp3 = s.recv(4096)
        self.assertIn(b"400", resp3)

    def test_11_strict_done_and_legacy_compatibility(self):
        # Gateway strict_done=True accepts done=True and preserves unverified_ai_response
        with patch.object(lab, "request", return_value={"done": True, "message": {"content": "ok"}}):
            code2, body2 = self._call("/ask", {"question": "kiểm tra"})
        self.assertEqual(code2, 200)
        self.assertEqual(body2["status"], "unverified_ai_response")

        # Gateway strict_done=True rejects done=False and quarantines (GW-SEC-11)
        with patch.object(lab, "request", return_value={"done": False, "message": {"content": "partial"}}):
            code, body = self._call("/ask", {"question": "kiểm tra"})
        self.assertEqual(code, 503)
        self.assertIn("quarantined", body["error"])
        h_code, h_body = self._call("/health")
        self.assertEqual(h_code, 200)
        self.assertIs(h_body["quarantined"], True)

        # Legacy lab.chat (strict_done=False) still accepts missing done, isolated from strict Gateway proof
        with patch.object(lab, "request", return_value={"message": {"content": "legacy ok"}}):
            res = lab.chat("test", retries=0)
        self.assertIsNone(res["error"])
        self.assertEqual(res["answer"], "legacy ok")
        self.assertEqual(res["completion_state"], "legacy_completed")
        self.assertEqual(gw._classify_gateway_result(res), ("unknown", True))

    def test_12_inference_timeout_quarantine(self):
        with patch(
            "mechcad.local_gateway.chat",
            return_value={"answer": "", "error": "timeout", "timed_out": True, "completion_state": "timed_out"},
        ) as mock_chat:
            code1, body1 = self._call("/ask", {"question": "câu hỏi chậm"})
            self.assertEqual(code1, 504)
            self.assertIn("quarantined", body1["error"])
            h_code, h_body = self._call("/health")
            self.assertEqual(h_code, 200)
            self.assertIs(h_body["quarantined"], True)
            # Subsequent /ask must fail closed with 503 without calling chat again
            code2, body2 = self._call("/ask", {"question": "câu hỏi tiếp theo"})
            self.assertEqual(code2, 503)
            self.assertIn("quarantined", body2["error"])
            self.assertEqual(mock_chat.call_count, 1)

    def test_13_additional_validation_and_endpoint_allowlist(self):
        # Malformed Host causing ValueError in urlsplit
        raw_bad_host = (
            f"GET /health HTTP/1.1\r\nHost: [invalid\r\n"
            f"Authorization: Bearer {self.token}\r\nConnection: close\r\n\r\n"
        ).encode("ascii")
        self.assertEqual(_raw_http_request(self.port, raw_bad_host)[0], 403)

        # Malformed Origin causing ValueError in urlsplit
        code_orig, _ = self._call("/health", headers={"Origin": "http://[::1:bad"})
        self.assertEqual(code_orig, 403)

        # Non-ASCII decimal Content-Length
        raw_cl_uni = (
            f"POST /ask HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {self.token}\r\nContent-Type: application/json\r\n"
            f"Content-Length: ١٠\r\nConnection: close\r\n\r\n0123456789"
        ).encode("utf-8")
        self.assertEqual(_raw_http_request(self.port, raw_cl_uni)[0], 400)

        # Unsupported HTTP methods -> 405
        self.assertEqual(self._call("/health", method="PUT")[0], 405)
        self.assertEqual(self._call("/health", method="DELETE")[0], 405)

        # Endpoint allowlist in ollama_lab.request
        with self.assertRaisesRegex(RuntimeError, "không nằm trong danh sách cho phép"):
            lab.request("/api/delete", {"name": "qwen3:1.7b"})

    # R03 NEW TESTS 14-16
    def test_14_concurrent_quarantine_atomicity(self):
        """GW-SEC-08: Quarantine must activate BEFORE inference semaphore release."""
        real_bsem = threading.BoundedSemaphore
        sem_released = threading.Event()
        allow_a_continue = threading.Event()

        class HookedSem:
            def __init__(self, value=1):
                self._s = real_bsem(value)
                self._is_inf = (value == 1)
                self._releases = 0

            def acquire(self, blocking=True):
                return self._s.acquire(blocking=blocking)

            def release(self):
                self._s.release()
                if self._is_inf:
                    self._releases += 1
                    if self._releases == 1:
                        sem_released.set()
                        allow_a_continue.wait(timeout=3)

        tok = gw.generate_session_token()
        with patch.object(gw.threading, "BoundedSemaphore", HookedSem):
            srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), gw.make_handler(tok), max_workers=4)
        port = srv.server_address[1]
        t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
        t_srv.start()
        opener = build_opener(ProxyHandler({}))

        def ask(q):
            req = Request(
                f"http://127.0.0.1:{port}/ask",
                data=json.dumps({"question": q}).encode("utf-8"),
                headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
            )
            try:
                with opener.open(req, timeout=5) as r:
                    return r.status, json.load(r)
            except HTTPError as e:
                try:
                    return e.code, json.load(e)
                finally:
                    e.close()

        calls = 0

        def mock_chat(*args, **kwargs):
            nonlocal calls
            calls += 1
            return {"answer": "", "error": "timeout", "timed_out": True, "completion_state": "timed_out"}

        res_a = {}
        try:
            with patch.object(gw, "chat", side_effect=mock_chat):
                ta = threading.Thread(target=lambda: res_a.update({"r": ask("req A")}))
                ta.start()
                self.assertTrue(sem_released.wait(timeout=3))
                # Request B arrives right after Request A releases inference_sem
                code_b, body_b = ask("req B")
                allow_a_continue.set()
                ta.join(timeout=3)
                code_c, body_c = ask("req C")
            self.assertEqual(res_a["r"][0], 504)
            self.assertEqual(code_b, 503)
            self.assertIn("quarantined", body_b["error"])
            self.assertEqual(code_c, 503)
            self.assertIn("quarantined", body_c["error"])
            self.assertEqual(calls, 1)
        finally:
            srv.shutdown()
            srv.server_close()
            t_srv.join(timeout=2)
            self.assertEqual(srv.active_workers, 0)

    def test_15_enforced_upstream_hard_deadline(self):
        """GW-SEC-09: Hard monotonic deadline across slow headers, slow body, slow 500 error, and normal 200."""
        class ControlledUpstream(BaseHTTPRequestHandler):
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
                elif mode == "ok":
                    data = b'{"models":[{"name":"qwen3:1.7b"}]}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

        up_srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), ControlledUpstream, max_workers=4)
        up_srv.mode = "ok"
        up_port = up_srv.server_address[1]
        up_thread = threading.Thread(target=up_srv.serve_forever, daemon=True)
        up_thread.start()
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                # 1. Normal 200
                ok_res = lab.request("/api/tags", timeout=1.0)
                self.assertEqual(ok_res["models"][0]["name"], "qwen3:1.7b")

                # 2. Slow headers, slow body, slow 500 error: all must cut off near 0.25s (<= 0.48s)
                for mode in ("slow_headers", "slow_body", "slow_error"):
                    up_srv.mode = mode
                    t0 = time.monotonic()
                    with self.assertRaises(lab.UpstreamTimeoutError):
                        lab.request("/api/tags", timeout=0.25)
                    elapsed = time.monotonic() - t0
                    self.assertGreaterEqual(elapsed, 0.20, f"{mode} timed out too early: {elapsed:.3f}s")
                    self.assertLessEqual(elapsed, 0.48, f"{mode} exceeded hard deadline: {elapsed:.3f}s")
        finally:
            up_srv.shutdown()
            up_srv.server_close()
            up_thread.join(timeout=2)

    def test_16_quarantine_after_actual_http_client_timeout(self):
        """End-to-end: actual HTTP client timeout triggers quarantine without dispatching a 2nd upstream call."""
        hits = []

        class SlowChatUpstream(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                hits.append(self.path)
                cl = int(self.headers.get("Content-Length", "0"))
                if cl:
                    self.rfile.read(cl)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", "60")
                self.end_headers()
                for _ in range(10):
                    try:
                        self.wfile.write(b"a")
                        self.wfile.flush()
                    except OSError:
                        break
                    time.sleep(0.08)

        up_srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), SlowChatUpstream, max_workers=4)
        up_port = up_srv.server_address[1]
        up_thread = threading.Thread(target=up_srv.serve_forever, daemon=True)
        up_thread.start()
        try:
            fast_profile = dict(gw.GATEWAY_INFERENCE_PROFILE, timeout=0.25)
            with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"), patch.dict(
                gw.GATEWAY_INFERENCE_PROFILE, fast_profile
            ):
                t0 = time.monotonic()
                code1, body1 = self._call("/ask", {"question": "kiểm tra timeout thực"})
                elapsed = time.monotonic() - t0
                self.assertEqual(code1, 504)
                self.assertIn("quarantined", body1["error"])
                self.assertLessEqual(elapsed, 0.60)

                h_code, h_body = self._call("/health")
                self.assertEqual(h_code, 200)
                self.assertIs(h_body["quarantined"], True)

                code2, body2 = self._call("/ask", {"question": "yêu cầu thứ hai"})
                self.assertEqual(code2, 503)
                self.assertIn("quarantined", body2["error"])
                self.assertEqual(len(hits), 1)
        finally:
            up_srv.shutdown()
            up_srv.server_close()
            up_thread.join(timeout=2)

    # R04 NEW TESTS 17-20
    def _serve_raw_responses(self, responses: list[bytes]):
        """Serve raw byte responses sequentially on a loopback socket and record actual hits."""
        srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv_sock.bind(("127.0.0.1", 0))
        srv_sock.listen(8)
        port = srv_sock.getsockname()[1]
        hits = []
        stop_ev = threading.Event()

        def worker():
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
                    payload = responses[idx] if idx < len(responses) else responses[-1]
                    if payload:
                        try:
                            conn.sendall(payload)
                        except OSError:
                            pass

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        return port, hits, stop_ev, srv_sock, t

    def _run_fresh_gateway(self):
        tok = gw.generate_session_token()
        srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), gw.make_handler(tok), max_workers=4)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        opener = build_opener(ProxyHandler({}))

        def call(path, payload=None):
            hdrs = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
            data = None if payload is None else json.dumps(payload).encode("utf-8")
            req = Request(f"http://127.0.0.1:{port}{path}", data=data, headers=hdrs)
            try:
                with opener.open(req, timeout=3) as r:
                    return r.status, json.load(r)
            except HTTPError as e:
                try:
                    return e.code, json.load(e)
                finally:
                    e.close()

        return srv, t, call

    def test_17_upstream_http_response_validation_positive(self):
        """GW-SEC-10 positive: valid Content-Length, valid chunked (single/multi/ext/trailer), HTTP/1.0, and 500."""
        valid_cases = [
            (
                "http11_content_length",
                b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 13\r\nConnection: close\r\n\r\n{"models":[]}',
                {"models": []},
            ),
            (
                "http10_content_length",
                b'HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nContent-Length: 13\r\n\r\n{"models":[]}',
                {"models": []},
            ),
            (
                "chunked_single",
                b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\nd\r\n{"models":[]}\r\n0\r\n\r\n',
                {"models": []},
            ),
            (
                "chunked_multi_with_ext_and_trailer",
                b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n'
                b'6;ext=1\r\n{"mod\x65\r\n7\r\nls":[]}\r\n0\r\nX-Trailer: ok\r\n\r\n',
                {"models": []},
            ),
        ]
        for label, raw, expected in valid_cases:
            with self.subTest(case=label):
                port, _, stop_ev, srv_sock, t = self._serve_raw_responses([raw])
                try:
                    with patch.object(lab, "API", f"http://127.0.0.1:{port}"):
                        res = lab.request("/api/tags", timeout=2.0)
                    self.assertEqual(res, expected)
                finally:
                    stop_ev.set()
                    srv_sock.close()
                    t.join(timeout=2)

        # Valid HTTP 500 raises UpstreamHTTPError (terminal error, not UpstreamUnknownCompletionError)
        raw_500 = b'HTTP/1.1 500 Internal Server Error\r\nContent-Length: 17\r\nConnection: close\r\n\r\n{"error":"boom!"}'
        port, _, stop_ev, srv_sock, t = self._serve_raw_responses([raw_500])
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{port}"):
                with self.assertRaises(lab.UpstreamHTTPError) as ctx:
                    lab.request("/api/tags", timeout=2.0)
                self.assertEqual(ctx.exception.status_code, 500)
                self.assertNotIsInstance(ctx.exception, lab.UpstreamUnknownCompletionError)
        finally:
            stop_ev.set()
            srv_sock.close()
            t.join(timeout=2)

    def test_18_upstream_http_response_validation_negative(self):
        """GW-SEC-10 negative: reject non-200 success/304, malformed status/headers, framing conflicts, bad chunked, oversize, bad JSON."""
        oversize_hdr = b"HTTP/1.1 200 OK\r\n" + (b"X-Pad: " + b"a" * 1000 + b"\r\n") * 70 + b"Content-Length: 2\r\n\r\n{}"
        oversize_chunk_line = (
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1;" + b"a" * (lab.MAX_CHUNK_LINE_BYTES + 10) + b"\r\na\r\n0\r\n\r\n"
        )
        oversize_chunk_body = (
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
            + f"{lab.MAX_RESPONSE_BYTES + 10:x}\r\n".encode("ascii")
            + b"a" * 64
        )
        negative_cases = [
            ("http_304_with_json", b'HTTP/1.1 304 Not Modified\r\nContent-Length: 13\r\n\r\n{"models":[]}'),
            ("http_204_no_content", b'HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n'),
            ("http_201_created", b'HTTP/1.1 201 Created\r\nContent-Length: 2\r\n\r\n{}'),
            ("malformed_status_http2", b'HTTP/2 200 OK\r\nContent-Length: 2\r\n\r\n{}'),
            ("malformed_status_garbage", b'NOTHTTP 200 OK\r\nContent-Length: 2\r\n\r\n{}'),
            ("malformed_status_999", b'HTTP/1.1 999 Weird\r\nContent-Length: 2\r\n\r\n{}'),
            ("malformed_status_4digit", b'HTTP/1.1 2000 OK\r\nContent-Length: 2\r\n\r\n{}'),
            ("malformed_status_double_space", b'HTTP/1.1  200 OK\r\nContent-Length: 2\r\n\r\n{}'),
            ("conflicting_content_length", b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\nContent-Length: 13\r\n\r\n{"models":[]}'),
            ("duplicate_content_length_same", b'HTTP/1.1 200 OK\r\nContent-Length: 13\r\nContent-Length: 13\r\n\r\n{"models":[]}'),
            ("comma_content_length", b'HTTP/1.1 200 OK\r\nContent-Length: 13, 13\r\n\r\n{"models":[]}'),
            ("negative_content_length", b'HTTP/1.1 200 OK\r\nContent-Length: -5\r\n\r\n{}'),
            ("plus_content_length", b'HTTP/1.1 200 OK\r\nContent-Length: +2\r\n\r\n{}'),
            ("te_and_cl_together", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nContent-Length: 13\r\n\r\nd\r\n{"models":[]}\r\n0\r\n\r\n'),
            ("unsupported_te_gzip_chunked", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip, chunked\r\n\r\n0\r\n\r\n'),
            ("unsupported_te_double_chunked", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked, chunked\r\n\r\n0\r\n\r\n'),
            ("unsupported_te_identity", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: identity\r\n\r\n{}'),
            ("ambiguous_200_no_cl_no_te", b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{"models":[]}'),
            ("truncated_content_length", b'HTTP/1.1 200 OK\r\nContent-Length: 50\r\n\r\n{"models":[]}'),
            ("extra_bytes_beyond_cl", b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}EXTRA'),
            ("invalid_chunk_terminator", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nd\r\n{"models":[]}XX0\r\n\r\n'),
            ("missing_final_chunk_terminator", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nd\r\n{"models":[]}\r\n0\r\n'),
            ("trailing_garbage_after_chunked", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nd\r\n{"models":[]}\r\n0\r\n\r\nGARBAGE'),
            ("negative_chunk_size", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n-1\r\n\r\n0\r\n\r\n'),
            ("plus_chunk_size", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n+2\r\n{}\r\n0\r\n\r\n'),
            ("hex_prefix_chunk_size", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0x2\r\n{}\r\n0\r\n\r\n'),
            ("leading_space_chunk_size", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n 2\r\n{}\r\n0\r\n\r\n'),
            ("non_hex_chunk_size", b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n{}\r\n0\r\n\r\n'),
            ("malformed_header_no_colon", b'HTTP/1.1 200 OK\r\nBadHeaderLine\r\nContent-Length: 2\r\n\r\n{}'),
            ("malformed_header_space_before_colon", b'HTTP/1.1 200 OK\r\nContent-Length : 2\r\n\r\n{}'),
            ("malformed_header_obs_fold", b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n folded\r\n\r\n{}'),
            ("malformed_header_nul_value", b'HTTP/1.1 200 OK\r\nX-Test: a\x00b\r\nContent-Length: 2\r\n\r\n{}'),
            ("oversized_headers", oversize_hdr),
            ("oversized_chunk_line", oversize_chunk_line),
            ("oversized_chunk_body", oversize_chunk_body),
            ("invalid_json_syntax", b'HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\n{bad-json'),
            ("non_dict_json", b'HTTP/1.1 200 OK\r\nContent-Length: 7\r\n\r\n[1,2,3]'),
        ]
        for label, raw in negative_cases:
            with self.subTest(case=label):
                port, _, stop_ev, srv_sock, t = self._serve_raw_responses([raw])
                try:
                    with patch.object(lab, "API", f"http://127.0.0.1:{port}"):
                        with self.assertRaises(lab.UpstreamProtocolError):
                            lab.request("/api/tags", timeout=2.0)
                finally:
                    stop_ev.set()
                    srv_sock.close()
                    t.join(timeout=2)

    def test_19_quarantine_on_unknown_completion_end_to_end(self):
        """GW-SEC-11: done=false, missing done, malformed/truncated response, and mid-response EOF must quarantine."""
        ok_body = json.dumps({"done": True, "message": {"content": "should not dispatch"}}).encode("utf-8")
        ok_resp = (
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            + f"Content-Length: {len(ok_body)}\r\nConnection: close\r\n\r\n".encode("ascii")
            + ok_body
        )
        done_false_body = json.dumps({"done": False, "message": {"content": "partial"}}).encode("utf-8")
        missing_done_body = json.dumps({"message": {"content": "no done field"}}).encode("utf-8")

        scenarios = [
            (
                "done_false",
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                + f"Content-Length: {len(done_false_body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                + done_false_body,
            ),
            (
                "missing_done",
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                + f"Content-Length: {len(missing_done_body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                + missing_done_body,
            ),
            (
                "truncated_after_dispatch",
                b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100\r\nConnection: close\r\n\r\n{"done":true',
            ),
            (
                "malformed_chunked_after_dispatch",
                b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n10\r\n{"done":true,"m"XX0\r\n\r\n',
            ),
            (
                "eof_before_headers_after_dispatch",
                b"",
            ),
        ]

        for label, first_raw in scenarios:
            with self.subTest(scenario=label):
                up_port, hits, stop_ev, up_sock, up_t = self._serve_raw_responses([first_raw, ok_resp])
                gw_srv, gw_t, call = self._run_fresh_gateway()
                try:
                    with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                        code_a, body_a = call("/ask", {"question": f"Req A ({label})"})
                        self.assertEqual(code_a, 503)
                        self.assertIn("quarantined", body_a["error"])

                        code_h, body_h = call("/health")
                        self.assertEqual(code_h, 200)
                        self.assertIs(body_h["quarantined"], True)

                        code_b, body_b = call("/ask", {"question": f"Req B ({label})"})
                        self.assertEqual(code_b, 503)
                        self.assertIn("quarantined", body_b["error"])
                        self.assertEqual(len(hits), 1)
                finally:
                    gw_srv.shutdown()
                    gw_srv.server_close()
                    gw_t.join(timeout=2)
                    self.assertEqual(gw_srv.active_workers, 0)
                    stop_ev.set()
                    up_sock.close()
                    up_t.join(timeout=2)

        # Verify lab.chat does NOT abuse timed_out for unknown completion
        up_port, _, stop_ev, up_sock, up_t = self._serve_raw_responses([scenarios[0][1]])
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                res = lab.chat("test", retries=0, strict_done=True)
            self.assertIs(res["timed_out"], False)
            self.assertEqual(res["completion_state"], "unknown")
            self.assertTrue(bool(res["error"]))
        finally:
            stop_ev.set()
            up_sock.close()
            up_t.join(timeout=2)

    def test_20_terminal_error_normal_completion_and_unknown_atomicity(self):
        """GW-SEC-11: normal done=true and known terminal errors do NOT quarantine; unknown completion quarantine is atomic."""
        ok_body = json.dumps({"done": True, "message": {"content": "xác nhận ok"}}).encode("utf-8")
        ok_resp = (
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            + f"Content-Length: {len(ok_body)}\r\nConnection: close\r\n\r\n".encode("ascii")
            + ok_body
        )
        err500_resp = (
            b'HTTP/1.1 500 Internal Server Error\r\nContent-Type: application/json\r\n'
            b'Content-Length: 24\r\nConnection: close\r\n\r\n{"error":"model failed"}'
        )

        # 1. Normal done=true (2 requests -> both 200, quarantined=False, hits=2)
        up_port, hits, stop_ev, up_sock, up_t = self._serve_raw_responses([ok_resp, ok_resp])
        gw_srv, gw_t, call = self._run_fresh_gateway()
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                c1, b1 = call("/ask", {"question": "câu 1"})
                self.assertEqual(c1, 200)
                self.assertEqual(b1["status"], "unverified_ai_response")
                _, bh = call("/health")
                self.assertIs(bh["quarantined"], False)
                c2, _ = call("/ask", {"question": "câu 2"})
                self.assertEqual(c2, 200)
                self.assertEqual(len(hits), 2)
        finally:
            gw_srv.shutdown()
            gw_srv.server_close()
            gw_t.join(timeout=2)
            stop_ev.set()
            up_sock.close()
            up_t.join(timeout=2)

        # 2. Post-dispatch HTTP 500 -> R05 contract: http_error quarantines (A503, Q=True, B503, hits=1)
        up_port, hits, stop_ev, up_sock, up_t = self._serve_raw_responses([err500_resp, ok_resp])
        gw_srv, gw_t, call = self._run_fresh_gateway()
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                c1, b1 = call("/ask", {"question": "câu lỗi 500"})
                self.assertEqual(c1, 503)
                self.assertIn("quarantined", b1["error"])
                _, bh = call("/health")
                self.assertIs(bh["quarantined"], True)
                c2, b2 = call("/ask", {"question": "câu sau lỗi 500"})
                self.assertEqual(c2, 503)
                self.assertIn("quarantined", b2["error"])
                self.assertEqual(len(hits), 1)
        finally:
            gw_srv.shutdown()
            gw_srv.server_close()
            gw_t.join(timeout=2)
            stop_ev.set()
            up_sock.close()
            up_t.join(timeout=2)

        # 3. Pre-dispatch connection refused -> known terminal error, quarantined=False
        closed_port = _free_loopback_port()
        gw_srv, gw_t, call = self._run_fresh_gateway()
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{closed_port}"):
                c1, b1 = call("/ask", {"question": "ollama chưa chạy"})
                self.assertEqual(c1, 503)
                self.assertEqual(b1, {"error": "Ollama request failed"})
                _, bh = call("/health")
                self.assertIs(bh["quarantined"], False)
        finally:
            gw_srv.shutdown()
            gw_srv.server_close()
            gw_t.join(timeout=2)

        # 4. Concurrent quarantine atomicity for unknown completion (quarantine set BEFORE semaphore release)
        real_bsem = threading.BoundedSemaphore
        sem_released = threading.Event()
        allow_a_continue = threading.Event()

        class HookedSem:
            def __init__(self, value=1):
                self._s = real_bsem(value)
                self._is_inf = (value == 1)
                self._releases = 0

            def acquire(self, blocking=True):
                return self._s.acquire(blocking=blocking)

            def release(self):
                self._s.release()
                if self._is_inf:
                    self._releases += 1
                    if self._releases == 1:
                        sem_released.set()
                        allow_a_continue.wait(timeout=3)

        tok = gw.generate_session_token()
        with patch.object(gw.threading, "BoundedSemaphore", HookedSem):
            srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), gw.make_handler(tok), max_workers=4)
        port = srv.server_address[1]
        t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
        t_srv.start()
        opener = build_opener(ProxyHandler({}))

        def ask(q):
            req = Request(
                f"http://127.0.0.1:{port}/ask",
                data=json.dumps({"question": q}).encode("utf-8"),
                headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
            )
            try:
                with opener.open(req, timeout=5) as r:
                    return r.status, json.load(r)
            except HTTPError as e:
                try:
                    return e.code, json.load(e)
                finally:
                    e.close()

        calls = 0

        def mock_unknown_chat(*args, **kwargs):
            nonlocal calls
            calls += 1
            return {
                "answer": "",
                "done_reason": None,
                "model": gw.MODEL,
                "error": "Phản hồi model chưa hoàn tất (done!=true)",
                "timed_out": False,
                "completion_state": "unknown",
            }

        res_a = {}
        try:
            with patch.object(gw, "chat", side_effect=mock_unknown_chat):
                ta = threading.Thread(target=lambda: res_a.update({"r": ask("req A")}))
                ta.start()
                self.assertTrue(sem_released.wait(timeout=3))
                code_b, body_b = ask("req B")
                allow_a_continue.set()
                ta.join(timeout=3)
            self.assertEqual(res_a["r"][0], 503)
            self.assertIn("quarantined", res_a["r"][1]["error"])
            self.assertEqual(code_b, 503)
            self.assertIn("quarantined", body_b["error"])
            self.assertEqual(calls, 1)
        finally:
            srv.shutdown()
            srv.server_close()
            t_srv.join(timeout=2)
            self.assertEqual(srv.active_workers, 0)

    # R05 NEW TESTS 21-25 (I1-I8 finite invariants)
    def test_21_i1_completion_positive_controls_and_pre_dispatch(self):
        """I1: CL/chunked done=true, completed_unusable, pre-dispatch refusal, evidence failure, strict retries=0."""
        ok_body = json.dumps({"done": True, "message": {"content": "ok"}}).encode("utf-8")
        ok_cl = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(ok_body)).encode() + b"\r\n\r\n" + ok_body
        ok_chunked = (
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
            + f"{len(ok_body):x}\r\n".encode("ascii")
            + ok_body
            + b"\r\n0\r\n\r\n"
        )
        unusable_empty = json.dumps({"done": True, "message": {"content": "   "}}).encode("utf-8")
        unusable_nondict = json.dumps({"done": True, "message": "not-a-dict"}).encode("utf-8")
        unusable_cl_1 = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(unusable_empty)).encode() + b"\r\n\r\n" + unusable_empty
        unusable_cl_2 = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(unusable_nondict)).encode() + b"\r\n\r\n" + unusable_nondict

        # 1. Valid CL and chunked done=true -> A200 Qfalse B200 hits2
        for label, first_raw in (("valid_cl", ok_cl), ("valid_chunked", ok_chunked)):
            with self.subTest(case=label):
                up_port, hits, stop_ev, up_sock, up_t = self._serve_raw_responses([first_raw, ok_cl])
                gw_srv, gw_t, call = self._run_fresh_gateway()
                try:
                    with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                        ca, ba = call("/ask", {"question": "A"})
                        _, bh = call("/health")
                        cb, _ = call("/ask", {"question": "B"})
                    self.assertEqual((ca, bh["quarantined"], cb, len(hits)), (200, False, 200, 2))
                    self.assertEqual(ba["status"], "unverified_ai_response")
                finally:
                    gw_srv.shutdown(); gw_srv.server_close(); gw_t.join(timeout=2)
                    stop_ev.set(); up_sock.close(); up_t.join(timeout=2)

        # 2. done=true unusable answer -> A503 Qfalse B200 hits2
        for label, first_raw in (("unusable_whitespace", unusable_cl_1), ("unusable_nondict_msg", unusable_cl_2)):
            with self.subTest(case=label):
                up_port, hits, stop_ev, up_sock, up_t = self._serve_raw_responses([first_raw, ok_cl])
                gw_srv, gw_t, call = self._run_fresh_gateway()
                try:
                    with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                        ca, ba = call("/ask", {"question": "A"})
                        _, bh = call("/health")
                        cb, _ = call("/ask", {"question": "B"})
                    self.assertEqual((ca, bh["quarantined"], cb, len(hits)), (503, False, 200, 2))
                    self.assertEqual(ba, {"error": "Ollama request failed"})
                finally:
                    gw_srv.shutdown(); gw_srv.server_close(); gw_t.join(timeout=2)
                    stop_ev.set(); up_sock.close(); up_t.join(timeout=2)

        # 3. Local evidence() failure in rag mode -> A503 Qfalse, zero upstream dispatch A, B succeeds
        up_port, hits, stop_ev, up_sock, up_t = self._serve_raw_responses([ok_cl])
        gw_srv, gw_t, call = self._run_fresh_gateway()
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                with patch.object(gw, "evidence", side_effect=RuntimeError("kb missing")):
                    ca, ba = call("/ask", {"question": "A", "mode": "rag"})
                _, bh = call("/health")
                self.assertEqual((ca, bh["quarantined"], len(hits)), (503, False, 0))
                self.assertEqual(ba, {"error": "Ollama request failed"})
                cb, _ = call("/ask", {"question": "B", "mode": "baseline"})
                self.assertEqual((cb, len(hits)), (200, 1))
        finally:
            gw_srv.shutdown(); gw_srv.server_close(); gw_t.join(timeout=2)
            stop_ev.set(); up_sock.close(); up_t.join(timeout=2)

        # 4. Strict mode enforces retries=0 even if retries>0 passed
        df_body = json.dumps({"done": False, "message": {"content": "partial"}}).encode("utf-8")
        df_raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(df_body)).encode() + b"\r\n\r\n" + df_body
        up_port, hits, stop_ev, up_sock, up_t = self._serve_raw_responses([df_raw, ok_cl])
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                res = lab.chat("test", retries=2, strict_done=True)
            self.assertEqual(res["completion_state"], "unknown")
            self.assertEqual(len(hits), 1)
        finally:
            stop_ev.set(); up_sock.close(); up_t.join(timeout=2)

    def test_22_i2_http_error_framing_and_wire_budget(self):
        """I2: Complete/truncated CL & chunked HTTP 4xx/5xx, close-delimited, 600B retain cap, 64 KiB wire budget."""
        ok_body = json.dumps({"done": True, "message": {"content": "ok"}}).encode("utf-8")
        ok_cl = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(ok_body)).encode() + b"\r\n\r\n" + ok_body

        body_600 = b"E" * 600
        body_1000 = b"E" * 1000
        chunk_700 = f"{700:x}\r\n".encode("ascii") + b"C" * 700 + b"\r\n0\r\n\r\n"
        # Oversize wire error (> 64 KiB)
        cl_over_wire = b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 70000\r\n\r\n" + b"W" * 1024
        chunk_over_wire = (
            b"HTTP/1.1 500 Internal Server Error\r\nTransfer-Encoding: chunked\r\n\r\n"
            + f"{70000:x}\r\n".encode("ascii")
            + b"W" * 1024
        )

        # (label, raw_bytes, expected_status, expected_verified, min_total_bytes, max_retained_bytes)
        error_cases = [
            ("complete_400", b'HTTP/1.1 400 Bad Request\r\nContent-Length: 15\r\n\r\n{"error":"bad"}', 400, True, 45, 15),
            ("complete_404", b'HTTP/1.1 404 Not Found\r\nContent-Length: 15\r\n\r\n{"error":"404"}', 404, True, 43, 15),
            ("complete_503", b'HTTP/1.1 503 Service Unavailable\r\nContent-Length: 15\r\n\r\n{"error":"503"}', 503, True, 53, 15),
            ("complete_500_at_600", b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 600\r\n\r\n" + body_600, 500, True, 650, 600),
            ("complete_500_above_600", b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 1000\r\n\r\n" + body_1000, 500, True, 1050, 600),
            ("truncated_cl_before_600", b'HTTP/1.1 500 Internal Server Error\r\nContent-Length: 100\r\n\r\n{"error":"', 500, False, 60, 10),
            ("truncated_cl_after_600", b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 1000\r\n\r\n" + b"X" * 700, 500, False, 750, 600),
            ("complete_chunked_500_above_600", b"HTTP/1.1 500 Internal Server Error\r\nTransfer-Encoding: chunked\r\n\r\n" + chunk_700, 500, True, 750, 600),
            ("truncated_chunked_500", b"HTTP/1.1 500 Internal Server Error\r\nTransfer-Encoding: chunked\r\n\r\n10\r\nshort", 500, False, 60, 600),
            ("missing_chunk_terminator_500", b"HTTP/1.1 500 Internal Server Error\r\nTransfer-Encoding: chunked\r\n\r\n4\r\nabcdXX0\r\n\r\n", 500, False, 60, 600),
            ("missing_final_trailer_500", b"HTTP/1.1 500 Internal Server Error\r\nTransfer-Encoding: chunked\r\n\r\n4\r\nabcd\r\n0\r\n", 500, False, 60, 600),
            ("close_delimited_500", b"HTTP/1.1 500 Internal Server Error\r\n\r\nclose-delimited-err", 500, False, 38, 600),
            ("wire_cap_cl_500", cl_over_wire, 500, False, 60, 600),
            ("wire_cap_chunked_500", chunk_over_wire, 500, False, 60, 600),
        ]

        # Transport-level assertions (retained <= 600, total_bytes_read vs retained, framing_verified)
        for label, raw, exp_status, exp_verified, min_total, max_ret in error_cases:
            with self.subTest(transport_case=label):
                up_port, _, stop_ev, up_sock, up_t = self._serve_raw_responses([raw])
                try:
                    with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                        with self.assertRaises(lab.UpstreamHTTPError) as ctx:
                            lab.request("/api/tags", timeout=2.0)
                    exc = ctx.exception
                    self.assertEqual(exc.status_code, exp_status)
                    self.assertIs(exc.framing_verified, exp_verified)
                    self.assertLessEqual(exc.retained_bytes, lab.MAX_ERROR_BODY_BYTES)
                    self.assertLessEqual(exc.retained_bytes, max_ret)
                    self.assertGreaterEqual(exc.total_bytes_read, min_total)
                    self.assertLessEqual(exc.total_bytes_read, lab.MAX_ERROR_WIRE_BYTES + 4096)
                    if label in ("complete_500_above_600", "truncated_cl_after_600", "complete_chunked_500_above_600"):
                        self.assertGreater(exc.total_bytes_read, exc.retained_bytes)
                        self.assertEqual(exc.retained_bytes, lab.MAX_ERROR_BODY_BYTES)
                finally:
                    stop_ev.set(); up_sock.close(); up_t.join(timeout=2)

        # Actual Gateway E2E assertions: all post-dispatch errors -> A503 Qtrue B503 hits1
        for label, raw, _, _, _, _ in error_cases:
            with self.subTest(e2e_case=label):
                up_port, hits, stop_ev, up_sock, up_t = self._serve_raw_responses([raw, ok_cl])
                gw_srv, gw_t, call = self._run_fresh_gateway()
                try:
                    with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                        ca, ba = call("/ask", {"question": f"E2E {label}"})
                        _, bh = call("/health")
                        cb, _ = call("/ask", {"question": "B"})
                    self.assertEqual((ca, bh["quarantined"], cb, len(hits)), (503, True, 503, 1))
                    self.assertIn("quarantined", ba["error"])
                finally:
                    gw_srv.shutdown(); gw_srv.server_close(); gw_t.join(timeout=2)
                    stop_ev.set(); up_sock.close(); up_t.join(timeout=2)

    def test_23_i3_strict_upstream_json(self):
        """I3: Reject duplicate keys (top & nested), NaN/Infinity, invalid UTF-8/BOM, non-object, ambiguous done."""
        ok_body = json.dumps({"done": True, "message": {"content": "ok"}}).encode("utf-8")
        ok_cl = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(ok_body)).encode() + b"\r\n\r\n" + ok_body

        bad_json_bodies = [
            ("dup_done_false_true", b'{"done":false,"done":true,"message":{"content":"ok"}}'),
            ("dup_done_true_true", b'{"done":true,"done":true,"message":{"content":"ok"}}'),
            ("nested_dup_key", b'{"done":true,"message":{"content":"a","content":"b"}}'),
            ("json_nan", b'{"done":true,"x":NaN,"message":{"content":"ok"}}'),
            ("json_inf", b'{"done":true,"x":Infinity,"message":{"content":"ok"}}'),
            ("json_neg_inf", b'{"done":true,"x":-Infinity,"message":{"content":"ok"}}'),
            ("invalid_utf8", b'{"done":true,"message":{"content":"\xff\xfe"}}'),
            ("utf8_bom", b'\xef\xbb\xbf{"done":true,"message":{"content":"ok"}}'),
            ("non_object_list", b'[{"done":true}]'),
            ("non_object_str", b'"done"'),
            ("missing_done", b'{"message":{"content":"ok"}}'),
            ("done_false", b'{"done":false,"message":{"content":"ok"}}'),
            ("done_string_true", b'{"done":"true","message":{"content":"ok"}}'),
            ("done_int_1", b'{"done":1,"message":{"content":"ok"}}'),
        ]
        for label, body in bad_json_bodies:
            with self.subTest(case=label):
                raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
                up_port, hits, stop_ev, up_sock, up_t = self._serve_raw_responses([raw, ok_cl])
                gw_srv, gw_t, call = self._run_fresh_gateway()
                try:
                    with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                        ca, ba = call("/ask", {"question": f"JSON {label}"})
                        _, bh = call("/health")
                        cb, _ = call("/ask", {"question": "B"})
                    self.assertEqual((ca, bh["quarantined"], cb, len(hits)), (503, True, 503, 1))
                    self.assertIn("quarantined", ba["error"])
                finally:
                    gw_srv.shutdown(); gw_srv.server_close(); gw_t.join(timeout=2)
                    stop_ev.set(); up_sock.close(); up_t.join(timeout=2)

    def test_24_i4_gateway_result_contract_and_base_exception(self):
        """I4: Absent/null/unknown/unhashable states, contradictions, exceptions, synthetic BaseException, sanitization."""
        bad_results = [
            ("absent_state_ok", {"answer": "ok", "error": None, "timed_out": False}, 503),
            ("absent_state_err", {"answer": "", "error": "SECRET_RAW", "timed_out": False}, 503),
            ("null_state", {"answer": "ok", "error": None, "timed_out": False, "completion_state": None}, 503),
            ("unknown_state_str", {"answer": "ok", "error": None, "timed_out": False, "completion_state": "weird"}, 503),
            ("unhashable_list_state", {"answer": "ok", "error": None, "timed_out": False, "completion_state": ["completed"]}, 503),
            ("unhashable_dict_state", {"answer": "ok", "error": None, "timed_out": False, "completion_state": {"k": "v"}}, 503),
            ("legacy_completed_rejected", {"answer": "ok", "error": None, "timed_out": False, "completion_state": "legacy_completed"}, 503),
            ("non_dict_none", None, 503),
            ("non_dict_str", "completed", 503),
            ("completed_missing_answer", {"error": None, "timed_out": False, "completion_state": "completed"}, 503),
            ("completed_empty_answer", {"answer": "  ", "error": None, "timed_out": False, "completion_state": "completed"}, 503),
            ("completed_with_error", {"answer": "ok", "error": "SECRET_ERR", "timed_out": False, "completion_state": "completed"}, 503),
            ("completed_with_timed_out_true", {"answer": "ok", "error": None, "timed_out": True, "completion_state": "completed"}, 504),
            ("completed_with_timed_out_int_0", {"answer": "ok", "error": None, "timed_out": 0, "completion_state": "completed"}, 503),
            ("unusable_with_none_error", {"answer": "", "error": None, "timed_out": False, "completion_state": "completed_unusable"}, 503),
            ("not_dispatched_with_answer", {"answer": "x", "error": "e", "timed_out": False, "completion_state": "not_dispatched"}, 503),
        ]
        for label, ret_val, exp_code in bad_results:
            with self.subTest(case=label):
                gw_srv, gw_t, call = self._run_fresh_gateway()
                calls = 0

                def fake_chat(*args, **kwargs):
                    nonlocal calls
                    calls += 1
                    return ret_val

                try:
                    with patch.object(gw, "chat", side_effect=fake_chat):
                        ca, ba = call("/ask", {"question": f"I4 {label}"})
                        _, bh = call("/health")
                        cb, _ = call("/ask", {"question": "B"})
                    self.assertEqual((ca, bh["quarantined"], cb, calls), (exp_code, True, 503, 1))
                    self.assertIn("quarantined", ba["error"])
                    self.assertNotIn("SECRET", json.dumps(ba))
                finally:
                    gw_srv.shutdown(); gw_srv.server_close(); gw_t.join(timeout=2)
                    self.assertEqual(gw_srv.active_workers, 0)

        # RuntimeError and generic Exception from chat() -> 503, quarantined, sanitized
        for exc_cls in (RuntimeError, ValueError):
            with self.subTest(exc=exc_cls.__name__):
                gw_srv, gw_t, call = self._run_fresh_gateway()
                try:
                    with patch.object(gw, "chat", side_effect=exc_cls("SECRET_TRACE")) as mc:
                        ca, ba = call("/ask", {"question": "exc"})
                        _, bh = call("/health")
                        cb, _ = call("/ask", {"question": "B"})
                    self.assertEqual((ca, bh["quarantined"], cb, mc.call_count), (503, True, 503, 1))
                    self.assertNotIn("SECRET_TRACE", json.dumps(ba))
                finally:
                    gw_srv.shutdown(); gw_srv.server_close(); gw_t.join(timeout=2)

        # Synthetic BaseException: quarantine activates BEFORE semaphore release AND BaseException propagates
        class _SyntheticBase(BaseException):
            pass

        gw_srv, gw_t, call = self._run_fresh_gateway()
        propagated = threading.Event()
        orig_excepthook = threading.excepthook

        def capture_excepthook(args):
            if isinstance(args.exc_value, _SyntheticBase):
                propagated.set()
            else:
                orig_excepthook(args)

        try:
            with patch.object(threading, "excepthook", capture_excepthook), patch.object(
                gw, "chat", side_effect=_SyntheticBase("synthetic-stop")
            ) as mc:
                try:
                    call("/ask", {"question": "base-exc"})
                except Exception:
                    pass
                self.assertTrue(propagated.wait(timeout=2.0), "BaseException must propagate, not be swallowed")
                _, bh = call("/health")
                self.assertIs(bh["quarantined"], True)
                cb, bb = call("/ask", {"question": "B after BaseException"})
                self.assertEqual(cb, 503)
                self.assertIn("quarantined", bb["error"])
                self.assertEqual(mc.call_count, 1)
        finally:
            gw_srv.shutdown(); gw_srv.server_close(); gw_t.join(timeout=2)
            self.assertEqual(gw_srv.active_workers, 0)

    def test_25_i5_i6_i7_i8_transport_concurrency_bounds_and_readonly(self):
        """I5/I6/I7/I8: partial send, connect timeout, slow chunk/trailer deadline, CL digit/metadata caps, concurrency, read-only /models."""
        # 1. Partial send failure -> UpstreamUnknownCompletionError (NOT not_dispatched) -> Q=True
        class PartialSendSock:
            def __init__(self):
                self.calls = 0
                self.closed = False

            def settimeout(self, t):
                pass

            def send(self, view):
                self.calls += 1
                if self.calls == 1:
                    return 5  # partial send!
                raise ConnectionResetError("reset mid-send")

            def close(self):
                self.closed = True

        fake_sock = PartialSendSock()
        with patch.object(lab.socket, "create_connection", return_value=fake_sock):
            res = lab.chat("partial send", retries=0, strict_done=True)
        self.assertEqual(res["completion_state"], "unknown")
        self.assertIs(res["timed_out"], False)
        self.assertTrue(fake_sock.closed)

        # 2. Connect timeout -> UpstreamTimeoutError -> 504 Q=True
        gw_srv, gw_t, call = self._run_fresh_gateway()
        gw_port = gw_srv.server_address[1]
        real_create_conn = socket.create_connection

        def selective_connect_timeout(addr, *args, **kwargs):
            if addr[1] != gw_port:
                raise socket.timeout("connect timeout")
            return real_create_conn(addr, *args, **kwargs)

        try:
            with patch.object(lab.socket, "create_connection", side_effect=selective_connect_timeout):
                ca, ba = call("/ask", {"question": "connect timeout"})
                _, bh = call("/health")
            self.assertEqual((ca, bh["quarantined"]), (504, True))
            self.assertIn("quarantined", ba["error"])
        finally:
            gw_srv.shutdown(); gw_srv.server_close(); gw_t.join(timeout=2)

        # 3. Excessive Content-Length digits (>10) & cumulative chunk metadata cap (>64 KiB) rejected
        cl_many_digits = b"HTTP/1.1 200 OK\r\nContent-Length: 00000000002\r\n\r\n{}"
        many_ext_chunks = (
            b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
            + (b"1;" + b"e" * 500 + b"\r\na\r\n") * 140
            + b"0\r\n\r\n"
        )
        for label, raw in (("cl_excessive_digits", cl_many_digits), ("cumulative_chunk_metadata_cap", many_ext_chunks)):
            with self.subTest(bound=label):
                up_port, _, stop_ev, up_sock, up_t = self._serve_raw_responses([raw])
                try:
                    with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                        with self.assertRaises(lab.UpstreamProtocolError):
                            lab.request("/api/tags", timeout=2.0)
                finally:
                    stop_ev.set(); up_sock.close(); up_t.join(timeout=2)

        # 4. Slow chunked / slow trailer hard deadline cutoff (0.25s)
        srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv_sock.bind(("127.0.0.1", 0))
        srv_sock.listen(4)
        slow_port = srv_sock.getsockname()[1]

        def slow_chunk_srv():
            try:
                srv_sock.settimeout(2.0)
                c, _ = srv_sock.accept()
                with c:
                    c.settimeout(1.0)
                    try:
                        c.recv(4096)
                    except OSError:
                        pass
                    try:
                        c.sendall(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1\r\n{\r\n")
                        for _ in range(10):
                            time.sleep(0.08)
                            c.sendall(b"1\r\n \r\n")
                    except OSError:
                        pass
            finally:
                srv_sock.close()

        ts = threading.Thread(target=slow_chunk_srv, daemon=True)
        ts.start()
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{slow_port}"):
                t0 = time.monotonic()
                with self.assertRaises(lab.UpstreamTimeoutError):
                    lab.request("/api/tags", timeout=0.25)
                el = time.monotonic() - t0
            self.assertGreaterEqual(el, 0.20)
            self.assertLessEqual(el, 0.48)
        finally:
            ts.join(timeout=2)

        # 5. I6 Synchronized concurrency: A in-flight -> B 429 -> A unknown -> parallel C/D/E all 503 with 0 dispatch
        gw_srv, gw_t, call = self._run_fresh_gateway()
        in_flight = threading.Event()
        release_a = threading.Event()
        calls = 0

        def slow_unknown(*args, **kwargs):
            nonlocal calls
            calls += 1
            in_flight.set()
            release_a.wait(timeout=3)
            return {"answer": "", "error": "done!=true", "timed_out": False, "completion_state": "unknown"}

        res_a = {}
        try:
            with patch.object(gw, "chat", side_effect=slow_unknown):
                ta = threading.Thread(target=lambda: res_a.update({"r": call("/ask", {"question": "A"})}))
                ta.start()
                self.assertTrue(in_flight.wait(timeout=2))
                cb, _ = call("/ask", {"question": "B"})
                self.assertEqual(cb, 429)
                release_a.set()
                ta.join(timeout=3)
                self.assertEqual(res_a["r"][0], 503)

                # Parallel post-quarantine requests must never dispatch
                par_results = []
                par_threads = [
                    threading.Thread(target=lambda: par_results.append(call("/ask", {"question": "post-Q"})[0]))
                    for _ in range(3)
                ]
                for pt in par_threads:
                    pt.start()
                for pt in par_threads:
                    pt.join(timeout=3)
                self.assertEqual(par_results, [503, 503, 503])
                self.assertEqual(calls, 1)
                # /health remains usable while quarantined
                ch, bh = call("/health")
                self.assertEqual((ch, bh["quarantined"]), (200, True))
        finally:
            gw_srv.shutdown(); gw_srv.server_close(); gw_t.join(timeout=2)
            self.assertEqual(gw_srv.active_workers, 0)

        # 6. I8 Read-only /models error does NOT quarantine Gateway
        closed_port = _free_loopback_port()
        gw_srv, gw_t, call = self._run_fresh_gateway()
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{closed_port}"):
                cm, _ = call("/models")
                ch, bh = call("/health")
            self.assertEqual((cm, ch, bh["quarantined"]), (503, 200, False))
        finally:
            gw_srv.shutdown(); gw_srv.server_close(); gw_t.join(timeout=2)
            self.assertEqual(gw_srv.active_workers, 0)


if __name__ == "__main__":
    unittest.main()
