"""Terminal wizard for Hermes Desktop and CLI installations. Local or VPS."""

from dataclasses import asdict, dataclass, field
from pathlib import Path
import contextlib
import json
import os
import re
import socket
import shlex
import subprocess
import sys
import tempfile
import time

from .config import DEFAULT_PATH, private_address, private_json
from .discovery import discover, interfaces, profiles, root_path
from .install import (
    InstallError,
    RECEIPT,
    enable_autostart,
    disable_autostart,
    install_files,
)
from .pairing import PORTS, display_code, open_pairing
from .upstream import _RESERVED, UpstreamError

BACKENDS = {"hermes-local-v1": "chat", "hermes-agent-v1": "agent"}
WIZARD_PATH = DEFAULT_PATH.with_name("wizard.json")


@dataclass(frozen=True)
class Linked:
    listen: str
    port: int
    station_ip: str
    station_token: str = field(repr=False)
    profile: str
    home: str
    python: str
    source: str
    backend: str = "hermes-local-v1"
    public_url: str = ""
    tls_cert = tls_key = hermes_key = ""
    allowed_tools = ()
    session_seconds = 180

    @property
    def mode(self):
        return BACKENDS[self.backend]

    @property
    def allow_http(self):
        return not self.public_url

    @property
    def url(self):
        return self.public_url or f"http://{self.listen}:{self.port}"

    def __post_init__(self):
        if not isinstance(self.public_url, str):
            raise ValueError("Invalid origin")
        if self.public_url:
            from .remote import normalize_origin

            if (
                normalize_origin(self.public_url) != self.public_url
                or self.listen != "127.0.0.1"
                or self.station_ip != "127.0.0.1"
            ):
                raise ValueError("Invalid proxy")
        elif not (
            private_address(self.listen)
            and private_address(self.station_ip)
            and self.station_ip != self.listen
        ):
            raise ValueError("Invalid LAN")
        if not (
            type(self.port) is int
            and self.port in PORTS
            and re.fullmatch("[A-Za-z0-9_-]{43}", self.station_token)
            and self.backend in BACKENDS
            and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", self.profile)
            and self.profile not in _RESERVED
            and Path(self.home).is_absolute()
            and Path(self.python).is_absolute()
            and (self.source == "" or Path(self.source).is_absolute())
        ):
            raise ValueError("Invalid setup")

    def client(self):
        if self.profile not in profiles(Path(self.home)):
            raise UpstreamError("scope")
        return client_type(self.mode)(
            self.profile,
            Path(self.home),
            Path(self.python),
            Path(self.source) if self.source else None,
        )

    def save(self, path):
        # Publish a complete, private file, never replacing an earlier pair.
        tmp = tempfile.NamedTemporaryFile(
            dir=path.parent, mode="w", encoding="utf8", delete=False
        )
        try:
            with tmp:
                json.dump(asdict(self), tmp, indent=2)
                tmp.flush()
                os.fsync(tmp.fileno())
            if os.name == "nt":
                os.rename(tmp.name, path)
            else:
                os.link(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def ready_file(path):
    return path.with_name(path.name + ".ready")


@contextlib.contextmanager
def ready(path):
    """The launcher checks this only once the actual HTTP listener is bound."""
    marker = ready_file(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(str(os.getpid()).encode("ascii"))
    os.replace(tmp.name, marker)
    try:
        yield
    finally:
        marker.unlink(missing_ok=True)


def running(path, cfg):
    if not ready_file(path).is_file():
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((cfg.listen, cfg.port)) == 0


def choose(label, values, preferred=None):
    if preferred:
        if preferred not in values:
            raise ValueError(label)
        return preferred
    print("\n" + label)
    for number, value in enumerate(values, 1):
        print(f"  {number}. {value}")
    if len(values) == 1:
        return values[0]
    while True:
        choice = input("Номер / Number > ").strip()
        if (
            choice.isascii()
            and choice.isdigit()
            and len(choice) <= 5
            and 1 <= int(choice) <= len(values)
        ):
            return values[int(choice) - 1]


def yes(question):
    return input(question + " [y/N] ").strip().casefold() in ("да", "д", "y", "yes")


def run_service(command, path, foreground):
    from .__main__ import run_bridge

    root = path.parent
    if not foreground:
        ready_file(path).unlink(missing_ok=True)
        try:
            manager = enable_autostart(command, root)
        except InstallError:
            if (root / RECEIPT).exists():
                raise
            print(
                "Автозапуск недоступен. Запускаю в терминале. / No service manager. Using foreground mode."
            )
        else:
            for _ in range(175):
                if ready_file(path).is_file():
                    print(f"✓ Мост запущен / Bridge running · {manager}", flush=True)
                    print(
                        "В плагине нажмите «Проверить связь». / Use Check connection in YaJarvis."
                    )
                    return 0
                time.sleep(0.2)
            disable_autostart(root)
            print("Служба не запустилась. / Service did not report ready.")
    print(
        "Оставьте терминал открытым. Ctrl+C для остановки. / Keep this terminal open."
    )
    print("Повторный запуск / Start again:")
    print(subprocess.list2cmdline(command) if os.name == "nt" else shlex.join(command))
    return run_bridge(path, True)


def client_type(mode):
    if mode == "agent":
        from .agent import AgentClient

        return AgentClient
    if mode == "chat":
        from .local import LocalClient

        return LocalClient
    raise ValueError("Unknown mode")


def prepare_vps(url, port, dest=None):
    from .remote import build_plugin, caddy_example, normalize_origin

    origin = normalize_origin(url)
    out = (dest or Path("jarvis-plugin-vps.zip")).expanduser().absolute()
    plugin = build_plugin(origin, out)
    print(f"VPS · {origin} → 127.0.0.1:{port}")
    print("Пример для Caddy / Caddy example:\n" + caddy_example(origin, port))
    print("Загрузите в YaJarvis / Upload to YaJarvis:", plugin)
    print(
        "В архиве только адрес и плагин. / The ZIP contains the public origin, no credentials."
    )
    return origin


def choose_mode(args):
    mode = getattr(args, "mode", None)
    if mode:
        return mode
    if args.trusted_lan:
        # Older setup invocations must never silently grant more privileges.
        return "chat"
    full = "Полный агент · Все инструменты профиля / Full agent with profile tools"
    chat = "Только беседа · Чтение памяти / Chat with read-only memory"
    selection = choose("Доступ с колонки / Speaker access", [full, chat])
    return "agent" if selection == full else "chat"


def connection(args):
    url = getattr(args, "public_url", None)
    dest = getattr(args, "plugin_out", None)
    if not url and not args.listen and not args.trusted_lan:
        vps = "VPS · HTTPS"
        if (
            choose(
                "Где работает Hermes? / Where is Hermes running?",
                ["Дома / Home LAN", vps],
            )
            == vps
        ):
            url = input("HTTPS URL > ").strip()
            if not url:
                raise ValueError("Missing VPS origin")
    if url:
        if args.listen or args.trusted_lan:
            raise ValueError("Cannot combine LAN and VPS options")
        try:
            origin = prepare_vps(url, args.port or PORTS.start, dest)
        except ValueError:
            print("Укажите HTTPS-домен без пути, например https://voice.example.org")
            print("Use a dedicated HTTPS origin and the matching plugin templates.")
            raise
        print("Настройте HTTPS до получения кода. Оставьте порт моста закрытым извне.")
        print("Configure the HTTPS proxy first. Keep the bridge port private.")
        return "127.0.0.1", origin
    if dest:
        raise ValueError("--plugin-out requires VPS mode")
    addresses = interfaces() if not args.listen else [args.listen]
    if not addresses:
        addresses = [input("LAN IPv4 > ").strip()]
    listen = choose("Адрес этого компьютера / Computer IP", addresses)
    if not private_address(listen):
        raise ValueError("Not a private LAN IP")
    return listen, ""


def setup(args, path):
    root = path.parent
    print("\n  YaJarvis  ×  Hermes  ·  0.3.0\n")
    if path.exists() or path.is_symlink():
        linked = read_link(path)
        print("Профиль / Profile:", linked.profile, " · ", linked.url)
        mode = getattr(args, "mode", None)
        url = getattr(args, "public_url", None)
        print("Режим / Mode:", linked.mode)
        if url:
            from .remote import normalize_origin

            url = normalize_origin(url)
        if (
            args.profile
            and args.profile != linked.profile
            or mode
            and mode != linked.mode
            or url
            and url != linked.public_url
            or args.listen
            and args.listen != linked.listen
            or args.port
            and args.port != linked.port
        ):
            print(
                "Для смены настроек сначала выполните remove. / Run remove before changing this pairing."
            )
            return 2
        if running(path, linked):
            print("Мост уже запущен. / Bridge is already running.")
            print(
                "Для замены сначала отключите через remove. / Run remove before pairing again."
            )
            return 0
        if (root / RECEIPT).exists():
            print(
                "Нет ответа службы. Выполните check или remove. / Service not ready. Run check or remove."
            )
            return 2
        print("Возобновляю прежнее подключение. / Reusing your existing pairing.")
        cmd = install_files(root, Path(sys.executable), path)
        return run_service(cmd, path, args.foreground)
    if (root / RECEIPT).exists():
        raise InstallError("Existing service")
    home = root_path(args.home)
    options = [v for v in profiles(home) if v not in _RESERVED]
    if not options:
        print(
            "Профили не найдены. Запустите hermes setup или задайте --home. / No profiles. Run hermes setup or pass --home."
        )
        return 2
    profile = choose(
        "1 / 3   Выберите профиль Hermes · Select a Hermes profile",
        options,
        args.profile,
    )
    try:
        python, src = discover(home, args.hermes_python, args.source)
    except FileNotFoundError:
        print(
            "Не нашёл Python Hermes. Укажите --hermes-python и при необходимости --source."
        )
        print(
            "Hermes runtime not found. Specify --hermes-python and optionally --source."
        )
        return 2
    if not sys.stdout.isatty():
        print(
            "Для показа кода нужен терминал. / Use an interactive terminal (SSH: ssh -t)."
        )
        return 2
    mode = choose_mode(args)
    print("Проверяю профиль / Checking profile…", flush=True)
    if client_type(mode)(profile, home, python, src).check():
        raise UpstreamError("scope")
    print("\n2 / 3   Подключение · Connection")
    listen, origin = connection(args)
    print("Профиль / Profile:", profile, " · ", mode, " · ", origin or listen)
    print("Комната услышит ответы с памятью профиля. Запросы видит провайдер модели.")
    print("Anyone nearby may hear profile memories. The provider sees prompts.")
    if not origin:
        print(
            "HTTP без шифрования. В сети видны текст и токен колонки. Только для доверенной сети."
        )
        print("LAN HTTP exposes text and token. Only use a trusted network.")
    if mode == "agent":
        print(
            "Любой у колонки сможет использовать инструменты профиля, включая доступ к файлам, сообщениям и командам, если они разрешены. Hermes может сохранять диалоги."
        )
        print(
            "Anyone nearby can invoke enabled tools, including files, messages and commands. Hermes may save conversations."
        )
        accepted = yes(
            "Дать колонке права этого профиля? / Allow this speaker to use the profile's tools?"
        )
    elif origin:
        accepted = yes(
            "HTTPS настроен и плагин установлен? / HTTPS and plugin ready for pairing?"
        )
    else:
        accepted = args.trusted_lan or yes(
            "Доверяете сети и разрешаете этот профиль? / Trust LAN and share this profile?"
        )
    if not accepted:
        print("Отменено / Cancelled")
        return 2
    command = install_files(root, Path(sys.executable), path)
    with open_pairing(listen, args.port, public_url=origin) as host:
        plugin_name = "Hermes VPS" if origin else "Hermes Agent"
        print(f"\n3 / 3   YaJarvis → Плагины → {plugin_name} → Подключить по коду")
        print(f"        Plugins → {plugin_name} → Pair by code")
        print("\n     " + display_code(host.pairing.code) + "\n", flush=True)
        print(
            "3 минуты, 5 попыток / 3 minutes, 5 attempts · TCP",
            host.server_port,
            flush=True,
        )

        def store(peer, token):
            Linked(
                listen,
                host.server_port,
                peer,
                token,
                profile,
                str(home),
                str(python),
                str(src or ""),
                backend="hermes-agent-v1" if mode == "agent" else "hermes-local-v1",
                public_url=origin,
            ).save(path)

        host.pairing.on_verified = store
        try:
            peer, _ = host.wait()
        except TimeoutError:
            print("Код больше не действует. Проверьте сеть и запустите ещё раз.")
            print("Code expired. Check LAN/firewall and run setup again.")
            return 2

    print(f"✓ Станция / Speaker → {origin or peer} · {profile} ({mode})", flush=True)
    return run_service(command, path, args.foreground)


def read_link(path):
    obj = private_json(path)
    if obj.get("backend") not in BACKENDS:
        raise ValueError("Not a wizard configuration")
    return Linked(**obj)


def remove(path):
    """Only undo the installation recorded by this wizard."""
    cfg = read_link(path)
    root = path.parent
    if not yes(
        "Отключить профиль "
        + cfg.profile
        + " и удалить привязку? / Remove this pairing and service?"
    ):
        return 2
    if (root / RECEIPT).exists():
        registration = private_json(root / RECEIPT)
        if registration["command"][5] != str(path):
            raise InstallError("Different service")
        disable_autostart(root)
    # A stopped service may have received SIGTERM before clearing its marker.
    if ready_file(path).exists():
        for _ in range(30):
            if not running(path, cfg):
                break
            time.sleep(0.1)
        else:
            print(
                "Сначала остановите запущенный мост. / Stop foreground bridge before removing."
            )
            return 2
        ready_file(path).unlink(missing_ok=True)
    path.unlink()
    print(
        "Привязка удалена. Нажмите «Отвязать» в плагине. / Removed. Unpair in the plugin."
    )
    return 0
