import http.client
import io
import json
import os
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
            except socket.timeout:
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
            gw.make_handler(self.token, max_handlers=2, read_timeout=0.5, read_deadline=1.0),
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = build_opener(ProxyHandler({}))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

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

    # 1-4: Credential lifecycle & fail-closed startup
    def test_01_fail_closed_missing_and_weak_token(self):
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {}, clear=True), patch("sys.stdout", buf_out), patch("sys.stderr", buf_err):
            rc = gw.main(["--port", "8799"])
        self.assertEqual(rc, 2)
        self.assertIn("AI_CAD_API_TOKEN", buf_err.getvalue())

        weak = "short-token"
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {"AI_CAD_API_TOKEN": weak}, clear=True), patch("sys.stdout", buf_out), patch("sys.stderr", buf_err):
            rc2 = gw.main(["--port", "8799"])
        self.assertEqual(rc2, 2)
        self.assertNotIn(weak, buf_out.getvalue())
        self.assertNotIn(weak, buf_err.getvalue())

    def test_02_no_credential_printed_on_startup(self):
        fake_token = gw.generate_session_token()
        self.assertGreaterEqual(len(fake_token), 48)
        buf_out, buf_err = io.StringIO(), io.StringIO()
        with (
            patch.dict(os.environ, {"AI_CAD_API_TOKEN": fake_token}, clear=True),
            patch("sys.stdout", buf_out),
            patch("sys.stderr", buf_err),
            patch.object(gw.BoundedThreadingHTTPServer, "serve_forever", side_effect=KeyboardInterrupt),
        ):
            rc = gw.main(["--port", "0"] if False else ["--port", "18791"])
        self.assertEqual(rc, 0)
        self.assertNotIn(fake_token, buf_out.getvalue())
        self.assertNotIn(fake_token, buf_err.getvalue())

    # 5-7: Authentication negative cases (wrong scheme, Unicode, duplicate Authorization)
    def test_03_auth_negative_cases(self):
        code, _ = self._call("/health", headers={"Authorization": "Basic dXNlcjpwYXNz"})
        self.assertEqual(code, 401)
        code, _ = self._call("/health", headers={"Authorization": "Bearer wrong-token-value"})
        self.assertEqual(code, 401)
        # Raw Unicode / non-ASCII in Authorization header
        raw_uni = (
            f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer mật-khẩu-không-hợp-lệ\r\nConnection: close\r\n\r\n"
        ).encode("utf-8")
        self.assertEqual(_raw_http_request(self.port, raw_uni)[0], 401)
        # Duplicate Authorization headers
        raw_dup = (
            f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {self.token}\r\nAuthorization: Bearer {self.token}\r\nConnection: close\r\n\r\n"
        ).encode("ascii")
        self.assertEqual(_raw_http_request(self.port, raw_dup)[0], 401)

    # 8-12: Host, Origin, HTTP framing, JSON duplicate keys
    def test_04_host_origin_framing_and_json_validation(self):
        # Invalid Host
        raw_host = (
            f"GET /health HTTP/1.1\r\nHost: evil.example.com\r\n"
            f"Authorization: Bearer {self.token}\r\nConnection: close\r\n\r\n"
        ).encode("ascii")
        self.assertEqual(_raw_http_request(self.port, raw_host)[0], 403)

        # Invalid Origin
        code, _ = self._call("/health", headers={"Origin": "https://evil.example.com"})
        self.assertEqual(code, 403)

        # Transfer-Encoding rejected
        raw_te = (
            f"POST /ask HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {self.token}\r\nContent-Type: application/json\r\n"
            f"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n0\r\n\r\n"
        ).encode("ascii")
        self.assertEqual(_raw_http_request(self.port, raw_te)[0], 400)

        # Duplicate Content-Length rejected
        body = b'{"question":"ok"}'
        raw_cl = (
            f"POST /ask HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {self.token}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode("ascii") + body
        self.assertEqual(_raw_http_request(self.port, raw_cl)[0], 400)

        # JSON duplicate keys rejected
        dup_json = b'{"question":"a","question":"b"}'
        code, _ = self._call("/ask", payload=dup_json)
        self.assertEqual(code, 400)

    # 13-14: Endpoint, model, and mode allowlists + body size
    def test_05_allowlists_and_body_size(self):
        with self.assertRaises(ValueError):
            gw.make_handler(self.token, model_name="llama3:8b")
        self.assertEqual(self._call("/admin")[0], 404)
        self.assertEqual(self._call("/ask", payload=b'{"question":"' + b"a" * 8200 + b'"}')[0], 413)
        self.assertEqual(self._call("/ask", {"question": "ok", "mode": "invalid"})[0], 400)

    # 15-18: Proxy disabled, redirect rejected, loopback enforced, response size limited
    def test_06_ollama_client_network_hardening(self):
        with patch.object(lab, "API", "http://example.com:11434"):
            with self.assertRaises(RuntimeError):
                lab.request("/api/tags")

        class MockUpstream(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1/other")
                    self.end_headers()
                elif self.path == "/oversize":
                    data = b'{"x":"' + b"a" * (lab.MAX_RESPONSE_BYTES + 100) + b'"}'
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                elif self.path == "/err500":
                    data = b'{"error":"internal secret detail"}'
                    self.send_response(500)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

        up_srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), MockUpstream)
        up_port = up_srv.server_address[1]
        up_thread = threading.Thread(target=up_srv.serve_forever, daemon=True)
        up_thread.start()
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"), patch.dict(
                os.environ, {"HTTP_PROXY": "http://192.0.2.1:9999", "HTTPS_PROXY": "http://192.0.2.1:9999"}
            ):
                with self.assertRaisesRegex(RuntimeError, "redirect"):
                    lab.request("/redirect", timeout=2)
                with self.assertRaisesRegex(RuntimeError, "giới hạn kích thước"):
                    lab.request("/oversize", timeout=2)
                with warnings.catch_warnings(record=True) as wlist:
                    warnings.simplefilter("always", ResourceWarning)
                    with self.assertRaisesRegex(RuntimeError, "HTTP 500"):
                        lab.request("/err500", timeout=2)
                    self.assertEqual([w for w in wlist if issubclass(w.category, ResourceWarning)], [])
        finally:
            up_srv.shutdown()
            up_srv.server_close()
            up_thread.join(timeout=2)

    # 19: Request read inactivity timeout
    def test_07_request_read_timeout(self):
        raw_partial = (
            f"POST /ask HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
            f"Authorization: Bearer {self.token}\r\nContent-Type: application/json\r\n"
            f"Content-Length: 50\r\nConnection: close\r\n\r\n" + '{"question":'
        ).encode("ascii")
        code, _ = _raw_http_request(self.port, raw_partial, timeout=2.5)
        self.assertEqual(code, 408)

    # 20: Inference concurrency limit (max 1) and upstream error sanitization + profile check
    def test_08_concurrency_limit_and_error_sanitization(self):
        started = threading.Event()
        release = threading.Event()

        def slow_chat(*args, **kwargs):
            started.set()
            release.wait(timeout=3)
            return {"answer": "", "error": "SENSITIVE_UPSTREAM_STACK_TRACE"}

        results = {}

        def worker1():
            results["first"] = self._call("/ask", {"question": "câu 1"})

        with patch("mechcad.local_gateway.chat", side_effect=slow_chat) as mock_chat:
            t1 = threading.Thread(target=worker1)
            t1.start()
            self.assertTrue(started.wait(timeout=2))
            code2, body2 = self._call("/ask", {"question": "câu 2"})
            self.assertEqual(code2, 429)
            release.set()
            t1.join(timeout=3)

            code1, body1 = results["first"]
            self.assertEqual(code1, 503)
            self.assertEqual(body1, {"error": "Ollama request failed"})
            self.assertNotIn("SENSITIVE_UPSTREAM_STACK_TRACE", json.dumps(body1))
            # Verify bounded gateway inference profile
            kw = mock_chat.call_args.kwargs
            self.assertEqual(kw["num_ctx"], 1024)
            self.assertEqual(kw["num_predict"], 128)
            self.assertEqual(kw["keep_alive"], "60s")
            self.assertEqual(kw["retries"], 0)
            self.assertEqual(kw["timeout"], 120)


if __name__ == "__main__":
    unittest.main()
