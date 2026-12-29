"""Package tests operate exclusively on disposable, synthetic repository trees."""

import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from zipfile import ZipFile

from scripts import package


class PackageTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manifest = {
            "id": "hermes-agent", "name": "Hermes Agent", "version": "0.1.0",
            "kind": "lua", "api": 1, "main": "main.lua", "min_core": "0.11.8",
            "category": "assistant", "icon": "voice", "provides": ["llm"],
            "permissions": ["network", "storage"],
            "actions": [{"id": k} for k in ("pair", "check", "reset", "unpair")],
            "network_allow": ["192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12"],
            "settings": [
                {"key": "bridge_url", "type": "text", "required": False},
                {"key": "station_token", "type": "password", "required": False},
            ],
        }
        self.files = {
            "plugin.json": json.dumps(self.manifest), "main.lua": "return {chat = function() end}",
            "launch.py": "pass", "setup.sh":"echo", "Setup.command":"sh", "Setup.cmd":"echo",
            "README.md": "Project guide", "LICENSE": "Test license", "docs/setup.md": "Setup",
            "bridge/__init__.py": "", "bridge/run.py": "pass\n",
        }
        for name, text in self.files.items():
            self.write(name, text)

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(value, encoding="utf-8")

    def build(self, tag=None):
        return package.build(self.root, tag=tag)

    def test_exact_members_bytes_permissions_and_checksums(self):
        for name in (".env", "bridge/.tmp.py", "bridge/config.json", "bridge/__pycache__/stale.pyc",
                     "bridge/local/data.py", "docs/.draft.md", "docs/setup.md.bak", "tests/test_x.py"):
            self.write(name, "ignored")
        dist = self.build("v0.1.0")
        archives = {
            "jarvis-plugin.zip": ["plugin.json", "main.lua"],
            "hermes-bridge.zip": ["README.md", "LICENSE", "launch.py", "setup.sh", "Setup.command", "Setup.cmd", "plugin.json", "main.lua", "bridge/__init__.py", "bridge/run.py", "docs/setup.md"],
        }
        self.assertEqual({x.name for x in dist.iterdir()}, set(archives) | {"SHA256SUMS"})
        sums = []
        for name, expected in archives.items():
            path = dist / name
            with ZipFile(path) as archive:
                self.assertEqual(archive.namelist(), expected)
                for info in archive.infolist():
                    self.assertEqual(archive.read(info), self.files[info.filename].encode("utf-8"))
                    self.assertEqual(info.external_attr >> 16, stat.S_IFREG | (0o755 if info.filename in ("setup.sh","Setup.command") else 0o644))
            sums.append(hashlib.sha256(path.read_bytes()).hexdigest() + "  " + name + "\n")
        self.assertEqual((dist / "SHA256SUMS").read_bytes(), "".join(sums).encode("ascii"))

    def test_same_inputs_ignore_mtime_and_mode(self):
        first = {p.name: p.read_bytes() for p in self.build().iterdir()}
        for name in self.files:
            path = self.root / name
            os.utime(path, (1, 1))
            path.chmod(0o700)
        self.assertEqual(first, {p.name: p.read_bytes() for p in self.build().iterdir()})

    def test_stable_versions_and_tag_match(self):
        self.write("plugin.json", json.dumps(dict(self.manifest, version="1.12.3")))
        for tag in ("v0.1.0", "1.12.3", "v1.12.3-rc.1", "v1.12.3\n"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                self.build(tag)
        self.assertFalse((self.root / "dist").exists())
        self.assertTrue(self.build("v1.12.3").is_dir())

    def test_invalid_manifest_does_not_replace_artifacts(self):
        dist = self.build()
        previous = {p.name: p.read_bytes() for p in dist.iterdir()}
        bad_values = [
            ("id", "other"), ("name", ""), ("version", "0.1"), ("version", "01.2.3"),
            ("main", "../main.lua"), ("kind", "rust"), ("min_core", "0.11.7"), ("api", True),
            ("provides", ["llm", "tools"]), ("permissions", ["network"]), ("actions", []),
            ("network_allow", ["0.0.0.0/0"]), ("network_allow", ["10.0.0.0/8"] * 3),
            ("network_allow", self.manifest["network_allow"] + ["example.org"]),
        ]
        for field, value in bad_values:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.write("plugin.json", json.dumps(dict(self.manifest, **{field: value})))
                self.build()
        self.write("plugin.json", '{"api":2,' + self.files["plugin.json"][1:])
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual(previous, {p.name: p.read_bytes() for p in dist.iterdir()})

    def test_disallow_credential_defaults_and_literal_keys(self):
        for extra in ({"required": True}, {"default": "sample"}, {"value": "sample"}, {"type": "text"}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                settings = [self.manifest["settings"][0], dict(self.manifest["settings"][1], **extra)]
                self.write("plugin.json", json.dumps(dict(self.manifest, settings=settings)))
                self.build()
        self.write("plugin.json", self.files["plugin.json"])
        for path, value in (("bridge/run.py", 'api_key = "' + "x"*32 + '"'),
                            ("README.md", "https://demo:example@example.org/path"),
                            ("main.lua", 'local auth = "Bearer ' + "a"*32 + '"')):
            self.write(path, value)
            with self.subTest(path=path), self.assertRaises(ValueError) as exc:
                self.build()
            self.assertNotIn(value, str(exc.exception))
            self.write(path, self.files[path])

    def test_source_size_limits(self):
        for path, size in (("main.lua", 512), ("plugin.json", 256)):
            self.write(path, " " * (size * 1024) + self.files[path])
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.build()
            self.write(path, self.files[path])

    def test_reject_linked_inputs_and_output_directory(self):
        for path in ("main.lua", "bridge/run.py", "docs"):
            src = self.root / path
            moved = src.with_name("backing")
            src.rename(moved)
            src.symlink_to(moved, target_is_directory=moved.is_dir())
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.build()
            src.unlink()
            moved.rename(src)
        (self.root / "dist").symlink_to(self.root / "docs", target_is_directory=True)
        with self.assertRaises(ValueError):
            self.build()
        self.assertEqual([x.name for x in (self.root / "docs").iterdir()], ["setup.md"])

    def test_reject_unsafe_member_names(self):
        self.write("bridge/..\\escape.py", "pass")
        with self.assertRaises(ValueError):
            self.build()


if __name__ == "__main__":
    unittest.main()
