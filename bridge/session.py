"""One short-lived, serialized voice session per bridge. Hermes may separately persist agent turns."""

import hashlib
import re
import threading
import time
import unicodedata
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Optional

from .intent import is_continuation, question_type, status_only
from .upstream import UpstreamError

HTTP_CODES = {"auth": 502, "unavailable": 503, "timeout": 504, "invalid_response": 502, "scope": 403, "attention": 428}
ID = re.compile(r"[A-Za-z0-9_-]{16,80}")


def speakable(text, secrets=()):
    """Presentation hygiene only. The upstream profile must be safe for the room."""
    if not isinstance(text, str) or not text or len(text) > 65536:
        return ""
    if any(s and s in text for s in secrets):
        return ""
    if re.search(r"<(?:think|analysis|reasoning)\b|(?:^|\s)Bearer\s+\S+|-----BEGIN .*KEY-----", text, re.I):
        return ""
    text = re.sub(r"~~~.*?(?:~~~|\Z)|\x60\x60\x60.*?(?:\x60\x60\x60|\Z)", " ", text, flags=re.S)
    text = re.sub(r"!?\[([^\]\n]{1,300})\]\([^)\n]*\)", r"\1", text)
    text = re.sub(r"(?i)(?:https?://|www\.|mailto:|tg://)\S+|(?<!\S)\S+@\S+", " ", text)
    text = re.sub(r"<[^>\n]{1,256}>|[*#_\x60~|]", " ", text)
    text = "".join(" " if unicodedata.category(c) in {"Cf", "Cc", "Cs", "So"} else c for c in text)
    text = re.sub(r" +([.,!?…])", r"\1", " ".join(text.split()))
    if len(text) > 1200:
        short = text[:1199]
        boundary = max(short.rfind(mark) for mark in (". ", "? ", "! "))
        text = short[:boundary+1] if boundary > 600 else short.rsplit(" ", 1)[0] + "…"
    return text


@dataclass
class Ticket:
    request_id: str
    fingerprint: bytes = field(repr=False)
    generation: str
    ready: threading.Event = field(default_factory=threading.Event)
    text: str = field(default="", repr=False)
    error: Optional[str] = None
    continuation: Optional[re.Pattern] = field(default=None, repr=False)
    returned: bool = False
    last_pending: Optional[float] = None


class Conversation:
    """Bound admission and retries, with explicit result retrieval for slow answers."""

    def __init__(self, client, settings, wait=7.5, clock=time.monotonic):
        self.client = client
        self.settings = settings
        self.wait = wait
        self.clock = clock
        self.lock = threading.Condition()
        self.running = False
        self.recent = OrderedDict()
        self._clear()

    def _clear(self):
        self.generation = "speaker-" + uuid.uuid4().hex
        self.last = None
        self.expiry = self.clock() + self.settings.session_seconds

    def _expire(self):
        if not self.running and self.clock() >= self.expiry:
            self._clear()

    def reset(self):
        with self.lock:
            # In-flight work cannot be cancelled here. Its eventual answer is discarded.
            self._clear()
            self.lock.notify_all()
        return 200, {"status": "ok"}

    def disallowed(self):
        inventory = getattr(self.client, "advertised_tools", self.client.check)
        return sorted(set(inventory()) - set(self.settings.allowed_tools))

    def _work(self, ticket, text):
        error, reply = None, ""
        try:
            if self.disallowed():
                error = "scope"
            else:
                with self.lock:
                    current = self.last is ticket
                if current:
                    raw = self.client.ask(text, ticket.generation, ticket.generation + "-" + ticket.request_id)
                    reply = speakable(raw, (self.settings.station_token, self.settings.hermes_key,
                                            ticket.generation, ticket.request_id))
                    if not reply:
                        error = "invalid_response"
        except UpstreamError as exc:
            error = exc.code if exc.code in HTTP_CODES else "unavailable"
        except Exception:
            error = "unavailable"
        finally:
            with self.lock:
                if self.last is ticket:
                    ticket.text, ticket.error = reply, error
                    self.expiry = self.clock() + self.settings.session_seconds
                self.running = False
                ticket.ready.set()
                self.lock.notify_all()

    def result(self, expected=None, *, request_id=None):
        """Long-poll only a specific ticket. Legacy empty-body checks stay immediate."""
        with self.lock:
            self._expire()
            ticket = self.last
            if (not ticket or (expected is not None and expected is not ticket)
                    or (request_id is not None and request_id != ticket.request_id)):
                return 200, {"status": "empty"}
            if expected is not None or request_id is not None:
                # Release the lock while waiting. Reset wakes all callers but
                # cannot make the old worker safe to run a second time.
                self.lock.wait_for(lambda: ticket.ready.is_set() or self.last is not ticket,
                                   timeout=self.wait)
                self._expire()
                if self.last is not ticket:
                    return 200, {"status": "empty"}
            if not ticket.ready.is_set():
                ticket.last_pending = self.clock()
                return 202, {"status": "pending", "request_id": ticket.request_id}
            ticket.returned = True
            if ticket.error:
                return HTTP_CODES[ticket.error], {"error": ticket.error}
            return 200, {"status": "done", "text": ticket.text}

    def _track(self, request_id, ticket, fingerprint):
        # Bind retries of a continuation to the original request, never to a
        # subsequent answer. Only identifiers and digests survive ticket expiry.
        self.recent[request_id] = (ticket.request_id, fingerprint)
        self.recent.move_to_end(ticket.request_id)
        if len(self.recent) > 256:
            self.recent.popitem(last=False)

    def _same_question(self, ticket, text, fingerprint):
        if ticket.returned:
            return False
        if fingerprint == ticket.fingerprint:
            return True
        # Plugin calls are serialized. A second fragment may reach us just
        # after the first 202, even if Hermes has since finished.
        if not self.running and (ticket.last_pending is None or self.clock() - ticket.last_pending > 2.5):
            return False
        return is_continuation(ticket.continuation, text)

    def turn(self, text, request_id):
        if (not isinstance(text, str) or not isinstance(request_id, str) or not ID.fullmatch(request_id)
                or not text.strip() or "\x00" in text or any(0xD800 <= ord(c) <= 0xDFFF for c in text)
                or len(text.encode("utf-8")) > 4096):
            return 400, {"error": "invalid_request"}
        fingerprint = hashlib.sha256(text.encode("utf-8")).digest()
        with self.lock:
            self._expire()
            ticket = self.last
            prior = self.recent.get(request_id)
            if prior:
                if not ticket or prior[0] != ticket.request_id:
                    return 409, {"error": "busy"}
                if fingerprint != prior[1]:
                    return 409, {"error": "conflict"}
            elif status_only(text) or (ticket and self._same_question(ticket, text, fingerprint)):
                if not ticket:
                    return 200, {"status": "empty"}
                self._track(request_id, ticket, fingerprint)
            elif self.running:
                return 409, {"error": "busy"}
            else:
                ticket = Ticket(request_id, fingerprint, self.generation, continuation=question_type(text))
                self._track(request_id, ticket, fingerprint)
                self.running, self.last = True, ticket
                try:
                    threading.Thread(target=self._work, args=(ticket, text), daemon=True).start()
                except RuntimeError:
                    self.running, ticket.error = False, "unavailable"
                    ticket.ready.set()
        return self.result(ticket)
