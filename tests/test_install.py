"""All service-manager commands are intercepted. Only a dummy CLI runs as a child."""

import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bridge import install


run_dummy = subprocess.run


class InstallTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = self.home = Path(temp.name).resolve() / "temporary home"
        self.root = home / "bridge & voice"
        self.config = self.root / "private config.json"
        self.source = home / "unpacked"
        package = self.source / "bridge"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        (package / "__main__.py").write_text(
            "import json, sys\nfrom .info import example\n"
            "print(json.dumps([example, sys.flags.isolated, sys.dont_write_bytecode, sys.argv[1:]]))\n")
        (package / "info.py").write_text("example = 42\n")
        (package / ".env").write_text("never copy")
        (self.source / "LICENSE").write_text("sample license")
        self.python = Path(sys.executable)
        self.subprocess = self.mock(patch.object(subprocess, "run", side_effect=AssertionError("unexpected call")))
        self.mock(patch.object(install, "SOURCE", self.source))
        self.mock(patch.object(Path, "home", return_value=home))
        self.mock(patch.dict(os.environ, {"XDG_CONFIG_HOME": str(home / "XDG"), "SystemRoot": str(home)}))
        self.command = self.copy()
        self.config.write_text("dummy credential")
        self.receipt = self.root / install.RECEIPT

    def mock(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def copy(self):
        return install.install_files(self.root, self.python, self.config)

    def enable(self):
        return install.enable_autostart(self.command, self.root)

    def disable(self):
        return install.disable_autostart(self.root)

    def test_standalone_immutable_files_and_no_source_dependency(self):
        self.assertEqual(self.command, self.copy())
        runtime = Path(self.command[3]).parent
        self.assertEqual({"bridge", "LICENSE", "run.py"}, {p.name for p in runtime.iterdir()})
        self.assertEqual({"__init__.py", "__main__.py", "info.py"}, {p.name for p in (runtime / "bridge").iterdir()})
        self.assertEqual((runtime / "LICENSE").read_text(), "sample license")
        if os.name == "posix":
            self.assertEqual(0o700, self.root.stat().st_mode & 0o777)
            self.assertEqual(0o600, (runtime / "run.py").stat().st_mode & 0o777)
        shutil.rmtree(self.source)
        (self.home / "bridge.py").write_text("raise AssertionError('wrong import path')")
        result = run_dummy(self.command, cwd=self.home, capture_output=True, text=True, timeout=10, check=True)
        self.assertEqual(json.loads(result.stdout), [42, 1, True, ["--config", str(self.config), "serve"]])
        self.assertFalse((runtime / "bridge/__pycache__").exists())

    def test_does_not_repair_or_replace_modified_files(self):
        path = Path(self.command[3])
        path.write_text("unexpected")
        with self.assertRaises(install.InstallError):
            self.copy()
        self.assertEqual("unexpected", path.read_text())

    @unittest.skipUnless(os.name == "posix", "requires POSIX links")
    def test_reject_symlink_and_nonprivate_root(self):
        (self.source / "bridge/sneaky.py").symlink_to(self.config)
        with self.assertRaises(install.InstallError):
            self.copy()
        (self.source / "bridge/sneaky.py").unlink()
        self.root.chmod(0o755)
        with self.assertRaises(install.InstallError):
            self.copy()

    def test_untrusted_command_and_missing_registration(self):
        self.command.append("--key")
        with self.assertRaises(install.InstallError):
            self.enable()
        self.disable()
        self.subprocess.assert_not_called()

    def test_launchd_login_repeat_remove_and_explicit_upgrade(self):
        self.mock(patch.object(install, "_manager", return_value=install.MAC))
        self.mock(patch.object(os, "getuid", create=True, return_value=self.root.stat().st_uid))
        agent = self.home / "Library/LaunchAgents" / (install.LABEL + ".plist")
        loaded = []

        def fake(args, **kwargs):
            if args[1] == "bootstrap":
                self.assertEqual(str(agent), args[-1])
                loaded.append(args[-1])
            if args[1] == "bootout":
                self.assertEqual([args[-1]], loaded)
                loaded.clear()
            if args[1] == "print" and args[-1].endswith(install.LABEL):
                if not loaded:
                    return subprocess.CompletedProcess(args, 113, b"")
                return subprocess.CompletedProcess(args, 0, f"  path = {agent}\n  state = running".encode())
            return subprocess.CompletedProcess(args, 0, b"")

        self.subprocess.side_effect = fake
        self.assertEqual(self.enable(), install.MAC)
        plist = plistlib.loads(agent.read_bytes())
        self.assertEqual(plist["ProgramArguments"], self.command)
        self.assertTrue(plist["RunAtLoad"])
        self.assertEqual(plist["Label"], install.LABEL)
        self.assertEqual(self.enable(), install.MAC)
        self.assertEqual([str(agent)], loaded)
        self.assertNotIn("dummy credential", self.receipt.read_text())
        (self.source / "bridge/info.py").write_text("example = 43\n")
        with self.assertRaises(install.InstallError):
            self.copy()
        self.disable()
        self.disable()
        self.assertFalse(loaded)
        self.assertFalse(agent.exists())
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.config.read_text(), "dummy credential")
        self.assertNotEqual(self.copy(), self.command)
        self.assertEqual((Path(self.command[3]).parent / "bridge/info.py").read_text(), "example = 42\n")

    def systemd(self, fail_enable=False):
        self.mock(patch.object(install, "_manager", return_value=install.LINUX))
        unit = self.home / "XDG/systemd/user" / (install.LABEL + ".service")

        def fake(args, **kwargs):
            self.assertEqual(args[:2], ("systemctl", "--user"))
            self.assertNotIn("shell", kwargs)
            if "--property=LoadState" in args:
                return subprocess.CompletedProcess(args, 4, b"not-found")
            if "--property=FragmentPath" in args:
                return subprocess.CompletedProcess(args, 0, str(unit).encode())
            return subprocess.CompletedProcess(args, int(fail_enable and "enable" in args), b"")

        self.subprocess.side_effect = fake
        return unit

    def test_systemd_direct_start_and_escaping(self):
        self.config = self.root / 'a%h "${HOME}"; $(id).json'
        self.command = self.copy()
        unit = self.systemd()
        self.assertEqual(self.enable(), install.LINUX)
        text = unit.read_text()
        self.assertIn(r'a%%h \"$$' + '{HOME}' + r'\"; $$(id).json', text)
        self.assertIn('"-I" "-B"', text)
        self.assertIn("WantedBy=default.target", text)
        self.disable()
        self.assertFalse(unit.exists())
        commands = [c.args[0][2:] for c in self.subprocess.call_args_list]
        self.assertIn(("enable", "--now", unit.name), commands)
        self.assertIn(("disable", "--now", unit.name), commands)

    def test_failure_rolls_back_only_our_registration(self):
        unit = self.systemd(fail_enable=True)
        with self.assertRaises(install.InstallError):
            self.enable()
        self.assertTrue(any("disable" in c.args[0] for c in self.subprocess.call_args_list))
        self.assertFalse(self.receipt.exists())
        self.assertFalse(unit.exists())
        self.assertTrue(self.config.exists())

    def test_existing_service_or_modified_definition_is_never_stopped(self):
        unit = self.systemd()
        unit.parent.mkdir(parents=True)
        unit.write_text("other service")
        with self.assertRaises(install.InstallError):
            self.enable()
        self.assertEqual(unit.read_text(), "other service")
        self.assertFalse(self.receipt.exists())
        unit.unlink()
        self.enable()
        unit.write_text("replacement service")
        self.subprocess.reset_mock()
        with self.assertRaises(install.InstallError):
            self.disable()
        self.subprocess.assert_not_called()
        self.assertEqual(unit.read_text(), "replacement service")
        self.assertTrue(self.receipt.exists())

    def test_foreign_manager_path_is_never_stopped(self):
        unit = self.systemd()
        self.enable()
        self.subprocess.reset_mock()
        self.subprocess.side_effect = None
        self.subprocess.return_value = subprocess.CompletedProcess([], 0, b"/another/location")
        with self.assertRaises(install.InstallError):
            self.disable()
        self.assertTrue(unit.is_file())
        self.assertTrue(self.receipt.is_file())
        self.assertFalse(any("disable" in c.args[0] for c in self.subprocess.call_args_list))

    def test_manager_unavailable_leaves_foreground_runtime(self):
        unit = self.systemd()
        self.subprocess.side_effect = FileNotFoundError()
        with self.assertRaises(install.InstallError):
            self.enable()
        self.assertFalse(unit.exists())
        self.assertFalse(self.receipt.exists())
        self.assertTrue(Path(self.command[3]).is_file())

    def test_wsl_never_registers_a_native_task(self):
        with patch.object(sys, "platform", "linux"), patch.dict(os.environ, {"WSL_INTEROP": "fixture"}):
            with self.assertRaises(install.InstallError):
                self.enable()
        self.subprocess.assert_not_called()
        self.assertFalse(self.receipt.exists())

    def test_windows_failure_removes_only_its_own_task(self):
        self.mock(patch.object(install, "_manager", return_value=install.WINDOWS))
        self.subprocess.side_effect = [subprocess.CompletedProcess([], 1, b""),
                                       subprocess.CompletedProcess([], 0, b"")]
        with self.assertRaises(install.InstallError):
            self.enable()
        requests = [json.loads(c.kwargs["input"]) for c in self.subprocess.call_args_list]
        self.assertEqual(["install", "remove"], [request["action"] for request in requests])
        self.assertEqual(requests[0]["owner"], requests[1]["owner"])
        self.assertIn("$t.Description -cne $d.owner", self.subprocess.call_args.args[0][-1])
        self.assertFalse(self.receipt.exists())
        self.assertTrue(self.config.exists())

    def test_windows_uses_static_powershell_and_current_user(self):
        self.mock(patch.object(install, "_manager", return_value=install.WINDOWS))
        self.python = self.home / "installed app" / "python.exe"
        self.command = self.copy()
        self.subprocess.side_effect = None
        self.subprocess.return_value = subprocess.CompletedProcess([], 0, b"")
        self.assertEqual(self.enable(), install.WINDOWS)
        self.enable()
        self.disable()
        requests = []
        for call in self.subprocess.call_args_list:
            args = call.args[0]
            self.assertNotIn("shell", call.kwargs)
            self.assertNotIn(str(self.home), args[-1])
            self.assertIn("-LogonType Interactive -RunLevel Limited", args[-1])
            self.assertIn("Start-ScheduledTask", args[-1])
            self.assertIn("Stop-ScheduledTask", args[-1])
            request = json.loads(call.kwargs["input"])
            self.assertEqual(request["args"], subprocess.list2cmdline(self.command[1:]))
            self.assertEqual(request["exe"], str(self.python))
            self.assertNotIn("dummy credential", str(request))
            requests.append(request)
        self.assertEqual([r["action"] for r in requests], ["install", "start", "remove"])
        self.assertEqual(len({r["owner"] for r in requests}), 1)
        self.assertTrue(self.config.exists())
        self.assertFalse(self.receipt.exists())


if __name__ == "__main__":
    unittest.main()
