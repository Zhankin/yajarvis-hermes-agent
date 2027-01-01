"""Protocol and lifecycle tests. All sockets bind loopback with synthetic identities."""

import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bridge.config import Settings
from bridge.server import VoiceServer
from bridge.session import Conversation, speakable
from bridge.upstream import UpstreamError
from bridge.__main__ import main


def make_settings(**overrides):
    values = dict(listen="192.168.10.5", station_ip="192.168.10.6", profile="kitchen",
                  station_token=secrets.token_urlsafe(32), hermes_key=secrets.token_urlsafe(32),
                  allow_http=True)
    return Settings(**dict(values, **overrides))


class SettingsTests(unittest.TestCase):
    def test_lan(self):
        for ip in ("0.0.0.0", "8.8.8.8", "127.0.0.1", "172.32.1.5", "169.254.1.2",
                   "192.168.1.001", "localhost", "192.168.10.6", "::", 12345):
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                make_settings(listen=ip)
        self.assertEqual(make_settings(listen="172.31.0.2").url, "http://172.31.0.2:8787")

    def test_bad_configuration(self):
        token = secrets.token_urlsafe(32)
        for bad in (dict(station_token=token, hermes_key=token), dict(station_token="short"),
                    dict(profile=""), dict(allowed_tools=["*"]), dict(allowed_tools="shell"), dict(port=True),
                    dict(station_ip="::1"), dict(session_seconds=0), dict(allow_http=False),
                    dict(tls_cert="/cert", tls_key="/key"), dict(allow_http="true")):
            with self.subTest(keys=list(bad)), self.assertRaises(ValueError):
                make_settings(**bad)
        self.assertTrue(make_settings(allow_http=False, tls_cert="/cert", tls_key="/key").url.startswith("https://"))

    def test_file_protection_and_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)/"voice"/"bridge.json"
            settings = make_settings(allowed_tools=["lookup"])
            settings.save_new(p)
            self.assertEqual(Settings.read(p), settings)
            self.assertNotIn(settings.station_token, repr(settings))
            self.assertNotIn(settings.hermes_key, repr(settings))
            with self.assertRaises(FileExistsError):
                make_settings().save_new(p)
            if os.name == "posix":
                self.assertEqual(0o600, p.stat().st_mode & 0o777)
                p.chmod(0o644)
                with self.assertRaises(ValueError):
                    Settings.read(p)

    def test_cli_init_no_token_in_piped_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"config.json"
            argv = ["voice", "--config", str(path), "init", "--profile", "kitchen",
                    "--listen", "192.168.10.5", "--station", "192.168.10.6", "--allow-http"]
            with patch("sys.argv", argv), patch("getpass.getpass", return_value=secrets.token_urlsafe(32)), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(), 0)
            config = Settings.read(path)
            self.assertIn(config.url, out.getvalue())
            self.assertNotIn(config.hermes_key, out.getvalue())
            self.assertNotIn(config.station_token, out.getvalue())


class Dummy:
    def __init__(self):
        self.queries = []
        self.names = []
        self.answer = "Встреча в **пятницу**."
        self.started, self.ready = threading.Event(), threading.Event()
        self.ready.set()

    def check(self):
        return self.names

    def ask(self, *args):
        self.queries.append(args)
        self.started.set()
        if not self.ready.wait(4):
            raise UpstreamError("timeout")
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


ONE, TWO, THREE = "x"*16, "y"*16, "z"*16


