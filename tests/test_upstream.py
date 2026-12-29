"""Hermes v1.1.1 response fixtures served exclusively on ephemeral loopback."""

import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from bridge.upstream import HermesClient, UpstreamError


KEY = "stub-only-api-key-12345"
SESSION = "speaker:room:one"
REQUEST = "turn-001"


def message(text, **values):
    return {"type": "message", "role": "assistant",
            "content": [{"type": "output_text", "text": text}], **values}


def result(*items, **values):
    return {"object": "response", "status": "completed", "output": list(items), **values}


def toolsets(*rows):
    return {"object": "list", "platform": "api_server", "data": list(rows)}


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.calls.append((self.command, self.path, self.headers, body))
        status, data, delay = self.server.reply
        if delay:
            time.sleep(delay)
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            if 300 <= status < 400:
                self.send_header("Location", "/redirected")
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Expected in timeout and oversized-response tests.

    do_POST = do_GET


class TestUpstream(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        cls.origin = f"http://127.0.0.1:{cls.server.server_port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      kwargs={"poll_interval": 0.02}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.server.calls = []
        self.client = HermesClient(self.origin, KEY, "voice-01")
        self.reply(result(message("Hello")))

    def reply(self, data, status=200, delay=0):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode("utf-8")
        self.server.reply = (status, data, delay)

    def failure(self, code, function, *args):
        with self.assertRaises(UpstreamError) as caught:
            function(*args)
        error = caught.exception
        self.assertEqual(error.code, code)
        self.assertEqual(str(error), code)
        self.assertIsNone(error.__context__)
        self.assertIsNone(error.__cause__)

    def test_named_conversation_and_final_spoken_text_only(self):
        answer = message("  Good", phase="final_answer", status="completed")
        answer["content"].extend([{"type": "reasoning", "text": "private"},
                                  {"type": "output_text", "text": "morning!  "}])
        self.reply(result(
            {"type": "reasoning", "text": "private"},
            {"type": "function_call", "arguments": "private"},
            {"type": "function_call_output", "output": "private"},
            message("private", role="user"),
            message("working", phase="commentary"),
            answer,
        ))
        self.assertEqual(self.client.ask("Bonjour ☀", SESSION, REQUEST), "Good morning!")
        self.assertEqual(len(self.server.calls), 1)
        method, path, headers, payload = self.server.calls[0]
        self.assertEqual((method, path), ("POST", "/p/voice-01/v1/responses"))
        self.assertEqual(headers["Authorization"], "Bearer " + KEY)
        self.assertEqual(headers["X-Hermes-Session-Key"], SESSION)
        self.assertEqual(headers["Idempotency-Key"], REQUEST)
        self.assertEqual(headers.get_content_type(), "application/json")
        body = json.loads(payload)
        self.assertEqual(body["input"], "Bonjour ☀")
        self.assertEqual(body["conversation"], SESSION)
        self.assertIs(body["stream"], False)
        self.assertIn("user's language", body["instructions"])
        self.assertIn("separate trusted channel", body["instructions"])
        self.assertNotIn(KEY, str(body))

    def test_default_profile_and_no_proxy(self):
        local = self.origin.replace("127.0.0.1", "localhost") + "/"
        proxy = "http://127.0.0.1:1"
        with patch.dict(os.environ, {"HTTP_PROXY": proxy, "http_proxy": proxy,
                                     "NO_PROXY": "", "no_proxy": ""}):
            for profile in ("default", ""):
                client = HermesClient(local, KEY, profile)
                self.assertEqual(client.ask("Hello", SESSION, REQUEST), "Hello")
                self.assertEqual(self.server.calls[-1][1], "/v1/responses")
        HermesClient("http://[::1]:8642", KEY, "room_2")

    def test_inventory_includes_all_enabled_concrete_names(self):
        self.reply(toolsets(
            {"name": "a", "enabled": True, "configured": True, "tools": ["read", "find"]},
            {"name": "b", "enabled": False, "configured": True, "tools": ["write"]},
            {"name": "c", "enabled": True, "configured": False, "tools": ["read", "run"]},
        ))
        self.assertEqual(self.client.check(), ["find", "read", "run"])
        method, path, headers, payload = self.server.calls[0]
        self.assertEqual((method, path), ("GET", "/p/voice-01/v1/toolsets"))
        self.assertEqual(headers["Authorization"], "Bearer " + KEY)
        self.assertNotIn("X-Hermes-Session-Key", headers)
        self.assertEqual(payload, b"")
        self.reply(toolsets({"name": "a", "enabled": False, "tools": []}))
        self.assertEqual(HermesClient(self.origin, KEY, "").check(), [])
        self.assertEqual(self.server.calls[-1][1], "/v1/toolsets")

    def test_invalid_inventory_fails_closed(self):
        for data in (None, {}, {"data": []}, dict(toolsets(), platform="cli"),
                     toolsets(None), toolsets({"enabled": "false", "tools": ["run"]}),
                     toolsets({"enabled": True}), toolsets({"enabled": True, "tools": []}),
                     toolsets({"enabled": True, "tools": [None]}),
                     toolsets({"enabled": True, "tools": ["bad\nvalue"]})):
            with self.subTest(data=data):
                self.reply(data)
                self.failure("invalid_response", self.client.check)

    def test_incomplete_or_private_outputs_are_never_spoken(self):
        for data in (b"{private", b"\xff", None, {}, result(),
                     result(message("private"), status="incomplete"),
                     result(message("private"), status="failed"),
                     result(message("private"), status="cancelled"),
                     result(message("private"), error={"message": "private"}),
                     result(message("private", status="in_progress")),
                     result(message("private", phase="commentary")),
                     result(message("private", role="tool")),
                     result({"type": "function_call_output", "output": "private"}),
                     result({"type": "reasoning", "text": "private"}),
                     result(message(" ")), result(message(None)),
                     result(message("(No response generated)")),
                     result(message("x" * (2 * 1024 * 1024)))):
            self.reply(data)
            self.failure("invalid_response", self.client.ask, "private", SESSION, REQUEST)

    def test_unsafe_origins_or_headers_never_reach_server(self):
        for address in ("https://localhost", "http://localhost.", "http://127.1",
                        "http://127.0.0.2", "http://0.0.0.0", "http://[::]",
                        "http://localhost@127.0.0.1", "http://localhost:0",
                        "http://localhost:65536", self.origin + "/v1", self.origin + "?",
                        self.origin + "#fragment", self.origin + "\n", None):
            self.failure("invalid_response", HermesClient, address, KEY, "")
        for profile in ("/", "../default", "Mixed", "x\n", "root", "hermes", "-x", "x" * 65):
            self.failure("invalid_response", HermesClient, self.origin, KEY, profile)
        for timeout in (True, 0, -1, float("nan"), float("inf"), None):
            self.failure("invalid_response", HermesClient, self.origin, KEY, "", timeout)
        for token in ("", "short", KEY + "\r\n", KEY + " ", None):
            self.failure("auth", HermesClient, self.origin, token, "")
        for token in ("", "x\r\ny", "a b", "☀", "x" * 257, None):
            self.failure("invalid_response", self.client.ask, "hello", token, REQUEST)
            self.failure("invalid_response", self.client.ask, "hello", SESSION, token)
        self.failure("invalid_response", self.client.ask, "hello", SESSION, "x" * 256)
        self.failure("invalid_response", self.client.ask, "  ", SESSION, REQUEST)
        self.assertEqual(self.server.calls, [])

    def test_errors_are_sanitized_and_never_redirected_or_retried(self):
        for status, code in ((401, "auth"), (403, "auth"), (408, "timeout"),
                             (504, "timeout"), (503, "unavailable"),
                             (404, "unavailable"), (307, "unavailable")):
            with self.subTest(status=status):
                self.server.calls.clear()
                self.reply({"error": "private " + KEY}, status)
                self.failure(code, self.client.check)
                self.assertEqual(len(self.server.calls), 1)

    def test_timeout(self):
        self.reply(result(message("late")), delay=0.15)
        client = HermesClient(self.origin, KEY, "", timeout=0.03)
        self.failure("timeout", client.ask, "private", SESSION, REQUEST)


if __name__ == "__main__":
    unittest.main()
