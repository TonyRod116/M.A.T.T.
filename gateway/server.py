"""Local pilot gateway. Access from an iPhone requires private HTTPS."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import argparse
import fcntl
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import subprocess
from threading import Lock
import time
import unicodedata
from http.client import HTTPConnection, HTTPException
import uuid

from .claude import included_only as claude_included_only, run_claude
from .catalog import SessionCatalog
from .codex import AgentUnavailable, Codex, Completion, UnconfirmedTurn
from .conversations import choice_prompt, local_suggestion, normalize, resolve, title_for


PERSONAS = {
    "jarvis": ("Jarvis", "General", "Lead with the conclusion and a practical next step."),
    "roberto": ("Roberto", "BuildApp", "Explain the current state and supporting evidence precisely."),
    "trading": ("Trading", "MTM Trading", "Explain documentation and code. Keep brokerage, market data, research data, campaigns and live execution outside this scope."),
    "rato": ("Rato al Sol", "Rato al Sol", "Explain product, design and code decisions concretely."),
}
MODELS = {"gpt-6-luna", "gpt-5.6-terra", "gpt-6.1-terra", "gpt-6-sol", "gpt-6.1-sol",
          "gpt-6.2-sol", "gpt-6-astra", "gpt-6.2-astra"}
FAST_MODELS = MODELS - {"gpt-5.6-terra"}
EFFORTS = {"low", "medium", "high", "xhigh", "max", "ultra"}
CLAUDE_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5"}
QUOTA_ORIGINS = {
    "codex": {"codex_official_cli"},
    "claude": {"claude_official_cli", "claude_official_statusline", "claude_browser"},
    "gemini": {"gemini_agy_statusline"},
}


class InvalidRequest(ValueError):
    pass


def validate_request(value):
    if not isinstance(value, dict) or set(value) - {"conversation"} != {"id", "persona", "text", "fast"}:
        raise InvalidRequest("Invalid request format.")
    ident, persona, text, fast = (value[key] for key in ("id", "persona", "text", "fast"))
    ident = identifier(ident)
    if not isinstance(persona, str) or persona not in PERSONAS:
        raise InvalidRequest("Unknown assistant.")
    if type(fast) is not bool:
        raise InvalidRequest("Invalid Turbo setting.")
    conversation = identifier(value["conversation"]) if "conversation" in value else None
    return ident, persona, request_text(text), fast, conversation


def identifier(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value):
        return value
    raise InvalidRequest("Invalid identifier.")


def request_text(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 4000 or "\x00" in value:
        raise InvalidRequest("Enter between 1 and 4,000 characters.")
    return value.strip()


@dataclass(frozen=True)
class Decision:
    model: str
    effort: str
    category: str | None = None
    reason: str | None = None
    quota_at_start: float | None = None
    provider: str = "openai"


def route(command, cwd, text, remaining=None, *, personal_claude=None):
    options = [*command, "--stdin", "--repo", str(cwd), "--surface", "jarvis"]
    if remaining is not None:
        options.extend(["--remaining-quota", str(remaining)])
    if personal_claude is not None:
        options.extend(["--personal-claude-quota", str(personal_claude)])
    receipt = subprocess.run(options,
                             input=text, text=True, capture_output=True, timeout=15)
    decision = json.loads(receipt.stdout) if receipt.stdout else {}
    if receipt.returncode:
        if decision.get("requested_model") == "gemini-4-neon-xhigh":
            raise AgentUnavailable("Gemini 4 Neon XHigh is pending verification with included Antigravity usage.")
        if decision.get("provider") == "claude":
            raise AgentUnavailable("Claude subscription access is unavailable for this assistant.")
        if decision.get("reason") == "jarvis_quota_reserve":
            raise AgentUnavailable("Jarvis is reserving usage for priority work. Try a focused question or wait for the reset.")
        if decision.get("reason") == "jarvis_quota_exhausted":
            raise AgentUnavailable("The included Codex allowance is exhausted.")
        raise AgentUnavailable("No authorized route was available.")
    provider, access, model = (decision.get(key) for key in ("provider", "access", "model"))
    codex = provider == "openai" and access == "chatgpt_subscription" and model in MODELS
    claude = (provider == "claude" and access == "subscription_cli" and model in CLAUDE_MODELS
              and personal_claude is not None)
    if decision.get("status") != "ready" or not (codex or claude) or decision.get("effort") not in EFFORTS:
        raise AgentUnavailable("No authorized subscription route is available for this request.")
    return Decision(decision["model"], decision["effort"], decision.get("category"),
                    decision.get("reason"), personal_claude if claude else remaining, provider)


def plan_request(command, cwd, text, quotas, fast, *, personal_claude=False):
    row = next(row for row in quotas if row["provider"] == "codex")
    remaining = min((window["remaining"] for window in row["windows"]), default=None)
    claude = next((item for item in quotas if item["provider"] == "claude"), {})
    claude_remaining = (
        min((window["remaining"] for window in claude["windows"]), default=None)
        if personal_claude and not fast and claude.get("observed_at")
        and 0 <= time.time() - claude["observed_at"] <= 180
        and {window["label"] for window in claude["windows"]} == {"5H", "WEEK"}
        else None
    )
    if remaining is None and claude_remaining is None:
        raise AgentUnavailable("Codex usage is unconfirmed. Try again after the usage monitor updates.")
    if fast and (remaining is None or remaining <= 20):
        raise AgentUnavailable("The included allowance is too low for Turbo. You can submit this request in normal mode.")
    if claude_remaining is not None:
        decision = route(command, cwd, text, remaining, personal_claude=claude_remaining)
        if decision.provider == "openai" and remaining is None:
            raise AgentUnavailable("Codex usage is unconfirmed.")
        return decision
    return route(command, cwd, text, remaining)


def decide_claude(quotas, text):
    row = next((row for row in quotas if row["provider"] == "claude"), {})
    stamp = row.get("observed_at")
    windows = {entry["label"]: entry["remaining"] for entry in row.get("windows", ())}
    if not stamp or not 0 <= time.time() - stamp <= 180 or set(windows) != {"5H", "WEEK"}:
        raise AgentUnavailable("Claude needs recent readings for both usage windows.")
    remaining = min(windows.values())
    if remaining <= 0:
        raise AgentUnavailable("The included Claude allowance is exhausted.")
    wording = normalize(text)
    if re.search(r"\b(?:con|usa|utiliza|modelo) (?:codex|gemini|antigravity)\b", wording):
        raise AgentUnavailable("Start a new conversation to switch providers.")
    requested = re.search(r"\b(?:con|usa|utiliza|modelo) (?:claude )?(opus|sonnet)\b", wording)
    complex_task = bool(re.search(r"\b(?:audita|auditoria|arquitectura|investiga|diagnostica|revisa a fondo)\b", wording))
    opus = requested[1] == "opus" if requested else complex_task and remaining > 20
    model = "claude-opus-5-5" if opus else "claude-sonnet-5-5"
    explicit = re.search(r"\besfuerzo (bajo|medio|alto|maximo|xhigh|max)\b", wording)
    effort = {"bajo": "low", "medio": "medium", "alto": "high", "maximo": "max"}.get(
        explicit[1], explicit[1]) if explicit else "high" if opus and complex_task else "medium"
    category = "explicit" if requested or explicit else "complex" if complex_task else "routine"
    return Decision(model, effort, category, "continuidad_claude", remaining, "claude")


def normalize_quotas(snapshot, gemini=None, now=None):
    now = time.time() if now is None else now
    if not isinstance(snapshot, dict):
        snapshot = {}
    accounts = snapshot.get("accounts")
    accounts = list(accounts.values()) if isinstance(accounts, dict) else []
    result = []
    for provider, origins in QUOTA_ORIGINS.items():
        rows = [row for row in accounts if isinstance(row, dict) and row.get("provider") == provider]
        if provider == "gemini" and isinstance(gemini, dict):
            rows = [gemini]
        row = rows[0] if len(rows) == 1 else {}
        stamp = row.get("fetched_at")
        max_age = 7 * 86400 if provider == "gemini" else 480
        fresh = type(stamp) in (int, float) and 0 <= now - stamp <= max_age
        windows = []
        readings = row.get("windows")
        origin = row.get("quota_origin")
        if (fresh and row.get("status") == "ok" and row.get("identity_verified") is True
                and isinstance(origin, str) and origin in origins and isinstance(readings, list)):
            for window in readings:
                if not isinstance(window, dict):
                    continue
                used, reset, label = (window.get(k) for k in ("used_percent", "resets_at", "label"))
                if (type(used) in (int, float) and 0 <= used <= 100
                        and type(reset) in (int, float) and math.isfinite(reset) and reset > now
                        and label in ("WEEK", "5H")):
                    windows.append({"label": label, "remaining": 100 - used, "resets_at": reset})
        windows = [entries[0] for label in ("WEEK", "5H")
                   if len(entries := [item for item in windows if item["label"] == label]) == 1]
        result.append({"provider": provider, "windows": windows,
                       "observed_at": stamp if windows else None})
    return result


def read_gemini_quota(home):
    path = home / ".config/token-tv/offline/gemini-official.json"
    try:
        with path.open("rb") as stream:
            data = stream.read(256001)
        value = json.loads(data) if len(data) <= 256000 else None
    except (OSError, ValueError):
        return None
    origin = hashlib.sha256(str((home / ".gemini/antigravity-cli").resolve()).encode()).hexdigest()
    if (not isinstance(value, dict) or value.get("source") != "gemini_agy_statusline"
            or value.get("origin") != origin):
        return None
    return {"quota_origin": value["source"], "status": "ok", "identity_verified": True,
            "fetched_at": value.get("fetched_at"), "windows": value.get("windows")}


def load_quotas(url, gemini=None):
    if not url:
        return normalize_quotas({}, gemini)
    match = re.fullmatch(r"http://127\.0\.0\.1:(\d{1,5})/snapshot", url)
    if not match or not 0 < int(match[1]) <= 65535:
        raise ValueError("La fuente de cuotas debe ser el monitor local de WSL.")
    local = HTTPConnection("127.0.0.1", int(match[1]), timeout=2)
    try:
        local.request("GET", "/snapshot")
        with local.getresponse() as response:
            data = response.read(1048577) if response.status == 200 else b""
        return normalize_quotas(json.loads(data) if len(data) <= 1048576 else {}, gemini)
    except (OSError, ValueError, HTTPException):
        return normalize_quotas({}, gemini)
    finally:
        local.close()


@dataclass(frozen=True)
class Paths:
    jarvis: Path
    roberto: Path
    trading: Path | None = None
    rato: Path | None = None

    def for_persona(self, persona):
        return getattr(self, persona)


class Store:
    def __init__(self, file):
        self.file = file
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS threads (persona TEXT PRIMARY KEY, id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, persona TEXT NOT NULL, title TEXT NOT NULL,
                    provider TEXT NOT NULL, thread TEXT, cwd TEXT,
                    updated INTEGER NOT NULL, UNIQUE(provider, thread));
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, persona TEXT NOT NULL, text TEXT NOT NULL,
                    fast INTEGER NOT NULL, created_at INTEGER NOT NULL, status TEXT NOT NULL,
                    model TEXT, effort TEXT, answer TEXT, usage INTEGER, cached_input INTEGER, error TEXT,
                    category TEXT, route_reason TEXT, duration_ms INTEGER, quota_at_start REAL,
                    input_tokens INTEGER, output_tokens INTEGER, rerouted_model TEXT, provider TEXT);
                UPDATE jobs SET status='interrupted',
                    error='The service stopped before confirming the result. Check the original session.'
                    WHERE status IN ('queued','running');
            """)
            existing = {column["name"] for column in db.execute("PRAGMA table_info(jobs)")}
            for column, kind in (("cached_input", "INTEGER"), ("category", "TEXT"),
                                 ("route_reason", "TEXT"), ("duration_ms", "INTEGER"),
                                 ("quota_at_start", "REAL"), ("input_tokens", "INTEGER"),
                                 ("output_tokens", "INTEGER"), ("rerouted_model", "TEXT"), ("provider", "TEXT"),
                                 ("conversation", "TEXT")):
                if column not in existing:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {column} {kind}")
            for persona, (name, _, _) in PERSONAS.items():
                thread = db.execute("SELECT id FROM threads WHERE persona=?", (persona,)).fetchone()
                row = db.execute("SELECT max(created_at) FROM jobs WHERE persona=? AND conversation IS NULL", (persona,)).fetchone()
                if thread or row[0] is not None:
                    ident = self.legacy_id(persona)
                    db.execute("INSERT OR IGNORE INTO conversations VALUES (?, ?, ?, 'openai', ?, NULL, ?)",
                               (ident, persona, f"History for {name}", thread[0] if thread else None, row[0] or 0))
                    db.execute("UPDATE jobs SET conversation=? WHERE persona=? AND conversation IS NULL",
                               (ident, persona))
            db.execute("CREATE INDEX IF NOT EXISTS jobs_conversation ON jobs(conversation)")

    @staticmethod
    def legacy_id(persona):
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"matt:legacy:{persona}"))

    def db(self):
        db = sqlite3.connect(self.file, timeout=10)
        db.row_factory = sqlite3.Row
        return Connection(db)

    def submit(self, ident, persona, text, fast, conversation=None):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            destination = conversation or self.legacy_id(persona)
            row = db.execute("SELECT persona,text,fast,conversation FROM jobs WHERE id=?", (ident,)).fetchone()
            if row:
                if tuple(row) != (persona, text, int(fast), destination):
                    raise InvalidRequest("That identifier belongs to another request.")
                return False
            pending = db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0]
            if pending >= 5:
                raise InvalidRequest("Five requests are already queued or running.")
            now = int(time.time())
            if conversation is None:
                db.execute("INSERT OR IGNORE INTO conversations VALUES (?, ?, ?, 'openai', NULL, NULL, ?)",
                           (destination, persona, f"History for {PERSONAS[persona][0]}", now))
            db.execute("UPDATE conversations SET updated=? WHERE id=?", (now, destination))
            db.execute("INSERT INTO jobs (id,persona,text,fast,created_at,status,conversation) VALUES (?,?,?,?,?,'queued',?)",
                       (ident, persona, text, fast, now, destination))
        return True

    def add_conversation(self, ident, persona, title, provider, thread=None, cwd=None, updated=None):
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO conversations VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (ident, persona, title, provider, thread, cwd, updated or int(time.time())))
            if cwd and thread and updated:
                db.execute("""UPDATE conversations SET title=?, updated=?
                    WHERE provider=? AND thread=? AND persona=? AND cwd=? AND updated<?""",
                           (title, updated, provider, thread, persona, cwd, updated))
            row = db.execute("SELECT * FROM conversations WHERE id=?", (ident,)).fetchone()
            if row is None and thread:
                row = db.execute("SELECT * FROM conversations WHERE provider=? AND thread=?", (provider, thread)).fetchone()
            return dict(row) if row else None

    def conversation(self, ident):
        with self.db() as db:
            row = db.execute("SELECT * FROM conversations WHERE id=?", (ident,)).fetchone()
            return dict(row) if row else None

    def conversations(self):
        with self.db() as db:
            return [public_conversation(dict(row)) for row in db.execute("""
                SELECT c.*, (SELECT status FROM jobs WHERE conversation=c.id ORDER BY rowid DESC LIMIT 1) AS status
                FROM conversations c ORDER BY updated DESC, id LIMIT 250
            """)]

    def conversation_history(self, ident):
        with self.db() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM jobs WHERE conversation=? ORDER BY rowid DESC LIMIT 25", (ident,))]

    def remember_conversation(self, ident, thread):
        with self.db() as db:
            db.execute("UPDATE conversations SET thread=? WHERE id=? AND thread IS NULL", (thread, ident))

    def get(self, ident):
        with self.db() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone()
            return dict(row) if row else None

    def recent(self, persona):
        return self.conversation_history(self.legacy_id(persona))

    def thread(self, persona):
        with self.db() as db:
            row = db.execute("SELECT id FROM threads WHERE persona=?", (persona,)).fetchone()
            return row[0] if row else None

    def previous_answer(self, persona):
        with self.db() as db:
            return db.execute("""SELECT coalesce(provider,'openai') AS provider, answer
                                 FROM jobs WHERE conversation=? AND status='completed' AND model IS NOT NULL
                                 ORDER BY rowid DESC LIMIT 1""", (self.legacy_id(persona),)).fetchone()

    def remember(self, persona, thread):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO threads VALUES (?,?)", (persona, thread))
            db.execute("UPDATE conversations SET thread=? WHERE id=? AND thread IS NULL", (thread, self.legacy_id(persona)))

    def set_job(self, ident, status, *, decision=None, completion=None, duration_ms=None, error=None):
        model, effort, category, reason, quota_at_start = (
            (decision.model, decision.effort, decision.category, decision.reason, decision.quota_at_start)
            if decision else (None, None, None, None, None)
        )
        answer, usage, cached, input_tokens, output_tokens = (
            (completion.answer[:24000], completion.usage, completion.cached_input,
             completion.input_tokens, completion.output_tokens)
            if completion else (None, None, None, None, None)
        )
        with self.db() as db:
            db.execute("""UPDATE jobs SET status=?,model=coalesce(?,model),effort=coalesce(?,effort),
                          category=coalesce(?,category),route_reason=coalesce(?,route_reason),
                          quota_at_start=coalesce(?,quota_at_start),provider=coalesce(?,provider),
                          answer=?,usage=?,cached_input=?,input_tokens=?,output_tokens=?,
                          rerouted_model=?,duration_ms=?,error=? WHERE id=?""",
                       (status, model, effort, category, reason, quota_at_start,
                        decision.provider if decision else None, answer, usage,
                        cached, input_tokens, output_tokens,
                        completion.rerouted_model if completion else None, duration_ms, error, ident))


