"""Optional Hermes 1.1.1 adapter check. Run via check_hermes.sh only.

Use trusted Hermes sources and dependencies. Python audit hooks guard against
accidental I/O during this test and are not a sandbox for untrusted code.
"""

import asyncio
import contextlib
import http.client
import json
import mimetypes
import os
from pathlib import Path
import secrets
import sys
import threading
from types import SimpleNamespace
from typing import NamedTuple
from unittest.mock import patch


def isolate():
    home = Path.cwd()
    root = home / ".hermes"
    if not (len(sys.argv) == 3 and sys.flags.isolated and sys.flags.no_site
            and sys.flags.dont_write_bytecode and not sys.flags.optimize
            and os.environ.get("YAJARVIS_FIXTURE") == "1"
            and os.environ.get("HERMES_DISABLE_LAZY_INSTALLS") == "1"
            and os.environ.get("HOME") == str(home)
            and os.environ.get("HERMES_HOME") == str(root)
            and home.parent == Path("/tmp").resolve()
            and home.name.startswith("yajarvis-hermes.") and not any(home.iterdir())):
        raise SystemExit("Run this check with sh scripts/check_hermes.sh and two absolute paths.")

    code, venv = [Path(arg).resolve(strict=True) for arg in sys.argv[1:]]
    project = Path(__file__).resolve().parents[1]
    packages = venv / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
    if not packages.is_dir() or not Path(sys.executable).samefile(venv / "bin/python"):
        raise SystemExit("Expected an existing Hermes virtual environment with its dependencies.")
    sys.path[:0] = [str(project), str(code), str(packages)]
    mimetypes.knownfiles = []  # aiohttp only needs the built-in table.
    root.mkdir(mode=0o700)  # Exclusive creation before any Hermes import.
    allowed = set()
    libraries = (code, project / "bridge", packages.resolve(),
                 Path(asyncio.__file__).resolve().parents[1], Path("/usr/share/zoneinfo"))

    def audit(event, args):
        if event in ("socket.connect", "socket.sendto") and args[1] not in allowed:
            raise PermissionError("Only the test server is allowed")
        if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
            raise PermissionError("No DNS")
        if event in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.exec"):
            raise PermissionError("No child processes")
        pairs = ("os.rename", "os.symlink", "os.link")
        if event in pairs or event in ("open", "sqlite3.connect", "os.mkdir", "os.remove",
                                       "os.rmdir", "os.chmod", "os.truncate"):
            for arg in args[:2 if event in pairs else 1]:
                if isinstance(arg, int) or arg in (":memory:", os.devnull):
                    continue
                path = Path(os.fsdecode(arg)).resolve()
                if home == path or home in path.parents:
                    continue
                if event != "open" or args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
                    raise PermissionError("No writes outside the fixture")
                if str(path) in ("/System/Library/CoreServices/SystemVersion.plist", "/proc/version",
                                 "/usr/lib/os-release", "/etc/os-release"):
                    continue
                if (path.name.startswith(".env") or ".git" in path.parts
                        or not any(base in path.parents for base in libraries)):
                    raise PermissionError("No external configuration")

    sys.addaudithook(audit)
    return root, allowed


def fixtures(root):
    config = {
        "model": {"default": "stub", "provider": "custom",
                  "base_url": "http://127.0.0.1:1/v1", "api_key": secrets.token_hex()},
        "memory": {"memory_enabled": True, "user_profile_enabled": False},
    }
    keys, markers = {}, {}
    for name in ("default", "speaker", "catalog"):
        folder = root if name == "default" else root / "profiles" / name
        (folder / "memories").mkdir(parents=True)
        keys[name] = secrets.token_hex()
        markers[folder] = "Fixture color " + secrets.token_hex(8)
        tools = ["web", "no_mcp"] if name == "catalog" else ["no_mcp"]
        with (folder / "config.yaml").open("x") as f:
            json.dump({**config, "platform_toolsets": {"api_server": tools}}, f)
        with (folder / ".env").open("x") as f:
            f.write("API_SERVER_KEY=" + keys[name] + "\n")
        with (folder / "memories" / "MEMORY.md").open("x") as f:
            f.write(markers[folder] + "\n")
    return keys, markers


