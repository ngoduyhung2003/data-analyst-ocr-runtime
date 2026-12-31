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
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .ollama_lab import MODEL, chat, evidence, status

HOST = "127.0.0.1"
DEFAULT_PORT = 8791
MAX_BODY = 8192
MAX_QUESTION = 1500


def make_handler(token: str, *, model_name: str = MODEL):
    if not token or len(token) < 32:
        raise ValueError("Cần token ngẫu nhiên dài ít nhất 32 ký tự.")

    class Handler(BaseHTTPRequestHandler):
        server_version = "MechCADLocal/0.2"
        sys_version = ""

        def log_message(self, _format, *_args):
            # Never log bearer token, question text or model output.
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

        def _authorized(self):
            bearer = self.headers.get("Authorization", "")
            # Don't compare or expose the secret without fixed scheme.
            good = bearer.startswith("Bearer ") and hmac.compare_digest(bearer[7:], token)
            if not good:
                self._reply(401, {"error": "Unauthorized"})
            return good

        def do_GET(self):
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
            if not self._authorized():
                return
            if urlsplit(self.path).path != "/ask":
                self._reply(404, {"error": "Not found"})
                return
            content_type = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if content_type != "application/json":
                self._reply(415, {"error": "Only application/json accepted"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._reply(400, {"error": "Invalid body length"})
                return
            if not 0 < length <= MAX_BODY:
                self._reply(413, {"error": "Request size invalid or too large"})
                return
            try:
                payload = json.loads(self.rfile.read(length))
            except (UnicodeDecodeError, ValueError):
                self._reply(400, {"error": "Invalid JSON"})
                return
            if not isinstance(payload, dict):
                self._reply(400, {"error": "Request must be an object"})
                return
            # No arbitrary model name or parameter access; restrict to configured model.
            question = payload.get("question")
            mode = payload.get("mode", "baseline")
            if not isinstance(question, str) or not 0 < len(question.strip()) <= MAX_QUESTION:
                self._reply(400, {"error": "Invalid question length"})
                return
            if mode not in ("baseline", "rag"):
                self._reply(400, {"error": "mode must be baseline or rag"})
                return
            if any(key not in ("question", "mode") for key in payload):
                self._reply(400, {"error": "Unsupported request parameter"})
                return
            result = chat(question.strip(), model=model_name,
                          context=evidence(question.strip()) if mode == "rag" else "", retries=1)
            if result["error"]:
                # No claim about technical correctness on Ollama failure.
                self._reply(503, {"error": "Ollama request failed", "message": str(result["error"])[:250]})
            else:
                self._reply(200, {"model": model_name, "mode": mode,
                                  "answer": result["answer"], "status": "unverified_ai_response"})

    return Handler


def main(argv=None):
    p = argparse.ArgumentParser(description="Read-only, authenticated gateway bound to loopback")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = p.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        p.error("Port must be between 1024 and 65535")
    token = os.environ.get("AI_CAD_API_TOKEN") or secrets.token_urlsafe(36)
    if len(token) < 32:
        print("LỖI: AI_CAD_API_TOKEN phải dài ít nhất 32 ký tự", file=sys.stderr)
        return 2
    srv = ThreadingHTTPServer((HOST, args.port), make_handler(token))
    print(f"Local gateway: http://{HOST}:{args.port} (chỉ trên PC này)")
    print(f"Token tạm thời (không chia sẻ, không đưa lên Git): {token}")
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
