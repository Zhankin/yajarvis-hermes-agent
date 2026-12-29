"""Offline subprocess tests. The synthetic Hermes modules have no network client."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from bridge.local import LocalClient
from bridge.upstream import UpstreamError


HERMES = r'''
import json, os, sys
from pathlib import Path

config = runtime_provider = auth = sys.modules[__name__]
home = Path(os.environ["HERMES_HOME"])
assert "OUTSIDE_SECRET" not in os.environ and Path.home().resolve() == Path.cwd()
assert os.environ["HERMES_SAFE_MODE"] == "1"
assert Path(os.environ["HERMES_INSTALL_STATE_DIR"]).resolve() == Path.cwd()
assert sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode

def get_config_path():
    return home / "config.yaml"

def read_raw_config_readonly():
    return json.loads(get_config_path().read_text(encoding="utf-8"))

def _load_config_impl(*, config_path, want_deepcopy, allow_backup, fail_closed):
    assert not allow_backup and fail_closed and config_path == get_config_path()
    return read_raw_config_readonly()

def _get_model_config():
    return read_raw_config_readonly()["model"]

def resolve_requested_provider():
    return _get_model_config()["provider"]

def resolve_provider(name):
    assert name == "auto"
    return "openai-codex"

def _raise_if_provider_disabled(name):
    assert name == "openai-codex"

def resolve_codex_runtime_credentials(*, read_only):
    assert read_only
    store = home / "auth.json"
    if not store.exists():
        store = home.parent.parent / "auth.json"
    return {"api_key": store.read_text(), "base_url": "https://example.invalid"}

def _codex_access_token_is_expiring(key, skew):
    return key == "expired"

def resolve_runtime_provider(*, requested, target_model):
    assert requested == "custom" and target_model == _get_model_config()["default"]
    return {"provider": requested, "api_mode": _get_model_config()["api_mode"],
            "base_url": "https://example.invalid", "api_key": (home / ".env").read_text()}
'''

PROVIDER = r'''
import json, os, sys
from types import SimpleNamespace as NS
from hermes_cli import home

def _normalize_resolved_model(model, provider):
    return model

def _codex_cloudflare_headers(key, base_url):
    return {}

def _create_openai_client(api_key, **kwargs):
    assert api_key == "fixture-" + home.name
    return "fixture"

def CodexAuxiliaryClient(raw, model):
    assert raw == "fixture"
    return make_client()

def resolve_provider_client(*, provider, model, explicit_api_key, explicit_base_url, api_mode, main_runtime):
    assert provider == "custom" and explicit_api_key == "fixture-" + home.name
    assert main_runtime["api_mode"] == api_mode == "chat_completions"
    assert model == home.name
    print("provider diagnostic", flush=True)
    return make_client(), "fallback" if (home / "auth.json").read_text() == "fallback" else model

def make_client():
    return NS(chat=NS(completions=NS(create=reply)))

def reply(*, model, messages, timeout):
    # The strict signature also rejects tools, extra instructions and options.
    assert model == home.name and messages[0]["role"] == "system" and timeout > 0
    text = messages[-1]["content"]
    assert text not in str(sys.argv) and text not in str(os.environ)
    os.write(1, b"this must never reach the caller")
    if text == "simulate write":
        (home / "session.log").write_text("unsafe")
    if text == "simulate sibling read":
        (home.parent / "other" / "memories" / "MEMORY.md").read_text()
    if text == "read shared login during inference":
        (home.parent.parent / "auth.json").read_text()
    if text == "read root memory":
        (home.parent.parent / "memories" / "MEMORY.md").read_text()
    if text == "simulate exception":
        raise RuntimeError("private text")
    if text == "simulate timeout":
        raise TimeoutError("private text")
    answer = json.dumps([messages[0]["content"], len(messages) - 2, messages[-2]["role"]])
    if text == "echo key":
        answer = (home / ".env").read_text()
    msg = NS(role="assistant", content=answer, tool_calls=["unknown"] if text == "tool call" else [])
    return NS(choices=[NS(message=msg, finish_reason="length" if text == "truncated" else "stop")])
'''


class LocalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "fake home"
        self.source = self.root.parent / "trusted source"
        for module, contents in (("hermes_cli/__init__.py", HERMES), ("agent/__init__.py", ""),
                                 ("agent/auxiliary_client.py", PROVIDER)):
            path = self.source / module
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents, encoding="utf-8")
        self.configure(self.root)
        self.profile = self.root / "profiles" / "kitchen"
        self.configure(self.profile)
        self.configure(self.profile.parent / "other")
        self.client = self.connect()

    def configure(self, folder, provider="custom", mode="chat_completions", user=False):
        memory = folder / "memories"
        memory.mkdir(parents=True, exist_ok=True)
        (memory / "MEMORY.md").write_text(folder.name + "-memory", encoding="utf-8")
        (memory / "USER.md").write_text(folder.name + "-user", encoding="utf-8")
        (folder / "config.yaml").write_text(json.dumps({
            "model": {"default": folder.name, "provider": provider, "api_mode": mode},
            "memory": {"memory_enabled": True, "user_profile_enabled": user},
        }), encoding="utf-8")
        for name in (".env", "auth.json"):
            (folder / name).write_text("fixture-" + folder.name)

    def connect(self, name="kitchen"):
        return LocalClient(name, self.root, Path(sys.executable), self.source)

    def test_profile_and_private_pipe(self):
        text = "Вопрос со специальными символами %*! & $()"
        with patch.dict(os.environ, OUTSIDE_SECRET="never inherit"), \
                patch("bridge.local.subprocess.run", wraps=subprocess.run) as run:
            self.assertEqual(self.client.check(), [])
            prompt, count, role = json.loads(self.client.ask(text, "generation", "one"))
        args, kwargs = run.call_args
        self.assertNotIn(text, repr(args))
        self.assertEqual(json.loads(kwargs["input"])["turn"][-1]["content"], text)
        self.assertNotIn("OUTSIDE_SECRET", kwargs["env"])
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertIn("kitchen-memory", prompt)
        self.assertIn("shared speaker", prompt)
        self.assertEqual((count, role), (0, "system"))
        for excluded in ("fixture-", "kitchen-user", "fake home-memory", "other-memory"):
            self.assertNotIn(excluded, prompt)
        other = self.connect("default")
        self.assertIn("fake home-memory", other.ask("first turn", "generation", "one"))

    def test_session_rotation_and_bound(self):
        for turn in range(6):
            answer = self.client.ask("question number " + str(turn), "a", str(turn))
            _, count, role = json.loads(answer)
            self.assertEqual(count, min(8, 2 * turn))
            self.assertEqual(role, "assistant" if turn else "system")
        for key in ("b", "a"):
            self.assertEqual(json.loads(self.client.ask("start over", key, "id"))[1], 0)

    def test_auto_codex_and_expired_credentials(self):
        for provider in ("auto", "openai-codex"):
            self.configure(self.profile, provider, user=True)
            self.assertEqual(self.client.check(), [])
            self.assertIn("kitchen-user", self.client.ask("new question", "one", "id"))
        (self.profile / "auth.json").write_text("expired")
        with self.assertRaisesRegex(UpstreamError, "^auth$"):
            self.client.check()

    def test_shared_login_without_shared_memory_or_login_access_during_inference(self):
        self.configure(self.profile, "openai-codex")
        (self.profile / "auth.json").unlink()
        (self.root / "auth.json").write_text("fixture-" + self.profile.name)
        self.assertEqual(self.client.check(), [])
        reply = self.client.ask("hello", "a", "id")
        self.assertIn("kitchen-memory", reply)
        self.assertNotIn("fake home-memory", reply)
        for text in ("read root memory", "read shared login during inference"):
            with self.assertRaisesRegex(UpstreamError, "^scope$"):
                self.client.ask(text, "a", "id2")

    def test_invalid_scope(self):
        for name in ("../kitchen", "", "root", "x/y", "abc\\xyz"):
            with self.assertRaises(UpstreamError):
                self.connect(name)
        self.configure(self.profile, mode="external_process")
        with self.assertRaisesRegex(UpstreamError, "^scope$"):
            self.client.check()
        with self.assertRaisesRegex(UpstreamError, "^scope$"):
            self.client.ask("new question", "test", "request")

    def test_no_fallback_model_or_external_codex_agent(self):
        (self.profile / "auth.json").write_text("fallback")
        with self.assertRaisesRegex(UpstreamError, "^scope$"):
            self.client.check()
        self.configure(self.profile, "openai-codex")
        path = self.profile / "config.yaml"
        config = json.loads(path.read_text())
        config["model"]["openai_runtime"] = "codex_app_server"
        path.write_text(json.dumps(config))
        with self.assertRaisesRegex(UpstreamError, "^scope$"):
            self.client.check()

    def test_fail_closed_and_no_persistence(self):
        for text, code in (("simulate write", "scope"), ("simulate sibling read", "scope"),
                           ("tool call", "scope"), ("simulate exception", "unavailable"),
                           ("simulate timeout", "timeout"), ("truncated", "invalid_response"),
                           ("echo key", "invalid_response")):
            with self.subTest(text=text), self.assertRaises(UpstreamError) as caught:
                self.client.ask(text, "test", "id")
            self.assertEqual(str(caught.exception), code)
        self.assertFalse((self.profile / "session.log").exists())
        self.assertEqual(json.loads(self.client.ask("first success", "test", "id"))[1], 0)

    def test_symlink_to_another_profile_rejected(self):
        path = self.profile / "memories" / "MEMORY.md"
        path.unlink()
        try:
            path.symlink_to(self.root / "memories" / "MEMORY.md")
        except OSError:
            self.skipTest("symlinks are not supported")
        with self.assertRaisesRegex(UpstreamError, "^scope$"):
            self.client.check()

    def test_worker_protocol(self):
        for reply in (b"{}", b'{"tools":["unknown"]}', b'{"tools":null}'):
            with patch("bridge.local.subprocess.run", return_value=subprocess.CompletedProcess([], 0, reply)):
                with self.assertRaisesRegex(UpstreamError, "^scope$"):
                    self.client.check()
        with patch("bridge.local.subprocess.run", side_effect=subprocess.TimeoutExpired("private", 1)):
            with self.assertRaisesRegex(UpstreamError, "^timeout$") as raised:
                self.client.check()
            self.assertIsNone(raised.exception.__context__)


if __name__ == "__main__":
    unittest.main()
