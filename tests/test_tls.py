"""Use a temporary test CA on loopback. Never modify any trust store."""

import contextlib
import http.client
from pathlib import Path
import secrets
import shutil
import ssl
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest

from bridge.server import VoiceServer


@unittest.skipUnless(shutil.which("openssl"), "Optional TLS test needs openssl")
class TLSTests(unittest.TestCase):
    def test_requires_trust_and_handles_following_client(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        cert = str(root / "test.crt")
        key = str(root / "test.key")
        config = root / "openssl.cnf"
        config.write_text(
            "[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=ext\n"
            "[dn]\nCN=localhost\n[ext]\nsubjectAltName=IP:127.0.0.1\n"
            "basicConstraints=critical,CA:TRUE\n"
        )
        subprocess.run(["openssl", "req", "-newkey", "rsa:2048", "-x509", "-days", "1",
                        "-nodes", "-config", str(config), "-keyout", key, "-out", cert],
                       cwd=root, capture_output=True, check=True, timeout=20)
        token = secrets.token_urlsafe(32)
        opts = SimpleNamespace(listen="127.0.0.1", port=0, station_ip="127.0.0.1",
                               station_token=token, tls_cert=cert, tls_key=key,
                               session_seconds=180, allowed_tools=())
        server = VoiceServer(opts, SimpleNamespace(check=lambda: []))
        self.addCleanup(server.server_close)
        worker = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(server.shutdown)

        def connection(context):
            return contextlib.closing(http.client.HTTPSConnection(
                *server.server_address, timeout=3, context=context))

        with connection(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)) as client:
            with self.assertRaises(ssl.SSLCertVerificationError):
                client.connect()
        with connection(ssl.create_default_context(cafile=cert)) as client:
            client.request("POST", "/v1/check", b"{}", {
                "Authorization": "Bearer " + token, "Content-Type": "application/json"})
            response = client.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b'{"status":"ok"}')
