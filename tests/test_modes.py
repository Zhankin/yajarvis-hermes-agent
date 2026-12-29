"""Wizard policy and VPS listener tests. All sockets stay on loopback."""

from contextlib import redirect_stdout
from dataclasses import replace
from email.message import Message
import http.client
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

from bridge.agent import AgentClient
from bridge.local import LocalClient
from bridge.pairing import PairHandler, Pairing, PairServer, open_pairing
from bridge.server import VoiceServer, from_https_proxy
from bridge.upstream import UpstreamError
from bridge.wizard import Linked, setup, read_link, choose_mode

ORIGIN = "https://voice.example.org"


class Policy(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        profile = self.root / "profiles" / "kitchen"
        profile.mkdir(parents=True)
        (profile / "config.yaml").touch()
        self.args = SimpleNamespace(
            profile="kitchen",
            home=self.root,
            hermes_python=None,
            source=None,
            public_url=None,
            listen="10.0.0.11",
            trusted_lan=True,
            mode=None,
            port=8787,
            foreground=True,
        )
        self.path = self.root / "wizard.json"
        self.lan = Linked(
            "10.0.0.11",
            8787,
            "10.0.0.12",
            "x" * 43,
            "kitchen",
            str(self.root),
            sys.executable,
            "",
        )
        self.vps = replace(
            self.lan,
            listen="127.0.0.1",
            station_ip="127.0.0.1",
            public_url=ORIGIN,
            backend="hermes-agent-v1",
        )

    def test_legacy_pairing_cannot_gain_tools_by_restart(self):
        self.assertEqual(choose_mode(self.args), "chat")
        self.lan.save(self.path)
        old = json.loads(self.path.read_text())
        del old["public_url"]
        self.path.write_text(json.dumps(old))
        self.assertIsInstance(read_link(self.path).client(), LocalClient)
        self.args.mode = "agent"
        with redirect_stdout(io.StringIO()), patch("bridge.wizard.run_service") as run:
            self.assertEqual(setup(self.args, self.path), 2)
            run.assert_not_called()
        self.assertEqual(read_link(self.path), self.lan)

    def test_privileged_mode_always_needs_explicit_consent(self):
        self.args.mode = "agent"
        with (
            patch("bridge.wizard.discover", return_value=(Path(sys.executable), None)),
            patch.object(AgentClient, "check", return_value=[]),
            patch("sys.stdout.isatty", return_value=True),
            patch("builtins.input", return_value="") as answer,
            patch("bridge.wizard.open_pairing") as start,
            patch("builtins.print"),
        ):
            self.assertEqual(setup(self.args, self.path), 2)
            answer.assert_called_once()
            start.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_proxy_enforces_canonical_authority_and_loopback(self):
        self.vps.save(self.path)
        config = read_link(self.path)
        self.assertFalse(config.allow_http)
        self.assertEqual(config.url, ORIGIN)
        self.assertIsInstance(config.client(), AgentClient)
        for fields in (
            dict(listen="0.0.0.0"),
            dict(station_ip="10.0.0.12"),
            dict(public_url=""),
            dict(public_url="http://voice.example.org"),
            dict(public_url=ORIGIN + "/path"),
            dict(backend="other"),
        ):
            with self.assertRaises(ValueError):
                replace(config, **fields)
        with self.assertRaises(ValueError):
            open_pairing(self.lan.listen, 8787, public_url=ORIGIN)

    def test_no_trust_in_host_or_forged_forwarded_ips_alone(self):
        for host, scheme, accepted in (
            ("voice.example.org", "https", True),
            ("voice.example.org:443", "https", True),
            ("voice.example.org:8443", "https", False),
            ("another.example.org", "https", False),
            ("voice.example.org", "http", False),
        ):
            headers = Message()
            headers["Host"] = host
            headers["X-Forwarded-Proto"] = scheme
            headers["X-Forwarded-For"] = "10.0.0.12"
            self.assertEqual(from_https_proxy(headers, ORIGIN), accepted)
            headers["X-Forwarded-Proto"] = scheme
            self.assertFalse(from_https_proxy(headers, ORIGIN))

    def serve(self, server):
        thread = threading.Thread(
            target=server.serve_forever, args=(0.01,), daemon=True
        )
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def send(self, server, route, auth=False, host=None, payload=None):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
        try:
            headers = {"Content-Type": "application/json"}
            if host:
                headers.update({"Host": host, "X-Forwarded-Proto": "https"})
            if auth:
                headers["Authorization"] = "Bearer " + self.vps.station_token
            conn.request("POST", "/v1/" + route, json.dumps(payload or {}), headers)
            res = conn.getresponse()
            return res.status, json.loads(res.read())
        finally:
            conn.close()

    def test_no_plaintext_pairing_or_claim_by_unauthorized_host(self):
        listener = PairServer(("127.0.0.1", 0), PairHandler)
        listener.pairing = Pairing("127.0.0.1", 8787, public_url=ORIGIN)
        self.serve(listener)
        code = {"code": listener.pairing.code}
        for host in (None, "other.example.org"):
            self.assertEqual(
                self.send(listener, "pair", host=host, payload=code)[0], 400
            )
        self.assertIsNone(listener.pairing.peer)
        self.assertEqual(
            listener.pairing.respond("10.1.1.1", "/v1/pair", code, [])[0], 403
        )
        self.assertEqual(
            self.send(listener, "pair", host="voice.example.org", payload=code)[0], 200
        )

    def test_no_automatic_action_retry_or_approval(self):
        client = Mock()
        client.advertised_tools.return_value = ()
        client.ask.side_effect = UpstreamError("attention")
        listener = self.serve(VoiceServer(replace_for_test(self.vps), client))
        host = "voice.example.org"
        data = {"request_id": "test-action-0001", "text": "Test"}
        self.assertEqual(self.send(listener, "turn", True, None, data)[0], 400)
        self.assertEqual(
            self.send(listener, "turn", True, "another.example.org", data)[0], 400
        )
        self.assertEqual(self.send(listener, "turn", False, host, data)[0], 401)
        self.assertEqual(self.send(listener, "pair", True, host)[0], 400)
        client.ask.assert_not_called()
        for _ in range(2):
            self.assertEqual(
                self.send(listener, "turn", True, host, data),
                (428, {"error": "attention"}),
            )
        client.ask.assert_called_once()


def replace_for_test(config):
    values = vars(config).copy()
    values.update(
        port=0, tls_cert="", hermes_key="", allowed_tools=(), session_seconds=180
    )
    return SimpleNamespace(**values)
