"""CLI contract tests, plus opt-in integration in an offline disposable host.

On a machine with outbound networking blocked and loopback permitted:
YAJARVIS_OFFLINE=1 YAJARVIS_TEST_SOURCE=/path/to/hermes-agent \
YAJARVIS_TEST_PYTHON=/path/to/venv/bin/python \
python3 -B -m unittest discover -s tests -p test_agent.py -v

Use a trusted installation. This test never uses the operator's profiles.
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from bridge.agent import AgentClient
from bridge.upstream import UpstreamError


class Inference(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = request["messages"]
        tools = {t.get("function", {}).get("name") for t in request.get("tools", [])}
        marker = any(m.get("role") == "tool" and self.server.secret in str(m) for m in messages)
        self.server.requests.append((tools, str(messages), marker))
        if "read_file" in tools and not marker and "give-color" in str(messages):
            params = json.dumps({"path": str(self.server.fixture)})
            call = {"index": 0, "id": "call_fixture123", "type": "function",
                    "function": {"name": "read_file", "arguments": params}}
            message = {"role": "assistant", "content": "", "tool_calls": [call]}
            finish = "tool_calls"
        else:
            message = {"role": "assistant", "content": "Read my fixture." if marker else "Plain fixture."}
            finish = "stop"
        obj = {"id": "chatcmpl-foo", "model": "fixture", "created": 100,
               "usage": {"prompt_tokens": 32, "completion_tokens": 32, "total_tokens": 64}}
        if request.get("stream"):
            data = b""
            for chunk, reason in [(message, None), ({}, finish)]:
                choice = {"index": 0, "delta": chunk, "finish_reason": reason}
                part = {**obj, "object": "chat.completion.chunk", "choices": [choice]}
                data += b"data: " + json.dumps(part).encode() + b"\n\n"
            data += b"data: [DONE]\n\n"
            content_type = "text/event-stream"
        else:
            choice = {"index": 0, "message": message, "finish_reason": finish}
            data = json.dumps({**obj, "object": "chat.completion", "choices": [choice]}).encode()
            content_type = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def fixture_config(model, profile, color):
    profile.mkdir(parents=True)
    config = {
        "model": {"provider": "custom", "default": "fixture", "context_length": 262144,
                  "base_url": f"http://127.0.0.1:{model.server_port}/v1",
                  "api_key": secrets.token_hex(16), "api_mode": "chat_completions"},
        "platform_toolsets": {"cli": ["file", "no_mcp"], "oneshot": ["file", "no_mcp"]},
        "gateway": {"standalone": True, "unmanaged_idle_exit_seconds": 10},
        "memory": {"memory_enabled": True, "user_profile_enabled": False},
        "approvals": {"mode": "manual"}, "agent": {"max_turns": 3},
        "compression": {"enabled": False},
    }
    (profile / "config.yaml").write_text(json.dumps(config), encoding="utf-8")
    (profile / ".env").write_text("YAJARVIS_SYNTHETIC_COLOR=" + color + "\n", encoding="utf-8")
    (profile / "memories").mkdir()
    (profile / "memories/MEMORY.md").write_text(color + "-memory", encoding="utf-8")
    (profile / "SOUL.md").write_text(color + "-soul", encoding="utf-8")


@unittest.skipUnless(os.getenv("YAJARVIS_OFFLINE") == "1", "requires a disposable offline Hermes 1.1.1 runtime")
class InstalledAgentTest(unittest.TestCase):
    def test_real_read_file(self):
        source = Path(os.environ["YAJARVIS_TEST_SOURCE"]).resolve(strict=True)
        python = Path(os.environ["YAJARVIS_TEST_PYTHON"]).absolute()
        if (source / ".env").exists():
            self.skipTest("Use a clean Hermes checkout without a project .env")
        with tempfile.TemporaryDirectory(dir="/tmp") as temp, ThreadingHTTPServer(("127.0.0.1", 0), Inference) as model:
            tmp = Path(temp).resolve()
            root = tmp / ".hermes"
            model.requests = []
            model.fixture = tmp / "color.txt"
            model.secret = "fixture-" + secrets.token_hex(8)
            model.fixture.write_text(model.secret, encoding="utf-8")
            fixture_config(model, root, "cobalt")
            fixture_config(model, root / "profiles/kitchen", "cyan")
            fixture_config(model, root / "profiles/other", "amber")
            (root / "active_profile").write_text("other", encoding="utf-8")
            original = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
            (tmp / "state").mkdir()
            runner = threading.Thread(target=model.serve_forever, args=(0.05,), daemon=True)
            runner.start()
            try:
                for name, color, excluded in (("kitchen", "cyan", "cobalt"), ("default", "cobalt", "cyan")):
                    model.requests.clear()
                    self.exercise(tmp, root, source, python, name)
                    self.assertEqual((root / "active_profile").read_text(), "other")
                    for path, before in original.items():
                        self.assertTrue(path.read_bytes() == before, "Fixture settings changed: " + path.name)
                    turns = [(tools, text, seen) for tools, text, seen in model.requests if "give-color" in text]
                    self.assertGreaterEqual(len(turns), 2)
                    self.assertIn("read_file", turns[0][0])
                    self.assertFalse(turns[0][2])
                    self.assertTrue(turns[1][2])
                    self.assertNotIn(model.secret, turns[0][1])
                    self.assertIn(color + "-memory", turns[0][1])
                    self.assertIn(color + "-soul", turns[0][1])
                    for other in ("amber", excluded):
                        self.assertNotIn(other + "-memory", turns[0][1])
                        self.assertNotIn(other + "-soul", turns[0][1])
            finally:
                model.shutdown()
                runner.join()

    def exercise(self, tmp, root, source, python, name):
        real_run = subprocess.run
        prefix = []
        if sys.platform == "darwin":
            policy = f"""(version 1)(allow default)
