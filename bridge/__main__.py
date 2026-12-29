"""Run from the extracted project directory with python3 -m bridge."""

import argparse
import contextlib
import getpass
import sys
import warnings
from pathlib import Path

from .config import DEFAULT_PATH, Settings, private_json
from . import wizard
from .install import InstallError
from .server import VoiceServer
from .upstream import HermesClient, UpstreamError


def make_client(config):
    return HermesClient(config.hermes_url, config.hermes_key, config.profile)


def setup(args):
    path = args.config
    if path.exists():
        raise FileExistsError
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("Hermes API_SERVER_KEY for the target profile (hidden): ")
    config = Settings.create(
        listen=args.listen,
        station_ip=args.station,
        port=args.port,
        hermes_url=args.hermes_url,
        profile=args.profile,
        hermes_key=key,
        tls_cert=args.tls_cert,
        tls_key=args.tls_key,
        allow_http=args.allow_http,
    )
    make_client(config)  # Validate the upstream before saving any credentials.
    config.save_new(path)
    print(f"Saved {path}. Keep this file private.")
    print(f"YaJarvis bridge URL: {config.url}")
    if sys.stdout.isatty():
        print(f"Station token (private): {config.station_token}")
    else:
        print("Read station_token privately from your configuration file.")


def run_bridge(path, serve):
    raw = private_json(path)
    managed = raw.get("backend") in wizard.BACKENDS
    config = wizard.Linked(**raw) if managed else Settings(**raw)
    client = config.client() if managed else make_client(config)
    extra = sorted(set(client.check()) - set(config.allowed_tools))
    if extra:
        print(
            "Blocked. Unexpected tools on the API surface:",
            ", ".join(extra),
            file=sys.stderr,
        )
        print(
            "Limit the Hermes API toolsets before starting the bridge.", file=sys.stderr
        )
        return 2
    if not serve:
        print(
            (
                "Agent CLI and profile detected. Tools and login are checked on the first turn."
                if config.mode == "agent"
                else "Profile model client ready. No model request sent."
            )
            if managed
            else "Hermes answered. Advertised tools are within the local allowlist."
        )
        return 0
    if config.allow_http:
        print(
            "Warning: HTTP exposes speech and the station token on the LAN.",
            file=sys.stderr,
        )
    with VoiceServer(config, client) as server:
        with wizard.ready(path) if managed else contextlib.nullcontext():
            if sys.stdout is not None:
                print(f"Listening at {config.url}", flush=True)
            server.serve_forever()
    return 0


def main():
    parser = argparse.ArgumentParser(
        prog="python3 -m bridge",
        description="YaJarvis voice bridge for one Hermes Agent profile",
    )
    parser.add_argument("--config", type=Path, default=None)
    commands = parser.add_subparsers(dest="action", required=True)
    quick = commands.add_parser(
        "setup", help="pick an installed Hermes profile and pair a speaker"
    )
    quick.add_argument(
        "--home", type=Path, help="Hermes base directory, usually ~/.hermes"
    )
    quick.add_argument("--profile", help="select one of the existing profiles")
    quick.add_argument(
        "--mode",
        choices=("agent", "chat"),
        help="full profile agent or text-only model",
    )
    destination = quick.add_mutually_exclusive_group()
    destination.add_argument("--listen", help="private LAN IPv4 of this computer")
    destination.add_argument(
        "--public-url", help="VPS HTTPS origin, e.g. https://voice.example.org"
    )
    quick.add_argument(
        "--plugin-out", type=Path, help="save a domain-specific VPS plugin ZIP here"
    )
    vps = commands.add_parser(
        "prepare-vps",
        help="build the VPS plugin and print a Caddy example, without pairing",
    )
    vps.add_argument("--public-url", required=True, help="HTTPS origin for this bridge")
    vps.add_argument(
        "--port", type=int, choices=range(8787, 8819), default=8787, metavar="PORT"
    )
    vps.add_argument("--plugin-out", type=Path)
    quick.add_argument(
        "--port",
        type=int,
        choices=range(8787, 8819),
        metavar="PORT",
        help="8787 to 8818",
    )
    quick.add_argument(
        "--source", type=Path, help="Hermes checkout containing run_agent.py"
    )
    quick.add_argument(
        "--hermes-python", type=Path, help="Python in Hermes's environment"
    )
    quick.add_argument(
        "--trusted-lan",
        action="store_true",
        help="allow plaintext LAN pairing and share the selected profile",
    )
    quick.add_argument(
        "--foreground",
        action="store_true",
        help="keep this terminal open instead of enabling autostart",
    )
    commands.add_parser(
        "remove",
        help="stop the setup service and remove the pairing, retaining Hermes data",
    )
    init = commands.add_parser(
        "init", help="create an owner-only config without overwriting an existing file"
    )
    init.add_argument(
        "--listen", required=True, help="private IPv4 address of this computer"
    )
    init.add_argument(
        "--station", required=True, help="private IPv4 address of the speaker"
    )
    init.add_argument("--port", type=int, default=8787)
    init.add_argument(
        "--profile", required=True, help="named Hermes profile or default"
    )
    init.add_argument("--hermes-url", default="http://127.0.0.1:8642")
    mode = init.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--allow-http",
        action="store_true",
        help="plaintext LAN transport, isolated networks only",
    )
    mode.add_argument(
        "--tls-cert", default="", help="absolute path to server certificate chain"
    )
    init.add_argument("--tls-key", default="", help="absolute path to TLS private key")
    commands.add_parser(
        "check", help="check the selected backend without starting a conversation"
    )
    commands.add_parser(
        "serve", help="check configuration and start the bridge in the foreground"
    )
    args = parser.parse_args()
    try:
        if args.action == "prepare-vps":
            wizard.prepare_vps(args.public_url, args.port, args.plugin_out)
            return 0
        if args.action == "init":
            args.config = args.config or DEFAULT_PATH
            setup(args)
            return 0
        if args.action in ("setup", "remove"):
            path = (args.config or wizard.WIZARD_PATH).expanduser().absolute()
            if args.action == "remove":
                return wizard.remove(path)
            return wizard.setup(args, path)
        path = args.config or (
            wizard.WIZARD_PATH if wizard.WIZARD_PATH.exists() else DEFAULT_PATH
        )
        return run_bridge(path.expanduser().absolute(), args.action == "serve")
    except InstallError as exc:
        print(f"Ошибка установки / Install failed: {exc}", file=sys.stderr)
    except FileExistsError:
        print(
            "File already exists. For a different VPS use a fresh --plugin-out path.",
            file=sys.stderr,
        )
    except getpass.GetPassWarning:
        print("Run init in an interactive terminal.", file=sys.stderr)
    except UpstreamError as exc:
        print(
            f"Проверка Hermes не пройдена / Hermes check failed ({exc.code}). "
            "Check the selected profile, its login and model settings.",
            file=sys.stderr,
        )
    except FileNotFoundError:
        print(
            "Missing config or TLS files. Run init first and check the paths.",
            file=sys.stderr,
        )
    except (ValueError, TypeError, OSError, EOFError, RecursionError):
        print(
            "Check your configuration, file permissions, interface, port and TLS settings.",
            file=sys.stderr,
        )
    except KeyboardInterrupt:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
