import fcntl
import hashlib
import json
import re
import sqlite3
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import Mock, patch
import uuid

from gateway.claude import included_only
from gateway.catalog import claude_projects, project_for
from gateway.codex import AgentUnavailable, Codex, Completion, Disconnected, UnconfirmedTurn, ordinary_usage_available
from gateway.conversations import Session, resolve
from gateway.push import notification_payload
from gateway.semantic_selector import pick_candidate
from gateway.server import Decision, Gateway, Paths, Store, handler, load_quotas, normalize_quotas, plan_request, read_gemini_quota, route, state_directory


class FakeAgent:
    def __init__(self, cwd, observed):
        self.cwd = cwd
        self.observed = observed

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def run(self, *, thread, model, effort, fast, text, remember):
        self.observed.append((self.cwd, thread, fast))
        if "corte" in text:
            raise UnconfirmedTurn("Encargo sin confirmar.")
        if thread is None:
            count = sum(call[0] == self.cwd and call[1] is None for call in self.observed)
            remember(self.cwd.name + "-thread" + (str(count) if count > 1 else ""))
        return Completion("respuesta", 725, 600, 700, 25)


class PilotHTTP(unittest.TestCase):
    def test_document_requests_follow_the_profile_without_using_a_model(self):
        searches = [
            ("trading", "Búscame el DOI 10.2307/1913210", "10.2307/1913210", "Fuente de Forge"),
            ("roberto", "Busca el CTE DB-SI", "CTE DB-SI", "Documento del CTE"),
        ]
        for persona, phrase, reference, answer in searches:
            with self.subTest(persona=persona), patch(
                "gateway.server.document_reference", return_value=answer, create=True,
            ) as lookup:
                reply = self.finished(self.submit(persona, phrase))
                self.assertEqual((reply["status"], reply["usage"], reply["answer"]),
                                 ("completed", 0, answer))
                lookup.assert_called_once_with(persona, reference)
                lookup.reset_mock()
                address = "Dalio" if persona == "trading" else "Roberto"
                code, report = self.request("POST", "/v1/resolve", {
                    "text": f"Hola {address}, {phrase}", "speak": True,
                })
                self.assertEqual((code, report), (200, {"action": "report", "prompt": answer}))
                lookup.assert_called_once_with(persona, reference)
        self.assertEqual(self.calls, [])

    def test_explicit_new_voice_thread_opens_blank_or_keeps_only_the_actual_task(self):
        phrase = "Hola Dalio, quiero que me empieces una nueva conversación"
        def route_phrase(text):
            status, plan = self.request("POST", "/v1/resolve", {"text": text, "speak": True})
            self.assertEqual(status, 200)
            return plan
        empty = route_phrase(phrase)
        self.assertEqual((empty["action"], empty["persona"], empty["provider"], empty["openOnly"]),
                         ("new", "trading", "openai", True))
        work = route_phrase(phrase + ", y dime qué significa OR30.")
        self.assertEqual((work["action"], work["instruction"]), ("new", "dime qué significa OR30."))
        self.assertEqual(self.calls, [])

    def test_spoken_model_and_effort_change_stays_in_the_same_thread(self):
        ident, native, other = (str(uuid.uuid4()) for _ in range(3))
        self.gateway.store.add_conversation(ident, "trading", "Primary", "openai", native)
        self.gateway.store.add_conversation(other, "trading", "Other", "openai")
        status, plan = self.request("POST", "/v1/resolve", {
            "text": "Cámbiame el modelo a Astra 6.2 y sube el esfuerzo a alto", "focus": ident,
        })
        self.assertEqual((status, plan["action"], plan["conversation"]["id"]), (200, "resume", ident))
        job = str(uuid.uuid4())
        self.request("POST", "/v1/jobs", {
            "id": job, "persona": "trading", "text": plan["instruction"], "fast": False,
            "conversation": ident,
        })
        reply = self.finished(job)
        self.assertEqual((reply["status"], reply["usage"]), ("completed", 0))
        self.assertEqual(self.calls, [])
        row = self.gateway.store.conversation(ident)
        self.assertEqual((row["thread"], row["model_override"], row["effort_override"]),
                         (native, "gpt-6.2-astra", "high"))
        self.assertIsNone(self.gateway.store.conversation(other)["model_override"])
        self.gateway.decide_codex = Mock(return_value=Decision("gpt-6.2-astra", "high"))
        self.gateway.run(job, "trading", "Explain the documentation", False, ident)
        self.gateway.decide_codex.assert_called_once_with(self.paths.trading, "Explain the documentation", False,
                                                         model="gpt-6.2-astra", effort="high")

    def test_explicit_claude_model_and_effort_survive_new_empty_thread(self):
        self.gateway.resume_claude = Mock(return_value=Completion("Done"))
        speech = {"text": "Hola Dalio, quiero empezar una nueva conversación con Claude Ops 5.5 High",
                  "speak": True, "voiceControls": True}
        status, plan = self.request("POST", "/v1/resolve", speech)
        self.assertEqual((status, plan["action"], plan["provider"], plan["model"], plan["effort"], plan["openOnly"]),
                         (200, "new", "claude", "claude-opus-5-5", "high", True))
        ident = str(uuid.uuid4())
        payload = {"id": ident, **{key: plan[key] for key in ("persona", "title", "provider", "model", "effort")}}
        self.assertEqual(self.request("POST", "/v1/conversations", {**payload, "provider": "openai"})[0], 400)
        created = self.request("POST", "/v1/conversations", payload)
        self.assertEqual(created[0], 201)
        self.assertEqual(self.request("POST", "/v1/conversations", payload), created)
        self.assertEqual(self.gateway.store.conversation_history(ident), [])
        self.assertEqual((created[1]["model_override"], created[1]["effort_override"]), (plan["model"], "high"))
        self.gateway.resume_claude.assert_not_called()
        self.gateway.quotas = lambda: [{"provider": "claude", "observed_at": time.time(),
                                        "windows": [{"label": label, "remaining": 61} for label in ("5H", "WEEK")]}]
        job = str(uuid.uuid4())
        self.request("POST", "/v1/jobs", {
            "id": job, "persona": "trading", "text": "Explain the repository documentation", "fast": False,
            "conversation": ident,
        })
        reply = self.finished(job)
        self.assertEqual((reply["status"], reply["model"], reply["effort"]), ("completed", plan["model"], "high"))
        self.assertEqual(self.gateway.resume_claude.call_args.args[1:3], (plan["model"], "high"))
        self.assertEqual(self.gateway.store.conversation(ident)["thread"], ident)
        self.assertEqual(self.calls, [])
        _, unsupported = self.request("POST", "/v1/resolve", {**speech, "text": speech["text"].replace("5.5", "5.6")})
        self.assertEqual(unsupported["action"], "report")
        _, unsupported_model = self.request("POST", "/v1/resolve", {
            **speech, "text": "Hola Dalio abre una nueva conversación con GPT 7",
        })
        self.assertEqual(unsupported_model["action"], "report")
        _, legacy = self.request("POST", "/v1/resolve", {**speech, "voiceControls": False})
        self.assertEqual(legacy["action"], "report")
    def test_slow_provider_discovery_does_not_block_the_cached_phone_inbox(self):
        from gateway.catalog import SessionCatalog
        catalog = SessionCatalog(self.gateway.store.file.parent, self.paths, None)
        self.gateway.catalog = catalog
        saved = str(uuid.uuid4())
        self.gateway.store.add_conversation(saved, "trading", "Saved thread", "openai")
        started, release = threading.Event(), threading.Event()
        def delayed():
            started.set()
            release.wait(8)
            return []
        with patch.object(catalog, "codex_sessions", side_effect=delayed) as scan:
            try:
                status, inbox = self.request("GET", "/v1/conversations")
                self.assertEqual(status, 200)
                self.assertIn(saved, [row["id"] for row in inbox["conversations"]])
                self.assertTrue(started.wait(2))
                self.assertEqual(self.request("GET", "/v1/conversations/all")[0], 200)
                scan.assert_called_once()
            finally:
                release.set()
                self.assertTrue(catalog.lock.acquire(timeout=4))
                catalog.lock.release()

    def test_pairing_ticket_is_private_single_use_and_expires(self):
        from gateway.pairing import issue
        state = self.gateway.store.file.parent
        origin = "https://computer.example.ts.net:9443"
        def claim(link, source=None):
            return self.request("POST", "/v1/pair", {"ticket": link.split("#")[1]},
                                authenticated=False, origin=source)
        first, _ = issue(state, origin)
        second, _ = issue(state, origin)
        self.assertEqual(claim(first)[0], 403)
        self.assertEqual(claim(second, "https://unrelated.example")[0], 403)
        status, response = claim(second, origin)
        self.assertEqual(status, 200)
        credential = response["token"]
        self.assertNotEqual(credential, self.token)
        client = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            client.request("GET", "/v1/status", headers={"Authorization": "Bearer " + credential})
            with client.getresponse() as result:
                self.assertEqual(result.status, 200)
        finally:
            client.close()
        self.assertEqual(claim(second)[0], 403)
        third, expires = issue(state, origin)
        with patch("gateway.pairing.time.time", return_value=expires):
            self.assertEqual(claim(third)[0], 403)
        last, _ = issue(state, origin)
        status, response = claim(last)
        self.assertEqual(status, 200)
        self.assertNotEqual(response["token"], credential)

    def setUp(self):
        state = TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.paths = Paths(*(Path(state.name) / name for name in ("jarvis", "roberto", "trading", "rato")))
        self.calls = []
        self.gateway = Gateway(
            Store(Path(state.name) / "jobs.sqlite"), self.paths,
            lambda *_: Decision("gpt-6.2-sol", "medium", "complex"),
            lambda cwd: FakeAgent(cwd, self.calls),
            lambda: normalize_quotas({}),
        )
        self.addCleanup(self.gateway.worker.shutdown)
        self.token = "a" * 43
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.gateway, self.token))
        self.port = server.server_port
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def test_only_the_paired_phone_can_upload_bounded_audio_without_creating_a_job(self):
        whisper = Mock()
        whisper.available.return_value = True
        whisper.transcribe.return_value = {"language": "en", "text": "Open the pilot thread."}
        self.gateway.whisper = whisper

        def upload(mime, audio, authorization):
            client = HTTPConnection("127.0.0.1", self.port, timeout=5)
            headers = {"Content-Type": mime}
            if authorization:
                headers["Authorization"] = "Bearer " + self.token
            try:
                client.request("POST", "/v1/transcribe", audio, headers)
                with client.getresponse() as response:
                    return response.status, json.load(response)
            finally:
                client.close()

        audio = b"sample" * 100
        self.assertEqual(upload("audio/wav", audio, False)[0], 401)
        self.assertEqual(upload("application/json", audio, True)[0], 400)
        self.assertEqual(upload("audio/wav", b"no", True)[0], 400)
        whisper.transcribe.assert_not_called()
        self.assertEqual(upload("audio/wav", audio, True), (200, whisper.transcribe.return_value))
        whisper.transcribe.assert_called_once_with(audio)
        self.assertEqual(self.gateway.store.recent("jarvis"), [])
        self.assertEqual(self.request("GET", "/v1/status")[1]["whisper"], True)

    def test_paired_phone_can_open_a_thread_in_a_discovered_repository(self):
        from gateway.catalog import SessionCatalog
        home = self.gateway.store.file.parent
        root = home / "code" / "Side Project"
        root.mkdir(parents=True)
        (root / ".git").mkdir()
        catalog = SessionCatalog(home, self.paths, None)
        self.gateway.catalog = catalog
        with patch.object(catalog, "refresh"):
            status, inbox = self.request("GET", "/v1/conversations/all")
            self.assertEqual(status, 200)
            repo, = inbox["repositories"]
            self.assertEqual(set(repo), {"id", "name", "persona"})
            speech = {"text": "Abre un hilo nuevo en Side Project con Codex sobre la portada", "speak": True}
            _, legacy_route = self.request("POST", "/v1/resolve", speech)
            self.assertEqual(legacy_route["action"], "browse")
            _, route = self.request("POST", "/v1/resolve", {**speech, "createInRepo": True})
            self.assertEqual((route["action"], route["repository"]), ("new", repo["id"]))
            value = {"id": str(uuid.uuid4()), "persona": "jarvis", "provider": "openai",
                     "title": "Investigate the homepage", "repository": repo["id"]}
            status, row = self.request("POST", "/v1/conversations", value)
            self.assertEqual((status, row["project"]), (201, "Side Project"))
            self.assertNotIn("cwd", row)
            self.assertEqual(self.request("POST", "/v1/conversations", value), (201, row))
            self.assertEqual(self.gateway.conversation_directory(self.gateway.store.conversation(row["id"]), "jarvis"), root)
            self.assertEqual(self.request("POST", "/v1/conversations", {**value, "repository": str(uuid.uuid4())})[0], 400)
            self.assertEqual(self.request("POST", "/v1/conversations", {**value, "persona": "roberto"})[0], 400)

    def request(self, method, path, body=None, authenticated=True, origin=None):
        headers = {"Content-Type": "application/json"}
        if authenticated:
            headers["Authorization"] = "Bearer " + self.token
        if origin:
            headers["Origin"] = origin
        client = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            client.request(method, path, json.dumps(body) if body is not None else None, headers)
            with client.getresponse() as response:
                return response.status, json.load(response)
        finally:
            client.close()

    def submit(self, persona, text, fast=False, ident=None):
        payload = {"persona": persona, "text": text, "fast": fast, "id": ident or str(uuid.uuid4())}
        code, ticket = self.request("POST", "/v1/jobs", payload)
        self.assertEqual(code, 202)
        return payload["id"]

    def finished(self, ident):
        for _ in range(100):
            code, ticket = self.request("GET", "/v1/jobs/" + ident)
            self.assertEqual(code, 200)
            if ticket["status"] not in {"queued", "running"}:
                return ticket
            time.sleep(0.02)
        self.fail("El encargo no llegó a un estado final")

    def test_auth_requires_phone_code_and_rejects_browser_origin(self):
        self.assertEqual(self.request("GET", "/v1/status", authenticated=False)[0], 401)
        self.assertEqual(self.request("GET", "/v1/history/roberto", origin="https://example.test")[0], 401)
        self.assertEqual(self.request("GET", "/v1/status")[0], 200)
        ident = str(uuid.uuid4())
        self.assertEqual(self.request("POST", "/v1/jobs", {
            "id": ident, "persona": "roberto", "text": "hola", "fast": False, "cwd": "/tmp",
        })[0], 400)
        self.assertEqual(self.calls, [])

    def test_full_library_keeps_old_threads_and_orders_activity(self):
        ids = [str(uuid.uuid4()) for _ in range(260)]
        for index, ident in enumerate(ids, 1):
            self.gateway.store.add_conversation(ident, "roberto", f"Topic {index}", "openai", updated=index)
        undated = str(uuid.uuid4())
        self.gateway.store.add_conversation(undated, "roberto", "Undated", "openai", updated=0)
        code, result = self.request("GET", "/v1/conversations/all")
        self.assertEqual(code, 200)
        self.assertEqual([row["id"] for row in result["conversations"]], list(reversed(ids)) + [undated])
        self.assertEqual(self.request("GET", "/v1/conversations/all", authenticated=False)[0], 401)

    def test_conversation_commands_stay_local_and_rename_survives_catalog_refresh(self):
        ident, thread = str(uuid.uuid4()), str(uuid.uuid4())
        self.gateway.store.add_conversation(ident, "roberto", "Original title", "openai", thread, "/fixture", 100)
        for command, expected in (("/rename Apple login notes", "Renamed to Apple login notes in M.A.T.T. Codex rename is unconfirmed."),
                                  ("/model", "No model has replied to this conversation in M.A.T.T. yet.")):
            job = str(uuid.uuid4())
            status, _ = self.request("POST", "/v1/jobs", {
                "id": job, "persona": "roberto", "text": command, "fast": False, "conversation": ident,
            })
            self.assertEqual(status, 202)
            reply = self.finished(job)
            self.assertEqual((reply["status"], reply["usage"], reply["answer"]), ("completed", 0, expected))
        self.gateway.store.add_conversation(ident, "roberto", "Updated provider title", "openai",
                                            thread, "/fixture", 2_000_000_000)
        code, result = self.request("GET", f"/v1/conversations/{ident}")
        self.assertEqual(code, 200)
        self.assertEqual(result["conversation"]["title"], "Apple login notes")
        self.assertEqual(self.calls, [])

    def test_explicit_rename_updates_the_verified_native_codex_id_without_a_model_turn(self):
        ident, thread = str(uuid.uuid4()), str(uuid.uuid4())
        self.gateway.store.add_conversation(ident, "trading", "AMT 2", "openai", thread=thread)
        rename = Mock()
        with patch.object(FakeAgent, "rename_thread", rename, create=True):
            job = str(uuid.uuid4())
            code, _ = self.request("POST", "/v1/jobs", {
                "id": job, "persona": "trading", "text": "/rename AMT principal", "fast": False,
                "conversation": ident,
            })
            self.assertEqual(code, 202)
            self.assertEqual(self.finished(job)["answer"], "Renamed to AMT principal in M.A.T.T. and Codex.")
        rename.assert_called_once_with(thread, "AMT principal")
        self.assertEqual(self.gateway.store.conversation(ident)["thread"], thread)
        self.assertEqual(self.calls, [])

    def test_apple_notice_is_private_persistent_and_only_for_the_watched_job(self):
        self.gateway.push = Mock()
        install, ident, job, other = (str(uuid.uuid4()) for _ in range(4))
        store = self.gateway.store
        store.add_conversation(ident, "trading", "Private strategy title", "openai")
        registration = {"installation": install, "token": "d" * 64, "automatic": False}
        self.assertEqual(self.request("POST", "/v1/notifications", registration, authenticated=False)[0], 401)
        self.assertEqual(self.request("POST", "/v1/notifications", registration), (200, {"enabled": True}))
        store.submit(other, "trading", "Unwatched result", False, ident)
        store.submit(job, "trading", "Private strategy instructions", False, ident)
        code, plan = self.request("POST", "/v1/resolve", {
            "text": "Dalio, avísame cuando termine Private strategy title", "speak": True,
        })
        self.assertEqual((code, plan["action"], plan["watch"], plan["conversation"]["id"]), (200, "open", True, ident))
        code, plan = self.request("POST", "/v1/resolve", {
            "text": "Notify me when Private strategy title is done", "speak": True, "language": "en",
        })
        self.assertEqual((code, plan["action"], plan["watch"], plan["conversation"]["id"]), (200, "open", True, ident))
        watch = {"installation": install, "conversation": ident}
        self.assertEqual(self.request("POST", "/v1/notifications/watch", watch), (200, {"watching": True}))
        self.assertEqual(self.request("POST", "/v1/notifications/watch", watch), (200, {"watching": True}))
        completion = Completion("Private model result", usage=725)
        for current in (other, job, job):
            store.set_job(current, "completed", completion=completion)
        restarted = Store(store.file)
        item, = restarted.notification_batch()
        self.assertEqual((item["installation"], item["job"], item["conversation"]), (install, job, ident))
        payload = notification_payload(item)
        self.assertEqual((payload["job"], payload["conversation"]), (job, ident))
        self.assertNotIn("Private", json.dumps(payload))
        restarted.notification_result(item, "retry")
        self.assertEqual(restarted.notification_batch(), [])
        self.assertEqual(self.request("POST", "/v1/notifications", {"installation": install, "token": None}),
                         (200, {"enabled": False}))
        with restarted.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM notification_outbox").fetchone()[0], 0)

    def test_ai_reports_activity_and_records_each_read_reply_without_dispatch(self):
        ident, running, unread = (str(uuid.uuid4()) for _ in range(3))
        store = self.gateway.store
        store.add_conversation(ident, "trading", "AMT 2", "openai")
        store.submit(running, "trading", "started", False, ident)
        store.submit(unread, "trading", "completed", False, ident)
        store.set_job(unread, "completed", completion=Completion("result", usage=725))
        request = {"text": "¿Qué tengo corriendo y qué tengo pendiente de leer?", "speak": True}
        _, plan = self.request("POST", "/v1/resolve", request)
        self.assertEqual(plan["action"], "report")
        self.assertIn("1 encargo en curso", plan["prompt"])
        self.assertIn("1 respuesta pendiente", plan["prompt"])
        self.assertEqual(self.request("POST", "/v1/conversations/seen", {"conversation": ident, "jobs": [unread]}),
                         (200, {"ok": True}))
        _, plan = self.request("POST", "/v1/resolve", request)
        self.assertIn("0 respuestas", plan["prompt"])
        self.assertEqual(self.calls, [])

    def test_voice_selects_between_two_threads_in_the_same_project(self):
        replies = []
        for title in ("Login de Apple", "Login de Android"):
            ident = str(uuid.uuid4())
            code, row = self.request("POST", "/v1/conversations", {
                "id": ident, "persona": "roberto", "title": title,
            })
            self.assertEqual(code, 201)
            replies.append(row)
        code, route = self.request("POST", "/v1/resolve", {"text": "sigue con el login de BuildApp"})
        self.assertEqual((code, route["action"]), (200, "choose"))
        self.assertEqual({row["id"] for row in route["choices"]}, {row["id"] for row in replies})
        code, route = self.request("POST", "/v1/resolve", {"text": "sigue con el login de Apple en BuildApp"})
        self.assertEqual((code, route["action"], route["conversation"]["id"]), (200, "resume", replies[0]["id"]))
        self.assertEqual(self.calls, [])
        for row in replies:
            code, ticket = self.request("POST", "/v1/jobs", {
                "id": str(uuid.uuid4()), "persona": "roberto", "conversation": row["id"],
                "text": "qué queda", "fast": False,
            })
            self.assertEqual(code, 202)
            self.assertEqual(self.finished(ticket["id"])["status"], "completed")
            code, history = self.request("GET", f"/v1/conversations/{row['id']}")
            self.assertEqual((code, [job["id"] for job in history["jobs"]]), (200, [ticket["id"]]))
        self.assertEqual([call[1] for call in self.calls], [None, None])
        self.assertEqual(self.request("GET", "/v1/history/roberto")[1]["jobs"], [])
        code, _ = self.request("POST", "/v1/jobs", {
            "id": str(uuid.uuid4()), "persona": "trading", "conversation": replies[0]["id"],
            "text": "encargo cruzado", "fast": False,
        })
        self.assertEqual(code, 400)

    def test_provider_session_keeps_its_native_id_and_does_not_fall_back(self):
        now = time.time()
        self.gateway.quotas = lambda: [
            {"provider": "claude", "observed_at": now,
             "windows": [{"label": "5H", "remaining": 64}, {"label": "WEEK", "remaining": 41}]},
        ]
        self.gateway.resume_claude = Mock(return_value=Completion("seguí en el hilo original"))
        for provider in ("claude", "gemini"):
            native = str(uuid.uuid4())
            ident = str(uuid.uuid4())
            self.gateway.store.add_conversation(ident, "roberto", "Login", provider, native)
            code, ticket = self.request("POST", "/v1/jobs", {
                "id": str(uuid.uuid4()), "persona": "roberto", "conversation": ident,
                "text": "qué queda", "fast": False,
            })
            self.assertEqual(code, 202)
            result = self.finished(ticket["id"])
            if provider == "claude":
                self.assertEqual((result["status"], result["provider"]), ("completed", "claude"))
                self.assertEqual(self.gateway.resume_claude.call_args.args[-2:], (native, native))
            else:
                self.assertEqual(result["status"], "failed")
        self.gateway.resume_claude.assert_called_once()
        self.assertEqual(self.calls, [])

    def test_selector_suggestion_never_dispatches_or_invents_a_destination(self):
        for title in ("Login Apple", "Login Android"):
            self.gateway.store.add_conversation(str(uuid.uuid4()), "roberto", title, "openai")
        self.gateway.suggest = Mock(return_value=6)
        request = {"text": "sigue con el login de BuildApp"}
        code, plan = self.request("POST", "/v1/resolve", request)
        self.assertEqual((code, plan["action"], len(plan["choices"])), (200, "choose", 2))
        self.gateway.suggest.return_value = 1
        _, proposed = self.request("POST", "/v1/resolve", request)
        self.assertEqual(proposed["action"], "choose")
        self.assertEqual(proposed["choices"], list(reversed(plan["choices"])))
        self.assertEqual(self.calls, [])

    def test_project_navigation_keeps_the_existing_library_and_skips_the_model(self):
        trading = str(uuid.uuid4())
        buildapp = str(uuid.uuid4())
        self.gateway.store.add_conversation(trading, "trading", "Validación OR30", "claude")
        self.gateway.store.add_conversation(buildapp, "roberto", "Login", "openai")
        self.gateway.suggest = Mock()
        for utterance, focus in (("Hola Dalio", None), ("Ve al repo Trading", buildapp),
                                 ("Hola Dalio", trading), ("Open the Trading project", None)):
            payload = {"text": utterance, "language": "en" if utterance.startswith("Open") else "es"}
            if focus:
                payload["focus"] = focus
            code, plan = self.request("POST", "/v1/resolve", payload)
            self.assertEqual((code, plan["action"], plan["projects"]), (200, "browse", ["trading"]))
            self.assertEqual([row["id"] for row in plan["choices"]], [trading])
        self.gateway.suggest.assert_not_called()
        self.assertEqual(set(row["id"] for row in self.gateway.store.conversations()), {trading, buildapp})
        self.assertEqual(self.calls, [])

    def test_model_can_rank_a_scoped_semantic_match_but_only_as_a_choice(self):
        older = str(uuid.uuid4())
        newer = str(uuid.uuid4())
        self.gateway.store.add_conversation(older, "trading", "Validación OR30", "claude", updated=1)
        self.gateway.store.add_conversation(newer, "trading", "Paridad de datos", "openai", updated=2)
        self.gateway.store.add_conversation(str(uuid.uuid4()), "roberto", "Sesión inicial", "openai")
        self.gateway.suggest = Mock(return_value=1)
        _, plan = self.request("POST", "/v1/resolve", {"text": "Dalio, repasa el rango de apertura"})
        self.assertEqual((plan["action"], [row["id"] for row in plan["choices"]]),
                         ("choose", [older, newer]))
        self.gateway.suggest.assert_called_once()
        _, options = self.gateway.suggest.call_args.args
        self.assertEqual([row["id"] for row in options], [newer, older])
        self.assertEqual(self.calls, [])

    def test_speak_opens_precise_threads_and_keeps_the_instruction_for_that_same_thread(self):
        amt2, amt20, native = (str(uuid.uuid4()) for _ in range(3))
        self.gateway.store.add_conversation(amt2, "trading", "Trading - AMT 2", "openai", thread=native)
        self.gateway.store.add_conversation(amt20, "trading", "Trading - AMT 20", "openai")
        self.gateway.suggest = Mock(return_value=None)

        def speak(text):
            code, plan = self.request("POST", "/v1/resolve", {"text": text, "speak": True})
            self.assertEqual(code, 200)
            return plan

        for reference in ("AMT 2", "amt dos"):
            opened = speak("Hola Dalio, sigue por donde íbamos en " + reference)
            self.assertEqual((opened["action"], opened["conversation"]["id"]), ("open", amt2))
            self.assertNotIn("instruction", opened)
        ambiguous = speak("Hola Dalio, sigamos donde estábamos de los AMT")
        self.assertEqual(ambiguous["action"], "browse")
        self.assertEqual({row["id"] for row in ambiguous["choices"]}, {amt2, amt20})
        work = "quiero que pruebes la última estrategia, pero en 2025 ahora"
        clarification = speak("Hola Dalio, sigamos donde estábamos de los AMT, " + work)
        self.assertEqual((clarification["action"], clarification["instruction"]), ("choose", work))
        self.assertEqual(self.gateway.suggest.call_args.args[0], "Hola Dalio, sigamos donde estábamos de los AMT")
        confirmed = speak("Hola Dalio, sigamos donde estábamos en AMT 2, " + work)
        self.assertEqual((confirmed["action"], confirmed["instruction"], confirmed["conversation"]["id"]),
                         ("resume", work, amt2))
        denied = speak("Hola Dalio, sigamos donde estábamos en AMT 2, no quiero que pruebes nada")
        self.assertEqual((denied["action"], denied["conversation"]["id"]), ("open", amt2))
        joined = speak("Hola Dalio, retoma AMT 2 y prueba la última estrategia en 2025")
        self.assertEqual((joined["action"], joined["instruction"]), ("resume", "prueba la última estrategia en 2025"))
        self.assertEqual(self.calls, [])
        status, ticket = self.request("POST", "/v1/jobs", {
            "id": str(uuid.uuid4()), "persona": "trading", "conversation": confirmed["conversation"]["id"],
            "text": confirmed["instruction"], "fast": False,
        })
        self.assertEqual(status, 202)
        result = self.finished(ticket["id"])
        self.assertEqual((result["status"], result["text"], result["conversation"]), ("completed", work, amt2))
        self.assertEqual(self.calls, [(self.paths.trading, native, False)])

    def test_repo_entry_only_opens_while_entry_plus_prompt_extracts_instruction(self):
        mm2 = str(uuid.uuid4())
        mm3 = str(uuid.uuid4())
        self.gateway.store.add_conversation(mm2, "trading", "AMT MM2", "openai")
        self.gateway.store.add_conversation(mm3, "trading", "AMT MM3", "openai")

        def speak(text):
            code, plan = self.request("POST", "/v1/resolve", {"text": text, "language": "es", "speak": True})
            self.assertEqual(code, 200)
            return plan

        for phrase in (
            "quiero ir al repo de amt mm2 de trading",
            "quiero entrar al repo de amt mm2 de trading",
            "Hola Dalio, entra al repo AMT MM2",
        ):
            opened = speak(phrase)
            self.assertEqual((opened["action"], opened["conversation"]["id"]), ("open", mm2), phrase)
            self.assertNotIn("instruction", opened, phrase)

        ambiguous = speak("quiero entrar al repo de los AMT de trading")
        self.assertEqual(ambiguous["action"], "browse")
        self.assertNotIn("instruction", ambiguous)

        routed = speak("Hola Dalio, entra al repo AMT MM2 y sigue el trabajo existente")
        self.assertEqual(
            (routed["action"], routed["conversation"]["id"], routed["instruction"]),
            ("resume", mm2, "sigue el trabajo existente"),
        )
        analyzed = speak("Hola Dalio, entra al repo AMT MM2 y analiza los resultados")
        self.assertEqual(
            (analyzed["action"], analyzed["conversation"]["id"], analyzed["instruction"]),
            ("resume", mm2, "analiza los resultados"),
        )
        self.assertEqual(self.calls, [])

    def test_other_threads_can_run_and_a_cut_blocks_the_already_queued_follow_up(self):
        started, release = threading.Event(), threading.Event()
        observed = []

        def run(_agent, *, text, remember, **_):
            if "primero" in text:
                started.set()
                release.wait(5)
                raise UnconfirmedTurn("sin confirmar")
            observed.append(text.rsplit("\n", 1)[-1])
            remember(str(uuid.uuid4()))
            return Completion("listo")

        ident_a, ident_b = str(uuid.uuid4()), str(uuid.uuid4())
        for ident in (ident_a, ident_b):
            self.gateway.store.add_conversation(ident, "roberto", ident, "openai")

        def send(destination, text):
            code, ticket = self.request("POST", "/v1/jobs", {
                "id": str(uuid.uuid4()), "persona": "roberto", "conversation": destination,
                "text": text, "fast": False,
            })
            self.assertEqual(code, 202)
            return ticket["id"]

        with patch.object(FakeAgent, "run", run):
            try:
                first = send(ident_a, "primero")
                self.assertTrue(started.wait(2))
                queued = send(ident_a, "segundo del mismo hilo")
                other = send(ident_b, "otra conversación")
                self.assertEqual(self.finished(other)["status"], "completed")
                self.assertEqual(self.request("GET", "/v1/jobs/" + queued)[1]["status"], "queued")
            finally:
                release.set()
            self.assertEqual(self.finished(first)["status"], "interrupted")
            self.assertEqual(self.finished(queued)["status"], "failed")
        self.assertEqual(observed, ["User request: otra conversación"])

    def test_persists_threads_isolates_history_and_deduplicates_retries(self):
        first = self.submit("roberto", "estado", fast=True)
        self.assertEqual(self.submit("roberto", "estado", fast=True, ident=first), first)
        complete = self.finished(first)
        self.assertEqual((complete["usage"], complete["cached_input"]), (725, 600))
        self.assertEqual((complete["input_tokens"], complete["output_tokens"]), (700, 25))
        for persona in ("jarvis", "roberto"):
            self.assertEqual(self.finished(self.submit(persona, "continúa"))["status"], "completed")
        self.assertEqual(self.request("POST", "/v1/jobs", {
            "id": first, "persona": "jarvis", "text": "estado", "fast": True,
        })[0], 400)
        self.assertEqual(self.calls, [
            (self.paths.roberto, None, True),
            (self.paths.jarvis, None, False),
            (self.paths.roberto, "roberto-thread", False),
        ])
        code, body = self.request("GET", "/v1/history/jarvis")
        self.assertEqual(code, 200)
        self.assertEqual([job["persona"] for job in body["jobs"]], ["jarvis"])

    def test_quota_question_uses_zero_model_tokens(self):
        ticket = self.finished(self.submit("jarvis", "¿Cómo van las cuotas?"))
        self.assertEqual(ticket["status"], "completed")
        self.assertEqual(ticket["usage"], 0)
        self.assertIn("Gemini", ticket["answer"])
        fast = self.finished(self.submit("roberto", "¿Cuánta cuota me queda?", fast=True))
        self.assertEqual((fast["usage"], fast["model"]), (0, None))
        self.assertEqual(self.calls, [])

    def test_service_health_question_never_starts_a_model(self):
        ticket = self.finished(self.submit("jarvis", "funcionas bien?"))
        self.assertEqual((ticket["status"], ticket["usage"], ticket["model"]), ("completed", 0, None))
        self.assertIn("Jarvis", ticket["answer"])
        english = self.finished(self.submit("jarvis", "Are you there?"))
        self.assertIn("The service is online", english["answer"])
        self.assertEqual(english["usage"], 0)
        self.assertEqual(self.calls, [])

    def test_new_projects_keep_separate_paths_and_threads(self):
        for persona in ("trading", "rato", "trading"):
            self.assertEqual(self.finished(self.submit(persona, "Lee el documento de ejemplo"))["status"], "completed")
        self.assertEqual(self.calls, [
            (self.paths.trading, None, False), (self.paths.rato, None, False),
            (self.paths.trading, "trading-thread", False),
        ])
        status = self.finished(self.submit("rato", "¿Cómo van mis encargos?"))
        self.assertEqual(status["usage"], 0)
        self.assertIn("Rato al Sol", status["answer"])
        self.assertEqual(len(self.calls), 3)

    def test_claude_isolates_the_personal_profile(self):
        self.gateway.decide = lambda *_: Decision("claude-opus-5-5", "medium", provider="claude")
        self.gateway.claude = Mock(return_value=Completion("Claude listo", 27))
        personal = self.finished(self.submit("jarvis", "Responde con Claude"))
        other = self.finished(self.submit("roberto", "Responde con Claude"))
        self.assertEqual((personal["provider"], personal["status"]), ("claude", "completed"))
        self.assertEqual(other["status"], "failed")
        self.gateway.claude.assert_called_once()
        self.assertEqual(self.calls, [])

    def test_unconfirmed_turn_is_not_reexecuted(self):
        ident = self.submit("roberto", "corte")
        self.assertEqual(self.finished(ident)["status"], "interrupted")
        self.submit("roberto", "corte", ident=ident)
        self.assertEqual(len(self.calls), 1)


