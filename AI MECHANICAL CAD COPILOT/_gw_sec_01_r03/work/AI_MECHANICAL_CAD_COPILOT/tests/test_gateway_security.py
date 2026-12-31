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
                        self.wfile.write(data)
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
            return {"answer": "", "error": "SENSITIVE_UPSTREAM_STACK_TRACE", "timed_out": False}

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
        # Gateway strict_done=True rejects done=False
        with patch.object(lab, "request", return_value={"done": False, "message": {"content": "partial"}}):
            code, body = self._call("/ask", {"question": "kiểm tra"})
        self.assertEqual(code, 503)
        self.assertEqual(body, {"error": "Ollama request failed"})

        # Gateway strict_done=True accepts done=True and preserves unverified_ai_response
        with patch.object(lab, "request", return_value={"done": True, "message": {"content": "ok"}}):
            code2, body2 = self._call("/ask", {"question": "kiểm tra"})
        self.assertEqual(code2, 200)
        self.assertEqual(body2["status"], "unverified_ai_response")

        # Legacy lab.chat (strict_done=False) still accepts missing done
        with patch.object(lab, "request", return_value={"message": {"content": "legacy ok"}}):
            res = lab.chat("test", retries=0)
        self.assertIsNone(res["error"])
        self.assertEqual(res["answer"], "legacy ok")

    def test_12_inference_timeout_quarantine(self):
        with patch("mechcad.local_gateway.chat", return_value={"answer": "", "error": "timeout", "timed_out": True}) as mock_chat:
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
            return {"answer": "", "error": "timeout", "timed_out": True}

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


if __name__ == "__main__":
    unittest.main()
