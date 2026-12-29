"""One isolated Hermes Python process per turn. No gateway or persistent chat."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
from typing import Optional

from .upstream import _INSTRUCTIONS, _PROFILE, _RESERVED, _token, TURN_TIMEOUT, UpstreamError


class LocalClient:
    """Use the profile's text model, without a tool executor or agent session."""

    def __init__(self, profile: str, home: Path, python: Path, source: Optional[Path]):
        if not isinstance(profile, str) or not _PROFILE.fullmatch(profile) or profile in _RESERVED:
            raise UpstreamError("scope")
        self._profile = profile
        self._home = Path(home).absolute()
        # Resolving the executable symlink would bypass the selected venv.
        self._python = Path(python).absolute()
        self._source = str(Path(source).absolute()) if source is not None else None
        self._lock = threading.Lock()
        self._session = None
        self._history = []

    def _run(self, turn=None):
        data = {"home": str(self._home), "profile": self._profile, "source": self._source,
                "instructions": _INSTRUCTIONS, "turn": turn, "timeout": TURN_TIMEOUT - 15}
        command = [str(self._python), "-I", "-S", "-B", str(Path(__file__).with_name("worker.py").absolute())]
        try:
            with tempfile.TemporaryDirectory(prefix="hermes-voice-") as tmp:
                env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
                env.update(HOME=tmp, USERPROFILE=tmp, TMPDIR=tmp, TEMP=tmp, TMP=tmp,
                           APPDATA=tmp, LOCALAPPDATA=tmp, HERMES_SAFE_MODE="1",
                           HERMES_INSTALL_STATE_DIR=tmp, HERMES_DISABLE_LAZY_INSTALLS="1")
                process = subprocess.run(
                    command, input=json.dumps(data).encode("ascii"), stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, cwd=tmp, env=env, timeout=TURN_TIMEOUT if turn else 25,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if process.returncode or len(process.stdout) > 1024 * 1024:
                raise UpstreamError("unavailable")
            result = json.loads(process.stdout.decode("utf-8"))
            if not isinstance(result, dict):
                raise UpstreamError("invalid_response")
            if "error" in result:
                code = result["error"]
                if code not in ("auth", "timeout", "scope", "invalid_response"):
                    code = "unavailable"
                raise UpstreamError(code)
            if result.get("tools") != []:
                raise UpstreamError("scope")
            return result.get("text")
        except (subprocess.TimeoutExpired, TimeoutError):
            error = "timeout"
        except (OSError, ValueError, RecursionError):
            error = "unavailable"
        raise UpstreamError(error)

    def check(self):
        """Build the actual provider client without making an inference request."""
        self._run()
        return []

    def advertised_tools(self):
        # The worker has no tool dispatcher and validates every response.
        # Avoid starting Hermes twice on every turn after startup preflight.
        return ()

    def ask(self, text: str, session_key: str, request_id: str) -> str:
        if (not isinstance(text, str) or not text.strip() or "\x00" in text
                or any(0xD800 <= ord(c) <= 0xDFFF for c in text) or len(text.encode()) > 4096
                or not _token(session_key, 256) or not _token(request_id, 255)):
            raise UpstreamError("invalid_response")
        with self._lock:
            # Conversation rotates this key after reset or idle expiry. Never
            # retrieve an older generation, even if an earlier key is reused.
            if self._session != session_key:
                self._session, self._history = session_key, []
            prompt = self._history + [{"role": "user", "content": text}]
            answer = self._run(prompt)
            if (not isinstance(answer, str) or not answer.strip() or len(answer) > 65536
                    or any(0xD800 <= ord(c) <= 0xDFFF for c in answer)):
                raise UpstreamError("invalid_response")
            self._history = (prompt + [{"role": "assistant", "content": answer[:1200]}])[-8:]
            return answer
