"""Per-user bridge runtime and optional login services. No privileged operations."""

import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import suppress


LABEL = "io.yajarvis.hermes.bridge"
SOURCE = Path(__file__).resolve().parent.parent
RECEIPT = "autostart.json"
BOOTSTRAP = b"""import runpy, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
runpy.run_module('bridge', run_name='__main__', alter_sys=True)
"""
MAC, LINUX, WINDOWS = "launchd", "systemd --user", "Task Scheduler"


class InstallError(RuntimeError):
    """Autostart unavailable or an installation needs manual attention."""


def _private(root, create=False):
    root = root.absolute()
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = root.lstat()
    if (not stat.S_ISDIR(info.st_mode) or
            (os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
        raise InstallError("Use a private, owner-only installation directory.")
    return root.resolve()


def _write(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    except OSError:
        path.unlink(missing_ok=True)
        raise


def _read(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise InstallError("Unexpected link or non-regular file.")
    return path.read_bytes()


def _validate(root, command):
    if (not isinstance(command, list) or len(command) != 7
            or not all(isinstance(a, str) and not re.search(r"[\x00-\x1f]", a) for a in command)
            or command[1:3] != ["-I", "-B"] or command[4] != "--config" or command[6] != "serve"
            or not all(Path(command[i]).is_absolute() for i in (0, 3, 5))
            or Path(command[3]).parent.parent != root or Path(command[3]).name != "run.py"
            or not re.fullmatch(r"runtime-[a-f0-9]{20}", Path(command[3]).parent.name)):
        raise InstallError("Invalid installed bridge command.")


def _receipt(root):
    path = root / RECEIPT
    if not path.exists() and not path.is_symlink():
        return None
    try:
        receipt = json.loads(_read(path))
        _validate(root, receipt["command"])
        if (receipt["manager"] in (MAC, LINUX, WINDOWS)
                and re.fullmatch(r"[0-9a-f]{32}", receipt["owner"])):
            return receipt
    except (KeyError, TypeError, ValueError):
        pass
    raise InstallError("Invalid autostart registration.")


def install_files(root: Path, python: Path, config: Path) -> list[str]:
    """Publish one immutable snapshot. Never replace code under a running process."""
    try:
        root = _private(root, create=True)
        files = {"run.py": BOOTSTRAP, "LICENSE": _read(SOURCE / "LICENSE")}
        if (SOURCE / "bridge").is_symlink():
            raise InstallError("Unexpected bridge directory link.")
        for source in sorted((SOURCE / "bridge").glob("*.py")):
            files["bridge/" + source.name] = _read(source)
        if not {"bridge/__main__.py", "bridge/__init__.py"} <= files.keys():
            raise InstallError("Incomplete bridge package.")
        digest = hashlib.sha256()
        for name, data in files.items():
            digest.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
        dest = root / ("runtime-" + digest.hexdigest()[:20])
        command = [str(python.absolute()), "-I", "-B", str(dest / "run.py"),
                   "--config", str(config.absolute()), "serve"]
        _validate(root, command)
        previous = _receipt(root)
        if previous and previous["command"] != command:
            raise InstallError("Disable the previous autostart before changing the bridge.")
        if dest.exists() or dest.is_symlink():
            _private(dest)
            _private(dest / "bridge")
            if (set(p.relative_to(dest).as_posix() for p in dest.rglob("*")) != {*files, "bridge"}
                    or any(_read(dest / name) != data for name, data in files.items())):
                raise InstallError("Installed bridge files changed. Check the runtime directory.")
        else:
            staging = Path(tempfile.mkdtemp(dir=root))
            try:
                (staging / "bridge").mkdir(mode=0o700)
                for name, data in files.items():
                    _write(staging / name, data)
                staging.rename(dest)
            finally:
                if staging.exists():
                    shutil.rmtree(staging)
        return command
    except OSError as exc:
        raise InstallError("Cannot install the private bridge runtime.") from exc


def _manager():
    if sys.platform == "darwin":
        return MAC
    if sys.platform == "win32":
        return WINDOWS
    if (sys.platform.startswith("linux") and not os.environ.get("WSL_INTEROP")
            and not os.environ.get("WSL_DISTRO_NAME") and "microsoft" not in os.uname().release.lower()):
        return LINUX
    raise InstallError("No supported login service. Run the bridge in the foreground.")


def _run(*args, data=b"", allowed=(0,)):
    try:
        result = subprocess.run(args, input=data, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InstallError("Cannot reach the user service manager.") from exc
    if result.returncode not in allowed:
        raise InstallError("User service manager rejected the operation.")
    return result.stdout.decode("utf-8", errors="replace").strip() if result.returncode == 0 else ""


def _unit_arg(arg):
    # systemd expands both environment variables and %-specifiers inside quotes.
    return '"' + arg.replace('\\', '\\\\').replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def _definition(manager, command):
    if manager == MAC:
        file = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
        return file, plistlib.dumps({"Label": LABEL, "ProgramArguments": command,
                                     "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False},
                                     "ThrottleInterval": 15})
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    if not base.is_absolute():
        raise InstallError("Use an absolute XDG_CONFIG_HOME.")
    file = base / "systemd/user" / (LABEL + ".service")
    args = " ".join(map(_unit_arg, command))
    return file, (f"[Unit]\nDescription=YaJarvis Hermes bridge\n\n[Service]\n"
                  f"ExecStart={args}\nRestart=on-failure\nRestartSec=15\n"
                  "\n[Install]\nWantedBy=default.target\n").encode()


def _launchd(path, action):
    domain = "gui/" + str(os.getuid())
    service = domain + "/" + LABEL
    ctl = "/bin/launchctl"
    # Probe the GUI domain without dumping every job and its environment.
    _run(ctl, "print-disabled", domain)
    state = _run(ctl, "print", service, allowed=(0, 3, 113))
    if state and (action in ("probe", "install") or
                  not any(line.strip() == "path = " + str(path) for line in state.splitlines())):
        raise InstallError("A different launch agent uses this name.")
    if action == "probe":
        return
    if action == "remove":
        if state:
            _run(ctl, "bootout", domain, str(path))
    elif state:
        if not any(line.strip() == "state = running" for line in state.splitlines()):
            _run(ctl, "kickstart", service)  # Never -k (restart).
    else:
        _run(ctl, "bootstrap", domain, str(path))  # RunAtLoad starts it immediately.


def _systemd(path, action):
    ctl = ("systemctl", "--user")
    if action == "probe":
        state = _run(*ctl, "show", path.name, "--property=LoadState", "--value", allowed=(0, 4))
        if state not in ("", "not-found"):
            raise InstallError("An existing systemd unit uses this name.")
        return
    if action == "install":
        _run(*ctl, "daemon-reload")
    fragment = _run(*ctl, "show", path.name, "--property=FragmentPath", "--value")
    if not fragment or Path(fragment).resolve() != path.resolve():
        raise InstallError("Cannot verify ownership of the systemd unit.")
    _run(*ctl, "disable" if action == "remove" else "enable", "--now", path.name)


# No command interpolation. User paths are JSON on stdin, the action runs Python
# directly and Task Scheduler manages its lifetime under the interactive user.
_TASK = """
$ErrorActionPreference = 'Stop'
$d = [Console]::In.ReadToEnd() | ConvertFrom-Json
$user = [Security.Principal.WindowsIdentity]::GetCurrent()
$sid = $user.User.Value
$name = $d.label + '.' + $sid
$t = Get-ScheduledTask -TaskName $name -TaskPath '\\' -ErrorAction SilentlyContinue
if ($t) {
    if ($d.action -eq 'install' -or $t.Description -cne $d.owner -or
        $t.Principal.UserId -notin @($sid, $user.Name) -or $t.Actions.Count -ne 1 -or
        $t.Actions[0].Execute -ne $d.exe -or $t.Actions[0].Arguments -cne $d.args) { exit 2 }
    if ($d.action -eq 'remove') {
        if ($t.State -in @('Running','Queued')) { Stop-ScheduledTask -InputObject $t }
        Unregister-ScheduledTask -InputObject $t -Confirm:$false
    } elseif ($t.State -notin @('Running','Queued')) {
        Start-ScheduledTask -InputObject $t
    }
} elseif ($d.action -ne 'remove') {
    $p = New-ScheduledTaskPrincipal -UserId $sid -LogonType Interactive -RunLevel Limited
    $a = New-ScheduledTaskAction -Execute $d.exe -Argument $d.args
    $tr = New-ScheduledTaskTrigger -AtLogOn -User $sid
    $s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    $t = Register-ScheduledTask -TaskName $name -TaskPath '\\' -Description $d.owner -Principal $p -Action $a -Trigger $tr -Settings $s
    Start-ScheduledTask -InputObject $t
}
"""


def _windows(command, action, owner):
    exe = Path(command[0])
    windowless = exe.with_name("pythonw.exe")
    if exe.name.lower() == "python.exe" and windowless.is_file():
        exe = windowless
    if any("%" in arg for arg in command):
        raise InstallError("Task Scheduler requires paths without environment substitutions.")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    payload = {"label": LABEL, "owner": LABEL + " " + owner, "action": action,
               "exe": str(exe), "args": subprocess.list2cmdline(command[1:])}
    _run(str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _TASK,
         data=json.dumps(payload).encode("ascii"))


def _service(registration, action):
    manager = registration["manager"]
    command = registration["command"]
    if manager == WINDOWS:
        _windows(command, action, registration["owner"])
        return
    path, content = _definition(manager, command)
    control = _launchd if manager == MAC else _systemd
    if action == "install":
        control(path, "probe")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        _write(path, content)
    elif _read(path) != content:
        raise InstallError("Service definition changed. Check it before continuing.")
    try:
        control(path, action)
    except InstallError:
        if action == "install":
            with suppress(InstallError):
                control(path, "remove")
            _unlink_definition(manager, path)
        raise
    if action == "remove":
        _unlink_definition(manager, path)


def _unlink_definition(manager, path):
    path.unlink(missing_ok=True)
    if manager == LINUX:
        with suppress(InstallError):
            _run("systemctl", "--user", "daemon-reload")


def enable_autostart(command: list[str], root: Path) -> str:
    """Register and start only this user's installation, without restarting on repeat."""
    try:
        root = _private(root)
        _validate(root, command)
        manager = _manager()
        previous = _receipt(root)
        if previous:
            if previous["command"] != command or previous["manager"] != manager:
                raise InstallError("Disable the previous autostart before changing the bridge.")
            _service(previous, "start")
        else:
            registration = {"manager": manager, "command": command, "owner": secrets.token_hex(16)}
            _write(root / RECEIPT, json.dumps(registration).encode("ascii"))
            try:
                _service(registration, "install")
            except (OSError, InstallError, KeyError):
                if manager == WINDOWS:
                    with suppress(InstallError, OSError, KeyError):
                        _service(registration, "remove")
                (root / RECEIPT).unlink()
                raise
        return manager
    except (OSError, KeyError) as exc:
        raise InstallError("Cannot register the bridge. Check for an existing service.") from exc


def disable_autostart(root: Path) -> None:
    """Leave user configuration and foreground copies alone."""
    try:
        if not root.exists():
            return
        root = _private(root)
        previous = _receipt(root)
        if previous:
            if previous["manager"] != _manager():
                raise InstallError("Remove autostart on the system where it was installed.")
            _service(previous, "remove")
            (root / RECEIPT).unlink()
    except (OSError, KeyError) as exc:
        raise InstallError("Cannot remove the registered bridge service.") from exc
