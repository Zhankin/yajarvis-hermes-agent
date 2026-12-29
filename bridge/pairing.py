"""One visit to the installer's temporary pairing listener.

A 30-bit route encodes the RFC 1918 address and one of 32 ports. The second
half is a random, short-lived capability. It is never a permanent password.
In proxy mode all twelve symbols are random, and only a local HTTPS proxy
can reach the listener. No pairing route exists on the normal speech server.
"""

import hmac
import ipaddress
import json
import secrets
import time
from http.server import HTTPServer
from socketserver import TCPServer

from .config import PRIVATE, private_address
from .server import Handler, from_https_proxy, unique_keys

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
PORTS = range(8787, 8819)
TTL = 180
LIMIT = 5


def route(ip, port):
    if port not in PORTS or not private_address(ip):
        raise ValueError("Expected private LAN address and setup port")
    address = ipaddress.IPv4Address(ip)
    value = (port - PORTS.start) << 25
    for network in PRIVATE:
        if address in network:
            value += int(address) - int(network.network_address)
            return "".join(
                ALPHABET[(value >> shift) & 31] for shift in range(25, -1, -5)
            )
        value += network.num_addresses
    raise ValueError("Invalid address")


def display_code(code):
    return "-".join(code[i : i + 4] for i in range(0, 12, 4))


class Pairing:
    def __init__(self, ip, port, clock=time.monotonic, public_url=""):
        self.clock = clock
        self.deadline = clock() + TTL
        self.public_url = public_url
        if public_url:
            from .remote import normalize_origin

            if (
                ip != "127.0.0.1"
                or normalize_origin(public_url) != public_url
                or port not in PORTS
            ):
                raise ValueError("Invalid VPS listener")
        prefix = "" if public_url else route(ip, port)
        self.code = prefix + "".join(
            secrets.choice(ALPHABET) for _ in range(12 - len(prefix))
        )
        self.token = secrets.token_urlsafe(32)
        self.peer = None
        self.verified = False
        self.on_verified = None
        self.attempts = 0

    @property
    def expired(self):
        return self.clock() >= self.deadline

    def respond(self, peer, path, data, auth):
        if self.expired:
            return 410, {"error": "expired"}
        if not (peer == "127.0.0.1" if self.public_url else private_address(peer)):
            return 403, {"error": "lan"}
        if self.verified:
            return 409, {"error": "claimed"}
        if path == "/v1/check":
            if (
                not self.peer
                or peer != self.peer
                or data != {}
                or len(auth) != 1
                or not hmac.compare_digest(
                    auth[0].encode(), ("Bearer " + self.token).encode()
                )
            ):
                return 401, {"error": "token"}
            if self.on_verified is not None:
                try:
                    self.on_verified(peer, self.token)
                except (ValueError, OSError):
                    self.deadline = self.clock()
                    return 503, {"error": "save"}
            self.verified = True
            return 200, {"status": "ok"}
        if (
            path != "/v1/pair"
            or auth
            or type(data) is not dict
            or set(data) != {"code"}
            or type(data["code"]) is not str
        ):
            return 400, {"error": "invalid_request"}
        if self.peer:
            return 409, {"error": "claimed"}
        if self.attempts >= LIMIT:
            return 429, {"error": "rate"}
        if not hmac.compare_digest(self.code.encode(), data["code"].encode()):
            self.attempts += 1
            return (429 if self.attempts == LIMIT else 403), {"error": "pair"}
        self.peer = peer
        self.deadline = self.clock() + 15
        return 200, {"status": "paired", "station_token": self.token}


class PairHandler(Handler):
    def do_POST(self):
        h = self.headers
        if not from_https_proxy(h, self.server.pairing.public_url):
            return self.send_error(400)
        lengths = h.get_all("Content-Length", [])
        if (
            len(lengths) != 1
            or not lengths[0].isascii()
            or not lengths[0].isdigit()
            or len(lengths[0]) > 3
            or int(lengths[0]) > 256
            or any(
                k in h
                for k in ("Origin", "Transfer-Encoding", "Content-Encoding", "Expect")
            )
            or h.get_content_type() != "application/json"
        ):
            return self.send_error(400)
        try:
            raw = self.rfile.read(int(lengths[0]))
            if len(raw) != int(lengths[0]):
                raise ValueError
            body = json.loads(raw.decode(), object_pairs_hook=unique_keys)
        except (OSError, RecursionError, ValueError):
            return self.send_error(400)
        self._send(
            *self.server.pairing.respond(
                self.client_address[0], self.path, body, h.get_all("Authorization", [])
            )
        )


class PairServer(HTTPServer):
    """Single-threaded so only one Station can consume a code. No HTTP logs."""

    def server_bind(self):
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def verify_request(self, request, client_address):
        request.settimeout(3)
        if self.pairing.public_url:
            return client_address[0] == "127.0.0.1"
        return (
            private_address(client_address[0]) and client_address[0] != self.server_name
        )

    def handle_error(self, request, client_address):
        pass

    def wait(self):
        self.timeout = 0.4
        p = self.pairing
        while not (p.verified or p.expired or p.attempts >= LIMIT):
            self.handle_request()
        if not p.verified:
            raise TimeoutError("Code expired or attempts exhausted")
        return p.peer, p.token


def open_pairing(ip, port=None, public_url=""):
    if public_url:
        # The proxy route must always use exactly the port in its config.
        port = PORTS.start if port is None else port
        pairing = Pairing(ip, port, public_url=public_url)
        host = PairServer((ip, port), PairHandler)
        host.pairing = pairing
        return host
    if not private_address(ip) or (port is not None and port not in PORTS):
        raise ValueError("Invalid route")
    for candidate in PORTS if port is None else [port]:
        try:
            host = PairServer((ip, candidate), PairHandler)
        except OSError:
            continue
        host.pairing = Pairing(ip, candidate)
        return host
    raise OSError("Cannot bind pairing listener")
