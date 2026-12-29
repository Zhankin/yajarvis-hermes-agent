"""Build a per-origin YaJarvis VPS plugin offline, before pairing."""

from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
from zipfile import ZIP_STORED, ZipFile, ZipInfo


_ROOT = Path(__file__).resolve().parent.parent
_URL = re.compile(r"https://([a-z0-9.-]{1,253})(?::([1-9][0-9]{0,4}))?/?", re.ASCII | re.I)
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_RESERVED = frozenset("arpa alt corp example home internal invalid intranet lan local localdomain "
                      "localhost onion private test".split())
_MARKER = "local VPS_ORIGIN = nil"
_CREDENTIAL = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|"
    r"\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[A-Za-z0-9_-]{18,}|"
    r"\bBearer\s+[A-Za-z0-9._~-]{20,}|https?://[^/\s@]+@|"
    r"""\b(?:station_token|hermes_key|hermes_api_key|api_server_key|api_key|password|secret|access_token|pairing_code)["']?\s*[:=]\s*["'][^"'\r\n]+["']""",
    re.I,
)


def normalize_origin(url: str) -> str:
    """Return the ASCII HTTPS origin as compared by YaJarvis network_allow."""
    # Do not let a forgiving URL parser strip whitespace or rewrite authorities.
    match = _URL.fullmatch(url) if isinstance(url, str) else None
    if not match:
        raise ValueError("Expected an HTTPS DNS origin with an optional port.")
    host, port = match.groups()
    host = host.lower()
    labels = host.split(".")
    tld = labels[-1]
    if (len(labels) < 2 or tld in _RESERVED or "localhost" in labels
            or not (re.fullmatch("[a-z]{2,63}", tld) or tld.startswith("xn--"))
            or any(not _LABEL.fullmatch(label) for label in labels)):
        raise ValueError("Expected a public DNS name.")
    # Accept valid ASCII IDN labels, without silently mapping Unicode input.
    if any(label.startswith("xn--") for label in labels):
        try:
            host.encode("ascii").decode("idna")
        except UnicodeError:
            raise ValueError("Invalid ASCII IDN label.") from None
    if port and int(port) > 65535:
        raise ValueError("Invalid HTTPS port.")
    return "https://" + host + (":" + port if port and port != "443" else "")


def _template(name, limit):
    path = _ROOT / name
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
        raise ValueError("Invalid plugin template.")
    text = path.read_bytes().decode("utf-8")
    if "\0" in text or _CREDENTIAL.search(text):
        raise ValueError("Unsafe plugin template.")
    return text


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate manifest key.")
    return result


def _manifest(origin):
    source = json.loads(_template("plugin.json", 256 * 1024), object_pairs_hook=_unique)
    # Project known distribution fields only. In particular, never serialize
    # manual settings, defaults, custom metadata or a broader list of origins.
    fixed = {
        "kind": "lua", "main": "main.lua", "api": 1, "category": "assistant",
        "provides": ["llm"], "permissions": ["network", "storage"],
    }
    if (not isinstance(source, dict) or source.get("id") != "hermes-agent"
            or any(source.get(key) != value for key, value in fixed.items())
            or not isinstance(source.get("author"), str)
            or not all(isinstance(source.get(key), str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", source[key])
                       for key in ("version", "min_core"))):
        raise ValueError("Incompatible plugin manifest.")
    result = {
        "id": "hermes-vps", "name": "Hermes VPS", "version": source["version"],
        "description": "Запустите мастер Hermes на сервере и нажмите «Подключить по коду». "
                       "Плагин передаёт мосту текст последней реплики. "
                       "Доступ к памяти и инструментам зависит от настроек профиля. "
                       "Ответы слышны всем рядом. Если ответ задерживается, спросите «Готово?».",
        "author": source["author"], **fixed, "min_core": source["min_core"], "icon": "voice",
        "network_allow": [origin], "reboot_on_update": False, "settings": [],
        "actions": [
            {"id": "pair", "label": "Подключить по коду"},
            {"id": "check", "label": "Проверить связь"},
            {"id": "reset", "label": "Начать новый разговор"},
            {"id": "unpair", "label": "Отвязать сервер"},
        ],
    }
    return (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _archive(origin):
    lua = _template("main.lua", 512 * 1024)
    if lua.count(_MARKER) != 1 or not re.search(r"^" + _MARKER + r"\r?$", lua, re.MULTILINE):
        raise ValueError("Expected exactly one VPS origin placeholder.")
    lua = lua.replace(_MARKER, "local VPS_ORIGIN = " + json.dumps(origin), 1)
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_STORED) as package:
        for name, content in (("plugin.json", _manifest(origin)), ("main.lua", lua.encode("utf-8"))):
            item = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            item.create_system = 3
            item.external_attr = (stat.S_IFREG | 0o644) << 16
            package.writestr(item, content)
    return output.getvalue()


def build_plugin(url: str, dest: Path) -> Path:
    """Write exactly dest. A different existing archive must be moved explicitly."""
    payload = _archive(normalize_origin(url))
    dest = Path(dest)
    if dest.parent.is_symlink():
        raise ValueError("Refusing a linked output directory.")
    dest.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    try:
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        existing = dest.lstat()
        if (stat.S_ISREG(existing.st_mode) and existing.st_nlink == 1
                and existing.st_size == len(payload) and dest.read_bytes() == payload):
            return dest
        raise FileExistsError("Choose a different output file for the VPS plugin.") from None
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
    except OSError:
        dest.unlink(missing_ok=True)
        raise
    return dest


def caddy_example(url: str, port: int) -> str:
    """A site block for a loopback bridge which closes each HTTP response."""
    origin = normalize_origin(url)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid bridge port.")
    return f"""{origin} {{
    @hermes {{
        method POST
        path /v1/pair /v1/check /v1/turn /v1/result /v1/reset
    }}
    handle @hermes {{
        reverse_proxy 127.0.0.1:{port} {{
            header_up Host {{hostport}}
            header_up X-Forwarded-Proto https
            transport http {{
                keepalive off
            }}
        }}
    }}
    handle {{
        respond 404
    }}
}}
"""
