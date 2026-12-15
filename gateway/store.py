"""SQLite persistence with WAL mode, idempotent job receipts, and notification outbox."""
import re
import sqlite3
import time
import uuid

from .config import PERSONAS


class InvalidRequest(ValueError):
    pass


def identifier(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value):
        return value
    raise InvalidRequest("Invalid identifier.")


def request_text(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 4000 or "\x00" in value:
        raise InvalidRequest("Enter between 1 and 4,000 characters.")
    return value.strip()


def validate_request(value):
    if not isinstance(value, dict) or set(value) - {"conversation", "profile", "attachment"} != {"id", "persona", "text", "fast"}:
        raise InvalidRequest("Invalid request format.")
    ident, persona, text, fast = (value[key] for key in ("id", "persona", "text", "fast"))
    ident = identifier(ident)
    if not isinstance(persona, str) or persona not in PERSONAS:
        raise InvalidRequest("Unknown assistant.")
    if type(fast) is not bool:
        raise InvalidRequest("Invalid Turbo setting.")
    conversation = identifier(value["conversation"]) if "conversation" in value else None
    return ident, persona, request_text(text), fast, conversation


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


class Store:
    def __init__(self, file):
        self.file = file
        with self.db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS threads (persona TEXT PRIMARY KEY, id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, persona TEXT NOT NULL, title TEXT NOT NULL,
                    provider TEXT NOT NULL, thread TEXT, cwd TEXT,
                    updated INTEGER NOT NULL, title_override TEXT, UNIQUE(provider, thread));
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, persona TEXT NOT NULL, text TEXT NOT NULL,
                    fast INTEGER NOT NULL, created_at INTEGER NOT NULL, status TEXT NOT NULL,
                    model TEXT, effort TEXT, answer TEXT, usage INTEGER, cached_input INTEGER, error TEXT,
                    category TEXT, route_reason TEXT, duration_ms INTEGER, quota_at_start REAL,
                    input_tokens INTEGER, output_tokens INTEGER, rerouted_model TEXT, provider TEXT);
                CREATE TABLE IF NOT EXISTS notification_devices (
                    installation TEXT PRIMARY KEY, token TEXT NOT NULL, automatic INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS notification_watches (
                    job TEXT NOT NULL, installation TEXT NOT NULL, PRIMARY KEY(job, installation));
                CREATE TABLE IF NOT EXISTS notification_outbox (
                    job TEXT NOT NULL, installation TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                    due INTEGER NOT NULL, expires INTEGER NOT NULL,
                    PRIMARY KEY(job, installation));
                CREATE TABLE IF NOT EXISTS memory_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope TEXT NOT NULL DEFAULT '',
                    body TEXT NOT NULL,
                    updated INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS incidents (
                    id TEXT PRIMARY KEY,
                    created_at INTEGER NOT NULL,
                    component TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    code TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    hint TEXT NOT NULL);
            """)
            existing = {column["name"] for column in db.execute("PRAGMA table_info(jobs)")}
            conversation_columns = {column["name"] for column in db.execute("PRAGMA table_info(conversations)")}
            for name in ("title_override", "model_override", "effort_override"):
                if name not in conversation_columns:
                    db.execute(f"ALTER TABLE conversations ADD COLUMN {name} TEXT")
            for column, kind in (("cached_input", "INTEGER"), ("category", "TEXT"),
                                 ("route_reason", "TEXT"), ("duration_ms", "INTEGER"),
                                 ("quota_at_start", "REAL"), ("input_tokens", "INTEGER"),
                                 ("output_tokens", "INTEGER"), ("rerouted_model", "TEXT"), ("provider", "TEXT"),
                                 ("conversation", "TEXT"), ("seen", "INTEGER NOT NULL DEFAULT 0"),
                                 ("progress", "TEXT")):
                if column not in existing:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {column} {kind}")
                    if column == "seen":
                        db.execute("UPDATE jobs SET seen=1 WHERE status='completed'")
            for persona, (name, _, _) in PERSONAS.items():
                thread = db.execute("SELECT id FROM threads WHERE persona=?", (persona,)).fetchone()
                row = db.execute("SELECT max(created_at) FROM jobs WHERE persona=? AND conversation IS NULL", (persona,)).fetchone()
                if thread or row[0] is not None:
                    ident = self.legacy_id(persona)
                    db.execute("""INSERT OR IGNORE INTO conversations (id, persona, title, provider, thread, cwd, updated)
                                  VALUES (?, ?, ?, 'openai', ?, NULL, ?)""",
                               (ident, persona, f"History for {name}", thread[0] if thread else None, row[0] or 0))
                    db.execute("UPDATE jobs SET conversation=? WHERE persona=? AND conversation IS NULL",
                               (ident, persona))
            db.execute("CREATE INDEX IF NOT EXISTS jobs_conversation ON jobs(conversation)")
            pending = db.execute("SELECT id FROM jobs WHERE status IN ('queued','running')").fetchall()
            db.execute("""UPDATE jobs SET status='interrupted',
                       error='The service stopped before confirming the result. Check the original session.'
                       WHERE status IN ('queued','running')""")
            for row in pending:
                self.enqueue_alert(db, row["id"])

    @staticmethod
    def legacy_id(persona):
        return str(uuid.uuid5(uuid.NAMESPACE_URL, f"matt:legacy:{persona}"))

    def db(self):
        db = sqlite3.connect(self.file, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=10000")
        db.execute("PRAGMA foreign_keys=ON")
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
                db.execute("""INSERT OR IGNORE INTO conversations (id, persona, title, provider, thread, cwd, updated)
                              VALUES (?, ?, ?, 'openai', NULL, NULL, ?)""",
                           (destination, persona, f"History for {PERSONAS[persona][0]}", now))
            db.execute("UPDATE conversations SET updated=? WHERE id=?", (now, destination))
            db.execute("INSERT INTO jobs (id,persona,text,fast,created_at,status,conversation) VALUES (?,?,?,?,?,'queued',?)",
                       (ident, persona, text, fast, now, destination))
        return True

    def cancel_job(self, ident):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone()
            if row is None:
                return None, None
            previous = row["status"]
            if previous not in ("queued", "running"):
                return dict(row), previous
            db.execute("UPDATE jobs SET status='cancelled', error='Cancelled by user.' WHERE id=?", (ident,))
            db.execute("DELETE FROM notification_watches WHERE job=?", (ident,))
            updated = db.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone()
            return dict(updated), previous

    def add_conversation(self, ident, persona, title, provider, thread=None, cwd=None, updated=None,
                         *, model=None, effort=None):
        with self.db() as db:
            db.execute("""INSERT OR IGNORE INTO conversations
                          (id, persona, title, provider, thread, cwd, updated, model_override, effort_override)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (ident, persona, title, provider, thread, cwd, int(time.time()) if updated is None else updated,
                        model, effort))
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

    def conversations(self, *, full=False):
        with self.db() as db:
            sql = """
                SELECT c.*,
                    (SELECT status FROM jobs WHERE conversation=c.id ORDER BY rowid DESC LIMIT 1) AS status,
                    (SELECT progress FROM jobs WHERE conversation=c.id ORDER BY rowid DESC LIMIT 1) AS progress,
                    (SELECT count(*) FROM jobs WHERE conversation=c.id AND status='completed' AND seen=0
                     AND substr(text,1,1) != '/' AND (usage IS NULL OR usage != 0)) AS unread_count
                FROM conversations c ORDER BY updated DESC, id
            """
            return [dict(row) for row in db.execute(sql if full else sql + " LIMIT 250")]

    def rename_conversation(self, ident, title):
        with self.db() as db:
            db.execute("UPDATE conversations SET title_override=? WHERE id=?", (title, ident))

    def configure_conversation(self, ident, settings):
        with self.db() as db:
            db.execute("""UPDATE conversations
                          SET model_override=CASE WHEN ? THEN ? ELSE model_override END,
                              effort_override=CASE WHEN ? THEN ? ELSE effort_override END
                          WHERE id=?""",
                       ("model" in settings, settings.get("model"), "effort" in settings, settings.get("effort"), ident))
            row = db.execute("SELECT model_override, effort_override FROM conversations WHERE id=?", (ident,)).fetchone()
            return tuple(row)

    def notification_device(self, installation, token, automatic):
        with self.db() as db:
            if token is None:
                db.execute("DELETE FROM notification_devices WHERE installation=?", (installation,))
                db.execute("DELETE FROM notification_outbox WHERE installation=?", (installation,))
                db.execute("DELETE FROM notification_watches WHERE installation=?", (installation,))
            else:
                db.execute("""DELETE FROM notification_outbox WHERE installation IN (
                            SELECT installation FROM notification_devices WHERE token=? AND installation!=?)""",
                           (token, installation))
                db.execute("DELETE FROM notification_devices WHERE token=? AND installation!=?", (token, installation))
                db.execute("""INSERT INTO notification_devices (installation,token,automatic) VALUES (?,?,?)
                           ON CONFLICT(installation) DO UPDATE SET token=excluded.token,automatic=excluded.automatic""",
                           (installation, token, automatic))

    def watch_notification(self, installation, conversation):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM notification_devices WHERE installation=?", (installation,)).fetchone():
                raise InvalidRequest("Register the iPhone for notifications first.")
            row = db.execute("""SELECT id FROM jobs WHERE conversation=? AND status IN ('queued','running')
                             AND substr(text,1,1) != '/' ORDER BY rowid DESC LIMIT 1""", (conversation,)).fetchone()
            if row:
                db.execute("INSERT OR IGNORE INTO notification_watches (job,installation) VALUES (?,?)",
                           (row["id"], installation))
            return bool(row)

    @staticmethod
    def enqueue_alert(db, job):
        now = int(time.time())
        db.execute("""INSERT OR IGNORE INTO notification_outbox (job,installation,due,expires)
                   SELECT j.id,d.installation,?,? FROM jobs j CROSS JOIN notification_devices d
                   WHERE j.id=? AND j.conversation IS NOT NULL AND substr(j.text,1,1) != '/'
                   AND (j.usage IS NULL OR j.usage != 0) AND (d.automatic=1 OR EXISTS (
                       SELECT 1 FROM notification_watches w WHERE w.job=j.id AND w.installation=d.installation
                   ))""", (now, now + 86400, job))
        db.execute("DELETE FROM notification_watches WHERE job=?", (job,))

    def notification_batch(self):
        now = int(time.time())
        with self.db() as db:
            db.execute("DELETE FROM notification_outbox WHERE expires <= ?", (now,))
            return [dict(row) for row in db.execute("""
                SELECT n.*,d.token,j.conversation,j.status FROM notification_outbox n
                JOIN notification_devices d USING (installation) JOIN jobs j ON j.id=n.job
                WHERE n.due <= ? ORDER BY n.due,n.job LIMIT 10""", (now,))]

    def notification_result(self, row, result):
        with self.db() as db:
            key = row["job"], row["installation"]
            if result == "retry" and row["attempts"] < 4:
                due = int(time.time()) + 15 * (2 ** row["attempts"])
                db.execute("UPDATE notification_outbox SET attempts=attempts+1,due=? WHERE job=? AND installation=?",
                           (due, *key))
            else:
                db.execute("DELETE FROM notification_outbox WHERE job=? AND installation=?", key)
            if result == "unregistered":
                removed = db.execute("DELETE FROM notification_devices WHERE installation=? AND token=?",
                                     (row["installation"], row["token"])).rowcount
                if removed:
                    db.execute("DELETE FROM notification_outbox WHERE installation=?", (row["installation"],))
                    db.execute("DELETE FROM notification_watches WHERE installation=?", (row["installation"],))

    def mark_seen(self, conversation, jobs):
        with self.db() as db:
            db.executemany("UPDATE jobs SET seen=1 WHERE id=? AND conversation=? AND status='completed'",
                           ((job, conversation) for job in jobs))

    def activity(self):
        with self.db() as db:
            return [dict(row) for row in db.execute("""
                SELECT coalesce(c.title_override,c.title) AS title,c.provider,c.persona,j.status FROM jobs j
                JOIN conversations c ON c.id=j.conversation
                WHERE (j.status IN ('queued','running') OR (j.status='completed' AND j.seen=0))
                AND substr(j.text,1,1) != '/' AND (j.usage IS NULL OR j.usage != 0)
                ORDER BY j.created_at DESC,j.rowid DESC""")]

    def last_model(self, ident):
        with self.db() as db:
            row = db.execute("""SELECT coalesce(rerouted_model, model) FROM jobs
                WHERE conversation=? AND status='completed' AND model IS NOT NULL
                ORDER BY rowid DESC LIMIT 1""", (ident,)).fetchone()
            return row[0] if row else None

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

    def set_progress(self, ident, step):
        label = " ".join(str(step).split())[:140] if step else None
        with self.db() as db:
            db.execute("UPDATE jobs SET progress=? WHERE id=? AND status IN ('queued','running')", (label, ident))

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
            previous = db.execute("SELECT status FROM jobs WHERE id=?", (ident,)).fetchone()
            if previous and previous["status"] == "cancelled" and status != "cancelled":
                return False
            clear_progress = status in ("completed", "cancelled")
            db.execute("""UPDATE jobs SET status=?,model=coalesce(?,model),effort=coalesce(?,effort),
                          category=coalesce(?,category),route_reason=coalesce(?,route_reason),
                          quota_at_start=coalesce(?,quota_at_start),provider=coalesce(?,provider),
                          answer=?,usage=?,cached_input=?,input_tokens=?,output_tokens=?,
                          rerouted_model=?,duration_ms=?,error=?,
                          progress=CASE WHEN ? THEN NULL ELSE progress END WHERE id=?""",
                       (status, model, effort, category, reason, quota_at_start,
                        decision.provider if decision else None, answer, usage,
                        cached, input_tokens, output_tokens,
                        completion.rerouted_model if completion else None, duration_ms, error,
                        clear_progress, ident))
            if previous and previous["status"] in ("queued", "running") and status in ("completed", "failed", "interrupted"):
                self.enqueue_alert(db, ident)
            return True

    def list_memory(self, scope=None, limit=50):
        with self.db() as db:
            if scope:
                rows = db.execute(
                    "SELECT id, scope, body, updated FROM memory_notes WHERE scope IN ('', ?) ORDER BY updated DESC, id DESC LIMIT ?",
                    (scope, limit),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT id, scope, body, updated FROM memory_notes ORDER BY updated DESC, id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(row) for row in rows]

    def save_memory(self, body, scope="", note_id=None):
        clean_body = " ".join(str(body or "").split()).strip()
        if not 2 <= len(clean_body) <= 400 or "\x00" in clean_body:
            raise InvalidRequest("Memory note must be between 2 and 400 characters.")
        clean_scope = str(scope or "").strip().lower()
        if clean_scope not in ("", "jarvis", "roberto", "trading", "rato", "local"):
            raise InvalidRequest("Invalid memory scope.")
        now = int(time.time())
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if note_id is not None:
                cur = db.execute(
                    "UPDATE memory_notes SET scope=?, body=?, updated=? WHERE id=?",
                    (clean_scope, clean_body, now, int(note_id)),
                )
                if cur.rowcount == 0:
                    raise InvalidRequest("Memory note not found.")
                row = db.execute("SELECT id, scope, body, updated FROM memory_notes WHERE id=?", (int(note_id),)).fetchone()
                return dict(row)
            count = db.execute("SELECT count(*) FROM memory_notes").fetchone()[0]
            if count >= 50:
                raise InvalidRequest("Maximum of 50 memory notes reached. Delete an older note first.")
            cur = db.execute(
                "INSERT INTO memory_notes (scope, body, updated) VALUES (?, ?, ?)",
                (clean_scope, clean_body, now),
            )
            row = db.execute("SELECT id, scope, body, updated FROM memory_notes WHERE id=?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def delete_memory(self, note_id):
        with self.db() as db:
            cur = db.execute("DELETE FROM memory_notes WHERE id=?", (int(note_id),))
            return cur.rowcount > 0

    def record_incident(self, item):
        with self.db() as db:
            db.execute(
                """INSERT OR REPLACE INTO incidents (id, created_at, component, severity, stage, code, detail, hint)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    item["id"],
                    int(item["created_at"]),
                    item["component"],
                    item["severity"],
                    item["stage"],
                    item["code"],
                    item["detail"],
                    item["hint"],
                ),
            )
            db.execute(
                """DELETE FROM incidents WHERE id NOT IN (
                       SELECT id FROM incidents ORDER BY created_at DESC, rowid DESC LIMIT 100
                   )"""
            )

    def list_incidents(self, limit=40):
        with self.db() as db:
            rows = db.execute(
                "SELECT id, created_at, component, severity, stage, code, detail, hint FROM incidents ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            ).fetchall()
            return [dict(row) for row in rows]

    def clear_incidents(self):
        with self.db() as db:
            db.execute("DELETE FROM incidents")
