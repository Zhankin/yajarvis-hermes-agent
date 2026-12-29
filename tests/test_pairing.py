"""Pairing, console discovery and wizard invariants. No external services."""

from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from bridge.discovery import discover, interpreter, profiles, root_path
from bridge.pairing import LIMIT, TTL, Pairing, route, display_code
from bridge.wizard import Linked, read_link, remove, setup
from bridge.local import LocalClient
from bridge.session import Conversation


HOST = "192.168.20.5"
SPEAKER = "192.168.20.9"


class CodeTest(unittest.TestCase):
    def setUp(self):
        self.now = 100
        self.pair = Pairing(HOST, 8787, clock=lambda: self.now)
        self.code = self.pair.code

    def send(self, code):
        return self.pair.respond(SPEAKER, "/v1/pair", {"code": code}, [])

    def verify(self, auth, peer=SPEAKER):
        return self.pair.respond(peer, "/v1/check", {}, auth)[0]

    def test_private_routes_and_format(self):
        self.assertRegex(display_code(self.code), r"^[A-Z0-9]{4}(-[A-Z0-9]{4}){2}$")
        self.assertEqual(route("10.0.0.1", 8787), "000001")
        self.assertEqual(route("172.16.0.1", 8787), "0G0001")
        self.assertEqual(route("192.168.0.1", 8818), "ZH0001")
        for addr, port in [
            ("127.0.0.1", 8787),
            ("192.0.2.1", 8787),
            (HOST, 0),
            (HOST, 8819),
            ("::1", 8801),
        ]:
            with self.assertRaises(ValueError):
                route(addr, port)

    def test_ttl_and_guess_limit(self):
        for i in range(LIMIT):
            status, detail = self.send("wrong")
            self.assertEqual(status, 429 if i + 1 == LIMIT else 403)
            self.assertNotIn(self.pair.token, str(detail))
        self.assertEqual(self.send(self.code)[0], 429)
        self.now += TTL
        self.assertEqual(self.send(self.code)[0], 410)

    def test_requires_same_speaker_and_second_step(self):
        self.assertEqual(self.verify(["Bearer " + self.pair.token]), 401)
        status, data = self.send(self.code)
        self.assertEqual(status, 200)
        headers = ["Bearer " + data["station_token"]]
        self.assertEqual(self.send(self.code)[0], 409)
        self.assertEqual(self.verify(headers, "192.168.20.7"), 401)
        self.assertEqual(self.verify(headers * 2), 401)
        self.assertEqual(self.verify(["Bearer other"]), 401)
        self.assertFalse(self.pair.verified)
        self.pair.on_verified = Mock()
        self.assertEqual(self.verify(headers), 200)
        self.assertTrue(self.pair.verified)
        self.assertEqual(self.verify(headers), 409)
        self.pair.on_verified.assert_called_once_with(SPEAKER, self.pair.token)

    def test_invalid_shape_and_abandoned_claim(self):
        for peer, body, auth in [
            (SPEAKER, {"code": self.code, "profile": "other"}, []),
            (SPEAKER, {"code": self.code}, ["Bearer old"]),
            ("127.0.0.1", {"code": self.code}, []),
        ]:
            self.assertIn(
                self.pair.respond(peer, "/v1/pair", body, auth)[0], (400, 403)
            )
        self.assertEqual(self.send(self.code)[0], 200)
        self.now += 15
        self.assertEqual(self.verify(["Bearer " + self.pair.token]), 410)
        self.assertFalse(self.pair.verified)


class WizardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "Hermes Agent"
        self.profile = self.home / "profiles/kitchen"
        self.profile.mkdir(parents=True)
        (self.profile / "config.yaml").touch()
        self.cfgfile = self.root / "wizard.json"
        self.config = Linked(
            HOST, 8787, SPEAKER, "x" * 43, "kitchen", str(self.home), sys.executable, ""
        )
        self.args = SimpleNamespace(
            profile=None,
            listen=HOST,
            home=self.home,
            hermes_python=None,
            source=None,
            trusted_lan=True,
            port=None,
            foreground=True,
        )

    def test_only_configured_profiles(self):
        (self.home / "config.yaml").touch()
        incomplete = self.home / "profiles/empty"
        incomplete.mkdir()
        (incomplete / ".env").touch()
        deleted = self.home / "profiles/old"
        deleted.mkdir()
        (deleted / "config.yaml").touch()
        (self.home / "profiles/.deleted/old").mkdir(parents=True)
        if os.name == "posix":
            (self.home / "profiles/linked").symlink_to(self.profile)
        self.assertEqual(profiles(self.home), ["default", "kitchen"])
        with patch.dict(os.environ, HERMES_HOME=str(self.profile)):
            self.assertEqual(root_path(), self.home)
        self.assertEqual(root_path(self.home), self.home)

    @unittest.skipUnless(os.name == "posix", "POSIX interpreter symlinks")
    def test_managed_discovery_prefers_active_venv(self):
        src = self.home / "hermes-agent"
        src.mkdir()
        for module in (
            "run_agent",
            "agent",
            "hermes_cli",
            "openai",
            "yaml",
            "dotenv",
            "httpx",
        ):
            (src / (module + ".py")).touch()
        tag = hashlib.sha256(str(src).encode()).hexdigest()[:16]
        folder = self.home / "installs" / tag
        env = folder / "environments/gen1/venv"
        py = interpreter(env)
        py.parent.mkdir(parents=True)
        py.symlink_to(sys.executable)
        (env / "pyvenv.cfg").touch()
        (folder / "facts.json").write_text(
            json.dumps({"packages": {"venv": {"environment": str(env)}}})
        )
        self.assertEqual(discover(self.home), (py, src))

    def test_native_windows_home_and_channel(self):
        with (
            patch("bridge.discovery.sys.platform", "win32"),
            patch.dict(
                os.environ,
                {
                    "HERMES_HOME": "",
                    "LOCALAPPDATA": str(self.root),
                    "HERMES_DATA_DIR_SUFFIX": "-preview",
                },
            ),
        ):
            self.assertEqual(root_path(), self.root / "hermes-preview")
            self.assertEqual(root_path(self.home), self.home)

    @unittest.skipUnless(os.name == "posix", "POSIX interpreter symlinks")
    def test_skips_unusable_python_even_with_source(self):
        src = self.home / "hermes-agent"
        src.mkdir()
        for module in ("run_agent", "agent", "hermes_cli"):
            (src / (module + ".py")).touch()
        candidates = []
        for env in ("empty", "full"):
            base = self.root / env
            py = interpreter(base)
            py.parent.mkdir(parents=True)
            py.symlink_to(sys.executable)
            site = (
                base / "lib" / ("python%d.%d" % sys.version_info[:2]) / "site-packages"
            )
            site.mkdir(parents=True)
            candidates.append((py, src))
        for mod in ("openai", "yaml", "dotenv", "httpx"):
            (site / (mod + ".py")).touch()
        with patch("bridge.discovery.runtimes", return_value=candidates):
            self.assertEqual(discover(self.home), candidates[-1])

    def test_without_gui_or_explicit_home(self):
        # Launch the CLI from outside the project. No profile or GUI needed.
        launcher = Path(__file__).resolve().parents[1] / "launch.py"
        result = subprocess.run(
            [sys.executable, "-IB", str(launcher), "setup", "--help"],
            cwd=self.root,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn(b"--foreground", result.stdout)

    def test_no_pair_code_to_log_or_redirect(self):
        out = io.StringIO()
        with (
            redirect_stdout(out),
            patch("bridge.wizard.discover", return_value=(Path(sys.executable), None)),
            patch.object(LocalClient, "check", return_value=[]),
            patch("bridge.wizard.open_pairing") as start,
        ):
            self.assertEqual(setup(self.args, self.cfgfile), 2)
            start.assert_not_called()
        self.assertFalse(self.cfgfile.exists())

    def test_config_private_atomic_and_remove_scoped(self):
        self.config.save(self.cfgfile)
        self.assertNotIn(self.config.station_token, repr(self.config))
        self.assertEqual(read_link(self.cfgfile), self.config)
        with self.assertRaises(FileExistsError):
            self.config.save(self.cfgfile)
        if os.name == "posix":
            self.assertEqual(self.cfgfile.stat().st_mode & 0o777, 0o600)
            self.cfgfile.chmod(0o644)
            with self.assertRaises(ValueError):
                read_link(self.cfgfile)
            self.cfgfile.chmod(0o600)
        other = self.root / "bridge.json"
        other.write_text("manual")
        with (
            redirect_stdout(io.StringIO()),
            patch("builtins.input", side_effect=["n", "да"]),
        ):
            self.assertEqual(remove(self.cfgfile), 2)
            self.assertTrue(self.cfgfile.exists())
            self.assertEqual(remove(self.cfgfile), 0)
        self.assertFalse(self.cfgfile.exists())
        self.assertTrue((self.profile / "config.yaml").exists())
        self.assertEqual(other.read_text(), "manual")

    def test_do_not_silently_change_profile_or_claim_stopped_service_is_ready(self):
        self.config.save(self.cfgfile)
        with (
            redirect_stdout(io.StringIO()),
            patch("bridge.wizard.run_service") as serve,
        ):
            self.args.profile = "other"
            self.assertEqual(setup(self.args, self.cfgfile), 2)
            self.args.profile = None
            (self.root / "autostart.json").touch()
            self.assertEqual(setup(self.args, self.cfgfile), 2)
            serve.assert_not_called()

    def test_one_worker_per_question(self):
        client = self.config.client()
        with patch.object(client, "_run", return_value="Hello") as run:
            session = Conversation(client, self.config)
            self.assertEqual(session.turn("Hi", "a" * 16)[0], 200)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args[0][0][-1]["content"], "Hi")
