"""Configuration stored outside the checkout and the distributable ZIPs."""

import ipaddress
import json
import os
import re
import secrets
import stat
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Tuple

DEFAULT_PATH = Path.home() / ".config" / "yajarvis-hermes" / "bridge.json"
PRIVATE = tuple(
    ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def private_address(value):
    try:
        return isinstance(value, str) and any(
            ipaddress.IPv4Address(value) in net for net in PRIVATE
        )
    except ValueError:
        return False


@dataclass(frozen=True)
class Settings:
    listen: str
    station_ip: str
    station_token: str = field(repr=False)
    hermes_key: str = field(repr=False)
    profile: str
    port: int = 8787
    hermes_url: str = "http://127.0.0.1:8642"
    session_seconds: int = 180
    allowed_tools: Tuple[str, ...] = ()
    tls_cert: str = ""
    tls_key: str = ""
    allow_http: bool = False

    def __post_init__(self):
        if not private_address(self.listen) or not private_address(self.station_ip):
            raise ValueError(
                "Use explicit private IPv4 addresses for the bridge and speaker."
            )
        if self.listen == self.station_ip:
            raise ValueError("The speaker and bridge need different IP addresses.")
        if not (type(self.port) is int and 1024 <= self.port <= 65535):
            raise ValueError("Invalid bridge port.")
        if not (
            type(self.session_seconds) is int and 30 <= self.session_seconds <= 1800
        ):
            raise ValueError("session_seconds must be between 30 and 1800.")
        if not isinstance(self.station_token, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{32,128}", self.station_token
        ):
            raise ValueError("Invalid station token.")
        if (
            not isinstance(self.hermes_key, str)
            or self.hermes_key == self.station_token
        ):
            raise ValueError("Use separate credentials for the bridge and Hermes.")
        if not self.profile or not all(
            isinstance(x, str)
            for x in (self.profile, self.hermes_url, self.tls_cert, self.tls_key)
        ):
            raise ValueError("Invalid profile, URL or certificate path.")
        if type(self.allow_http) is not bool or bool(self.tls_cert) != bool(
            self.tls_key
        ):
            raise ValueError("Check the certificate and key settings.")
        if bool(self.tls_cert) == self.allow_http:
            raise ValueError(
                "Use a TLS certificate and key, or explicitly select isolated-LAN HTTP."
            )
        if self.tls_cert and not all(
            Path(p).is_absolute() for p in (self.tls_cert, self.tls_key)
        ):
            raise ValueError("Use absolute paths for the certificate and key.")
        if not isinstance(self.allowed_tools, (tuple, list)) or any(
            not isinstance(x, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", x)
            for x in self.allowed_tools
        ):
            raise ValueError(
                "List individual tool names in allowed_tools. Wildcards are not allowed."
            )
        object.__setattr__(self, "allowed_tools", tuple(self.allowed_tools))

    @property
    def url(self):
        scheme = "https" if self.tls_cert else "http"
        return f"{scheme}://{self.listen}:{self.port}"

    @classmethod
    def create(cls, **values):
        return cls(station_token=secrets.token_urlsafe(32), **values)

    def save_new(self, path):
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with os.fdopen(
            os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
        ) as dest:
            json.dump(asdict(self), dest, indent=2)
            dest.write("\n")

    @classmethod
    def read(cls, path):
        return cls(**private_json(path))


def private_json(path):
    """Read bounded owner-only JSON, never follow POSIX symlinks."""
    if path.is_symlink():
        raise ValueError("Linked config")
    with os.fdopen(
        os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "r", encoding="utf-8"
    ) as src:
        info = os.fstat(src.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_size > 65536
            or (
                os.name == "posix"
                and (info.st_uid != os.getuid() or info.st_mode & 0o077)
            )
        ):
            raise ValueError(
                "Use a private, owner-only configuration file (chmod 600)."
            )
        data = json.load(src)
    if not isinstance(data, dict):
        raise ValueError("Invalid config")
    return data
