"""Optional Linux integration test with the native YaJarvis host and Lua 5.4.

From this plugin repository, run:
    python3 -I -S -B scripts/check_yajarvis.py /path/to/patched/YaJarvis

Use a trusted source checkout in a disposable Linux environment with the panel
already built (build/ui/panel/index.html), the Rust toolchain, build dependencies,
cached Cargo dependencies and iproute2. The checkout is copied, never edited.
Cargo runs offline with one build job. Build scripts are not sandboxed.
The unmodified Lua plugin requires an RFC 1918 address. The bridge briefly
listens on the VM's private IP and accepts only that same source IP with a
fresh test token. Run in an isolated VM. The fake gateway binds to 127.0.0.1.
No station, accounts or real Hermes instance needed.
"""

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
from socketserver import TCPServer
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
TEST = "chatgpt::station_live_lua_fixture::end_to_end"


def local_address():
    """The plugin rejects 127.0.0.1. Use a real local address routed via lo."""
    networks = [ipaddress.ip_network(cidr) for cidr in
                ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    interfaces = json.loads(subprocess.check_output(["ip", "-j", "-4", "address", "show"]))
    for interface in interfaces:
        for info in interface["addr_info"]:
            address = ipaddress.ip_address(info["local"])
            if not any(address in network for network in networks):
                continue
            routes = json.loads(subprocess.check_output(["ip", "-j", "-4", "route", "get", str(address)]))
            if any(r.get("type") == "local" and r.get("dev") == "lo"
                   and r.get("prefsrc") == str(address) for r in routes):
                return str(address)
    raise SystemExit("A local RFC 1918 address routed via lo is required for the station URL.")


def build(source, work):
    rust = source / "jarvis/core/src/chatgpt.rs"
    if not rust.is_file() or "live_poll" not in rust.read_text(encoding="utf-8"):
        raise SystemExit("Expected a YaJarvis checkout with GPT-Live plugin polling.")
    if not (source / "build/ui/panel/index.html").is_file():
        raise SystemExit("Build the YaJarvis panel first (build/ui/panel/index.html).")
    ignored = shutil.ignore_patterns(".env*", ".git", "node_modules", "target", "__pycache__")
    for folder in ("jarvis", "plugins", "station", "models", "build/ui/panel"):
        src = source / folder
        if src.is_symlink() or src.resolve() != src or src in work.parents:
            raise SystemExit("Use regular source directories and a separate temporary directory.")
        dest = work / folder
        shutil.copytree(src, dest, symlinks=True, ignore=ignored)
        if any(path.is_symlink() for path in dest.rglob("*")):
            raise SystemExit("Linked files are not supported in the test checkout.")
    with (work / "jarvis/core/src/chatgpt.rs").open("ab") as stream:
        stream.write(b"\n" + Path(__file__).with_suffix(".rs").read_bytes())

    target = work / "target"
    env = {
        "PATH": os.environ["PATH"], "HOME": str(work), "TMPDIR": str(work),
        "CARGO_HOME": str(Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")).resolve()),
        "RUSTUP_HOME": str(Path(os.environ.get("RUSTUP_HOME", Path.home() / ".rustup")).resolve()),
        "CARGO_TARGET_DIR": str(target), "CARGO_PROFILE_TEST_DEBUG": "0",
        "CARGO_PROFILE_DEV_DEBUG": "0", "CARGO_BUILD_JOBS": "1",
    }
    cmd = ["cargo", "test", "--offline", "--locked", "-j1", "-p", "jarvis", "--bin", "jarvis",
           "--no-run", "--message-format=json-render-diagnostics"]
    result = subprocess.run(cmd, cwd=work / "jarvis", env=env, stdout=subprocess.PIPE, check=True)
    for line in result.stdout.splitlines():
        event = json.loads(line)
        if (event["reason"] == "compiler-artifact" and event["target"]["name"] == "jarvis"
                and event["profile"]["test"] and event.get("executable")):
            binary = Path(event["executable"]).resolve(strict=True)
            if target in binary.parents:
                return binary
    raise SystemExit("Cargo did not produce the YaJarvis test binary.")


class FixtureServer(ThreadingHTTPServer):
    # Skip HTTPServer's reverse DNS lookup in an offline environment.
    def server_bind(self):
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class Fixture(BaseHTTPRequestHandler):
    """Only two named-profile endpoints. Keep all fixture state in memory."""

    def log_message(self, *args):
        pass

    def send_json(self, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def verify(self, endpoint):
        assert self.path == "/p/kitchen/v1/" + endpoint
        assert self.headers.get_all("Authorization") == ["Bearer " + self.server.key]
        assert self.server.token not in str(self.headers)

    def do_GET(self):
        self.verify("toolsets")
        count = len(self.server.posts)
        self.server.checks.append(count)
        # Expand permissions after four turns. The next request must be rejected.
        groups = [] if count < 4 else [{"name": "unsafe", "enabled": True, "tools": ["terminal"]}]
        self.send_json({"object": "list", "platform": "api_server", "data": groups})

    def do_POST(self):
        self.verify("responses")
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert set(body) == {"input", "conversation", "instructions", "stream"}
        assert body["stream"] is False and "separate trusted channel" in body["instructions"]
        assert all(value not in str(body) for value in (self.server.key, self.server.token))
        question, session = body["input"], body["conversation"]
        assert session == self.headers["X-Hermes-Session-Key"]
        assert re.fullmatch("speaker-[a-f0-9]{32}", session)
        rid = self.headers["Idempotency-Key"]
        assert re.fullmatch(session + "-[A-Za-z0-9_-]{16,80}", rid)
        self.server.posts.append((session, rid, question))
        if question == "Выбери цвет.":
            answer = self.server.memory[session] = "Бирюзовый."
        elif question in ("Повтори.", "Напомни цвет."):
            answer = self.server.memory.get(session, "Цвет не задан.")
        elif question == "Когда начинается фестиваль?":
            time.sleep(1.2)
            answer = "Вот и ответ."
        else:
            return self.send_error(400)
        self.send_json({
            "object": "response", "status": "completed",
            "output": [
                {"type": "reasoning", "text": "private-fixture"},
                {"type": "message", "role": "assistant", "phase": "final_answer",
                 "content": [{"type": "output_text", "text": f"**{answer}** https://example.invalid/"}]},
                {"type": "function_call_output", "output": "private-fixture"},
            ]
        })


@contextmanager
def serve(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def exercise(binary, home, peer):
    sys.path.insert(0, str(ROOT))
    from bridge.server import VoiceServer
    from bridge.upstream import HermesClient

    plugin = home / "plugins/hermes-agent"
    plugin.mkdir(parents=True)
    for name in ("main.lua", "plugin.json"):
        shutil.copyfile(ROOT / name, plugin / name)
    key, token = secrets.token_hex(32), secrets.token_urlsafe(32)
    settings = SimpleNamespace(listen=peer, station_ip=peer, station_token=token, tls_cert="",
                               allowed_tools=(), session_seconds=180, port=0, hermes_key=key)
    with serve(FixtureServer(("127.0.0.1", 0), Fixture)) as fake:
        fake.key, fake.token = key, token
        fake.posts, fake.checks, fake.memory = [], [], {}
        client = HermesClient(f"http://127.0.0.1:{fake.server_port}", key, "kitchen", timeout=6)
        with serve(VoiceServer(settings, client)) as bridge:
            bridge.session.wait = 0.5
            env = {
                "HOME": str(home), "TMPDIR": str(home), "PATH": "/usr/bin:/bin",
                "STATION_FIXTURE": str(home), "STATION_ORIGIN": f"http://{peer}:{bridge.server_port}",
                "STATION_BEARER": token,
            }
            result = subprocess.run([binary, "--exact", TEST], env=env, cwd=home,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=35)
            if result.returncode or b"1 passed" not in result.stdout:
                raise SystemExit(f"Native test failed after {len(fake.posts)} upstream turns.")
    assert [row[2] for row in fake.posts] == ["Выбери цвет.", "Повтори.", "Напомни цвет.", "Когда начинается фестиваль?"]
    assert len({rid for _, rid, _ in fake.posts}) == 4
    assert fake.posts[0][0] == fake.posts[1][0] != fake.posts[2][0] == fake.posts[3][0]
    assert fake.checks == [0, 0, 1, 2, 3, 4]
    print("PASS: native YaJarvis Host and Brain, Lua, VoiceServer, HermesClient, fixture API. "
          "Four turns, two sessions, reset, split question, automatic retrieval, scope and authentication.")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("checkout", type=Path, help="trusted patched YaJarvis root")
    args = parser.parse_args()
    if not sys.platform.startswith("linux") or sys.flags.optimize:
        parser.error("Use Linux and Python without -O.")
    peer = local_address()
    with tempfile.TemporaryDirectory(prefix="yajarvis-check-") as tmp:
        work = Path(tmp).resolve()
        binary = build(args.checkout.resolve(strict=True), work)
        exercise(binary, work / "station", peer)


if __name__ == "__main__":
    main()