class Connection:
    def __init__(self, db):
        self.connection = db

    def __enter__(self):
        return self.connection.__enter__()

    def __exit__(self, *exc):
        try:
            return self.connection.__exit__(*exc)
        finally:
            self.connection.close()


def public_conversation(row):
    return {key: row.get(key) for key in ("id", "persona", "title", "provider", "status", "updated")}


class Gateway:
    def __init__(self, store, paths, decide, agent, quotas, claude=None, catalog=None, resume_claude=None,
                 decide_codex=None, suggest=None):
        self.store = store
        self.paths = paths
        self.decide = decide
        self.agent = agent
        self.quotas = quotas
        self.claude = claude
        self.catalog = catalog
        self.resume_claude = resume_claude
        self.decide_codex = decide_codex or decide
        self.suggest = suggest
        self.worker = ThreadPoolExecutor(max_workers=3)
        self.queue_lock = Lock()
        self.queues = {}

    def list_conversations(self):
        if self.catalog:
            self.catalog.refresh(self.import_session)
        rows = self.store.conversations()
        return [row for row in rows if self.paths.for_persona(row["persona"]) is not None]

    def import_session(self, session):
        if session.provider == "claude":
            owned = self.store.conversation(session.thread)
            if owned and owned["provider"] == "claude":
                return
        self.store.add_conversation(session.id, session.persona, session.title, session.provider,
                                    session.thread, session.cwd, session.updated)

    def create_conversation(self, value):
        if set(value) - {"provider"} != {"id", "persona", "title"}:
            raise InvalidRequest("Invalid conversation format.")
        ident = identifier(value["id"])
        persona = value["persona"]
        if not isinstance(persona, str) or persona not in PERSONAS or self.paths.for_persona(persona) is None:
            raise InvalidRequest("The project is unavailable.")
        provider = value.get("provider", "openai")
        if provider not in ("openai", "claude") or provider == "claude" and self.resume_claude is None:
            raise InvalidRequest("This provider does not currently support new conversations in M.A.T.T.")
        title = title_for(request_text(value["title"]))
        row = self.store.add_conversation(ident, persona, title, provider)
        if (row["persona"], row["title"], row["provider"]) != (persona, title, provider):
            raise InvalidRequest("That identifier belongs to a different conversation.")
        return public_conversation(row)

    def resolve(self, value):
        if set(value) - {"focus", "aliases", "language"} != {"text"}:
            raise InvalidRequest("Invalid dictation request.")
        focus = identifier(value["focus"]) if "focus" in value else None
        aliases = value.get("aliases", {})
        language = value.get("language", "es")
        if language not in ("en", "es"):
            raise InvalidRequest("Unsupported voice language.")
        if (not isinstance(aliases, dict) or set(aliases) - PERSONAS.keys()
                or any(not isinstance(v, str) or len(v) > 40 for v in aliases.values())):
            raise InvalidRequest("Invalid project names.")
        rows = self.list_conversations()
        if focus and not any(row["id"] == focus for row in rows):
            row = self.store.conversation(focus)
            if row and self.paths.for_persona(row["persona"]) is not None:
                rows.append(public_conversation(row))
        available = [persona for persona in PERSONAS if self.paths.for_persona(persona) is not None]
        text = request_text(value["text"])
        plan = resolve(text, focus, rows, available, aliases, language=language)
        if plan["action"] == "new" and plan["provider"] is None:
            plan["provider"] = "openai"
            if plan["persona"] == "jarvis" and self.resume_claude:
                try:
                    decision = self.decide(self.paths.jarvis, text, False)
                    if decision.provider == "claude":
                        plan["provider"] = "claude"
                except AgentUnavailable:
                    pass
        options = plan.get("choices", [])
        if self.suggest and len(options) > 1 and len({row["persona"] for row in options}) == 1:
            index = self.suggest(text, options)
            if type(index) is int and 0 < index < len(options):
                options.insert(0, options.pop(index))
                plan["prompt"] = choice_prompt(options, language)
        return plan

    def submit(self, value):
        ident, persona, text, fast, conversation = validate_request(value)
        if conversation:
            row = self.store.conversation(conversation)
            if not row or row["persona"] != persona:
                raise InvalidRequest("The conversation does not belong to that project.")
        key = conversation or self.store.legacy_id(persona)
        with self.queue_lock:
            if self.store.submit(ident, persona, text, fast, conversation):
                pending = self.queues.get(key)
                if pending is None:
                    self.queues[key] = deque()
                    self.worker.submit(self.drain, key, (ident, persona, text, fast, conversation))
                else:
                    pending.append((ident, persona, text, fast, conversation))
        return self.store.get(ident)

    def drain(self, key, job):
        while True:
            self.run(*job)
            interrupted = self.store.get(job[0])["status"] == "interrupted"
            with self.queue_lock:
                pending = self.queues[key]
                if interrupted:
                    for waiting in pending:
                        self.store.set_job(waiting[0], "failed",
                                           error="The previous turn is unconfirmed. Check the thread before continuing.")
                    pending.clear()
                if not pending:
                    del self.queues[key]
                    return
                job = pending.popleft()

    def run(self, ident, persona, text, fast, conversation=None):
        cwd = self.paths.for_persona(persona)
        self.store.set_job(ident, "running")
        started = time.monotonic()
        try:
            normalized = "".join(c for c in unicodedata.normalize("NFD", text.casefold())
                                 if unicodedata.category(c) != "Mn").strip(" ?¿!¡.")
            health_en = {"hello", "hi", "are you there", "are you working", "are you connected", "who are you", "what can you do"}
            usage_en = {"usage", "quota", "how much usage is left", "how much quota is left"}
            status_en = {"task status", "request status", "what tasks are pending", "how are my requests going"}
            if normalized in health_en or normalized in ("funcionas", "funcionas bien", "estas ahi", "estas conectado",
                                                          "hola", "quien eres", "que puedes hacer"):
                name, project, _ = PERSONAS[persona]
                if normalized in health_en:
                    answer = f"I'm {name}. The service is online and your active workspace is {project}."
                    if normalized == "what can you do":
                        answer += " You can check usage and ask Codex read-only questions."
                        if persona == "jarvis" and self.claude is not None:
                            answer += " You can also ask Claude personal questions when it has included usage available."
                else:
                    answer = f"Soy {name}. El servicio está conectado y tu espacio activo es {project}."
                if normalized == "que puedes hacer":
                    answer += " Puedes consultar cuotas y enviar preguntas a Codex en modo de lectura."
                    if persona == "jarvis" and self.claude is not None:
                        answer += " También puedes pedir Claude para consultas personales cuando su cuota esté disponible."
                self.store.set_job(ident, "completed", completion=Completion(answer, usage=0))
                return
            if normalized in usage_en or normalized in ("cuotas", "como van las cuotas", "cuanta cuota me queda"):
                week, hours, remaining, unknown = (("Week", "5 hours", "remaining", "usage unavailable")
                    if normalized in usage_en else ("Semana", "5 horas", "restante", "cuota desconocida"))
                lines = []
                for quota in self.quotas():
                    windows = " · ".join(
                        f"{week if item['label'] == 'WEEK' else hours}: {item['remaining']:.0f}% {remaining}"
                        for item in quota["windows"])
                    name = {"codex": "Codex", "claude": "Claude", "gemini": "Gemini"}[quota["provider"]]
                    lines.append(f"{name}: {windows or unknown}.")
                self.store.set_job(ident, "completed", completion=Completion("\n".join(lines), usage=0))
                return
            if normalized in status_en or normalized in ("estado de mis encargos", "como van mis encargos", "que encargos tengo pendientes"):
                history = self.store.conversation_history(conversation) if conversation else self.store.recent(persona)
                previous = [job for job in history if job["id"] != ident]
                pending = sum(job["status"] in ("queued", "running") for job in previous)
                interrupted = sum(job["status"] == "interrupted" for job in previous)
                project = PERSONAS[persona][1]
                reply = (f"{project} has {pending} pending and {interrupted} unconfirmed requests."
                         if normalized in status_en else
                         f"En {project} hay {pending} encargos pendientes y {interrupted} sin confirmar.")
                self.store.set_job(ident, "completed", completion=Completion(reply, usage=0))
                return
            if cwd is None:
                raise AgentUnavailable("This project is unavailable on the paired computer.")
            destination = self.store.conversation(conversation) if conversation else None
            if destination and destination["cwd"]:
                if (self.catalog is None or self.catalog.persona_for(destination["cwd"]) != persona
                        or not Path(destination["cwd"]).is_dir()):
                    raise AgentUnavailable("The session is no longer in an authorized directory.")
                cwd = Path(destination["cwd"])
            provider = destination["provider"] if destination else None
            if provider == "gemini":
                raise AgentUnavailable("This session is in Antigravity. Sending to that provider is currently unavailable.")
            if provider == "claude":
                if fast or self.resume_claude is None:
                    raise AgentUnavailable("This Claude thread requires a normal turn and verified access.")
                decision = decide_claude(self.quotas(), text)
            else:
                policy_root = self.paths.for_persona(persona)
                decision = (self.decide_codex if provider == "openai" else self.decide)(policy_root, text, fast)
                if provider is not None and provider != decision.provider:
                    raise AgentUnavailable("This request requires a different provider. Start a new conversation to switch.")
            if fast and (decision.provider != "openai" or decision.model not in FAST_MODELS):
                raise AgentUnavailable("The selected model does not support Turbo. You can request a normal turn.")
            self.store.set_job(ident, "running", decision=decision)
            name, project, style = PERSONAS[persona]
            context = (f"You are {name}, assistant for {project}. {style}\n"
                       "This is a read-only pilot. Follow repository instructions and keep queries within this project. "
                       "Do not edit files, publish, or take external actions. Reply in the language of the request.\n\n"
                       f"User request: {text}")
            if conversation is None and persona == "jarvis" and re.match(r"^(?:sigue|continua|retoma|continue|resume)\b", normalized):
                previous = self.store.previous_answer(persona)
                if previous and previous["answer"] and (
                    previous["provider"] != decision.provider or decision.provider == "claude"
                ):
                    context += "\n\nPrevious result, for context only:\n" + previous["answer"][:1200]
            if provider == "claude":
                native_id = destination["thread"] or conversation
                if not destination["thread"] and any(
                    job["id"] != ident and job["status"] == "interrupted"
                    for job in self.store.conversation_history(conversation)
                ):
                    raise AgentUnavailable("The first turn is unconfirmed. Check the session in Claude before continuing.")
                completion = self.resume_claude(context, decision.model, decision.effort, cwd,
                                                destination["thread"], native_id)
                self.store.remember_conversation(conversation, native_id)
            elif decision.provider == "claude":
                if persona != "jarvis" or self.claude is None:
                    raise AgentUnavailable("Claude is available only for the personal assistant on this route.")
                completion = self.claude(context, decision.model, decision.effort)
            else:
                thread = destination["thread"] if destination else self.store.thread(persona)
                def remember(thread_id):
                    if conversation:
                        self.store.remember_conversation(conversation, thread_id)
                        if conversation == self.store.legacy_id(persona):
                            self.store.remember(persona, thread_id)
                    else:
                        self.store.remember(persona, thread_id)

                with self.agent(cwd) as agent:
                    completion = agent.run(
                        thread=thread, model=decision.model, effort=decision.effort,
                        fast=fast, text=context, remember=remember,
                    )
            self.store.set_job(ident, "completed", completion=completion,
                               duration_ms=round(1000 * (time.monotonic() - started)))
        except UnconfirmedTurn as error:
            self.store.set_job(ident, "interrupted", error=str(error),
                               duration_ms=round(1000 * (time.monotonic() - started)))
        except AgentUnavailable as error:
            self.store.set_job(ident, "failed", error=str(error),
                               duration_ms=round(1000 * (time.monotonic() - started)))
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError):
            self.store.set_job(ident, "failed", error="The result could not be verified. Check the original session on the paired computer.")


