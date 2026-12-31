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

from .ollama_lab import MODEL, chat, evidence, status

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
}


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


def _is_valid_host_header(host_header: str) -> bool:
    if not host_header or any(ch.isspace() for ch in host_header):
        return False
    parsed = urlsplit(f"http://{host_header}")
    if parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
        return False
    try:
        _ = parsed.port
    except ValueError:
        return False
    return parsed.hostname in ALLOWED_HOSTS


def _is_valid_origin_header(origin_header: str) -> bool:
    parsed = urlsplit(origin_header)
    if parsed.scheme != "http" or parsed.hostname not in ALLOWED_HOSTS:
        return False
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return False
    return True


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = MAX_CONCURRENT_HANDLERS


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

    class Handler(BaseHTTPRequestHandler):
        server_version = "MechCADLocal/0.2"
        sys_version = ""

        def setup(self):
            super().setup()
            self.connection.settimeout(read_timeout)

        def log_message(self, _format, *_args):
            # Never log bearer token, Authorization header, question text or model output.
            pass

        def _reply(self, status_code: int, data: dict):
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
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

        def _read_body_with_deadline(self, length: int) -> bytes:
            deadline = time.monotonic() + read_deadline
            chunks = []
            remaining = length
            while remaining > 0:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("Request read deadline exceeded")
                self.connection.settimeout(min(read_timeout, left))
                chunk = self.rfile.read(min(remaining, 4096))
                if not chunk:
                    raise ValueError("Incomplete request body")
                chunks.append(chunk)
                remaining -= len(chunk)
            return b"".join(chunks)

        def _handle_bounded(self, fn):
            if not handler_sem.acquire(blocking=False):
                self._reply(503, {"error": "Server busy"})
                return
            try:
                fn()
            finally:
                handler_sem.release()

        def do_GET(self):
            self._handle_bounded(self._do_get_impl)

        def _do_get_impl(self):
            if not self._validate_request_headers():
                return
            if not self._authorized():
                return
            path = urlsplit(self.path).path
            if path == "/health":
                self._reply(200, {"service": "AI Mechanical CAD Copilot", "scope": "local-read-only", "model": model_name})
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
            if raw_len is None or not raw_len.strip().isdigit():
                self._reply(400, {"error": "Invalid body length"})
                return
            length = int(raw_len.strip())
            if not 0 < length <= MAX_BODY:
                self._reply(413, {"error": "Request size invalid or too large"})
                return
            try:
                raw_body = self._read_body_with_deadline(length)
            except (TimeoutError, socket.timeout):
                self._reply(408, {"error": "Request read timeout"})
                return
            except ValueError:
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
            if not inference_sem.acquire(blocking=False):
                self._reply(429, {"error": "Inference busy"})
                return
            try:
                result = chat(
                    question.strip(),
                    model=model_name,
                    context=evidence(question.strip()) if mode == "rag" else "",
                    **GATEWAY_INFERENCE_PROFILE,
                )
            finally:
                inference_sem.release()
            if result.get("error"):
                # Never disclose raw upstream error details to client.
                self._reply(503, {"error": "Ollama request failed"})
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
    srv = BoundedThreadingHTTPServer((HOST, args.port), handler_cls)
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