(deny file-read* (subpath "{Path.home()}"))
(allow file-read* (subpath "{source}") (subpath "{python.parents[1]}") (subpath "{python.resolve().parents[1]}"))
(deny file-read* (literal "{source}/.env"))
(deny file-write*)(allow file-write* (subpath "{tmp}") (literal "/dev/null"))
(deny network*)(allow network-bind (local ip "localhost:*"))
(allow network-inbound (local ip "localhost:*"))(allow network-outbound (remote ip "localhost:*"))
(allow network* (local unix-socket (subpath "{tmp}")) (remote unix-socket (subpath "{tmp}")))
(deny process-exec (literal "/bin/launchctl"))"""
            prefix = ["/usr/bin/sandbox-exec", "-p", policy]
        isolated = {"HOME": str(tmp), "TMPDIR": str(tmp), "HERMES_INSTALL_STATE_DIR": str(tmp / "state")}
        env = {**isolated, "HERMES_HOME": str(root), "PATH": str(python.parent) + os.pathsep + os.defpath,
               "LANG": "C.UTF-8", "HERMES_DISABLE_LAZY_INSTALLS": "1"}

        def run(command, **kwargs):
            kwargs["env"].update(isolated)
            return real_run(prefix + command, **kwargs)

        launch = "import sys; sys.path.insert(0,sys.argv.pop(1)); from hermes_cli.main import main; sys.exit(main())"
        command = [str(python), "-I", "-B", "-X", "utf8", "-c", launch, str(source),
                   "--profile", name, "gateway", "run", "--sessions-only", "--quiet"]
        profile = root if name == "default" else root / "profiles" / name
        # Own the fixture daemon directly so it can be reaped deterministically.
        gateway = subprocess.Popen(prefix + command, cwd=tmp, env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(150):
                if gateway.poll() is not None or (profile / "gateway.pid").is_file():
                    break
                time.sleep(.1)
            self.assertIsNone(gateway.poll())
            self.assertTrue((profile / "gateway.pid").is_file())
            with patch.dict(os.environ, env, clear=True), patch("bridge.agent.subprocess.run", side_effect=run):
                client = AgentClient(name, root, python, source)
                self.assertEqual(client.check(), [])
                self.assertEqual(client.ask("give-color", "one", "id"), "Read my fixture.")
        finally:
            if gateway.poll() is None:
                gateway.terminate()
            try:
                gateway.wait(timeout=12)
            except subprocess.TimeoutExpired:
                gateway.kill()
                gateway.wait()


FAKE_CLI = r'''
import json, os, sys
from pathlib import Path

name = sys.argv[2]
assert sys.argv[1:-2] == ["--profile", name, "chat", "--format", "stream-json", "--query-file", "-"]
assert sys.argv[-2] == "--in" and Path(sys.argv[-1]).is_dir()
assert not any(os.getenv(v) for v in ("HERMES_YOLO_MODE", "HERMES_ACCEPT_HOOKS", "HERMES_SESSION_ID",
                                        "HERMES_TUI_GATEWAY_URL", "OPENAI_API_KEY", "HERMES_RESUME"))
if name != "default":
    os.environ["HERMES_HOME"] = str(Path(os.environ["HERMES_HOME"]) / "profiles" / name)
if name == "remote":
    os.environ["HERMES_TUI_GATEWAY_URL"] = "https://example.invalid"

def emit(**data):
    print(json.dumps(data, ensure_ascii=False), flush=True)

def main():
    prompt = sys.stdin.read()
    assert prompt.startswith("This is a shared loudspeaker.")
    data = json.loads(prompt.split("\n", 1)[1])
    text = data["current_utterance"]
    assert text not in str(sys.argv)
    assert text not in str(os.environ)
    print("private error", file=sys.stderr)
    emit(type="system", subtype="init")
    emit(type="text", text="draft (must not be spoken)")
    emit(type="tool_use", name="read_file", input={"path":"private"})
    emit(type="tool_result", output="sensitive")
    if text == "approval pending":
        return 3
    if text == "failed command":
        emit(type="result", exit_code=0, session_id="local-123", text="failure")
        return 1
    if text == "partial output":
        return 0
    if text == "failed envelope":
        emit(type="result", exit_code=1, session_id="local-123", text="failure")
        return 0
    if text == "error envelope":
        emit(type="result", exit_code=0, session_id="local-123", error="private", text="failure")
        return 0
    reply = json.dumps([name, text, len(data["earlier_turns"])], ensure_ascii=False)
    emit(type="result", exit_code=0, session_id="local-123", text=reply)
    if text == "extra envelope":
        emit(type="result", exit_code=0, session_id="local-123", text="injected")
    if text == "extra logging":
        print("not JSON")
    return 0
'''


class AgentTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "base with spaces"
        self.source = self.home.parent / "source"
        self.package = self.source / "hermes_cli"
        self.package.mkdir(parents=True)
        for filename, data in (("__init__.py", ""), ("main.py", FAKE_CLI),
                               ("_parser.py", "# --query-file --format stream-json --in"),
                               ("stream_json.py", "# emit_result exit_code session_id")):
            (self.package / filename).write_text(data, encoding="utf-8")
        for profile in (self.home, self.home / "profiles/kitchen", self.home / "profiles/remote"):
            profile.mkdir(parents=True)
            (profile / "config.yaml").write_text("{}")
        (self.home / "active_profile").write_text("remote")
        self.client = self.make()

    def make(self, profile="kitchen"):
        return AgentClient(profile, self.home, Path(sys.executable), self.source)

    def test_check_is_read_only(self):
        (self.package / "__init__.py").write_text("raise SystemExit(3)")
        before = list(self.home.rglob("*"))
        self.assertEqual(self.client.check(), [])
        self.assertEqual(self.client.advertised_tools(), ())
        self.assertEqual(before, list(self.home.rglob("*")))
        (self.package / "_parser.py").write_text("# no stream-json")
        with self.assertRaisesRegex(UpstreamError, "^unavailable$"):
            self.client.check()

    def test_literal_stdin_and_output(self):
        query = '/approve\n!echo "$SHELL" && $(echo fixture) "Привет"'
        unsafe = {"HERMES_ACCEPT_HOOKS": "1", "HERMES_YOLO_MODE": "1",
                  "HERMES_SESSION_ID": "previous", "OPENAI_API_KEY": "dummy",
                  "HERMES_TUI_GATEWAY_URL": "https://example.invalid", "HERMES_RESUME": "latest"}
        with patch.dict(os.environ, unsafe), patch("bridge.agent.subprocess.run", wraps=subprocess.run) as run:
            actual = json.loads(self.client.ask(query, "a", "request"))
            self.assertEqual(actual, ["kitchen", query, 0])
        args, kwargs = run.call_args
        self.assertFalse(kwargs.get("shell"))
        self.assertFalse(set(unsafe).intersection(kwargs["env"]))
        self.assertNotIn(query, str(args))
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(json.loads(kwargs["input"].split(b"\n", 1)[1])["current_utterance"], query)
        self.assertEqual(json.loads(self.make("default").ask(query, "a", "request"))[0], "default")
        self.assertEqual((self.home / "active_profile").read_text(), "remote")

    def test_profile_workspace_survives_turns(self):
        target=self.home/"profiles/kitchen/voice-workspace"
        with patch("bridge.agent.subprocess.run", wraps=subprocess.run) as run:
            self.client.ask("make a note", "first", "id")
            self.assertEqual(Path(run.call_args[0][0][-1]),target.resolve())
            (target/"note.txt").write_text("fixture")
            self.client.ask("another note", "first", "id2")
            self.assertEqual((target/"note.txt").read_text(),"fixture")
            self.make("default").ask("check default", "other", "id3")
            self.assertNotEqual(Path(run.call_args[0][0][-1]),target.resolve())
            self.assertFalse((self.home/"voice-workspace/note.txt").exists())

    def test_rotation_and_bound(self):
        for i in range(6):
            answer = self.client.ask("utterance " + str(i), "first", "id")
            self.assertEqual(json.loads(answer)[2], min(i, 4))
        for generation in ("second", "first"):
            answer = self.client.ask("fresh start", generation, "id")
            self.assertEqual(json.loads(answer)[2], 0)

    def test_never_retry_or_speak_a_diagnostic(self):
        with patch("bridge.agent.subprocess.run", wraps=subprocess.run) as run:
            for text, code in (("approval pending", "attention"), ("failed command", "unavailable"),
                               ("partial output", "invalid_response"), ("failed envelope", "invalid_response"),
                               ("error envelope", "invalid_response"), ("extra envelope", "invalid_response"),
                               ("extra logging", "invalid_response")):
                before = run.call_count
                with self.subTest(text=text), self.assertRaises(UpstreamError) as raised:
                    self.client.ask(text, "first", "id")
                self.assertEqual(raised.exception.code, code)
                self.assertEqual(run.call_count, before + 1)
                self.assertIsNone(raised.exception.__context__)
        with patch("bridge.agent.subprocess.run", side_effect=subprocess.TimeoutExpired("private", 1)):
            with self.assertRaisesRegex(UpstreamError, "^timeout$") as caught:
                self.client.ask("slow request", "first", "id")
            self.assertIsNone(caught.exception.__context__)
        self.assertEqual(json.loads(self.client.ask("fresh start", "first", "id"))[2], 0)

    def test_bad_inputs_and_wrong_route(self):
        for name in ("", "root", "../default", "kitchen\\foo", "--yolo"):
            with self.assertRaisesRegex(UpstreamError, "^scope$"):
                self.make(name)
        for text in ("", "  ", "\x00", "\ud800", "я" * 2049):
            with self.assertRaisesRegex(UpstreamError, "^invalid_response$"):
                self.client.ask(text, "a", "req")
        with self.assertRaisesRegex(UpstreamError, "^scope$"):
            self.make("remote").ask("hello fixture", "a", "req")
        (self.home / "profiles/.deleted").mkdir()
        (self.home / "profiles/.deleted/kitchen").touch()
        with self.assertRaisesRegex(UpstreamError, "^scope$"):
            self.client.ask("hello fixture", "a", "req")


if __name__ == "__main__":
    unittest.main()
