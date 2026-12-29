"""Build reproducible YaJarvis and Hermes bridge release assets with the standard library."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_STORED


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = "jarvis-plugin.zip"
BRIDGE = "hermes-bridge.zip"
NETWORKS = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"]
VERSION = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")
ICONS = set("puzzle shield cloud wifi home bolt music radio mic speaker voice moon heart "
            "search tune link list refresh play done".split())

# Defense in depth for accidental literal credentials. Never log a suspected value.
CREDENTIAL = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|"
    r"\b(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[A-Za-z0-9_-]{18,}|"
    r"\bBearer\s+[A-Za-z0-9._~-]{20,}|https?://[^/\s@]+@|"
    r"""\b(?:station_token|hermes_api_key|api_key|password|secret|access_token)["']?\s*[:=]\s*["'][A-Za-z0-9._~-]{12,}["']""",
    re.I,
)


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate field in plugin.json")
    return obj


def reject_constant(_):
    raise ValueError("Non-JSON number in plugin.json")


def validate_manifest(raw, tag=None):
    manifest = json.loads(raw, object_pairs_hook=unique_fields, parse_constant=reject_constant)
    required = {
        "id": "hermes-agent", "name": "Hermes Agent", "kind": "lua", "main": "main.lua",
        "api": 1, "min_core": "0.11.8", "category": "assistant",
        "provides": ["llm"], "permissions": ["network", "storage"],
    }
    if not isinstance(manifest, dict):
        raise ValueError("Expected a manifest object")
    for field, value in required.items():
        if type(manifest.get(field)) is not type(value) or manifest[field] != value:
            raise ValueError(f"Invalid plugin.json field: {field}")
    version = manifest.get("version")
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError("Expected a stable X.Y.Z version")
    if tag is not None and tag != "v" + version:
        raise ValueError("Release tag does not match plugin.json")
    if not isinstance(manifest.get("icon"), str) or manifest["icon"] not in ICONS:
        raise ValueError("Expected a built-in icon")
    allow = manifest.get("network_allow")
    if not isinstance(allow, list) or not all(isinstance(s, str) for s in allow) or sorted(allow) != NETWORKS:
        raise ValueError("Expected exactly the three RFC 1918 networks")
    settings = manifest.get("settings")
    if not isinstance(settings, list):
        raise ValueError("Missing settings")
    if any(re.search(r"token|password|secret|api_key", key, re.I) for key in manifest):
        raise ValueError("Credentials are not valid manifest fields")
    keys = set()
    for item in settings:
        key = item.get("key") if isinstance(item, dict) else None
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", key) or key in keys:
            raise ValueError("Invalid or duplicate setting")
        keys.add(key)
        if key in ("station_token", "bridge_url") and item.get("required",False) is not False:
            raise ValueError("Manual credentials must be optional in pairing mode")
        if key == "bridge_url" and (item.get("type") != "text" or item.get("default") or "value" in item):
            raise ValueError("The bridge URL must be configured at installation")
        if item.get("type") == "password" or re.search(r"token|password|secret|api_key", key, re.I):
            if item.get("type") != "password" or item.get("default", "") != "" or "value" in item:
                raise ValueError("Secrets must be empty password fields")
        if "fields" in item:
            raise ValueError("Nested settings are not used by this plugin")
    if not {"station_token", "bridge_url"} <= keys:
        raise ValueError("Missing bridge settings")
    actions = manifest.get("actions", [])
    if not isinstance(actions,list) or [a.get("id") for a in actions if isinstance(a,dict)] != ["pair","check","reset","unpair"] or len(actions)!=4:
        raise ValueError("Unexpected plugin actions")
    return version


def source(path, limit):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Expected a regular file without links: {path.name}")
    if info.st_size > limit:
        raise ValueError(f"Oversized input: {path.name}")
    data = path.read_bytes()
    text = data.decode("utf-8")
    if "\x00" in text or CREDENTIAL.search(text):
        raise ValueError(f"Binary data or possible credential in {path.name}")
    return data


def members(root, directory, suffix):
    folder = root / directory
    if not stat.S_ISDIR(folder.lstat().st_mode):
        raise ValueError(f"Expected a regular directory: {directory}")
    result = {}
    for path in sorted(folder.iterdir()):
        name = path.name
        if path.suffix != suffix:
            continue
        if ".." in name or not re.fullmatch(r"[\w.-]+", name):
            raise ValueError(f"Unsafe file name in {directory}")
        if name.startswith("."):
            continue
        result[f"{directory}/{name}"] = source(path, 2 * 1024 * 1024)
    if not result:
        raise ValueError(f"No {suffix} files in {directory}")
    return result


def write_archive(path, files):
    # Stored entries avoid changes in compressor output across platforms and zlib versions.
    with ZipFile(path, "w", compression=ZIP_STORED) as archive:
        for name, data in files.items():
            entry = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | (0o755 if name in ("Setup.command", "setup.sh") else 0o644)) << 16
            archive.writestr(entry, data)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(root=ROOT, tag=None):
    """Validate every input before replacing any release file."""
    root = Path(root)
    plugin = {"plugin.json": source(root / "plugin.json", 256 * 1024),
              "main.lua": source(root / "main.lua", 512 * 1024)}
    validate_manifest(plugin["plugin.json"], tag)
    if not plugin["main.lua"].strip():
        raise ValueError("Empty Lua entry point")
    bridge = {name: source(root / name, 2 * 1024 * 1024) for name in ("README.md", "LICENSE", "launch.py", "setup.sh", "Setup.command", "Setup.cmd")}
    # The VPS installer needs the same validated templates, never a token.
    bridge.update(plugin)
    bridge.update(members(root, "bridge", ".py"))
    bridge.update(members(root, "docs", ".md"))
    dist = root / "dist"
    if dist.is_symlink():
        raise ValueError("Refusing a linked dist directory")
    dist.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=dist) as folder:
        stage = Path(folder)
        sums = []
        for name, files in ((PLUGIN, plugin), (BRIDGE, bridge)):
            sums.append(f"{write_archive(stage / name, files)}  {name}\n")
        (stage / "SHA256SUMS").write_bytes("".join(sums).encode("ascii"))
        for name in (PLUGIN, BRIDGE, "SHA256SUMS"):
            (stage / name).replace(dist / name)
    return dist


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="Require a matching release tag, e.g. v0.3.0")
    try:
        build(tag=parser.parse_args().tag)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
