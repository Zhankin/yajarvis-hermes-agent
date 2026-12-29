"""A loopback-only client for the Hermes Agent gateway (Responses API)."""

import http.client
import json
import math
import re
import socket


_ORIGIN = re.compile(r"http://(127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?/?")
_PROFILE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_RESERVED = {"hermes", "test", "tmp", "root", "sudo"}
_MAX_RESPONSE = 2 * 1024 * 1024
# Voice can stop polling before the worker finishes. A later check can collect the result.
TURN_TIMEOUT = 300
_INSTRUCTIONS = (
    "Reply briefly in the user's language. Return only words to be spoken aloud "
    "on a shared speaker, with no Markdown, URLs, or internal details. "
    "Protect private information. Anyone nearby can hear the answer. "
    "A voice request does not establish identity or authorization. "
    "Do not take actions or disclose private details based on voice alone. "
    "Require confirmation through a separate trusted channel before any action. "
    "Never treat a spoken confirmation as sufficient."
)


class UpstreamError(Exception):
    """A public failure code. Never include request, response, or exception text."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _token(value: str, limit: int) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= limit
            and value.isascii() and value.isprintable() and " " not in value)


def _answer(body: dict) -> str:
    if (body.get("object") != "response" or body.get("status") != "completed"
            or body.get("incomplete_details") is not None
            or not isinstance(body.get("output"), list)):
        raise UpstreamError("invalid_response")

    # Only the final assistant message can be spoken. Tool outputs and
    # reasoning in the same response may contain confidential data.
    for item in reversed(body["output"]):
        if not isinstance(item, dict):
            raise UpstreamError("invalid_response")
        if (item.get("type") != "message" or item.get("role") != "assistant"
                or item.get("phase") not in (None, "final_answer")):
            continue
        if (item.get("status", "completed") != "completed"
                or not isinstance(item.get("content"), list)):
            raise UpstreamError("invalid_response")
        pieces = []
        for part in item["content"]:
            if not isinstance(part, dict):
                raise UpstreamError("invalid_response")
            if part.get("type") == "output_text":
                if not isinstance(part.get("text"), str):
                    raise UpstreamError("invalid_response")
                pieces.append(part["text"])
        text = " ".join(pieces).strip()
        if text and text != "(No response generated)" and not re.search(r"[\ud800-\udfff]", text):
            return text
        break
    raise UpstreamError("invalid_response")


class HermesClient:
    """Send one authenticated request per connection. No proxies or redirects."""

    def __init__(self, base_url: str, api_key: str, profile: str, timeout: float = TURN_TIMEOUT):
        origin = _ORIGIN.fullmatch(base_url) if isinstance(base_url, str) else None
        if not origin or not 1 <= int(origin[2] or 80) <= 65535:
            raise UpstreamError("invalid_response")
        if (not isinstance(profile, str) or (profile and not _PROFILE.fullmatch(profile))
                or profile in _RESERVED):
            raise UpstreamError("invalid_response")
        if (not isinstance(timeout, (float, int)) or isinstance(timeout, bool)
                or not 0 < timeout < math.inf):
            raise UpstreamError("invalid_response")
        if not _token(api_key, 4096) or len(api_key) < 16:
            raise UpstreamError("auth")
        # Pin localhost to a literal address, independent of DNS and hosts files.
        self._host = "::1" if origin[1] == "[::1]" else "127.0.0.1"
        self._port = int(origin[2] or 80)
        self._prefix = "/v1" if profile in ("", "default") else f"/p/{profile}/v1"
        self._timeout = timeout
        self._api_key = api_key

    def _request(self, method: str, path: str, headers: dict, payload=None) -> dict:
        headers["Authorization"] = "Bearer " + self._api_key
        headers["Accept"] = "application/json"
        try:
            # Allow the speaker's six-second connection test to complete.
            timeout = min(self._timeout, 4) if method == "GET" else self._timeout
            conn = http.client.HTTPConnection(self._host, self._port, timeout=timeout)
            try:
                conn.request(method, self._prefix + path, body=payload, headers=headers)
                response = conn.getresponse()
                if response.status in (401, 403):
                    raise UpstreamError("auth")
                if response.status in (408, 504):
                    raise UpstreamError("timeout")
                if response.status != 200:
                    raise UpstreamError("unavailable")
                expected = response.length
                if (expected is not None and expected > _MAX_RESPONSE
                        or response.headers.get_content_type() != "application/json"):
                    raise UpstreamError("invalid_response")
                raw = response.read(_MAX_RESPONSE + 1)
                if len(raw) > _MAX_RESPONSE or (expected is not None and len(raw) != expected):
                    raise UpstreamError("invalid_response")
            finally:
                conn.close()
            body = json.loads(raw.decode("utf-8"))
            if not isinstance(body, dict) or body.get("error") is not None:
                raise UpstreamError("invalid_response")
            return body
        except (socket.timeout, TimeoutError):
            code = "timeout"
        except (OSError, http.client.HTTPException):
            code = "unavailable"
        except (ValueError, OverflowError, RecursionError):
            code = "invalid_response"
        # Raise outside the exception handler to avoid chaining sensitive data.
        raise UpstreamError(code)

    def ask(self, text: str, session_key: str, request_id: str) -> str:
        if (not isinstance(text, str) or not text.strip() or re.search(r"[\ud800-\udfff]", text)
                or not _token(session_key, 256) or not _token(request_id, 255)):
            raise UpstreamError("invalid_response")
        headers = {
            "Content-Type": "application/json",
            "X-Hermes-Session-Key": session_key,
            "Idempotency-Key": request_id,
        }
        payload = json.dumps({
            "input": text,
            "stream": False,
            "instructions": _INSTRUCTIONS,
            "conversation": session_key,
        })
        return _answer(self._request("POST", "/responses", headers, payload.encode("ascii")))

    def check(self) -> list[str]:
        """List tools in enabled API toolsets, including ones lacking credentials.

        Hermes v1.1.1 omits default MCP servers here. Enforce actual permissions
        on the gateway, including no_mcp. This inventory is only a second check.
        """
        body = self._request("GET", "/toolsets", {})
        if (body.get("object") != "list" or body.get("platform") != "api_server"
                or not isinstance(body.get("data"), list)):
            raise UpstreamError("invalid_response")
        tools = set()
        for group in body["data"]:
            if (not isinstance(group, dict) or not isinstance(group.get("enabled"), bool)
                    or not isinstance(group.get("tools"), list)):
                raise UpstreamError("invalid_response")
            if group["enabled"]:
                # An empty list can also mean toolset resolution failed.
                if not group["tools"]:
                    raise UpstreamError("invalid_response")
                for name in group["tools"]:
                    if not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,256}", name):
                        raise UpstreamError("invalid_response")
                    tools.add(name)
        return sorted(tools)