class DialogueTests(unittest.TestCase):
    def setUp(self):
        self.time = 0.
        self.model = Dummy()
        self.dialog = Conversation(self.model, make_settings(), wait=1, clock=lambda: self.time)
        self.addCleanup(self.model.ready.set)

    def test_follow_up_expiry_and_reset(self):
        for text, req in (("Событие?", ONE), ("Когда?", TWO)):
            self.assertEqual(self.dialog.turn(text, req), (200, {"status":"done", "text":"Встреча в пятницу."}))
        self.assertEqual(self.model.queries[0][1], self.model.queries[1][1])
        self.assertNotEqual(self.model.queries[0][2], self.model.queries[1][2])
        self.time = 181.
        self.assertEqual(self.dialog.result()[1]["status"], "empty")
        self.dialog.turn("Новое?", THREE)
        self.assertNotEqual(self.model.queries[0][1], self.model.queries[-1][1])
        self.dialog.reset()
        self.assertEqual(self.dialog.result()[1]["status"], "empty")

    def test_pending_poll_and_duplicates(self):
        self.dialog.wait = 0
        self.model.ready.clear()
        self.assertEqual(self.dialog.turn("Test", ONE), (202, {"status": "pending", "request_id": ONE}))
        self.assertTrue(self.model.started.wait(1))
        self.assertEqual(self.dialog.turn("Test", ONE)[0], 202)
        self.assertEqual(self.dialog.turn("Changed", ONE)[0], 409)
        self.assertEqual(self.dialog.turn("Next", TWO)[0], 409)
        self.model.ready.set()
        self.assertTrue(self.dialog.last.ready.wait(1))
        self.assertEqual(self.dialog.result(), self.dialog.turn("Test", ONE))
        self.assertEqual(len(self.model.queries), 1)
        self.dialog.reset()
        self.assertEqual(self.dialog.turn("Test", ONE)[0], 409)

    def delayed(self, text):
        self.dialog.wait = 0
        self.model.ready.clear()
        self.assertEqual(self.dialog.turn(text, ONE),
                         (202, {"status": "pending", "request_id": ONE}))
        self.assertTrue(self.model.started.wait(1))

    def finish(self):
        self.model.ready.set()
        self.assertTrue(self.dialog.last.ready.wait(1))

    def test_split_question_preserves_one_ticket_and_one_call(self):
        self.delayed("Когда начинается фестиваль?")
        for text, req in [("С какого", TWO), ("Какого числа именно?", THREE)]:
            for _ in range(2):
                self.assertEqual(self.dialog.turn(text, req),
                                 (202, {"status": "pending", "request_id": ONE}))
        self.assertEqual(self.dialog.turn("Другой вопрос", TWO), (409, {"error": "conflict"}))
        self.assertEqual(self.dialog.result(request_id=TWO), (200, {"status": "empty"}))
        self.finish()
        answer = self.dialog.result(request_id=ONE)
        self.assertEqual(answer, (200, {"status": "done", "text": "Встреча в пятницу."}))
        self.assertEqual(answer, self.dialog.turn("С какого", TWO))
        self.assertEqual(len(self.model.queries), 1)
        self.dialog.reset()
        self.assertEqual(self.dialog.turn("С какого", TWO)[0], 409)

    def test_completed_between_first_pending_and_queued_fragment(self):
        self.delayed("When does the exhibition open?")
        self.finish()
        self.time += 0.05
        self.assertEqual(self.dialog.turn("What date?", TWO)[1]["status"], "done")
        self.assertEqual(len(self.model.queries), 1)
        # Once collected, this becomes a fresh question.
        self.dialog.wait = 1
        self.assertEqual(self.dialog.turn("What date?", THREE)[0], 200)
        self.assertEqual(len(self.model.queries), 2)
        self.assertEqual(self.dialog.result(request_id=ONE), (200, {"status": "empty"}))
        self.assertEqual(self.dialog.turn("What date?", TWO)[0], 409)

    def test_late_short_question_is_not_a_continuation(self):
        self.delayed("Where will we meet?")
        self.finish()
        self.time += 10
        self.dialog.wait = 1
        self.assertEqual(self.dialog.turn("Where exactly?", TWO)[0], 200)
        self.assertEqual(len(self.model.queries), 2)

    def test_unrelated_and_qualified_questions_do_not_reuse_ticket(self):
        self.delayed("Когда начнётся концерт?")
        for text in ("С какого числа в июне", "С какого адреса", "Отмени поездку",
                     "А когда начнётся спектакль?", "Проверь заново", "Где именно?",
                     "Когда начнётся концерт 12 мая?", "Готово расписание?", "Before June?"):
            with self.subTest(text=text):
                self.assertEqual(self.dialog.turn(text, TWO), (409, {"error": "busy"}))
        self.finish()
        self.assertEqual(len(self.model.queries), 1)

    def test_identical_inflight_action_and_progress_check_do_not_resubmit(self):
        self.delayed("Create a reminder")
        self.assertEqual(self.dialog.turn("Create a reminder", TWO)[1]["request_id"], ONE)
        self.assertEqual(self.dialog.turn("Create another reminder", THREE)[0], 409)
        self.assertEqual(self.dialog.turn("When?", THREE)[0], 409)
        self.assertEqual(self.dialog.turn("Any update?", THREE)[1]["request_id"], ONE)
        self.finish()
        self.assertEqual(self.dialog.result(request_id=ONE)[1]["status"], "done")
        self.assertEqual(len(self.model.queries), 1)

    def test_russian_status_questions_keep_the_pending_and_completed_answer(self):
        self.delayed("Когда открывается выставка?")
        for text, req in (("Ответ уже готов?", TWO), ("Есть ли ответ?", THREE)):
            with self.subTest(text=text):
                self.assertEqual(self.dialog.turn(text, req),
                                 (202, {"status": "pending", "request_id": ONE}))
        for text in ("Есть ли ответ от организатора?", "Ответ уже готов к отправке?"):
            with self.subTest(text=text):
                self.assertEqual(self.dialog.turn(text, "q" * 16), (409, {"error": "busy"}))
        self.finish()
        self.model.answer = "Другой ответ."
        self.dialog.wait = 1
        self.assertEqual(self.dialog.turn("Есть ли уже ответ?", "r" * 16),
                         (200, {"status": "done", "text": "Встреча в пятницу."}))
        self.assertEqual(len(self.model.queries), 1)

    def test_poll_survives_long_task_and_expires_after_completion(self):
        self.delayed("Check the order")
        # Simulate exhausting the voice budget. The worker continues running.
        for _ in range(23):
            self.time += 7.5
            self.assertEqual(self.dialog.result(request_id=ONE),
                             (202, {"status": "pending", "request_id": ONE}))
        self.time = 245
        self.finish()
        self.time += 30
        self.assertEqual(self.dialog.turn("Ну что, ты проверил?", TWO)[1]["status"], "done")
        self.assertEqual(len(self.model.queries), 1)
        self.time += 151
        self.assertEqual(self.dialog.result(request_id=ONE), (200, {"status": "empty"}))
        self.assertEqual(self.dialog.turn("Проверь ответ", THREE), (200, {"status": "empty"}))

    def test_reset_interrupts_long_poll_without_releasing_worker(self):
        self.delayed("Slow question")
        self.dialog.wait = 5
        entered = threading.Event()
        reply = []
        original = self.dialog.lock.wait_for

        def observe(*args, **kwargs):
            entered.set()
            return original(*args, **kwargs)

        with patch.object(self.dialog.lock, "wait_for", side_effect=observe):
            waiter = threading.Thread(
                target=lambda: reply.append(self.dialog.result(request_id=ONE)), daemon=True)
            waiter.start()
            self.assertTrue(entered.wait(1))
            self.dialog.reset()
            waiter.join(1)
        self.assertEqual(reply, [(200, {"status": "empty"})])
        self.assertEqual(self.dialog.turn("New question", TWO)[0], 409)

    def test_pending_attention_is_not_success_or_retried(self):
        self.model.answer = UpstreamError("attention")
        self.delayed("Check the order")
        self.finish()
        for _ in range(2):
            self.assertEqual(self.dialog.result(request_id=ONE), (428, {"error": "attention"}))
        self.assertEqual(len(self.model.queries), 1)

    def test_reset_discards_late_reply(self):
        self.dialog.wait = 0
        self.model.ready.clear()
        self.dialog.turn("Test", ONE)
        self.assertTrue(self.model.started.wait(1))
        old = self.dialog.last
        self.dialog.reset()
        self.assertEqual(self.dialog.turn("Another", TWO)[0], 409)
        self.model.ready.set()
        self.assertTrue(old.ready.wait(1))
        self.assertEqual(self.dialog.result()[1]["status"], "empty")
        self.assertFalse(old.text)
        self.dialog.wait = 1
        self.assertEqual(self.dialog.turn("Another", TWO)[0], 200)
        self.assertNotEqual(old.generation, self.dialog.last.generation)

    def test_ticket_and_conversation_are_not_spoken(self):
        self.model.answer = "Request " + ONE
        self.assertEqual(self.dialog.turn("Test", ONE), (502, {"error": "invalid_response"}))
        self.assertEqual(self.dialog.result(), (502, {"error": "invalid_response"}))
        self.model.answer = "Session " + self.dialog.generation
        self.assertEqual(self.dialog.turn("Next", TWO), (502, {"error": "invalid_response"}))

    def test_bad_inputs(self):
        for text, req in [(None, ONE), ("a", "x"), ("", TWO), (" \t ", ONE), ("Я"*2049, ONE),
                          ("\ud800", ONE), ("hi", "\n"*16), ("\0x", ONE), ("hey", [])]:
            self.assertEqual(self.dialog.turn(text, req)[0], 400)
        self.assertEqual(self.model.queries, [])

    def test_guest_tools_change_between_turns(self):
        self.assertEqual(self.dialog.turn("hello", ONE)[0], 200)
        self.model.names = ["terminal"]
        self.assertEqual(self.dialog.turn("next", TWO), (403, {"error": "scope"}))
        self.assertEqual(len(self.model.queries), 1)

    def test_voice_redaction(self):
        for unsafe in ("Bearer X", "<think>secret</think>Hi", "https://example.org",
                       self.dialog.settings.station_token, self.dialog.settings.hermes_key):
            self.assertFalse(speakable(unsafe, (self.dialog.settings.station_token,
                                               self.dialog.settings.hermes_key)))
        self.assertEqual(speakable("[See here](https://example.org)  🔥  a@example.com."), "See here")
        self.assertLessEqual(len(speakable("yes " * 800)), 1200)

    def test_no_raw_failures(self):
        for req, error in [(ONE, UpstreamError("timeout")), (TWO, ValueError("sensitive")),
                           (THREE, UpstreamError("sensitive"))]:
            self.model.answer = error
            result = self.dialog.turn("test", req)
            self.assertGreaterEqual(result[0], 500)
            self.assertNotIn("sensitive", repr(result))


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.model = Dummy()
        self.config = SimpleNamespace(**dict(vars(make_settings()), listen="127.0.0.1",
                                             station_ip="127.0.0.1", port=0))
        self.server = VoiceServer(self.config, self.model)
        self.addCleanup(self.server.server_close)
        worker = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(self.server.shutdown)

    def send(self, path, payload=None, **headers):
        with contextlib.closing(http.client.HTTPConnection(*self.server.server_address, timeout=2)) as conn:
            fields = {"Content-Type":"application/json", "Authorization":"Bearer " + self.config.station_token}
            fields.update(headers)
            conn.request("POST", path, payload if isinstance(payload, bytes) else json.dumps(payload or {}), fields)
            response = conn.getresponse()
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            return response.status, json.loads(response.read())

    def test_protocol(self):
        self.assertEqual(self.send("/v1/check"), (200, {"status":"ok"}))
        self.assertEqual(self.send("/v1/result"), (200, {"status":"empty"}))
        turn = self.send("/v1/turn", {"text":"hello", "request_id":ONE})
        self.assertEqual(turn, self.send("/v1/result"))
        self.assertEqual(turn[0], 200)
        self.assertEqual(self.send("/v1/reset"), (200, {"status":"ok"}))
        self.assertEqual(self.send("/v1/result"), (200, {"status":"empty"}))
        self.assertFalse(self.server.verify_request(None, ("192.168.10.6", 7777)))

    def test_long_poll_protocol_and_stale_ids(self):
        self.server.session.wait = 0.01
        self.model.ready.clear()
        self.addCleanup(self.model.ready.set)
        pending = (202, {"status": "pending", "request_id": ONE})
        self.assertEqual(self.send("/v1/turn", {"text": "hello", "request_id": ONE}), pending)
        self.assertEqual(self.send("/v1/result"), pending)
        self.assertEqual(self.send("/v1/result", {"request_id": ONE}), pending)
        self.assertEqual(self.send("/v1/result", {"request_id": TWO}), (200, {"status": "empty"}))
        self.assertEqual(self.send("/v1/result", {"request_id": ONE}, Authorization="Bearer invalid")[0], 401)
        for invalid in [None, "", "x", [], 2, ONE + ".", "z" * 81, "x" * 15 + "я"]:
            self.assertEqual(self.send("/v1/result", {"request_id": invalid})[0], 400)
        self.assertEqual(self.send("/v1/result", {"request_id": ONE, "text": "hi"})[0], 400)
        self.assertEqual(self.send("/v1/result", b'{"request_id":"xxxxxxxxxxxxxxxx",'
                                                b'"request_id":"yyyyyyyyyyyyyyyy"}')[0], 400)
        self.model.ready.set()
        self.assertTrue(self.server.session.last.ready.wait(1))
        self.assertEqual(self.send("/v1/result", {"request_id": ONE})[1]["status"], "done")
        self.assertEqual(self.send("/v1/reset"), (200, {"status": "ok"}))
        self.assertEqual(self.send("/v1/result", {"request_id": ONE}), (200, {"status": "empty"}))
        self.assertEqual(len(self.model.queries), 1)

    def test_ticket_requires_reverse_proxy_and_token_on_vps(self):
        self.server.public_url = "https://voice.example.org"
        self.server.session.wait = 0.01
        self.model.ready.clear()
        self.addCleanup(self.model.ready.set)
        proxy = {"Host": "voice.example.org", "X-Forwarded-Proto": "https"}
        body = {"request_id": ONE}
        pending = self.send("/v1/turn", dict(body, text="Slow task"), **proxy)
        self.assertEqual(pending, (202, dict(body, status="pending")))
        self.assertEqual(self.send("/v1/result", body)[0], 400)
        self.assertEqual(self.send("/v1/result", body, Authorization="Bearer invalid", **proxy)[0], 401)
        self.assertEqual(self.send("/v1/result", body, **proxy), pending)
        self.model.ready.set()
        self.assertTrue(self.server.session.last.ready.wait(1))
        self.assertEqual(self.send("/v1/result", body, **proxy)[1]["status"], "done")
        self.assertEqual(len(self.model.queries), 1)

    def test_rejections(self):
        for path in ("/v1/check", "/v1/turn", "/v1/reset", "/v1/result"):
            self.assertEqual(self.send(path, Authorization="Bearer "+self.config.hermes_key)[0], 401)
        for field in ("profile","model","system","tools","session_id","instructions","conversation"):
            self.assertEqual(self.send("/v1/turn", {"text":"hi","request_id":ONE,field:1})[0], 400)
        for path in ("/v1/check?url=x","/v1/chat/completions","/v1/responses"):
            self.assertEqual(self.send(path)[0], 400)
        self.assertEqual(self.send("/v1/turn", b'{"text":"x","text":"y","request_id":"xxxxxxxxxxxxxxxx"}')[0],400)
        self.assertEqual(self.send("/v1/check", b"x"*25000)[0], 413)
        self.assertEqual(self.send("/v1/check", Origin="https://example.org")[0], 400)
        self.assertEqual(self.model.queries, [])

    def test_live_scope(self):
        self.model.names = ["browser"]
        self.assertEqual(self.send("/v1/check"), (403, {"error":"scope"}))
        self.assertEqual(self.send("/v1/turn", {"text":"hi","request_id":ONE})[0],403)
        self.assertEqual(len(self.model.queries), 0)

    def test_only_pinned_address_and_rate_limit(self):
        self.assertFalse(self.server.verify_request(None, ("127.0.0.2", 5000)))
        self.assertTrue(self.server.verify_request(None, ("127.0.0.1", 5000)))
        with patch("bridge.server.time.monotonic", return_value=100) as clock:
            for _ in range(36):
                self.assertTrue(self.server.admit())
            self.assertFalse(self.server.admit())
            clock.return_value = 160
            self.assertTrue(self.server.admit())
