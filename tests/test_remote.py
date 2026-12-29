"""Offline checks for per-origin bundles. No server or credentials are needed."""

import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_STORED

from bridge import remote


ORIGIN = "https://voice.example.org"


class OriginTest(unittest.TestCase):
    def test_canonical_https_origin(self):
        for raw, expected in [
            (ORIGIN, ORIGIN), ("HTTPS://Voice.Example.ORG:443/", ORIGIN),
            (ORIGIN + "/", ORIGIN), (ORIGIN + ":8443/", ORIGIN + ":8443"),
            ("https://app-2.example.org:65535", "https://app-2.example.org:65535"),
            ("https://xn--bcher-kva.example.org", "https://xn--bcher-kva.example.org"),
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(remote.normalize_origin(raw), expected)
                self.assertEqual(remote.normalize_origin(expected), expected)

    def test_rejects_ambiguous_origins_without_echoing_input(self):
        for url in (
            None, 1, "", "https://", "http://voice.example.org", "voice.example.org",
            "https://user:pass@voice.example.org", "https://@voice.example.org",
            "https://*.example.org", "https://%76oice.example.org",
            " https://voice.example.org", ORIGIN + " ", ORIGIN + "\n", ORIGIN + "\0",
            ORIGIN + "//", ORIGIN + "/v1/turn", ORIGIN + "/../", ORIGIN + "#",
            ORIGIN + "?", ORIGIN + "/?code=fixture", ORIGIN + "/#abc",
            ORIGIN + "\\x", ORIGIN + ":", ORIGIN + ":0", ORIGIN + ":0443",
            ORIGIN + ":65536", ORIGIN + ":+443", ORIGIN + ":１２３",
            "https://127.0.0.1", "https://[::1]:443", "https://127.1",
            "https://2130706433", "https://0x7f000001", "https://0x7f.0.0.0x1",
            "https://123.456", "https://example.0", "https://localhost", "https://foo.localhost",
            "https://box.local", "https://box.internal", "https://box.home.arpa",
            "https://host", "https://a..org", "https://.example.org", "https://example.org.",
            "https://ex_ample.org", "https://-a.org", "https://example-.org",
            "https://exämple.org", "https://xn--a.org", "https://x\ny.org",
            "https://" + "a" * 64 + ".org", "https://" + ("a" * 63 + ".") * 4 + "org",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError) as caught:
                remote.normalize_origin(url)
            self.assertNotIn("user:pass", str(caught.exception))
            self.assertNotIn("code=fixture", str(caught.exception))

    def test_caddy_forwards_only_bridge_posts_and_keeps_origin_port(self):
        text = remote.caddy_example("https://VOICE.example.org:8443/", 8788)
        self.assertTrue(text.startswith(ORIGIN + ":8443 {"))
        self.assertIn("method POST", text)
        self.assertEqual(re.findall(r"/v1/\w+", text),
                         ["/v1/pair", "/v1/check", "/v1/turn", "/v1/result", "/v1/reset"])
        self.assertNotIn("*", text)
        self.assertIn("handle @hermes", text)
        self.assertIn("respond 404", text)
        self.assertEqual(text.count("reverse_proxy"), 1)
        self.assertIn("reverse_proxy 127.0.0.1:8788", text)
        self.assertIn("header_up Host {hostport}", text)
        self.assertIn("header_up X-Forwarded-Proto https", text)
        self.assertIn("keepalive off", text)
        self.assertTrue(remote.caddy_example(ORIGIN + ":443/", 9001).startswith(ORIGIN + " {"))

    def test_caddy_rejects_invalid_ports_and_directive_injection(self):
        for port in (False, True, None, 0, -1, 65536, 8787.0, "80\nrespond 200"):
            with self.subTest(port=port), self.assertRaises(ValueError):
                remote.caddy_example(ORIGIN, port)
        with self.assertRaises(ValueError):
            remote.caddy_example(ORIGIN + " {\nrespond 200", 8787)


class BundleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dest = self.root / "distribution" / "jarvis-plugin-vps.zip"

    def fixtures(self):
        for name in ("plugin.json", "main.lua"):
            shutil.copyfile(remote._ROOT / name, self.root / name)
        patcher = patch.object(remote, "_ROOT", self.root)
        self.addCleanup(patcher.stop)
        patcher.start()

    def test_real_templates_strict_manifest_and_exact_lua_delta(self):
        original = json.loads((remote._ROOT / "plugin.json").read_bytes())
        lua = (remote._ROOT / "main.lua").read_bytes().decode("utf-8")
        for port in ("", ":8443"):
            target = self.dest if not port else self.root / "specific filename.zip"
            url = ORIGIN + port
            self.assertEqual(remote.build_plugin(url, target), target)
            with ZipFile(target) as archive:
                self.assertEqual(archive.namelist(), ["plugin.json", "main.lua"])
                for item in archive.infolist():
                    self.assertEqual(item.compress_type, ZIP_STORED)
                    self.assertEqual(item.date_time, (1980, 1, 1, 0, 0, 0))
                    self.assertEqual(item.external_attr >> 16, stat.S_IFREG | 0o644)
                manifest = json.loads(archive.read("plugin.json"))
                self.assertEqual(manifest["id"], "hermes-vps")
                self.assertEqual(manifest["name"], "Hermes VPS")
                self.assertEqual(manifest["network_allow"], [url])
                self.assertIn("Плагин передаёт мосту текст последней реплики. "
                              "Доступ к памяти и инструментам зависит от настроек профиля. "
                              "Ответы слышны всем рядом.", manifest["description"])
                self.assertEqual(manifest["settings"], [])
                self.assertEqual(manifest["permissions"], ["network", "storage"])
                self.assertEqual(manifest["author"], original["author"])
                self.assertEqual(manifest["version"], original["version"])
                self.assertEqual([a["id"] for a in manifest["actions"]], ["pair", "check", "reset", "unpair"])
                self.assertEqual(manifest["actions"][-1]["label"], "Отвязать сервер")
                self.assertNotIn("ручн", json.dumps(manifest, ensure_ascii=False).lower())
                actual = archive.read("main.lua").decode("utf-8")
                self.assertEqual(actual, lua.replace("local VPS_ORIGIN = nil", f'local VPS_ORIGIN = "{url}"'))
                self.assertEqual(actual.count(url), 1)

    def test_only_the_marker_changes_with_windows_newlines(self):
        self.fixtures()
        path = self.root / "main.lua"
        windows = path.read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8")
        path.write_bytes(windows)
        with ZipFile(remote.build_plugin(ORIGIN, self.dest)) as archive:
            self.assertEqual(archive.read("main.lua"), windows.replace(
                b"local VPS_ORIGIN = nil", f'local VPS_ORIGIN = "{ORIGIN}"'.encode()))

    def test_identical_bytes_idempotent_and_refuse_different_destination(self):
        first = remote.build_plugin(ORIGIN, self.dest)
        original = first.read_bytes()
        os.utime(first, (123456, 123456))
        before = first.stat().st_mtime_ns
        self.assertEqual(remote.build_plugin(ORIGIN.upper() + ":443/", first), first)
        self.assertEqual(first.stat().st_mtime_ns, before)
        other = remote.build_plugin(ORIGIN, self.root / "replica.zip")
        self.assertEqual(original, other.read_bytes())
        with self.assertRaises(FileExistsError):
            remote.build_plugin(ORIGIN + ":8443", first)
        self.assertEqual(first.read_bytes(), original)
        first.write_bytes(b"unrelated data")
        with self.assertRaises(FileExistsError):
            remote.build_plugin(ORIGIN, first)
        self.assertEqual(first.read_bytes(), b"unrelated data")

    def test_no_adjacent_files_or_private_custom_fields_are_packaged(self):
        self.fixtures()
        marker = "private-fixture-outside-the-plugin"
        (self.root / "wizard.json").write_text(marker)
        path = self.root / "plugin.json"
        data = json.loads(path.read_bytes())
        data["custom"] = marker
        data["settings"][1]["default"] = marker
        data["description"] = marker
        path.write_text(json.dumps(data))
        self.assertNotIn(marker.encode(), remote.build_plugin(ORIGIN, self.dest).read_bytes())

    def test_malformed_or_sensitive_template_rejected_before_output(self):
        self.fixtures()
        script = self.root / "main.lua"
        marker = "local VPS_ORIGIN = nil"
        key = "fixture-credential" * 2
        for bad in ("return {}", marker + "\n" + marker, "-- " + marker, marker + " ",
                    marker + '\nlocal station_token = "' + key + '"', marker + "\0"):
            script.write_text(bad)
            with self.subTest(bad=bad), self.assertRaises(ValueError) as caught:
                remote.build_plugin(ORIGIN, self.dest)
            self.assertNotIn(key, str(caught.exception))
            self.assertFalse(self.dest.exists())

    def test_invalid_manifest_cannot_expand_permissions(self):
        self.fixtures()
        path = self.root / "plugin.json"
        manifest = json.loads(path.read_bytes())
        manifest["permissions"].append("plugins")
        path.write_text(json.dumps(manifest))
        with self.assertRaises(ValueError):
            remote.build_plugin(ORIGIN, self.dest)
        self.assertFalse(self.dest.exists())

    @unittest.skipUnless(os.name == "posix", "POSIX symlinks")
    def test_neither_reads_linked_templates_nor_follows_linked_destinations(self):
        self.fixtures()
        remote.build_plugin(ORIGIN, self.dest)
        linked = self.root / "link.zip"
        linked.symlink_to(self.dest)
        with self.assertRaises(FileExistsError):
            remote.build_plugin(ORIGIN, linked)
        script = self.root / "main.lua"
        actual = self.root / "external.lua"
        script.rename(actual)
        script.symlink_to(actual)
        with self.assertRaises(ValueError):
            remote.build_plugin(ORIGIN, self.dest)


if __name__ == "__main__":
    unittest.main()
