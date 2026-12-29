"""Small, single-station HTTP interface. No general proxy or arbitrary paths."""

import hmac
import json
import ssl
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .session import ID, Conversation
from .upstream import UpstreamError


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def from_https_proxy(headers, origin):
    """Only a local reverse proxy forwards to the VPS listener.

    Host and scheme detect proxy mistakes. Authorization is still mandatory
    for all voice traffic; forwarded client IPs are never authentication.
    """
    if not origin:
        return True
    host = origin[len("https://"):]
    authorities = {host} if ":" in host else {host, host + ":443"}
    hosts = headers.get_all("Host", [])
    return (len(hosts) == 1 and hosts[0].lower() in authorities
            and headers.get_all("X-Forwarded-Proto", []) == ["https"])


class Handler(BaseHTTPRequestHandler):
    server_version = "VoiceBridge"
    sys_version = ""

    def log_message(self, *args):
        # No paths, names, headers, transcripts or query parameters in logs.
        pass

    def _send(self, code, data):
        self.close_connection = True
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def send_error(self, code, *args, **kwargs):
        self._send(code, {"error": "invalid_request"})

    def do_POST(self):
        headers = self.headers
        if not from_https_proxy(headers, self.server.public_url):
            return self.send_error(400)
        if not self.server.public_url and not self.server.admit():
            return self._send(429, {"error": "rate"})
        auth = headers.get_all("Authorization", [])
        if len(auth) != 1 or not hmac.compare_digest(
                auth[0].encode("utf-8"), self.server.authorization):
            return self._send(401, {"error": "token"})
        # On a public origin, unauthenticated traffic must not consume
        # the speaker's budget of authenticated requests.
        if self.server.public_url and not self.server.admit():
            return self._send(429, {"error": "rate"})
        if (self.path not in {"/v1/check", "/v1/reset", "/v1/turn", "/v1/result"}
                or "Origin" in headers or "Transfer-Encoding" in headers or "Content-Encoding" in headers
                or headers.get_content_type() != "application/json"):
            return self.send_error(400)
        lengths = headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
            return self.send_error(411)
        if len(lengths[0]) > 5 or int(lengths[0]) > 24576:
            return self.send_error(413)
        try:
            raw = self.rfile.read(int(lengths[0]))
            if len(raw) != int(lengths[0]):
                raise ValueError
            data = json.loads(raw.decode() or "{}", object_pairs_hook=unique_keys)
            fields = {"text", "request_id"} if self.path == "/v1/turn" else set()
            if self.path == "/v1/result" and data:
                fields = {"request_id"}
                if (type(data) is not dict or not isinstance(data.get("request_id"), str)
                        or not ID.fullmatch(data["request_id"])):
                    raise ValueError
            if type(data) is not dict or set(data) != fields:
                raise ValueError
        except (ValueError, RecursionError, OSError):
            return self.send_error(400)

        session = self.server.session
        if self.path == "/v1/turn":
            return self._send(*session.turn(data["text"], data["request_id"]))
        if self.path == "/v1/result":
            return self._send(*session.result(request_id=data.get("request_id")))
        if self.path == "/v1/reset":
            return self._send(*session.reset())
        try:
            if session.disallowed():
                return self._send(403, {"error": "scope"})
        except UpstreamError:
            return self._send(503, {"error": "unavailable"})
        self._send(200, {"status": "ok"})


class VoiceServer(ThreadingHTTPServer):
    """Only the configured peer is admitted, even for TLS setup."""

    daemon_threads = True
    request_queue_size = 8

    def __init__(self, settings, client):
        self.public_url = getattr(settings, "public_url", "")
        if self.public_url and (settings.listen != "127.0.0.1" or settings.station_ip != "127.0.0.1"):
            raise ValueError("Proxy mode is restricted to loopback")
        self.station_ip = settings.station_ip
        self.authorization = ("Bearer " + settings.station_token).encode()
        self.session = Conversation(client, settings)
        self.recent = deque()
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(8)
        self.tls = None
        if settings.tls_cert:
            self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
            self.tls.load_cert_chain(settings.tls_cert, settings.tls_key)
        super().__init__((settings.listen, settings.port), Handler)

    def server_bind(self):
        # HTTPServer's default reverse lookup can stall offline hosts.
        from socketserver import TCPServer
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def admit(self):
        with self.lock:
            now = time.monotonic()
            while self.recent and self.recent[0] <= now - 60:
                self.recent.popleft()
            if len(self.recent) >= 36:
                return False
            self.recent.append(now)
            return True

    def verify_request(self, request, client_address):
        return client_address[0] == self.station_ip

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            request.settimeout(6)
            if self.tls:
                request = self.tls.wrap_socket(request, server_side=True)
            super().process_request_thread(request, client_address)
        except OSError:
            self.shutdown_request(request)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Do not expose request data in a traceback.
        pass