class QuotaAndRouting(unittest.TestCase):
    def test_pairing_code_can_be_read_while_the_gateway_owns_the_service_lock(self):
        from gateway.server import main
        with TemporaryDirectory() as directory:
            state = Path(directory)
            code = "x" * 43
            (state / "device-token").write_text(code)
            with (state / "lock").open("a") as service_lock:
                fcntl.flock(service_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with patch("sys.argv", ["matt", "--state", directory, "--show-token"]), \
                        patch("os.isatty", return_value=True), patch("builtins.print") as output:
                    main()
                    output.assert_called_once_with(code)

    def test_semantic_selector_requires_a_strong_unique_match(self):
        self.assertEqual(pick_candidate([0.228, 0.455, 0.008]), 1)
        for uncertain in ([0.28, 0.07], [0.8, 0.8], [0.56, 0.51], [float("nan"), 0.2], [0.88]):
            self.assertIsNone(pick_candidate(uncertain))

    def test_new_assistant_names_route_to_existing_projects(self):
        projects = ("trading", "rato")
        rows = [
            {"id": "trading", "persona": "trading", "provider": "openai", "title": "Review notes"},
            {"id": "rato", "persona": "rato", "provider": "claude", "title": "Review notes"},
        ]
        for name, expected in (("Dalio", "trading"), ("Trading", "trading"),
                               ("Solete", "rato"), ("Rato al Sol", "rato")):
            with self.subTest(name=name):
                result = resolve(f"Hola {name}, retoma Review notes", None, rows, projects)
                self.assertEqual(result["action"], "resume")
                self.assertEqual(result["conversation"]["id"], expected)

    def test_english_voice_continues_or_clarifies_without_opening_the_wrong_thread(self):
        rows = [
            {"id": "1", "persona": "roberto", "provider": "openai", "title": "Apple login"},
            {"id": "2", "persona": "roberto", "provider": "claude", "title": "Android login"},
        ]
        available = ["jarvis", "roberto"]
        exact = resolve("Continue the Apple login in BuildApp", None, rows, available, language="en")
        self.assertEqual((exact["action"], exact["conversation"]["id"]), ("resume", "1"))
        vague = resolve("Continue the login in BuildApp", None, rows, available, language="en")
        self.assertEqual((vague["action"], vague["prompt"]), ("choose", "Apple login or Android login?"))
        fresh = resolve("Open a new conversation about onboarding in BuildApp with Claude",
                        None, rows, available, language="en")
        self.assertEqual((fresh["action"], fresh["persona"], fresh["provider"]), ("new", "roberto", "claude"))

    def test_migrates_old_jobs_and_native_thread_id_without_a_duplicate(self):
        with TemporaryDirectory() as directory:
            file = Path(directory) / "old.sqlite"
            old_thread = str(uuid.uuid4())
            old_job = str(uuid.uuid4())
            with sqlite3.connect(file) as db:
                db.executescript("""
                    CREATE TABLE threads(persona TEXT PRIMARY KEY, id TEXT NOT NULL);
                    CREATE TABLE jobs(id TEXT PRIMARY KEY, persona TEXT NOT NULL, text TEXT NOT NULL,
                    fast INTEGER NOT NULL, created_at INTEGER NOT NULL, status TEXT NOT NULL, model TEXT,
                    effort TEXT, answer TEXT, usage INTEGER, error TEXT);
                """)
                db.execute("INSERT INTO threads VALUES ('roberto', ?)", (old_thread,))
                db.execute("INSERT INTO jobs(id,persona,text,fast,created_at,status) VALUES (?, 'roberto', 'antes', 0, 1, 'completed')", (old_job,))
            store = Store(file)
            session = Session("openai", old_thread, "roberto", directory, "Sesión antigua", 2)
            store.add_conversation(session.id, session.persona, session.title, session.provider, session.thread, session.cwd)
            store = Store(file)
            row, = store.conversations()
            self.assertEqual(store.conversation(row["id"])["thread"], old_thread)
            self.assertEqual(store.conversation_history(row["id"])[0]["id"], old_job)

    def test_import_drops_other_projects_sidechains_and_path_aliases(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / "repo"
            root.mkdir()
            outside = home / "other"
            outside.mkdir()
            (root / "alias").symlink_to(outside, target_is_directory=True)
            sources = home / ".claude/projects" / re.sub(r"[^a-zA-Z0-9-]", "-", str(root))
            sources.mkdir(parents=True)
            for cwd, sidechain in ((root, False), (root, True), (root / "alias", False), (outside, False)):
                thread = str(uuid.uuid4())
                (sources / f"{thread}.jsonl").write_text(json.dumps({
                    "type": "user", "cwd": str(cwd), "sessionId": thread, "isSidechain": sidechain,
                    "message": {"content": "Primer trabajo"},
                }) + "\n")
            self.assertIsNone(project_for(str(root / "alias"), {root: "roberto"}))
            discovered, = list(claude_projects(home, {root: "roberto"}))
            self.assertEqual((discovered.persona, discovered.cwd), ("roberto", str(root)))

    def test_discovers_local_repos_and_opens_the_named_project(self):
        from gateway.catalog import SessionCatalog
        with TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / "code" / "Apps" / "Weather Lab"
            root.mkdir(parents=True)
            (home / "code" / ".git").mkdir()
            (root / ".git").mkdir()
            outside = home / "other"
            outside.mkdir()
            (outside / ".git").mkdir()
            (root.parent / "escape").symlink_to(outside, target_is_directory=True)
            catalog = SessionCatalog(home, Paths(home / "workspace", home / "buildapp"), None)
            self.assertEqual(catalog.describe(str(root)), ("jarvis", "Weather Lab"))
            self.assertIsNone(catalog.describe(str(root.parent / "escape")))
            rows = [
                {"id": "weather", "persona": "jarvis", "project": "Weather Lab", "provider": "openai", "title": "Forecast API"},
                {"id": "other", "persona": "jarvis", "project": "Other repo", "provider": "openai", "title": "Forecast API"},
            ]
            result = resolve("Sigue con Forecast API en Weather Lab", None, rows, ["jarvis"], speak=True)
            self.assertEqual((result["action"], result["conversation"]["id"]), ("open", "weather"))
            self.assertEqual(resolve("Sigue con esta conversación", None, rows, ["jarvis"], speak=True)["action"], "browse")

    def test_an_unmatched_continuation_asks_and_explicit_new_uses_its_provider(self):
        only = {"id": "1", "persona": "roberto", "provider": "openai", "title": "Login Android"}
        route = resolve("Sigue con el presupuesto de BuildApp", None, [only], ["jarvis", "roberto"])
        self.assertEqual(route["action"], "choose")
        new = resolve("Abre un hilo nuevo en BuildApp con Claude sobre presupuestos", None, [only], ["jarvis", "roberto"])
        self.assertEqual((new["action"], new["persona"], new["provider"]), ("new", "roberto", "claude"))
        for utterance in ("No abras un hilo nuevo en BuildApp",
                          "Compara la conversación nueva de BuildApp con la anterior",
                          "No necesito un hilo nuevo", "Empecemos de cero con el cálculo",
                          "Start from scratch and recalculate the balance"):
            self.assertNotEqual(resolve(utterance, None, [only], ["jarvis", "roberto"])["action"], "new")

    def test_existing_state_is_reused_until_the_new_directory_exists(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            new = home / ".local/state/matt"
            legacy = new.with_name("jarvis-personal")
            self.assertEqual(state_directory(home), new)
            legacy.mkdir(parents=True)
            self.assertEqual(state_directory(home), legacy)
            new.mkdir()
            self.assertEqual(state_directory(home), new)

    def test_claude_credit_flag_must_be_fresh_bound_and_explicitly_off(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            settings = {
                "oauthAccount": {"accountUuid": "current"},
                "cachedUsageUtilization": {"accountUuid": "current", "fetchedAtMs": 1000000,
                                           "utilization": {"extra_usage": {"is_enabled": False}}},
            }
            file = home / ".claude.json"
            file.write_text(json.dumps(settings))
            self.assertTrue(included_only(home, now=1100))
            self.assertFalse(included_only(home, now=1181))
            for flag in (True, None):
                settings["cachedUsageUtilization"]["utilization"]["extra_usage"]["is_enabled"] = flag
                file.write_text(json.dumps(settings))
                self.assertFalse(included_only(home, now=1100))
            settings["cachedUsageUtilization"]["utilization"]["extra_usage"]["is_enabled"] = False
            settings["oauthAccount"]["accountUuid"] = "another"
            file.write_text(json.dumps(settings))
            self.assertFalse(included_only(home, now=1100))

    def test_only_unique_fresh_verified_windows_are_exposed(self):
        row = {
            "provider": "codex", "quota_origin": "codex_official_cli", "status": "ok",
            "identity_verified": True, "fetched_at": 1000, "account_id": "not-for-phone",
            "windows": [{"used_percent": 27, "resets_at": 3000, "label": "WEEK"}],
        }
        self.assertEqual(normalize_quotas({"accounts": {"a": row}}, now=1001)[0], {
            "provider": "codex", "windows": [{"label": "WEEK", "remaining": 73, "resets_at": 3000}],
            "observed_at": 1000,
        })
        self.assertFalse(normalize_quotas({"accounts": {"a": row, "b": row}}, now=1001)[0]["windows"])
        self.assertFalse(normalize_quotas({"accounts": {"a": row}}, now=1481)[0]["windows"])
        row["quota_origin"] = "estimate"
        self.assertFalse(normalize_quotas({"accounts": {"a": row}}, now=1001)[0]["windows"])

    def test_gemini_cache_origin_and_reset(self):
        with TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / ".config/token-tv/offline"
            root.mkdir(parents=True)
            path = root / "gemini-official.json"
            gemini_home = home / ".gemini/antigravity-cli"
            record = {"source": "gemini_agy_statusline", "origin": "wrong", "fetched_at": 800,
                      "windows": [{"label": "WEEK", "used_percent": 20, "resets_at": 1200}]}
            path.write_text(json.dumps(record))
            self.assertIsNone(read_gemini_quota(home))
            record["origin"] = hashlib.sha256(str(gemini_home).encode()).hexdigest()
            path.write_text(json.dumps(record))
            row = read_gemini_quota(home)
            self.assertEqual(normalize_quotas({}, row, now=1000)[2]["windows"][0]["remaining"], 80)
            self.assertEqual(normalize_quotas({}, row, now=1200)[2]["windows"], [])

    def test_snapshot_does_not_follow_redirects(self):
        seen = []

        class FakeMonitor(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                seen.append(self.path)
                self.send_response(302 if self.path == "/snapshot" else 200)
                self.send_header("Location", "/private")
                self.end_headers()

        with ThreadingHTTPServer(("127.0.0.1", 0), FakeMonitor) as server:
            serving = threading.Thread(target=server.serve_forever, daemon=True)
            serving.start()
            try:
                result = load_quotas(f"http://127.0.0.1:{server.server_port}/snapshot")
            finally:
                server.shutdown()
                serving.join()
        self.assertEqual(seen, ["/snapshot"])
        self.assertEqual(result, normalize_quotas({}))

    def test_router_cannot_switch_provider_or_billing(self):
        mock = Mock(returncode=0)
        decision = {"status": "ready", "provider": "openai", "access": "chatgpt_subscription",
                    "model": "gpt-6.2-sol", "effort": "medium"}
        with patch("gateway.server.subprocess.run", return_value=mock):
            mock.stdout = json.dumps(decision)
            self.assertEqual(route(["selector"], "/work", "consulta"), Decision("gpt-6.2-sol", "medium"))
            for mutation in ({"provider": "anthropic"}, {"access": "paid_api"}, {"model": "unknown"}):
                mock.stdout = json.dumps(decision | mutation)
                with self.assertRaises(AgentUnavailable):
                    route(["selector"], "/work", "consulta")

    def test_turbo_and_unverified_budget_stop_before_dispatch(self):
        with patch("gateway.server.route") as select:
            with self.assertRaises(AgentUnavailable):
                plan_request(["selector"], "/work", "consulta", normalize_quotas({}), False)
            quotas = [{"provider": "codex", "windows": [{"remaining": 40}, {"remaining": 19}]}]
            with self.assertRaises(AgentUnavailable):
                plan_request(["selector"], "/work", "consulta", quotas, True)
            select.assert_not_called()
            plan_request(["selector"], "/work", "consulta", quotas, False)
            select.assert_called_once_with(["selector"], "/work", "consulta", 19)

    def test_explicit_neon_remains_blocked_without_substituting_codex(self):
        response = Mock(returncode=3, stdout=json.dumps({
            "status": "blocked", "provider": "gemini", "requested_model": "gemini-4-neon-xhigh",
        }))
        with patch("gateway.server.subprocess.run", return_value=response):
            with self.assertRaisesRegex(AgentUnavailable, "Neon XHigh"):
                route(["selector"], "/work", "Usa Neon XHigh", 73)


class CodexContract(unittest.TestCase):
    def test_library_discovery_follows_codex_cursors(self):
        client = Codex("codex", "/work")
        calls = []

        def call(method, params):
            calls.append((method, dict(params)))
            if method == "account/read":
                return {"account": {"type": "chatgpt"}}
            if not params.get("cursor"):
                return {"data": [{"id": "new"}], "nextCursor": "older"}
            return {"data": [{"id": "old"}]}

        client.call = call
        self.assertEqual(list(client.list_threads()), [{"id": "new"}, {"id": "old"}])
        self.assertEqual(calls[-1][1]["cursor"], "older")

    def test_subscription_gate_uses_current_ordinary_quota(self):
        now = time.time()
        rate = {"rateLimits": {"primary": {"usedPercent": 12, "resetsAt": now + 500}}}
        self.assertTrue(ordinary_usage_available(rate))
        self.assertFalse(ordinary_usage_available(rate | {"ordinaryUsageAllowed": False}))
        rate["rateLimits"]["primary"]["resetsAt"] = now - 30
        self.assertFalse(ordinary_usage_available(rate))
        self.assertFalse(ordinary_usage_available({}))

    def test_read_only_turn_carries_turbo_and_filters_other_threads(self):
        client = Codex("codex", "/work")
        limits = {"rateLimits": {"primary": {"usedPercent": 40, "resetsAt": time.time() + 500}}}
        client.call = Mock(side_effect=[
            {"account": {"type": "chatgpt"}}, limits,
            {"thread": {"id": "mine"}}, {"turn": {"id": "this-one"}},
        ])
        client.receive = Mock(side_effect=[
            {"method": "item/completed", "params": {"threadId": "different", "turnId": "this-one",
             "item": {"type": "agentMessage", "text": "foreign"}}},
            {"method": "item/completed", "params": {"threadId": "mine", "turnId": "this-one",
             "item": {"type": "agentMessage", "text": "own"}}},
            {"method": "thread/tokenUsage/updated", "params": {"threadId": "mine", "turnId": "this-one",
             "tokenUsage": {"last": {"totalTokens": 74, "cachedInputTokens": 40}}}},
            {"method": "model/rerouted", "params": {"threadId": "mine", "turnId": "this-one",
             "fromModel": "gpt-6.2-sol", "toModel": "gpt-6.1-sol"}},
            {"method": "turn/completed", "params": {"threadId": "mine",
             "turn": {"id": "this-one", "status": "completed"}}},
        ])
        remembered = Mock()
        result = client.run(thread=None, model="gpt-6.2-sol", effort="medium", fast=True,
                            text="consulta", remember=remembered)
        self.assertEqual(result, Completion("own", 74, 40, rerouted_model="gpt-6.1-sol"))
        remembered.assert_called_once_with("mine")
        start = client.call.call_args_list[2].args[1]
        self.assertEqual(start["sandbox"], "read-only")
        turn = client.call.call_args.args[1]
        self.assertEqual(turn["serviceTierForTurn"], "priority")
        self.assertEqual(turn["sandboxPolicy"], {"type": "readOnly", "networkAccess": False})
        self.assertEqual(turn["approvalsReviewer"], "auto_review")

    def test_usage_receipt_counts_the_current_turn_instead_of_the_latest_request(self):
        client = Codex("codex", "/work")
        client.call = Mock(return_value={"turn": {"id": "turn"}})

        def usage_event(total, last, turn="turn"):
            def counts(values):
                return dict(zip(
                    ("totalTokens", "inputTokens", "outputTokens", "cachedInputTokens"),
                    values, strict=True,
                ))
            return {"method": "thread/tokenUsage/updated", "params": {
                "threadId": "thread", "turnId": turn,
                "tokenUsage": {"total": counts(total), "last": counts(last)},
            }}

        first = usage_event((110, 82, 28, 58), (10, 7, 3, 5))
        second = usage_event((130, 99, 31, 68), (20, 17, 3, 10))
        client.receive = Mock(side_effect=[
            first, second, second, first,
            usage_event((150, 115, 35, 75), (20, 16, 4, 7), turn="other"),
            {"method": "item/completed", "params": {"threadId": "thread", "turnId": "turn",
             "item": {"type": "agentMessage", "text": "done"}}},
            {"method": "turn/completed", "params": {"threadId": "thread",
             "turn": {"id": "turn", "status": "completed"}}},
        ])
        result = client._turn("thread", "model", "medium", False, "example", {})
        self.assertEqual(result, Completion("done", 30, 15, 24, 6))

    def test_lost_socket_after_submit_is_an_unknown_outcome(self):
        client = Codex("codex", "/work")
        client.call = Mock(side_effect=[
            {"account": {"type": "chatgpt"}},
            {"rateLimits": {"primary": {"usedPercent": 40, "resetsAt": time.time() + 500}}},
            {}, Disconnected("proxy cerrado"),
        ])
        with self.assertRaises(UnconfirmedTurn):
            client.run(thread="old", model="gpt-6.2-sol", effort="medium", fast=False,
                       text="consulta", remember=Mock())
        self.assertEqual(client.call.call_args.args[1]["serviceTierForTurn"], "default")


if __name__ == "__main__":
    unittest.main()
