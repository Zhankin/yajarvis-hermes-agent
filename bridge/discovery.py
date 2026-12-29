"""Read-only discovery for standard, managed and virtualenv Hermes installs."""

import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys

from .config import private_address

PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


def default_home():
    suffix = os.getenv("HERMES_DATA_DIR_SUFFIX", "")
    if sys.platform == "win32":
        base = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        native = base / ("hermes" + suffix)
        legacy = Path.home() / (".hermes" + suffix)
        if not native.exists() and legacy.is_dir():
            return legacy
        return native
    return Path.home() / (".hermes" + suffix)


def root_path(value=None):
    env_home = os.path.expandvars(os.getenv("HERMES_HOME", ""))
    root = Path(value or env_home or default_home()).expanduser().absolute()
    if root.parent.name == "profiles" and value is None:
        root = root.parent.parent
    return root.resolve()


def profiles(root):
    def configured(folder):
        return (
            folder.is_dir()
            and (folder / "config.yaml").is_file()
            and not (folder / "config.yaml").is_symlink()
        )

    result = ["default"] if configured(root) else []
    parent = root / "profiles"
    if parent.is_dir() and not parent.is_symlink():
        for entry in sorted(parent.iterdir()):
            if (
                entry.name != "default"
                and PROFILE.fullmatch(entry.name)
                and not entry.is_symlink()
                and not (parent / ".deleted" / entry.name).exists()
                and configured(entry)
            ):
                result.append(entry.name)
    return result


def interpreter(venv):
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def runtimes(root, python=None, source=None):
    """Never resolve the last component of a venv's Python symlink."""
    sources = []
    if source:
        path = Path(source).expanduser().resolve()
        if not (path / "run_agent.py").is_file():
            raise ValueError("Expected run_agent.py")
        sources.append(path)
    else:
        for folder in (
            root / "hermes-agent",
            default_home() / "hermes-agent",
            Path.home() / ".hermes/hermes-agent",
            Path.home() / "hermes-agent",
            Path.home() / ".local/share/hermes/hermes-agent",
        ):
            if (folder / "run_agent.py").is_file() and folder not in sources:
                sources.append(folder)
    if python:
        py = Path(python).expanduser().absolute()
        if not source:
            yield py, None
        for src in sources:
            yield py, src
        return

    # Hermes's package manager stores active venv generations in facts.json.
    import hashlib

    for src in sources:
        tag = hashlib.sha256(str(src.resolve()).encode()).hexdigest()[:16]
        folder = root / "installs" / tag
        try:
            facts = json.loads((folder / "facts.json").read_text(encoding="utf8"))
            env = Path(facts["packages"]["venv"]["environment"])
            if not env.is_absolute():
                env = folder / env
            env.resolve().relative_to((folder / "environments").resolve())
            if (env / "pyvenv.cfg").is_file():
                yield interpreter(env), src
        except (OSError, KeyError, TypeError, ValueError):
            pass
        for name in ("venv", ".venv", ".hermes"):
            yield interpreter(src / name), src
    for parent in dict.fromkeys(
        [root] + [d for src in sources for d in (src, src.parent)]
    ):
        try:
            info = json.loads((parent / "manifest.json").read_text(encoding="utf8"))
            src, env = ((parent / info[k]).resolve() for k in ("repo", "venv"))
            for path in (src, env):
                path.relative_to(parent.resolve())
            if (src / "run_agent.py").is_file() and (env / "pyvenv.cfg").is_file():
                yield interpreter(env), src
        except (OSError, KeyError, TypeError, ValueError):
            pass

    cli = shutil.which("hermes")
    candidates = []
    if cli:
        for binary in (Path(cli).absolute(), Path(cli).resolve()):
            candidates.append(
                binary.parent / ("python.exe" if os.name == "nt" else "python")
            )
            if os.name != "nt" and binary.is_file():
                with binary.open("rb") as f:
                    line = f.readline(512)
                if re.fullmatch(rb"#!/[^\\\r\n]*?/python[0-9.]*\r?\n?", line):
                    candidates.append(Path(os.fsdecode(line[2:].strip())))
    candidates += [
        Path(sys.executable),
        interpreter(root / "venv"),
        interpreter(root / ".venv"),
    ]
    for name in ("hermes-agent", "hermes"):
        for path in (
            ".local/share/pipx/venvs",
            ".local/share/uv/tools",
            ".local/pipx/venvs",
        ):
            candidates.append(interpreter(Path.home() / path / name))
    for candidate in dict.fromkeys(candidates):
        if not source:
            yield candidate, None
        for src in sources:
            yield candidate, src


def discover(root, python=None, source=None):
    # Mirror worker.py. Never process .pth hooks, and never accept a
    # bare checkout plus a Python that lacks the runtime dependencies.
    probe = """import sys, os, importlib.util
from pathlib import Path
env=Path(sys.executable).parent.parent
lib=env/'Lib' if os.name=='nt' else env/'lib'/('python%d.%d'%sys.version_info[:2])
sys.path.insert(0,str(lib/'site-packages'))
if len(sys.argv)>1:sys.path.insert(0,sys.argv[1])
modules=('run_agent','hermes_cli','agent','openai','dotenv','httpx')
sys.exit(0 if all(importlib.util.find_spec(m) for m in modules) else 1)
"""
    seen = set()
    for py, src in runtimes(root, python, source):
        if (py, src) in seen or not py.is_file() or not os.access(py, os.X_OK):
            continue
        seen.add((py, src))
        try:
            command = [str(py), "-ISB", "-c", probe] + ([str(src)] if src else [])
            if (
                subprocess.run(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=6,
                ).returncode
                == 0
            ):
                return py, src
        except (OSError, subprocess.TimeoutExpired):
            pass
    raise FileNotFoundError("Hermes runtime")


def interfaces():
    """Use local interface tables. Do not probe the LAN or require Internet."""
    found = []

    def add(value):
        if private_address(value) and value not in found:
            found.append(value)

    try:
        # UDP connect only selects a route. No packet or DNS request is sent.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 9))
            add(sock.getsockname()[0])
    except OSError:
        pass
    cmd = (
        ["ipconfig"]
        if os.name == "nt"
        else ["/sbin/ifconfig"]
        if sys.platform == "darwin"
        else ["ip", "-o", "-4", "addr", "show", "up"]
    )
    try:
        rows = subprocess.check_output(
            cmd, timeout=3, stderr=subprocess.DEVNULL
        ).decode(errors="replace")
        for line in rows.splitlines():
            if os.name == "nt" and "IPv4" not in line:
                continue
            if os.name != "nt" and (
                "inet " not in line or re.search(r"\b(docker|veth|br-)", line)
            ):
                continue
            for address in re.findall(r"\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b", line)[:1]:
                add(address)
    except (OSError, subprocess.SubprocessError):
        pass
    if not found:
        try:
            for entry in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                add(entry[4][0])
        except OSError:
            pass
    return found
