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
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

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

    def test_an_unmatched_continuation_asks_and_explicit_new_uses_its_provider(self):
        only = {"id": "1", "persona": "roberto", "provider": "openai", "title": "Login Android"}
        route = resolve("Sigue con el presupuesto de BuildApp", None, [only], ["jarvis", "roberto"])
        self.assertEqual(route["action"], "choose")
        new = resolve("Abre un hilo nuevo en BuildApp con Claude sobre presupuestos", None, [only], ["jarvis", "roberto"])
        self.assertEqual((new["action"], new["persona"], new["provider"]), ("new", "roberto", "claude"))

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
