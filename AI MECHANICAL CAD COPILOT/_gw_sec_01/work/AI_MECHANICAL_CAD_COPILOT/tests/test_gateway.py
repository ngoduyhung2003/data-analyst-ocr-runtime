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
        mock_chat.return_value = {"answer":"Trả lời thử nghiệm", "error":None}
        code, payload = self.call("/ask", {"question":"Kiểm tra bản vẽ?"})
        self.assertEqual(code, 200)
        self.assertEqual(payload["status"], "unverified_ai_response")
        self.assertEqual(mock_chat.call_args.kwargs["model"], "qwen3:1.7b")

    @patch("mechcad.local_gateway.chat")
    def test_ollama_error_not_success(self, mock_chat):
        mock_chat.return_value = {"answer":"", "error":"HTTP 500"}
        self.assertEqual(self.call("/ask", {"question":"test"})[0], 503)

    def test_no_weak_static_token(self):
        with self.assertRaises(ValueError):
            make_handler("password")


if __name__ == "__main__":
    unittest.main()