class Turn(NamedTuple):
    session: str
    question: str
    history: list
    memory_sources: list
    has_tools: bool


VOICE_QUESTIONS = ("Назови цвет из памяти.", "Повтори свой ответ.", "Мы уже говорили?")


def check_voice(allowed, client, key, marker):
    """Send the station's wire format through an actual bridge on a second loopback port."""
    from bridge.server import VoiceServer

    token = secrets.token_urlsafe(32)
    settings = SimpleNamespace(
        listen="127.0.0.1", station_ip="127.0.0.1", port=0, tls_cert="",
        session_seconds=180, allowed_tools=(), station_token=token, hermes_key=key)
    with VoiceServer(settings, client) as bridge:
        def post(route, **data):
            conn = http.client.HTTPConnection(*bridge.server_address, timeout=16)
            try:
                conn.request("POST", "/v1/" + route, json.dumps(data, ensure_ascii=False).encode(),
                             {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
                response = conn.getresponse()
                assert response.status == 200, "Voice bridge request failed"
                return json.loads(response.read())
            finally:
                conn.close()

        def turn(question):
            return post("turn", text=question, request_id=secrets.token_urlsafe(24))

        worker = threading.Thread(target=bridge.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        allowed.add(bridge.server_address)
        try:
            assert post("check") == {"status": "ok"}, "Voice profile scope mismatch"
            for question in VOICE_QUESTIONS[:2]:
                assert turn(question) == {"status": "done", "text": marker}, "Wrong spoken memory"
            assert post("result") == {"status": "done", "text": marker}, "Lost answer"
            assert post("reset") == {"status": "ok"}, "Reset failed"
            assert post("result") == {"status": "empty"}, "Reset retained a prior result"
            assert turn(VOICE_QUESTIONS[2]) == {"status": "done", "text": "Нет."}, "Stale dialogue"
        finally:
            allowed.discard(bridge.server_address)
            bridge.shutdown()
            worker.join()


async def check(root, allowed, keys, markers):
    from aiohttp import web
    from aiohttp.test_utils import TestServer
    from agent.secret_scope import set_multiplex_active
    from bridge.upstream import HermesClient, UpstreamError
    from gateway.config import GatewayConfig, PlatformConfig
    from gateway.platforms.api_server import APIServerAdapter
    from hermes_cli import __version__
    from hermes_constants import get_hermes_home
    from run_agent import AIAgent

    assert Path(get_hermes_home()) == root, "Unexpected profile root"
    questions = ["Pick a color", "Repeat the color"]
    answers = ["Teal.", "Teal again."]
    turns = []

    def offline_turn(agent, user_message, conversation_history, **kwargs):
        prompt = agent._build_system_prompt()
        origins = [folder for folder, marker in markers.items() if marker in prompt]
        history = [(m["role"], m["content"]) for m in conversation_history]
        if user_message == VOICE_QUESTIONS[0]:
            reply = markers[origins[0]] if len(origins) == 1 else "Unknown."
        elif user_message == VOICE_QUESTIONS[1]:
            # Only Hermes history can supply this answer: the station sends one utterance.
            reply = history[-1][1] if history else "Unknown."
        elif user_message == VOICE_QUESTIONS[2]:
            reply = "Да." if history else "Нет."
        else:
            reply = answers[len(turns)]
        turns.append(Turn(agent.session_id, user_message, history, origins,
                          bool(agent.tools or agent.valid_tool_names)))
        transcript = list(conversation_history) + [
            {"role": "user", "content": user_message}, {"role": "assistant", "content": reply}]
        return {"final_response": reply, "messages": transcript, "api_calls": 1,
                "completed": True, "failed": False}

    adapter = APIServerAdapter(PlatformConfig(enabled=True, extra={"key": keys["default"]}))
    # The middleware needs the multiplex flag. No gateway or platform is started.
    adapter.gateway_runner = SimpleNamespace(config=GatewayConfig(multiplex_profiles=True))
    app = web.Application(middlewares=[adapter._make_profile_prefix_middleware()])
    app["api_server_adapter"] = adapter
    for prefix in ("", "/p/{profile}"):
        app.router.add_get(prefix + "/v1/toolsets", adapter._handle_toolsets)
        app.router.add_post(prefix + "/v1/responses", adapter._handle_responses)

    async with TestServer(app, host="127.0.0.1") as server:
        allowed.add(("127.0.0.1", server.port))
        origin = f"http://127.0.0.1:{server.port}"
        set_multiplex_active(True)
        try:
            wrong = HermesClient(origin, keys["default"], "speaker")
            try:
                await asyncio.to_thread(wrong.check)
            except UpstreamError as exc:
                assert exc.code == "auth", "Unexpected cross-profile failure"
            else:
                raise AssertionError("The named profile accepted the default key")
            catalog = HermesClient(origin, keys["catalog"], "catalog")
            tools = await asyncio.to_thread(catalog.check)
            assert "web_search" in tools and "terminal" not in tools, "Unexpected tool inventory"
            sessions = set()
            with patch.object(AIAgent, "run_conversation", offline_turn):
                for name in ("default", "speaker"):
                    client = HermesClient(origin, keys[name], name)
                    expected = root if name == "default" else root / "profiles" / name
                    assert await asyncio.to_thread(client.check) == [], "Unexpected visible tools"
                    turns.clear()
                    for i, question in enumerate(questions):
                        # Reuse the same conversation and turn IDs across profiles on purpose.
                        reply = await asyncio.to_thread(client.ask, question, "voice:room", f"turn-{i}")
                        assert reply == answers[i], "Unexpected spoken answer"
                    assert len(turns) == 2 and turns[0].session == turns[1].session, "Session changed"
                    sessions.add(turns[0].session)
                    assert [row.question for row in turns] == questions, "Unexpected input"
                    assert not turns[0].history and turns[1].history == [
                        ("user", questions[0]), ("assistant", answers[0])], "Unexpected history"
                    assert all(row.memory_sources == [expected] for row in turns), "Unexpected prompt memory"
                    assert not any(row.has_tools for row in turns), "Unexpected agent tools"
                turns.clear()
                speaker = root / "profiles" / "speaker"
                client = HermesClient(origin, keys["speaker"], "speaker")
                await asyncio.to_thread(check_voice, allowed, client, keys["speaker"], markers[speaker])
                assert tuple(row.question for row in turns) == VOICE_QUESTIONS, "Unexpected voice input"
                first, second, fresh = turns
                assert first.session == second.session != fresh.session, "Voice session not rotated"
                assert not sessions.intersection({first.session, fresh.session}), "Reused another dialogue"
                assert not first.history and not fresh.history, "Voice history leaked across sessions"
                assert second.history == [("user", first.question), ("assistant", markers[speaker])]
                assert all(row.memory_sources == [speaker] and not row.has_tools for row in turns)
            assert len(sessions) == 2, "Profiles shared a session"
        finally:
            set_multiplex_active(False)
            allowed.clear()
    return __version__


if __name__ == "__main__":
    try:
        home, peers = isolate()
        # Suppress gateway logs (including the deliberate 401) and never echo raw errors.
        with open(os.devnull, "w") as sink, contextlib.redirect_stderr(sink), contextlib.redirect_stdout(sink):
            version = asyncio.run(check(home, peers, *fixtures(home)))
    except Exception as exc:
        raise SystemExit(f"FAIL: Hermes adapter integration ({type(exc).__name__}). "
                         "Check the source, venv dependencies and Hermes version.") from None
    print(f"PASS: Hermes {version} adapter, authentication, toolsets, two-turn profiles, "
          "VoiceServer memory isolation and reset.")