def handler(gateway, token):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(8)

        def log_message(self, *_):
            pass

        def reply(self, code, value):
            body = json.dumps(value, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def authenticated(self):
            supplied = self.headers.get("Authorization", "").encode("utf-8")
            if self.headers.get("Origin") or not hmac.compare_digest(supplied, b"Bearer " + token.encode("ascii")):
                self.reply(401, {"error": "Unauthorized connection."})
                return False
            return True

        def do_GET(self):
            if not self.authenticated():
                return
            if self.path == "/v1/status":
                self.reply(200, {"quotas": gateway.quotas()})
            elif self.path == "/v1/conversations":
                self.reply(200, {"conversations": gateway.list_conversations()})
            elif re.fullmatch(r"/v1/conversations/[a-f0-9-]{36}", self.path):
                ident = self.path.rsplit("/", 1)[1]
                row = gateway.store.conversation(ident)
                if row and gateway.paths.for_persona(row["persona"]) is not None:
                    self.reply(200, {"conversation": public_conversation(row),
                                     "jobs": gateway.store.conversation_history(ident)})
                else:
                    self.reply(404, {"error": "The conversation is unavailable."})
            elif self.path.startswith("/v1/history/") and self.path[12:] in PERSONAS:
                self.reply(200, {"jobs": gateway.store.recent(self.path[12:])})
            elif re.fullmatch(r"/v1/jobs/[a-f0-9-]{36}", self.path):
                job = gateway.store.get(self.path[9:])
                self.reply(200 if job else 404, job or {"error": "Request not found."})
            else:
                self.reply(404, {"error": "Endpoint unavailable."})

        def do_POST(self):
            if not self.authenticated():
                return
            actions = {"/v1/jobs": (202, gateway.submit),
                       "/v1/conversations": (201, gateway.create_conversation),
                       "/v1/resolve": (200, gateway.resolve)}
            if self.path not in actions:
                self.reply(404, {"error": "Endpoint unavailable."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 1 <= length <= 20000:
                    raise InvalidRequest("Request not accepted.")
                value = json.loads(self.rfile.read(length))
                if not isinstance(value, dict):
                    raise InvalidRequest("Invalid request.")
                status, action = actions[self.path]
                self.reply(status, action(value))
            except InvalidRequest as error:
                self.reply(400, {"error": str(error)})
            except (ValueError, TimeoutError):
                self.reply(400, {"error": "Invalid request."})
    return Handler


def state_directory(home):
    base = home / ".local/state"
    current = base / "matt"
    legacy = base / "jarvis-personal"
    return legacy if not current.exists() and legacy.is_dir() else current


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=state_directory(Path.home()))
    parser.add_argument("--port", type=int, default=8794)
    parser.add_argument("--quota-url", default="http://127.0.0.1:8787/snapshot")
    parser.add_argument("--show-token", action="store_true")
    parser.add_argument("--selector-model", help="Modelo local de Ollama para ordenar casos ambiguos.")
    args = parser.parse_args()
    os.umask(0o077)
    state = args.state.resolve()
    state.mkdir(parents=True, exist_ok=True)
    if state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o077:
        parser.error("El directorio de estado debe pertenecer al usuario y tener permisos 0700.")
    with (state / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        token_file = state / "device-token"
        if not token_file.exists():
            token_file.write_text(secrets.token_urlsafe(32))
        token = token_file.read_text().strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            parser.error("El código de dispositivo no es válido.")
        if args.show_token:
            if not os.isatty(1):
                parser.error("Muestra el código solo en tu terminal privada.")
            print(token)
            return
        home = Path.home()
        workspace = state / "workspace"
        workspace.mkdir(exist_ok=True)
        trading = home / "code/Trading/MTM_Trading"
        rato = home / "code/Cool_Projects/rato-al-sol"
        paths = Paths(workspace, home / "code/BuildApp/BuildApp_monorepo",
                      trading if (trading / "AGENTS.md").is_file() else None,
                      rato if (rato / "AGENTS.md").is_file() else None)
        if not (paths.roberto / "AGENTS.md").is_file():
            parser.error("No encuentro las instrucciones del repo BuildApp.")
        router = ["python3", "-B", str(home / "litellm/ai_route.py")]
        def quotas():
            return load_quotas(args.quota_url, read_gemini_quota(home))

        def agent(cwd):
            return Codex(str(home / ".local/bin/codex"), str(cwd))

        app = Gateway(Store(state / "jobs.sqlite"), paths,
                      lambda cwd, text, fast: plan_request(
                          router, cwd, text, quotas(), fast,
                          personal_claude=cwd == workspace and claude_included_only(home),
                      ),
                      agent, quotas, lambda text, model, effort: run_claude(home, text, model, effort),
                      catalog=SessionCatalog(home, paths, agent),
                      resume_claude=lambda text, model, effort, cwd, thread, expected: run_claude(
                          home, text, model, effort, cwd=cwd, thread=thread, expected=expected),
                      decide_codex=lambda cwd, text, fast: plan_request(router, cwd, text, quotas(), fast),
                      suggest=(lambda text, rows: local_suggestion(args.selector_model, text, rows))
                      if args.selector_model else None)
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler(app, token)) as server:
            print(f"M.A.T.T. en 127.0.0.1:{args.port}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
