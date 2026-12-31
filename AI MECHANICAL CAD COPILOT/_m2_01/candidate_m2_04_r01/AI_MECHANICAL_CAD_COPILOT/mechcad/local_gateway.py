"""Opt-in, local-only control gateway for Ollama inference.

No shell, file reads by remote request, model management, fine-tuning or CAD edits.
This is NOT an MCP endpoint and is NOT exposed to the Internet.
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .ollama_lab import MODEL, UpstreamTimeoutError, chat, evidence, status

HOST = "127.0.0.1"
DEFAULT_PORT = 8791
MAX_BODY = 8192
MAX_QUESTION = 1500
MIN_TOKEN_LENGTH = 32
ALLOWED_MODELS = (MODEL,)
ALLOWED_MODES = ("baseline", "rag")
ALLOWED_HOSTS = ("127.0.0.1", "localhost")

REQUEST_READ_TIMEOUT = 5.0
REQUEST_READ_DEADLINE = 10.0
MAX_CONCURRENT_HANDLERS = 8
MAX_CONCURRENT_INFERENCE = 1

GATEWAY_INFERENCE_PROFILE = {
    "num_ctx": 1024,
    "num_predict": 128,
    "keep_alive": "60s",
    "retries": 0,
    "timeout": 120,
    "strict_done": True,
}

_BUSY_HTTP_RESPONSE = (
    b"HTTP/1.1 503 Service Unavailable\r\n"
    b"Content-Type: application/json; charset=utf-8\r\n"
    b"Cache-Control: no-store\r\n"
    b"X-Content-Type-Options: nosniff\r\n"
    b"Content-Length: 24\r\n"
    b"Connection: close\r\n\r\n"
    b'{"error": "Server busy"}'
)


def generate_session_token() -> str:
    """Generate a per-session bearer token for an orchestrator to pass via child env."""
    return secrets.token_urlsafe(36)


def _validate_token_format(token: str) -> bytes:
    """Validate basic token syntax (length/ASCII/no whitespace). Does not prove entropy."""
    if not isinstance(token, str) or len(token) < MIN_TOKEN_LENGTH:
        raise ValueError("Cần token phiên hợp lệ dài ít nhất 32 ký tự.")
    if any(ch.isspace() or ord(ch) < 33 or ord(ch) > 126 for ch in token):
        raise ValueError("Token chứa ký tự không hợp lệ.")
    return token.encode("ascii")


def _no_duplicate_keys(pairs):
    obj = {}
    for k, v in pairs:
        if k in obj:
            raise ValueError("Duplicate JSON key")
        obj[k] = v
    return obj


def _classify_gateway_result(result) -> tuple[str, bool]:
    """Validate chat() result against the strict six-state allow-list.

    Returns (outcome, should_quarantine). Fails closed (quarantine=True) by default
    on missing/null/unknown/unhashable states, contradictory flags, or invalid answer.
    Timeout takes conservative precedence.
    """
    if not isinstance(result, dict):
        return "unknown", True
    raw_timed_out = result.get("timed_out")
    state = result.get("completion_state")
    if raw_timed_out is True or (type(state) is str and state == "timed_out"):
        return "timed_out", True
    if type(state) is not str or raw_timed_out is not False:
        return "unknown", True
    err = result.get("error")
    ans = result.get("answer")
    if state == "completed":
        if err is None and isinstance(ans, str) and bool(ans.strip()):
            return "completed", False
        return "unknown", True
    if state == "completed_unusable":
        if isinstance(err, str) and bool(err) and ans == "":
            return "completed_unusable", False
        return "unknown", True
    if state == "not_dispatched":
        if isinstance(err, str) and bool(err) and ans == "":
            return "not_dispatched", False
        return "unknown", True
    if state == "http_error":
        return "http_error", True
    return "unknown", True


def _is_valid_host_header(host_header: str) -> bool:
    if not host_header or any(ch.isspace() for ch in host_header):
        return False
    try:
        parsed = urlsplit(f"http://{host_header}")
        _ = parsed.port
    except ValueError:
        return False
    if parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        return False
    return parsed.hostname in ALLOWED_HOSTS


def _is_valid_origin_header(origin_header: str) -> bool:
    try:
        parsed = urlsplit(origin_header)
        _ = parsed.port
    except ValueError:
        return False
    if parsed.scheme != "http" or parsed.hostname not in ALLOWED_HOSTS:
        return False
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return False
    return True


class _RequestDeadlineError(Exception):
    """Raised when request read inactivity timeout or hard wall-clock deadline expires."""


class _DeadlineStream:
    """Unbuffered-style socket reader enforcing both inactivity timeout and hard wall-clock deadline."""

    def __init__(self, sock: socket.socket, read_timeout: float, read_deadline: float):
        self._sock = sock
        self._read_timeout = read_timeout
        self._deadline = time.monotonic() + read_deadline
        self._buf = bytearray()
        self.closed = False

    def _recv_more(self) -> bytes:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise _RequestDeadlineError("Request hard deadline exceeded")
        self._sock.settimeout(min(self._read_timeout, remaining))
        try:
            chunk = self._sock.recv(4096)
        except (TimeoutError, socket.timeout) as e:
            raise _RequestDeadlineError("Request read timeout") from e
        if time.monotonic() > self._deadline:
            raise _RequestDeadlineError("Request hard deadline exceeded")
        return chunk

    def readline(self, size: int = -1) -> bytes:
        while True:
            nl = self._buf.find(b"\n")
            if nl != -1:
                end = nl + 1
                if size is not None and size >= 0 and end > size:
                    end = size
                out = bytes(self._buf[:end])
                del self._buf[:end]
                return out
            if size is not None and size >= 0 and len(self._buf) >= size:
                out = bytes(self._buf[:size])
                del self._buf[:size]
                return out
            chunk = self._recv_more()
            if not chunk:
                out = bytes(self._buf)
                self._buf.clear()
                return out
            self._buf.extend(chunk)

    def read(self, size: int = -1) -> bytes:
        if size == 0:
            return b""
        while size < 0 or len(self._buf) < size:
            chunk = self._recv_more()
            if not chunk:
                break
            self._buf.extend(chunk)
        if size < 0 or len(self._buf) <= size:
            out = bytes(self._buf)
            self._buf.clear()
            return out
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out

    def close(self):
        self.closed = True


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = MAX_CONCURRENT_HANDLERS

    def __init__(self, server_address, RequestHandlerClass, *, max_workers: int = MAX_CONCURRENT_HANDLERS):
        if max_workers < 1:
            raise ValueError("max_workers phải >= 1.")
        self.max_workers = max_workers
        self._worker_sem = threading.BoundedSemaphore(max_workers)
        self._workers_lock = threading.Lock()
        self.active_workers = 0
        self.peak_workers = 0
        self.rejected_connections = 0
        super().__init__(server_address, RequestHandlerClass)

    def process_request(self, request, client_address):
        if not self._worker_sem.acquire(blocking=False):
            with self._workers_lock:
                self.rejected_connections += 1
            try:
                request.settimeout(0.2)
                request.sendall(_BUSY_HTTP_RESPONSE)
                request.shutdown(socket.SHUT_WR)
                try:
                    request.recv(1024)
                except OSError:
                    pass
            except OSError:
                pass
            finally:
                self.close_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._worker_sem.release()
            self.shutdown_request(request)
            raise

    def process_request_thread(self, request, client_address):
        with self._workers_lock:
            self.active_workers += 1
            if self.active_workers > self.peak_workers:
                self.peak_workers = self.active_workers
        try:
            super().process_request_thread(request, client_address)
        finally:
            with self._workers_lock:
                self.active_workers -= 1
            self._worker_sem.release()


def make_handler(
    token: str,
    *,
    model_name: str = MODEL,
    max_handlers: int = MAX_CONCURRENT_HANDLERS,
    read_timeout: float = REQUEST_READ_TIMEOUT,
    read_deadline: float = REQUEST_READ_DEADLINE,
):
    token_bytes = _validate_token_format(token)
    if model_name not in ALLOWED_MODELS:
        raise ValueError("Model không nằm trong danh sách cho phép của Gateway.")
    if max_handlers < 1:
        raise ValueError("max_handlers phải >= 1.")

    handler_sem = threading.BoundedSemaphore(max_handlers)
    inference_sem = threading.BoundedSemaphore(MAX_CONCURRENT_INFERENCE)
    quarantined = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        server_version = "MechCADLocal/0.2"
        sys_version = ""

        def setup(self):
            super().setup()
            try:
                self.rfile.close()
            except OSError:
                pass
            self.rfile = _DeadlineStream(self.connection, read_timeout, read_deadline)
            self._response_sent = False

        def log_message(self, _format, *_args):
            # Never log bearer token, Authorization header, question text or model output.
            pass

        def handle_one_request(self):
            try:
                super().handle_one_request()
            except _RequestDeadlineError:
                self.close_connection = True
                if not getattr(self, "_response_sent", False):
                    try:
                        self.connection.settimeout(0.5)
                        body = json.dumps({"error": "Request read timeout"}, ensure_ascii=False).encode("utf-8")
                        resp = (
                            b"HTTP/1.1 408 Request Timeout\r\n"
                            b"Content-Type: application/json; charset=utf-8\r\n"
                            b"Cache-Control: no-store\r\n"
                            b"X-Content-Type-Options: nosniff\r\n"
                            + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                            + body
                        )
                        self.connection.sendall(resp)
                        self._response_sent = True
                    except OSError:
                        pass
            except ConnectionError:
                self.close_connection = True

        def _reply(self, status_code: int, data: dict, extra_headers: dict | None = None):
            self._response_sent = True
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _validate_request_headers(self) -> bool:
            hosts = self.headers.get_all("Host") or []
            if len(hosts) != 1 or not _is_valid_host_header(hosts[0]):
                self._reply(403, {"error": "Invalid Host header"})
                return False
            origins = self.headers.get_all("Origin") or []
            if len(origins) > 1 or (len(origins) == 1 and not _is_valid_origin_header(origins[0])):
                self._reply(403, {"error": "Origin not allowed"})
                return False
            if self.headers.get_all("Transfer-Encoding"):
                self._reply(400, {"error": "Unsupported Transfer-Encoding"})
                return False
            content_lengths = self.headers.get_all("Content-Length") or []
            if len(content_lengths) > 1:
                self._reply(400, {"error": "Duplicate Content-Length"})
                return False
            return True

        def _authorized(self) -> bool:
            auth_headers = self.headers.get_all("Authorization") or []
            if len(auth_headers) != 1:
                self._reply(401, {"error": "Unauthorized"})
                return False
            bearer = auth_headers[0]
            if not bearer.startswith("Bearer "):
                self._reply(401, {"error": "Unauthorized"})
                return False
            provided = bearer[7:]
            try:
                provided_bytes = provided.encode("ascii")
            except UnicodeEncodeError:
                self._reply(401, {"error": "Unauthorized"})
                return False
            good = hmac.compare_digest(provided_bytes, token_bytes)
            if not good:
                self._reply(401, {"error": "Unauthorized"})
            return good

        def _handle_bounded(self, fn):
            if not handler_sem.acquire(blocking=False):
                self._reply(503, {"error": "Server busy"})
                return
            try:
                fn()
            finally:
                handler_sem.release()

        def _method_not_allowed(self):
            if not self._validate_request_headers():
                return
            if not self._authorized():
                return
            self._reply(405, {"error": "Method not allowed"}, extra_headers={"Allow": "GET, POST"})

        def do_PUT(self):
            self._handle_bounded(self._method_not_allowed)

        def do_DELETE(self):
            self._handle_bounded(self._method_not_allowed)

        def do_PATCH(self):
            self._handle_bounded(self._method_not_allowed)

        def do_HEAD(self):
            self._handle_bounded(self._method_not_allowed)

        def do_OPTIONS(self):
            self._handle_bounded(self._method_not_allowed)

        def do_GET(self):
            self._handle_bounded(self._do_get_impl)

        def _do_get_impl(self):
            if not self._validate_request_headers():
                return
            if not self._authorized():
                return
            path = urlsplit(self.path).path
            if path == "/health":
                self._reply(
                    200,
                    {
                        "service": "AI Mechanical CAD Copilot",
                        "scope": "local-read-only",
                        "model": model_name,
                        "quarantined": quarantined.is_set(),
                    },
                )
            elif path == "/models":
                try:
                    self._reply(200, {"models": status()})
                except RuntimeError:
                    self._reply(503, {"error": "Không thể kết nối Ollama cục bộ"})
            else:
                self._reply(404, {"error": "Not found"})

        def do_POST(self):
            self._handle_bounded(self._do_post_impl)

        def _do_post_impl(self):
            if not self._validate_request_headers():
                return
            if not self._authorized():
                return
            if urlsplit(self.path).path != "/ask":
                self._reply(404, {"error": "Not found"})
                return
            content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if content_type != "application/json":
                self._reply(415, {"error": "Only application/json accepted"})
                return
            raw_len = self.headers.get("Content-Length")
            if raw_len is None:
                self._reply(400, {"error": "Invalid body length"})
                return
            cl_str = raw_len.strip()
            if not cl_str or not cl_str.isascii() or not cl_str.isdigit():
                self._reply(400, {"error": "Invalid body length"})
                return
            length = int(cl_str)
            if not 0 < length <= MAX_BODY:
                self._reply(413, {"error": "Request size invalid or too large"})
                return
            try:
                raw_body = self.rfile.read(length)
            except (_RequestDeadlineError, TimeoutError, socket.timeout):
                self._reply(408, {"error": "Request read timeout"})
                return
            if len(raw_body) != length:
                self._reply(400, {"error": "Incomplete request body"})
                return
            try:
                payload = json.loads(raw_body.decode("utf-8"), object_pairs_hook=_no_duplicate_keys)
            except (UnicodeDecodeError, ValueError):
                self._reply(400, {"error": "Invalid JSON"})
                return
            if not isinstance(payload, dict):
                self._reply(400, {"error": "Request must be an object"})
                return
            question = payload.get("question")
            mode = payload.get("mode", "baseline")
            if not isinstance(question, str) or not 0 < len(question.strip()) <= MAX_QUESTION:
                self._reply(400, {"error": "Invalid question length"})
                return
            if mode not in ALLOWED_MODES:
                self._reply(400, {"error": "mode must be baseline or rag"})
                return
            if any(key not in ("question", "mode") for key in payload):
                self._reply(400, {"error": "Unsupported request parameter"})
                return
            if quarantined.is_set():
                self._reply(503, {"error": "Gateway quarantined; upstream state unverified"})
                return
            if not inference_sem.acquire(blocking=False):
                self._reply(429, {"error": "Inference busy"})
                return
            outcome = "unknown"
            result = None
            already_quarantined = False
            pre_dispatch_error = False
            try:
                # Re-check quarantine after acquiring semaphore to prevent stale-state dispatch.
                if quarantined.is_set():
                    already_quarantined = True
                else:
                    # Bounded local preparation before dispatch (never quarantines on Exception).
                    ctx_text = ""
                    if mode == "rag":
                        try:
                            ctx_text = evidence(question.strip())
                            if not isinstance(ctx_text, str):
                                pre_dispatch_error = True
                        except Exception:
                            pre_dispatch_error = True
                    if not pre_dispatch_error:
                        # Default-quarantine guard: covers Exception and BaseException before sem release.
                        should_quarantine = True
                        try:
                            result = chat(
                                question.strip(),
                                model=model_name,
                                context=ctx_text,
                                **GATEWAY_INFERENCE_PROFILE,
                            )
                        except (TimeoutError, UpstreamTimeoutError):
                            outcome = "timed_out"
                        except Exception:
                            outcome = "unknown"
                        else:
                            outcome, should_quarantine = _classify_gateway_result(result)
                        finally:
                            if should_quarantine:
                                quarantined.set()
            finally:
                inference_sem.release()
            if already_quarantined:
                self._reply(503, {"error": "Gateway quarantined; upstream state unverified"})
            elif pre_dispatch_error or outcome in ("completed_unusable", "not_dispatched"):
                # Never disclose raw upstream error details to client.
                self._reply(503, {"error": "Ollama request failed"})
            elif outcome == "timed_out":
                self._reply(504, {"error": "Upstream inference timeout; gateway quarantined"})
            elif outcome in ("http_error", "unknown"):
                self._reply(503, {"error": "Upstream inference completion unverified; gateway quarantined"})
            else:
                self._reply(
                    200,
                    {
                        "model": model_name,
                        "mode": mode,
                        "answer": result["answer"],
                        "status": "unverified_ai_response",
                    },
                )

    return Handler


def main(argv=None):
    p = argparse.ArgumentParser(description="Read-only, authenticated gateway bound to loopback")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = p.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        p.error("Port must be between 1024 and 65535")
    token = os.environ.get("AI_CAD_API_TOKEN")
    if not token:
        print("LỖI: Thiếu biến môi trường AI_CAD_API_TOKEN (fail closed).", file=sys.stderr)
        return 2
    try:
        handler_cls = make_handler(token)
    except ValueError:
        print("LỖI: AI_CAD_API_TOKEN không hợp lệ (cần tối thiểu 32 ký tự ASCII không chứa khoảng trắng).", file=sys.stderr)
        return 2
    srv = BoundedThreadingHTTPServer((HOST, args.port), handler_cls, max_workers=MAX_CONCURRENT_HANDLERS)
    print(f"Local gateway: http://{HOST}:{args.port} (chỉ trên PC này)")
    print("Xác thực: sử dụng AI_CAD_API_TOKEN từ môi trường tiến trình con (không hiển thị token).")
    print("Công cụ: GET /health, GET /models, POST /ask. Không sửa CAD, không huấn luyện, không shell.")
    print("Nhấn Ctrl+C để dừng.", flush=True)
    try:
        srv.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
