import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from unittest.mock import patch

from mechcad.local_gateway import BoundedThreadingHTTPServer, make_handler

SECRET = "local-test-token-not-for-production-0123456789"


class TestGateway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = BoundedThreadingHTTPServer(("127.0.0.1", 0), make_handler(SECRET))
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.opener = build_opener(ProxyHandler({}))

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def call(self, path, payload=None, auth=True):
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["Authorization"] = "Bearer " + SECRET
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = Request(f"http://127.0.0.1:{self.port}{path}", data=data, headers=headers)
        try:
            with self.opener.open(req, timeout=2) as res:
                return res.status, json.load(res)
        except HTTPError as exc:
            try:
                return exc.code, json.load(exc)
            finally:
                exc.close()

    def test_unauthorized(self):
        self.assertEqual(self.call("/health", auth=False)[0], 401)
        self.assertEqual(self.call("/ask", {"question":"hi"}, auth=False)[0], 401)

    def test_health(self):
        status, data = self.call("/health")
        self.assertEqual(status, 200)
        self.assertEqual(data["scope"], "local-read-only")

    def test_no_file_or_command_endpoint(self):
        self.assertEqual(self.call("/delete", {"path":"x.dxf"})[0], 404)
        self.assertEqual(self.call("/shell", {"command":"dir"})[0], 404)

    def test_reject_bad_request(self):
        self.assertEqual(self.call("/ask", {"question":"ok","model":"other"})[0], 400)
        self.assertEqual(self.call("/ask", {"question":"x"*1501})[0], 400)
        self.assertEqual(self.call("/ask", {"question":"ok","mode":"fine-tune"})[0], 400)

    @patch("mechcad.local_gateway.chat")
    def test_answer_is_unverified(self, mock_chat):
        mock_chat.return_value = {
            "answer": "Trả lời thử nghiệm",
            "error": None,
            "timed_out": False,
            "completion_state": "completed",
        }
        code, payload = self.call("/ask", {"question": "Kiểm tra bản vẽ?"})
        self.assertEqual(code, 200)
        self.assertEqual(payload["status"], "unverified_ai_response")
        self.assertEqual(mock_chat.call_args.kwargs["model"], "qwen3:1.7b")

    @patch("mechcad.local_gateway.chat")
    def test_ollama_error_not_success(self, mock_chat):
        mock_chat.return_value = {
            "answer": "",
            "error": "Connection refused",
            "timed_out": False,
            "completion_state": "not_dispatched",
        }
        self.assertEqual(self.call("/ask", {"question": "test"})[0], 503)

    def test_missing_completion_state_quarantines(self):
        srv = BoundedThreadingHTTPServer(("127.0.0.1", 0), make_handler(SECRET))
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        opener = build_opener(ProxyHandler({}))

        def call_local(path, payload=None):
            headers = {"Content-Type": "application/json", "Authorization": "Bearer " + SECRET}
            data = None if payload is None else json.dumps(payload).encode("utf-8")
            req = Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers)
            try:
                with opener.open(req, timeout=2) as res:
                    return res.status, json.load(res)
            except HTTPError as exc:
                try:
                    return exc.code, json.load(exc)
                finally:
                    exc.close()

        try:
            with patch("mechcad.local_gateway.chat", return_value={"answer": "ok", "error": None}) as mock_chat:
                code1, body1 = call_local("/ask", {"question": "thiếu completion_state"})
                self.assertEqual(code1, 503)
                self.assertIn("quarantined", body1["error"])
                _, h_body = call_local("/health")
                self.assertIs(h_body["quarantined"], True)
                code2, _ = call_local("/ask", {"question": "sau quarantine"})
                self.assertEqual(code2, 503)
                self.assertEqual(mock_chat.call_count, 1)
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2)

    def test_no_weak_static_token(self):
        with self.assertRaises(ValueError):
            make_handler("password")


if __name__ == "__main__":
    unittest.main()
