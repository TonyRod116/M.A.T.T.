"""Local pilot gateway. Access from an iPhone requires private HTTPS."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from pathlib import Path
import argparse
import fcntl
import inspect
import logging
import os
import queue
import re
import secrets
import shutil
import sqlite3
import subprocess
from threading import Event, Lock, Thread
import time
import unicodedata

from .antigravity import AntigravityACP, find_agy_binary
from .claude import included_only as claude_included_only, run_claude
from .catalog import SESSION_ID, SessionCatalog
from .codex import AgentUnavailable, Codex, Completion, UnconfirmedTurn
from .config import GatewayConfig, PERSONAS, Paths, load_config, resolve_paths
from .conversations import PROVIDER_NAMES, local_suggestion, normalize, resolve, title_for
from .diagnostics import IncidentTracker
from .documents import SAFE_EXPORT_NAME, export_document as render_document
from .http_api import handler
from .local_bridge import (
    ALLOWED_ATTACH_EXTS,
    LocalAIBridge,
    LocalBridgeError,
    MAX_ATTACH_BYTES,
    VALID_PROFILES,
)
from .local_fast import LocalFastLLM
from .orchestrator import VisorMemory, build_world_manifest, orchestrate as run_orchestrator
from .push import ApplePush
from .quotas import (
    ANTIGRAVITY_MODELS,
    CLAUDE_EFFORTS,
    CLAUDE_MODELS,
    Decision,
    EFFORTS,
    FAST_MODELS,
    LOCAL_MODELS,
    MODELS,
    QUOTA_ORIGINS,
    decide_antigravity,
    decide_claude,
    load_quotas,
    normalize_quotas,
    plan_request as _plan_request,
    read_gemini_quota,
    route,
    validate_preferences,
)
from .semantic_selector import minilm_selector
from .store import Connection, InvalidRequest, Store, identifier, request_text, validate_request
from .tts import AutoTTS, KokoroTTS, PiperTTS, Qwen3TTS
from .vram import VRAMArbiter
from .whisper import AutoSTT, FasterWhisperSTT, MAX_WAV_BYTES, VoiceError, Whisper


def plan_request(*args, **kwargs):
    return _plan_request(*args, _route=route, **kwargs)


def reference_request(persona, text):
    if persona not in {"trading", "roberto"}:
        return None
    folded = "".join(c for c in unicodedata.normalize("NFD", text.casefold())
                     if unicodedata.category(c) != "Mn").strip(" ?¿!¡.")
    match = re.fullmatch(r"(?:busca(?:me)?|consulta|localiza)\s+(?:el\s+)?(doi\s+.+|cte(?:\s+.+)?)", folded)
    if match:
        target = match[1]
        if target.startswith("doi "):
            return target[4:].strip()
        if persona == "roberto":
            return target.upper()
    return None


def document_reference(persona, reference):
    executable = Path.home() / ".local/bin/document-source"
    project = "trading" if persona == "trading" else "buildapp"
    try:
        result = subprocess.run(
            ["/usr/bin/python3", "-B", str(executable), "--project", project, "--", reference],
            capture_output=True, text=True, timeout=12, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return "La búsqueda de referencias no está disponible en este momento."
    if result.returncode or not result.stdout.strip():
        return "La búsqueda de referencias no está disponible en este equipo."
    return result.stdout.strip()[:4000]


def public_conversation(row):
    public = {key: row.get(key) for key in ("id", "persona", "title", "provider", "status", "updated")}
    if "project" in row:
        public["project"] = row["project"]
    public["title"] = row.get("title_override") or public["title"]
    for key in ("model_override", "effort_override"):
        if row.get(key) is not None:
            public[key] = row[key]
    if row.get("progress") and public.get("status") in ("queued", "running", "interrupted"):
        public["progress"] = row["progress"]
    unread = row.get("unread_count")
    if isinstance(unread, int) and unread > 0:
        public["unread_count"] = unread
    return public


class Gateway:
    def __init__(self, store, paths, decide, agent, quotas, claude=None, catalog=None, resume_claude=None,
                 decide_codex=None, suggest=None, push=None, whisper=None, tts=None,
                 antigravity=None, antigravity_allow_edits=(), antigravity_default_model=None,
                 vram=None, local_bridge=None, local_fast=None):
        self.store = store
        self.paths = paths
        self.decide = decide
        self.agent = agent
        self.quotas = quotas
        self.whisper = whisper
        self.tts = tts
        self.claude = claude
        self.catalog = catalog
        self.resume_claude = resume_claude
        self.decide_codex = decide_codex or decide
        self.suggest = suggest
        self.push = push
        self.antigravity = antigravity
        # Hard invariant: trading is ALWAYS read-only regardless of configuration.
        self.antigravity_allow_edits = tuple(p for p in (antigravity_allow_edits or ()) if p != "trading")
        self.antigravity_default_model = antigravity_default_model
        self.vram = vram or VRAMArbiter()
        self.local_bridge = local_bridge
        self.local_fast = local_fast
        self.visor_memory = VisorMemory()
        self.incidents = IncidentTracker(self.store)
        self.attachments_dir = self.store.file.parent / "attachments"
        self.exports_dir = self.store.file.parent / "exports"
        self.worker = ThreadPoolExecutor(max_workers=4)
        self.queue_lock = Lock()
        self.queues = {}
        self.active_agents = {}
        self.local_cancel_events = {}
        self.local_remote_jobs = {}
        self.pending_job_options = {}
        self.events_lock = Lock()
        self.subscribers = set()
        self.shutdown_event = Event()
        self.started_at = time.time()

    def stt_info(self):
        if self.whisper is None:
            return {"available": False, "engine": "none", "model": None, "device": None}
        info = self.whisper.info() if callable(getattr(self.whisper, "info", None)) else None
        if isinstance(info, dict) and "available" in info:
            return info
        return {"available": bool(self.whisper.available()), "engine": "whisper-cpp", "model": None, "device": "cpu"}

    def tts_info(self):
        if self.tts is None:
            return {"available": False, "engine": "none", "voices": {}}
        info = self.tts.info() if callable(getattr(self.tts, "info", None)) else None
        if isinstance(info, dict) and "available" in info:
            return info
        return {"available": bool(self.tts.available()), "engine": "kokoro-82m", "voices": {}}

    def diagnostics(self):
        """OpenClaw-style layered health check (gateway, voice, providers, catalog; zero tokens)."""
        now = time.time()
        stt = self.stt_info()
        tts = self.tts_info()
        quotas = []
        try:
            quotas = self.quotas() or []
        except Exception:
            quotas = []
        quota_map = {item.get("provider"): item for item in quotas if isinstance(item, dict)}

        def quota_summary(key):
            entry = quota_map.get(key)
            if not entry:
                return False, "No quota reading"
            obs = entry.get("observed_at")
            windows = entry.get("windows") or []
            age = max(0, int(now - obs)) if isinstance(obs, (int, float)) else None
            stale = age is None or age > 900
            parts = [f"{w.get('label')}: {w.get('remaining', 0):.0f}%" for w in windows if isinstance(w, dict)]
            summary = " · ".join(parts) if parts else "No active windows"
            if age is not None:
                mins = age // 60
                freshness = "just now" if mins < 1 else f"{mins}m ago"
                summary = f"{summary} ({freshness}{' · stale' if stale else ''})"
            return not stale and bool(windows), summary

        codex_bin = bool(shutil.which("codex")) or self.agent is not None
        codex_fresh, codex_q = quota_summary("codex")
        claude_ready = self.claude is not None or self.resume_claude is not None
        claude_fresh, claude_q = quota_summary("claude")
        agy_ready = self.antigravity is not None
        gemini_fresh, gemini_q = quota_summary("gemini")

        providers = [
            {
                "id": "openai",
                "name": "Codex",
                "ok": codex_bin and codex_fresh,
                "stale": not codex_fresh,
                "detail": codex_q if codex_bin else "Codex CLI not found on PC",
            },
            {
                "id": "claude",
                "name": "Claude",
                "ok": claude_ready and claude_fresh,
                "stale": not claude_fresh,
                "detail": claude_q if claude_ready else "Claude route disabled",
            },
            {
                "id": "gemini",
                "name": "Antigravity",
                "ok": agy_ready and gemini_fresh,
                "stale": not gemini_fresh,
                "detail": f"ACP ready · {gemini_q}" if agy_ready else f"Catalog only · {gemini_q}",
            },
        ]
        local_status = self.local_bridge.status() if self.local_bridge else {"configured": False, "available": False, "busy": False}
        if local_status.get("configured"):
            providers.append({
                "id": "local",
                "name": "Tony IA local",
                "ok": bool(local_status.get("available")),
                "stale": False,
                "detail": (
                    f"{local_status.get('ready_count', 0)}/{local_status.get('total_count', 0)} models"
                    + (" · Hermes active" if local_status.get("hermes") else "")
                    + (" · Busy" if local_status.get("busy") else "")
                ) if local_status.get("available") else "Offline on 127.0.0.1:19866",
            })
        with self.events_lock:
            sse_clients = len(self.subscribers)
        with self.queue_lock:
            active_jobs = len(self.active_agents)
        return {
            "ok": True,
            "gateway": {
                "ok": True,
                "uptime_seconds": max(0, int(now - self.started_at)),
                "active_jobs": active_jobs,
                "sse_clients": sse_clients,
            },
            "voice": {
                "stt": {
                    "ok": bool(stt.get("available")),
                    "engine": stt.get("engine") or "none",
                    "model": stt.get("model"),
                    "device": stt.get("device"),
                    "warm": bool(stt.get("warm")),
                },
                "tts": {
                    "ok": bool(tts.get("available")),
                    "engine": tts.get("engine") or "none",
                    "model": tts.get("model"),
                    "device": tts.get("device"),
                    "warm": bool(tts.get("warm")),
                },
            },
            "providers": providers,
            "vram": self.vram.status(local_busy=bool(local_status.get("busy"))),
            "local_fast": self.local_fast.info() if self.local_fast else {"available": False},
            "local_bridge": {k: v for k, v in local_status.items() if k != "models"},
            "catalog": {
                "conversations": len(self.store.conversations(full=False)),
                "repositories": len(self.catalog.repositories()) if self.catalog else 0,
            },
            "checked_at": now,
        }

    def system_info(self):
        local_status = self.local_bridge.status() if self.local_bridge else {"configured": False, "available": False, "hermes": False, "busy": False, "models": {}}
        recent_media = self.local_bridge.recent_results(limit=12) if self.local_bridge else []
        return {
            "vram": self.vram.status(local_busy=bool(local_status.get("busy"))),
            "local_fast": self.local_fast.info() if self.local_fast else {"available": False, "vram_mb": 0},
            "local_bridge": local_status,
            "recent_media": recent_media,
            "capabilities": {
                "antigravity_acp": self.antigravity is not None,
                "local_bridge": bool(local_status.get("available")),
                "local_fast": bool(self.local_fast and self.local_fast.available()),
            },
        }

    def set_vram_mode(self, mode):
        updated = self.vram.set_mode(mode)
        unloaded = []
        if updated == "sierra_safe":
            result = self.unload_voice(include_local_ai=True)
            unloaded = result.get("unloaded") or []
        status = self.vram.status(local_busy=bool(self.local_bridge and self.local_bridge.is_busy()))
        self.publish_event("system", {"id": "vram", "conversation": None, "status": updated})
        return {"ok": True, "mode": updated, "unloaded": unloaded, "vram": status}

    def fast_backchannel(self, value):
        text = request_text(value.get("text"))
        persona = value.get("persona", "jarvis")
        if persona not in PERSONAS:
            raise InvalidRequest("Unknown assistant.")
        language = "en" if value.get("language") == "en" else "es"
        action_hint = value.get("action_hint")
        if action_hint is not None and action_hint not in ("search", "local", "antigravity", "general"):
            action_hint = "general"
        if self.local_fast is not None:
            return self.local_fast.backchannel(text, persona=persona, language=language, action_hint=action_hint)
        from .local_fast import deterministic_backchannel
        return {
            "text": deterministic_backchannel(text, persona=persona, language=language, action_hint=action_hint),
            "source": "deterministic",
            "latency_ms": 0,
        }

    def fast_chat(self, value):
        text = request_text(value.get("text"))
        persona = value.get("persona", "jarvis")
        if persona not in PERSONAS:
            raise InvalidRequest("Unknown assistant.")
        language = "en" if value.get("language") == "en" else "es"
        if self.local_fast is None or not self.local_fast.available():
            raise InvalidRequest("Capa 1 local fast model is unavailable on this computer.")
        active_window = value.get("activeWindow") if isinstance(value.get("activeWindow"), str) else None
        manifest = build_world_manifest(self, active_window=active_window)
        reply = self.local_fast.quick_reply(text, persona=persona, language=language, manifest=manifest)
        if not reply:
            raise InvalidRequest("Capa 1 local fast model did not return a reply.")
        return reply

    def orchestrate(self, value):
        return run_orchestrator(self, value)

    def git_diff(self, conversation_id):
        row = self.store.conversation(conversation_id)
        if not row or self.paths.for_persona(row["persona"]) is None:
            return None
        try:
            cwd = self.conversation_directory(row, row["persona"])
        except AgentUnavailable:
            return {"ok": False, "error": "Workspace directory is unavailable."}
        try:
            branch_proc = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=str(cwd), capture_output=True, text=True, timeout=4, check=False,
            )
            if branch_proc.returncode != 0:
                return {"ok": True, "is_git": False, "cwd": cwd.name, "branch": None, "status": "", "stat": "", "diff": ""}
            status_proc = subprocess.run(
                ["git", "status", "--short"],
                cwd=str(cwd), capture_output=True, text=True, timeout=4, check=False,
            )
            stat_proc = subprocess.run(
                ["git", "diff", "--stat"],
                cwd=str(cwd), capture_output=True, text=True, timeout=4, check=False,
            )
            diff_proc = subprocess.run(
                ["git", "diff", "--no-color"],
                cwd=str(cwd), capture_output=True, text=True, timeout=6, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return {"ok": False, "error": "Could not inspect git status."}
        raw_diff = diff_proc.stdout or ""
        truncated = len(raw_diff) > 48_000
        return {
            "ok": True,
            "is_git": True,
            "cwd": cwd.name,
            "branch": (branch_proc.stdout or "").strip(),
            "status": (status_proc.stdout or "").strip(),
            "stat": (stat_proc.stdout or "").strip(),
            "diff": raw_diff[:48_000],
            "truncated": truncated,
        }

    def warm_voice(self):
        warming = False
        if self.whisper is not None and callable(getattr(self.whisper, "warm", None)):
            warming = bool(self.whisper.warm()) or warming
        if self.tts is not None and callable(getattr(self.tts, "warm", None)):
            warming = bool(self.tts.warm()) or warming
        if self.local_fast is not None and callable(getattr(self.local_fast, "warm", None)):
            warming = bool(self.local_fast.warm()) or warming
        return {
            "ok": True,
            "warming": warming,
            "stt": self.stt_info(),
            "tts": self.tts_info(),
            "local_fast": self.local_fast.info() if self.local_fast else {"available": False},
        }

    def unload_voice(self, *, include_local_ai=True):
        unloaded = []
        if self.whisper is not None and callable(getattr(self.whisper, "unload", None)):
            self.whisper.unload()
            unloaded.append("stt")
        if self.tts is not None and callable(getattr(self.tts, "unload", None)):
            self.tts.unload()
            unloaded.append("tts")
        if self.local_fast is not None and callable(getattr(self.local_fast, "unload", None)):
            self.local_fast.unload()
            unloaded.append("capa1")
        if include_local_ai and self.local_bridge is not None and self.local_bridge.configured():
            release_fn = getattr(self.local_bridge, "release_memory", None)
            if callable(release_fn):
                rel = release_fn()
                if isinstance(rel, dict) and rel.get("ok"):
                    unloaded.append("local_ai")
        return {"ok": True, "unloaded": unloaded}

    def list_memory(self, scope=None):
        clean_scope = str(scope or "").strip().lower() or None
        if clean_scope is not None and clean_scope not in ("jarvis", "roberto", "trading", "rato", "local"):
            clean_scope = None
        return {"notes": self.store.list_memory(scope=clean_scope)}

    def save_memory(self, value):
        if not isinstance(value, dict) or set(value) - {"scope", "id"} != {"body"}:
            raise InvalidRequest("Invalid memory note request.")
        note_id = value.get("id")
        if note_id is not None:
            if type(note_id) is not int or note_id < 1:
                raise InvalidRequest("Invalid memory note id.")
        saved = self.store.save_memory(value.get("body"), scope=value.get("scope", ""), note_id=note_id)
        self.publish_event("system", {"id": "memory", "conversation": None, "status": "updated"})
        return {"ok": True, "note": saved}

    def delete_memory(self, value):
        if not isinstance(value, dict) or set(value) != {"id"} or type(value.get("id")) is not int:
            raise InvalidRequest("Invalid memory delete request.")
        deleted = self.store.delete_memory(value["id"])
        self.publish_event("system", {"id": "memory", "conversation": None, "status": "updated"})
        return {"ok": deleted}

    def list_incidents(self, limit=30):
        return {
            "incidents": self.incidents.list(limit=limit),
            "report_text": self.incidents.format_report(diagnostics_snapshot=self.diagnostics(), limit=20),
        }

    def clear_incidents(self, _value=None):
        self.incidents.clear()
        return {"ok": True}

    def save_local_attachment(self, filename, data):
        if not data or len(data) > MAX_ATTACH_BYTES:
            raise InvalidRequest("Attachment must be between 1 byte and 25 MB.")
        base = Path(str(filename or "")).name
        ext = Path(base).suffix.lower()
        if ext not in ALLOWED_ATTACH_EXTS:
            raise InvalidRequest(f"Unsupported attachment extension: {ext or 'none'}.")
        stem = re.sub(r"[^A-Za-z0-9._-]", "_", Path(base).stem)[:72] or "archivo"
        safe_name = stem + ext
        uid = secrets.token_hex(16)
        self.attachments_dir.mkdir(parents=True, exist_ok=True)
        (self.attachments_dir / f"{uid}{ext}").write_bytes(data)
        return {"ok": True, "id": f"{uid}{ext}", "name": safe_name, "size_bytes": len(data)}

    def _consume_attachment(self, attach_id):
        if not attach_id or not re.fullmatch(r"[a-f0-9]{32}\.[a-z0-9]{1,8}", str(attach_id)):
            return None
        candidate = (self.attachments_dir / str(attach_id)).resolve()
        if candidate.parent != self.attachments_dir.resolve() or not candidate.is_file():
            return None
        return candidate

    def export_document(self, value):
        if not isinstance(value, dict) or set(value) - {"title", "content", "conversation", "subtitle"} != {"format"}:
            raise InvalidRequest("Invalid document export request.")
        fmt = value.get("format")
        title = value.get("title")
        content = value.get("content")
        subtitle = str(value.get("subtitle") or "")[:120]
        if not content and value.get("conversation"):
            cid = identifier(value["conversation"])
            conv = self.store.conversation(cid)
            if not conv or self.paths.for_persona(conv["persona"]) is None:
                raise InvalidRequest("The conversation is unavailable.")
            jobs = self.store.conversation_history(cid)
            latest = next((j for j in jobs if j.get("status") == "completed" and j.get("answer")), None)
            if not latest:
                raise InvalidRequest("This conversation has no completed answer to export yet.")
            content = latest["answer"]
            title = title or conv.get("title_override") or conv.get("title") or "Documento M.A.T.T."
        if not content:
            raise InvalidRequest("Provide content or a conversation with a completed answer.")
        try:
            return render_document(
                self.exports_dir,
                fmt=fmt,
                title=title or "Documento M.A.T.T.",
                content=content,
                subtitle=subtitle,
            )
        except ValueError as error:
            self.incidents.record("documents", "export", error, severity="warn")
            raise InvalidRequest(str(error)) from None

    def subscribe_events(self):
        inbox = queue.Queue(maxsize=64)
        with self.events_lock:
            self.subscribers.add(inbox)
        return inbox

    def unsubscribe_events(self, inbox):
        with self.events_lock:
            self.subscribers.discard(inbox)

    def publish_event(self, event_name, payload):
        with self.events_lock:
            targets = list(self.subscribers)
        for inbox in targets:
            try:
                inbox.put_nowait((event_name, payload))
            except queue.Full:
                pass

    def close_events(self):
        self.shutdown_event.set()
        with self.events_lock:
            targets = list(self.subscribers)
        for inbox in targets:
            try:
                inbox.put_nowait((None, None))
            except queue.Full:
                pass

    def register_notifications(self, value):
        if set(value) - {"automatic"} != {"installation", "token"} or type(value.get("automatic", True)) is not bool:
            raise InvalidRequest("Invalid notification registration.")
        installation = identifier(value["installation"])
        token = value["token"]
        if token is not None:
            if not isinstance(token, str) or not re.fullmatch(r"(?:[a-f0-9]{2}){16,128}", token):
                raise InvalidRequest("Invalid Apple push token.")
            if self.push is None:
                raise InvalidRequest("Push notifications aren't configured on the paired computer.")
        self.store.notification_device(installation, token, value.get("automatic", True))
        return {"enabled": token is not None}

    def watch_notification(self, value):
        if set(value) != {"installation", "conversation"}:
            raise InvalidRequest("Invalid notification request.")
        if self.push is None:
            raise InvalidRequest("Push notifications aren't configured on the paired computer.")
        installation, conversation = identifier(value["installation"]), identifier(value["conversation"])
        row = self.store.conversation(conversation)
        if not row or self.paths.for_persona(row["persona"]) is None:
            raise InvalidRequest("The conversation is unavailable.")
        return {"watching": self.store.watch_notification(installation, conversation)}

    def mark_seen(self, value):
        if set(value) != {"conversation", "jobs"} or not isinstance(value["jobs"], list) or not 1 <= len(value["jobs"]) <= 25:
            raise InvalidRequest("Invalid read receipt.")
        conversation = identifier(value["conversation"])
        row = self.store.conversation(conversation)
        if not row or self.paths.for_persona(row["persona"]) is None:
            raise InvalidRequest("The conversation is unavailable.")
        self.store.mark_seen(conversation, [identifier(job) for job in value["jobs"]])
        return {"ok": True}

    def activity_report(self, language):
        rows = [row for row in self.store.activity() if self.paths.for_persona(row["persona"]) is not None]
        running = [row for row in rows if row["status"] in ("queued", "running")]
        unread = [row for row in rows if row["status"] == "completed"]
        details = ", ".join(dict.fromkeys(row["title"] for row in (running + unread)[:4]))
        request_count, unread_count = len(running), len(unread)
        if language == "es":
            requests = "encargo" if request_count == 1 else "encargos"
            replies = "respuesta pendiente" if unread_count == 1 else "respuestas pendientes"
            report = f"Tienes {request_count} {requests} en curso o en cola y {unread_count} {replies} de leer."
        else:
            requests = "request" if request_count == 1 else "requests"
            replies = "reply" if unread_count == 1 else "replies"
            report = f"You have {request_count} running or queued {requests} and {unread_count} unread {replies}."
        return report + (" " + details + "." if details else "")

    def deliver_notifications(self, stop):
        while not stop.is_set():
            try:
                for row in self.store.notification_batch():
                    if stop.is_set():
                        return
                    result = self.push.deliver(row)
                    self.store.notification_result(row, result)
            except (OSError, sqlite3.Error) as error:
                logging.warning("M.A.T.T. notification worker unavailable (%s)", type(error).__name__)
            stop.wait(3)

    def _notify_catalog_changed(self):
        self.publish_event("catalog", {"id": "catalog", "conversation": None, "status": "updated"})

    def watch_catalog(self, stop):
        while not stop.is_set():
            if self.catalog:
                self.catalog.refresh(self.import_session, on_change=self._notify_catalog_changed)
            with self.events_lock:
                has_clients = bool(self.subscribers)
            stop.wait(60 if has_clients else 300)

    def list_conversations(self, *, full=False, include_local=False):
        if self.catalog:
            self.catalog.refresh(self.import_session, on_change=self._notify_catalog_changed)
        rows = self.store.conversations(full=full)
        labels = {}
        result = []
        for row in rows:
            if self.paths.for_persona(row["persona"]) is None:
                continue
            if not include_local and row.get("provider") == "local":
                continue
            result.append(self.label_conversation(row, labels))
        return result

    def conversation_preview(self, row):
        if self.catalog and row and row.get("thread"):
            return self.catalog.native_preview(row["provider"], row["thread"], limit=4)
        return []

    def label_conversation(self, row, labels=None):
        cwd = row.get("cwd")
        if self.catalog and cwd:
            if labels is None:
                labels = {}
            if cwd not in labels:
                labels[cwd] = self.catalog.describe(cwd)
            workspace = labels[cwd]
            if workspace and workspace[1]:
                row["project"] = workspace[1]
        return public_conversation(row)

    def import_session(self, session):
        if session.provider == "claude":
            owned = self.store.conversation(session.thread)
            if owned and owned["provider"] == "claude":
                return
        self.store.add_conversation(session.id, session.persona, session.title, session.provider,
                                    session.thread, session.cwd, session.updated)

    def create_conversation(self, value):
        if set(value) - {"provider", "repository", "model", "effort"} != {"id", "persona", "title"}:
            raise InvalidRequest("Invalid conversation format.")
        ident = identifier(value["id"])
        persona = value["persona"]
        if not isinstance(persona, str) or persona not in PERSONAS or self.paths.for_persona(persona) is None:
            raise InvalidRequest("The project is unavailable.")
        provider = value.get("provider", "openai")
        allowed_providers = {"openai"}
        if self.resume_claude is not None:
            allowed_providers.add("claude")
        if self.antigravity is not None:
            allowed_providers.add("gemini")
        if self.local_bridge is not None and self.local_bridge.configured():
            allowed_providers.add("local")
        if provider not in allowed_providers:
            raise InvalidRequest("This provider does not currently support new conversations in M.A.T.T.")
        settings = validate_preferences(provider, {key: value[key] for key in ("model", "effort") if key in value})
        cwd = None
        if "repository" in value:
            root = self.catalog.repository(identifier(value["repository"])) if self.catalog else None
            if root is None or self.catalog.persona_for(str(root)) != persona:
                raise InvalidRequest("The repository is unavailable on the paired computer.")
            cwd = str(root)
        title = title_for(request_text(value["title"]))
        row = self.store.add_conversation(ident, persona, title, provider, cwd=cwd, **settings)
        if (row["persona"], row["title"], row["provider"], row["cwd"],
            row["model_override"], row["effort_override"]) != (persona, title, provider, cwd,
                                                              settings.get("model"), settings.get("effort")):
            raise InvalidRequest("That identifier belongs to a different conversation.")
        return self.label_conversation(row)

    def resolve(self, value):
        if set(value) - {"focus", "aliases", "language", "speak", "createInRepo", "voiceControls"} != {"text"}:
            raise InvalidRequest("Invalid dictation request.")
        focus = identifier(value["focus"]) if "focus" in value else None
        aliases = value.get("aliases", {})
        language = value.get("language", "es")
        speak = value.get("speak", False)
        create_in_repo = value.get("createInRepo", False)
        voice_controls = value.get("voiceControls", False)
        if any(type(mode) is not bool for mode in (speak, create_in_repo, voice_controls)):
            raise InvalidRequest("Invalid voice routing mode.")
        if language not in ("en", "es"):
            raise InvalidRequest("Unsupported voice language.")
        if (not isinstance(aliases, dict) or set(aliases) - PERSONAS.keys()
                or any(not isinstance(v, str) or len(v) > 40 for v in aliases.values())):
            raise InvalidRequest("Invalid project names.")
        text = request_text(value["text"])
        if speak and (address := re.match(r"^(?:hola\s+)?(dalio|roberto)[,:\s]+(.+)$",
                                          text.lstrip("¡ "), re.IGNORECASE)):
            persona = "trading" if address[1].casefold() == "dalio" else "roberto"
            if self.paths.for_persona(persona) is not None and (query := reference_request(persona, address[2])):
                return {"action": "report", "prompt": document_reference(persona, query)}
        if speak and normalize(text) in {
            "que tengo corriendo", "que esta corriendo", "que tengo pendiente de leer",
            "que esta corriendo y que tengo pendiente de leer", "que tengo corriendo y que tengo pendiente de leer",
            "what is running", "what s running", "what is running and what is unread", "what is unread",
        }:
            return {"action": "report", "prompt": self.activity_report(language)}
        rows = self.list_conversations(full=True)
        if focus and not any(row["id"] == focus for row in rows):
            row = self.store.conversation(focus)
            if row and self.paths.for_persona(row["persona"]) is not None:
                rows.append(self.label_conversation(row))
        available = [persona for persona in PERSONAS if self.paths.for_persona(persona) is not None]
        plan = resolve(text, focus, rows, available, aliases, language=language, speak=speak, suggest=self.suggest,
                       repositories=self.catalog.repositories() if self.catalog else (), create_in_repo=create_in_repo)
        if plan["action"] == "new" and not voice_controls:
            if "model" in plan or "effort" in plan:
                return {"action": "report", "prompt": ("Update M.A.T.T. to open a conversation with custom model settings."
                        if language == "en" else "Actualiza M.A.T.T. para abrir un hilo con ese modelo o esfuerzo.")}
            if plan.get("openOnly"):
                plan["instruction"] = "hola" if language == "es" else "hello"
        if plan["action"] == "new" and plan["provider"] is None:
            plan["provider"] = "openai"
            if plan["persona"] == "jarvis" and not plan.get("repository") and self.resume_claude:
                try:
                    decision = self.decide(self.paths.jarvis, text, False)
                    if decision.provider == "claude":
                        plan["provider"] = "claude"
                except AgentUnavailable:
                    pass
        return plan

    def submit(self, value):
        ident, persona, text, fast, conversation = validate_request(value)
        profile = value.get("profile")
        if profile is not None:
            if not isinstance(profile, str) or profile.strip().lower() not in VALID_PROFILES:
                raise InvalidRequest("Invalid local quality profile.")
            profile = profile.strip().lower()
        attachment = value.get("attachment")
        if attachment is not None:
            if not isinstance(attachment, str) or not re.fullmatch(r"[a-f0-9]{32}\.[a-z0-9]{1,8}", attachment):
                raise InvalidRequest("Invalid attachment reference.")
        if conversation:
            row = self.store.conversation(conversation)
            if not row or row["persona"] != persona:
                raise InvalidRequest("The conversation does not belong to that project.")
        key = conversation or self.store.legacy_id(persona)
        with self.queue_lock:
            if profile or attachment:
                self.pending_job_options[ident] = {"profile": profile or "smart", "attachment": attachment}
            if self.store.submit(ident, persona, text, fast, conversation):
                pending = self.queues.get(key)
                if pending is None:
                    self.queues[key] = deque()
                    self.worker.submit(self.drain, key, (ident, persona, text, fast, conversation))
                else:
                    pending.append((ident, persona, text, fast, conversation))
        job = self.store.get(ident)
        self.publish_event("job", {"id": ident, "conversation": job["conversation"], "status": job["status"]})
        return job

    def cancel(self, ident):
        job, previous = self.store.cancel_job(ident)
        if job is None:
            return None
        if previous in ("queued", "running"):
            with self.queue_lock:
                key = job["conversation"]
                pending = self.queues.get(key)
                if pending:
                    self.queues[key] = deque(item for item in pending if item[0] != ident)
                active = self.active_agents.get(ident)
                cancel_ev = self.local_cancel_events.get(ident)
                remote_local_id = self.local_remote_jobs.get(ident)
            if cancel_ev is not None:
                cancel_ev.set()
            if remote_local_id and self.local_bridge is not None:
                self.local_bridge.cancel_job(remote_local_id)
            if active is not None and getattr(active, "process", None) is not None:
                try:
                    active.process.terminate()
                except OSError:
                    pass
            self.publish_event("job", {"id": ident, "conversation": job["conversation"], "status": "cancelled"})
        return job

    def conversation_command(self, conversation, text):
        if conversation is None:
            raise AgentUnavailable("Open a conversation before using a slash command.")
        command, *args = text.split(maxsplit=1)
        if command == "/rename":
            title = " ".join(args[0].split()) if args else ""
            if not 1 <= len(title) <= 96:
                raise AgentUnavailable("Usage: /rename followed by a title of 1–96 characters.")
            row = self.store.conversation(conversation)
            self.store.rename_conversation(conversation, title)
            if row["provider"] == "openai" and SESSION_ID.fullmatch(row["thread"] or ""):
                try:
                    with self.agent(self.conversation_directory(row, row["persona"])) as agent:
                        agent.rename_thread(row["thread"], title)
                    return f"Renamed to {title} in M.A.T.T. and Codex."
                except (AgentUnavailable, OSError, ValueError, KeyError, subprocess.SubprocessError):
                    return f"Renamed to {title} in M.A.T.T. Codex rename is unconfirmed."
            return f"Renamed to {title} in M.A.T.T."
        if command == "/model" and not args:
            model = self.store.last_model(conversation)
            last = f"Last model used: {model}." if model else "No model has replied to this conversation in M.A.T.T. yet."
            row = self.store.conversation(conversation)
            if row["model_override"] or row["effort_override"]:
                last += f' Next turns: {row["model_override"] or "automatic model"}, {row["effort_override"] or "automatic"} effort.'
            return last
        if command in ("/configure", "/model", "/effort") and args:
            row = self.store.conversation(conversation)
            if row["provider"] == "gemini" and self.antigravity is None:
                raise AgentUnavailable("Change model and effort in Antigravity for this conversation.")
            if command == "/configure":
                entries = [part.partition("=") for part in args[0].split()]
                settings = {key: value for key, separator, value in entries if separator and key in ("model", "effort")}
                if len(settings) != len(entries):
                    raise AgentUnavailable("Specify a model or effort for this conversation.")
            else:
                settings = {command[1:]: args[0].strip().lower()}
            try:
                model, effort = self.store.configure_conversation(conversation, validate_preferences(row["provider"], settings))
            except InvalidRequest as error:
                raise AgentUnavailable(str(error)) from None
            return f"Set for this conversation: {model or 'automatic model'}, {effort or 'automatic'} effort."
        raise AgentUnavailable("Available commands: /rename <title>, /model [model ID], and /effort <level>.")

    def conversation_directory(self, row, persona):
        cwd = self.paths.for_persona(persona)
        if row and row["cwd"]:
            candidate = Path(row["cwd"])
            if cwd is not None and candidate.is_dir() and candidate.resolve() == cwd.resolve():
                return cwd
            if (self.catalog is None or self.catalog.persona_for(row["cwd"]) != persona
                    or not candidate.is_dir()):
                raise AgentUnavailable("The session is no longer in an authorized directory.")
            cwd = candidate
        return cwd

    def drain(self, key, job):
        while True:
            current = self.store.get(job[0])
            if current and current["status"] != "cancelled":
                self.run(*job)
            row = self.store.get(job[0])
            interrupted = row is not None and row["status"] == "interrupted"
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

    def _finish_job(self, ident, conversation, status, **kwargs):
        if self.store.set_job(ident, status, **kwargs):
            self.publish_event("job", {"id": ident, "conversation": conversation, "status": status})

    def run(self, ident, persona, text, fast, conversation=None):
        cwd = self.paths.for_persona(persona)
        conv_id = conversation or self.store.legacy_id(persona)
        if not self.store.set_job(ident, "running"):
            return
        self.publish_event("job", {"id": ident, "conversation": conv_id, "status": "running"})
        started = time.monotonic()
        provider = None
        try:
            normalized = "".join(c for c in unicodedata.normalize("NFD", text.casefold())
                                 if unicodedata.category(c) != "Mn").strip(" ?¿!¡.")
            if cwd is not None and (query := reference_request(persona, text)):
                answer = document_reference(persona, query)
                self._finish_job(ident, conv_id, "completed", completion=Completion(answer, usage=0))
                return
            if text.startswith("/"):
                cmd_word = text.split(maxsplit=1)[0].lower()
                dest_row = self.store.conversation(conversation) if conversation else None
                is_local_skill = (
                    dest_row is not None
                    and dest_row.get("provider") == "local"
                    and cmd_word not in ("/rename", "/model", "/effort", "/configure")
                )
                if not is_local_skill:
                    if cwd is None:
                        raise AgentUnavailable("This project is unavailable on the paired computer.")
                    answer = self.conversation_command(conversation, text)
                    self._finish_job(ident, conv_id, "completed", completion=Completion(answer, usage=0))
                    return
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
                self._finish_job(ident, conv_id, "completed", completion=Completion(answer, usage=0))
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
                self._finish_job(ident, conv_id, "completed", completion=Completion("\n".join(lines), usage=0))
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
                self._finish_job(ident, conv_id, "completed", completion=Completion(reply, usage=0))
                return
            if cwd is None:
                raise AgentUnavailable("This project is unavailable on the paired computer.")
            destination = self.store.conversation(conversation) if conversation else None
            cwd = self.conversation_directory(destination, persona)
            provider = destination["provider"] if destination else None
            overrides = {key: destination[key + "_override"] for key in ("model", "effort")
                         if destination and destination[key + "_override"] is not None}
            if provider == "local":
                if fast:
                    raise AgentUnavailable("Turbo is only available for Codex turns.")
                if self.local_bridge is None or not self.local_bridge.configured():
                    raise AgentUnavailable("Local AI studio bridge is not configured.")
                local_mode = overrides.get("model") or "auto"
                decision = Decision(local_mode, "local", "local", "local_bridge", None, "local")
            elif provider == "gemini":
                if self.antigravity is None:
                    raise AgentUnavailable("This session is in Antigravity. Sending to that provider is currently unavailable.")
                if fast:
                    raise AgentUnavailable("Turbo is only available for Codex turns.")
                decision = decide_antigravity(
                    self.quotas(), text, default_model=self.antigravity_default_model, **overrides
                )
            elif provider == "claude":
                if fast or self.resume_claude is None:
                    raise AgentUnavailable("This Claude thread requires a normal turn and verified access.")
                decision = decide_claude(self.quotas(), text, **overrides)
            else:
                policy_root = self.catalog.policy_root(cwd) if self.catalog else cwd
                decision = (self.decide_codex if provider == "openai" else self.decide)(policy_root, text, fast, **overrides)
                if provider is not None and provider != decision.provider:
                    raise AgentUnavailable("This request requires a different provider. Start a new conversation to switch.")
            if fast and (decision.provider != "openai" or decision.model not in FAST_MODELS):
                raise AgentUnavailable("The selected model does not support Turbo. You can request a normal turn.")
            if not self.store.set_job(ident, "running", decision=decision):
                return
            def report_progress(step):
                self.store.set_progress(ident, step)
                self.publish_event("job", {
                    "id": ident, "conversation": conv_id, "status": "running", "progress": step,
                })
            report_progress(f"Routing to {decision.model}…")
            name, project, style = PERSONAS[persona]
            allow_agy_edits = (
                provider == "gemini"
                and persona != "trading"
                and persona in self.antigravity_allow_edits
            )
            mode_clause = (
                "Follow repository instructions and keep changes strictly within this project."
                if allow_agy_edits
                else "This is a read-only pilot. Follow repository instructions and keep queries within this project. "
                     "Do not edit files, publish, or take external actions."
            )
            context = (f"You are {name}, assistant for {project}. {style}\n"
                       f"{mode_clause} Reply in the language of the request.\n\n"
                       f"User request: {text}")
            if conversation is None and persona == "jarvis" and re.match(r"^(?:sigue|continua|retoma|continue|resume)\b", normalized):
                previous = self.store.previous_answer(persona)
                if previous and previous["answer"] and (
                    previous["provider"] != decision.provider or decision.provider == "claude"
                ):
                    context += "\n\nPrevious result, for context only:\n" + previous["answer"][:1200]
            if provider == "local":
                with self.queue_lock:
                    opts = self.pending_job_options.pop(ident, {})
                local_profile = opts.get("profile") or "smart"
                attach_path = self._consume_attachment(opts.get("attachment"))
                report_progress("Releasing M.A.T.T. VRAM before local run…")
                self.vram.prepare_for_heavy_local(lambda: self.unload_voice(include_local_ai=False))
                cancel_ev = Event()
                with self.queue_lock:
                    self.local_cancel_events[ident] = cancel_ev
                def remember_remote(remote_id):
                    with self.queue_lock:
                        self.local_remote_jobs[ident] = remote_id
                try:
                    local_reply = self.local_bridge.run_chat(
                        text,
                        chat_id=conv_id,
                        mode=decision.model,
                        profile=local_profile,
                        project=persona,
                        project_name=PERSONAS[persona][1],
                        file_path=attach_path,
                        on_progress=report_progress,
                        on_job_id=remember_remote,
                        cancel_event=cancel_ev,
                    )
                except LocalBridgeError as error:
                    self.incidents.record("local_bridge", f"run_chat ({decision.model}/{local_profile})", error)
                    raise AgentUnavailable(str(error)) from error
                finally:
                    with self.queue_lock:
                        self.local_cancel_events.pop(ident, None)
                        self.local_remote_jobs.pop(ident, None)
                    if attach_path is not None:
                        try:
                            attach_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                answer = local_reply.answer or "(Completed with media output.)"
                if local_reply.incomplete or local_reply.warnings:
                    warn_summary = "; ".join(local_reply.warnings[:3]) or "Resultado parcial en entrega local"
                    self.incidents.record(
                        "local_bridge",
                        f"resultado_parcial ({local_reply.model})",
                        warn_summary,
                        severity="warn",
                    )
                if local_reply.media:
                    links = "\n".join(f"- [{item}](/v1/local/file/{item})" for item in local_reply.media)
                    answer = f"{answer}\n\nGenerated files:\n{links}"
                if local_reply.audit and not (answer.lstrip().startswith(("{", "[")) and answer.rstrip().endswith(("}", "]"))):
                    audit_lines = "\n".join(f"- {item}" for item in local_reply.audit[:6])
                    header = "Auditoría local" + (f" ({local_reply.skill_name})" if local_reply.skill_name else "")
                    answer = f"{answer}\n\n**{header}**\n{audit_lines}"
                meta_parts = []
                if local_reply.incomplete:
                    meta_parts.append("Resultado parcial")
                if local_reply.skill_name:
                    meta_parts.append(f"guía {local_reply.skill_name}")
                if local_reply.profile and local_reply.profile != "smart":
                    meta_parts.append(f"perfil {local_reply.profile}")
                if local_reply.speed:
                    meta_parts.append(f"{local_reply.speed} tok/s")
                if local_reply.reason:
                    meta_parts.append(local_reply.reason[:90])
                if meta_parts:
                    updated_decision = Decision(
                        decision.model, local_reply.profile or "local", "local",
                        " · ".join(meta_parts), None, "local",
                    )
                    self.store.set_job(ident, "running", decision=updated_decision)
                completion = Completion(
                    answer, usage=0,
                    rerouted_model=local_reply.model if local_reply.model != decision.model else None,
                )
            elif provider == "gemini":
                thread = destination["thread"] if destination else None
                def remember_agy(session_id):
                    if conversation:
                        self.store.remember_conversation(conversation, session_id)
                report_progress("Connecting to Antigravity ACP…")
                with self.antigravity(cwd, persona, allow_agy_edits) as agy_client:
                    with self.queue_lock:
                        self.active_agents[ident] = agy_client
                    try:
                        completion = agy_client.run(
                            thread=thread,
                            model=overrides.get("model") or self.antigravity_default_model,
                            effort=overrides.get("effort"),
                            text=context,
                            remember=remember_agy,
                            on_progress=report_progress,
                        )
                    finally:
                        with self.queue_lock:
                            self.active_agents.pop(ident, None)
            elif provider == "claude":
                native_id = destination["thread"] or conversation
                if not destination["thread"] and any(
                    job["id"] != ident and job["status"] == "interrupted"
                    for job in self.store.conversation_history(conversation)
                ):
                    raise AgentUnavailable("The first turn is unconfirmed. Check the session in Claude before continuing.")
                report_progress("Sending to Claude…")
                completion = self.resume_claude(context, decision.model, decision.effort, cwd,
                                                destination["thread"], native_id)
                self.store.remember_conversation(conversation, native_id)
            elif decision.provider == "claude":
                if persona != "jarvis" or self.claude is None:
                    raise AgentUnavailable("Claude is available only for the personal assistant on this route.")
                report_progress("Sending to Claude…")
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

                report_progress("Connecting to Codex…")
                with self.agent(cwd) as agent:
                    with self.queue_lock:
                        self.active_agents[ident] = agent
                    try:
                        run_kwargs = dict(
                            thread=thread, model=decision.model, effort=decision.effort,
                            fast=fast, text=context, remember=remember,
                        )
                        try:
                            if "on_progress" in inspect.signature(agent.run).parameters:
                                run_kwargs["on_progress"] = report_progress
                        except (TypeError, ValueError):
                            pass
                        completion = agent.run(**run_kwargs)
                    finally:
                        with self.queue_lock:
                            self.active_agents.pop(ident, None)
            self._finish_job(ident, conv_id, "completed", completion=completion,
                             duration_ms=round(1000 * (time.monotonic() - started)))
        except UnconfirmedTurn as error:
            self.incidents.record(provider or "codex", "unconfirmed_turn", error, severity="warn")
            self._finish_job(ident, conv_id, "interrupted", error=str(error),
                             duration_ms=round(1000 * (time.monotonic() - started)))
        except AgentUnavailable as error:
            if provider != "local":
                self.incidents.record(provider or "codex", "agent_run", error)
            self._finish_job(ident, conv_id, "failed", error=str(error),
                             duration_ms=round(1000 * (time.monotonic() - started)))
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error, subprocess.SubprocessError):
            self._finish_job(ident, conv_id, "failed",
                             error="The result could not be verified. Check the original session on the paired computer.")


def state_directory(home):
    base = home / ".local/state"
    current = base / "matt"
    legacy = base / "jarvis-personal"
    return legacy if not current.exists() and legacy.is_dir() else current


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=state_directory(Path.home()))
    parser.add_argument("--config", type=Path, help="Optional config.toml path (defaults to <state>/config.toml).")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--quota-url", default=None)
    parser.add_argument("--show-token", action="store_true")
    parser.add_argument("--apns-config", type=Path, default=os.environ.get("MATT_APNS_CONFIG"))
    selector = parser.add_mutually_exclusive_group()
    selector.add_argument("--selector-model", help="Modelo local de Ollama para ordenar casos ambiguos.")
    selector.add_argument("--selector-embeddings", type=Path, help="Directorio del selector MiniLM para CPU.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    os.umask(0o077)
    state = args.state.resolve()
    state.mkdir(parents=True, exist_ok=True)
    if state.stat().st_uid != os.getuid() or state.stat().st_mode & 0o077:
        parser.error("El directorio de estado debe pertenecer al usuario y tener permisos 0700.")
    if args.show_token and not os.isatty(1):
        parser.error("Muestra el código solo en tu terminal privada.")
    with (state / "pairing-lock").open("a") as pairing_lock:
        fcntl.flock(pairing_lock, fcntl.LOCK_EX)
        token_file = state / "device-token"
        if not token_file.exists():
            token_file.write_text(secrets.token_urlsafe(32))
        token = token_file.read_text().strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            parser.error("El código de dispositivo no es válido.")
    if args.show_token:
        print(token)
        return
    config = load_config(state, args.config)
    port = args.port if args.port is not None else config.port
    quota_url = args.quota_url if args.quota_url is not None else config.quota_url
    with (state / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        home = Path.home()
        paths = resolve_paths(home, state, config)
        router = list(config.router_command) if config.router_command else ["python3", "-B", str(home / "litellm/ai_route.py")]
        codex_bin = str(config.codex_binary or (home / ".local/bin/codex"))

        def quotas():
            return load_quotas(quota_url, read_gemini_quota(home))

        def agent(cwd):
            return Codex(codex_bin, str(cwd))

        vram = VRAMArbiter(
            mode=config.local_ai.vram_mode,
            headroom_mb=config.local_ai.vram_headroom_mb,
        )
        local_bridge = (
            LocalAIBridge(
                config.local_ai.bridge_url,
                via_windows=config.local_ai.bridge_via_windows,
                results_dir=config.local_ai.results_dir,
            )
            if config.local_ai.bridge_url
            else None
        )
        local_fast = (
            LocalFastLLM(
                model_path=config.local_ai.fast_llm_model,
                server_binary=config.local_ai.fast_llm_server,
                enabled=config.local_ai.fast_llm_enabled,
                threads=config.local_ai.fast_llm_threads,
                idle_unload_seconds=config.local_ai.fast_llm_idle_unload_seconds,
            )
            if config.local_ai.fast_llm_model and config.local_ai.fast_llm_server
            else None
        )

        suggest = None
        if args.selector_model:
            def suggest(text, rows):
                return local_suggestion(args.selector_model, text, rows)
        embeddings_dir = args.selector_embeddings or config.local_ai.embeddings_path
        if embeddings_dir:
            try:
                suggest = minilm_selector(embeddings_dir)
            except Exception as error:
                logging.warning("M.A.T.T. MiniLM disabled (%s)", type(error).__name__)
        if suggest is None and local_fast is not None and local_fast.available():
            suggest = local_fast.suggest_thread

        try:
            push = ApplePush(args.apns_config, config.apns_topic) if args.apns_config else None
        except (ImportError, OSError, KeyError, ValueError, TypeError):
            parser.error("No se pudo cargar la configuración de notificaciones de Apple.")

        stt = AutoSTT(
            FasterWhisperSTT(
                state / "voice/whisper-cache",
                model=config.stt.model,
                model_path=config.stt.model_path,
                device=config.stt.device,
                compute_type=config.stt.compute_type,
                idle_unload_seconds=config.stt.idle_unload_seconds,
                device_selector=lambda configured: vram.preferred_stt_device(
                    configured, local_busy=bool(local_bridge and local_bridge.is_busy())
                ),
            ),
            Whisper(state / "whisper"),
            backend=config.stt.backend,
        )
        tts = AutoTTS(
            qwen3=Qwen3TTS(
                state / "voice/qwen3-cache",
                model=config.tts.qwen3_model,
                model_path=config.tts.qwen3_model_path,
                styles=config.tts.qwen3_styles,
                idle_unload_seconds=config.tts.idle_unload_seconds,
            ),
            kokoro=KokoroTTS(
                state / "voice/kokoro",
                voices=config.tts.voices,
                speed=config.tts.speed,
                idle_unload_seconds=config.tts.idle_unload_seconds,
            ),
            piper=PiperTTS(
                state / "voice/piper",
                voices=config.tts.piper_voices,
                idle_unload_seconds=config.tts.idle_unload_seconds,
            ),
            backend=config.tts.backend,
        )

        agy_bin = find_agy_binary(config.antigravity.binary) if config.antigravity.enabled else None
        antigravity_factory = (
            (lambda cwd, persona, allow_edits: AntigravityACP(
                agy_bin, str(cwd),
                sandbox=(persona == "trading" or not allow_edits),
                allow_edits=(persona != "trading" and allow_edits),
            ))
            if agy_bin
            else None
        )

        app = Gateway(
            Store(state / "jobs.sqlite"), paths,
            lambda cwd, text, fast: plan_request(
                router, cwd, text, quotas(), fast,
                personal_claude=cwd == paths.jarvis and claude_included_only(home),
            ),
            agent, quotas, lambda text, model, effort: run_claude(home, text, model, effort),
            catalog=SessionCatalog(home, paths, agent),
            resume_claude=lambda text, model, effort, cwd, thread, expected: run_claude(
                home, text, model, effort, cwd=cwd, thread=thread, expected=expected),
            decide_codex=lambda cwd, text, fast, **settings: plan_request(router, cwd, text, quotas(), fast, **settings),
            suggest=suggest, push=push, whisper=stt, tts=tts,
            antigravity=antigravity_factory,
            antigravity_allow_edits=config.antigravity.allow_edits_personas,
            antigravity_default_model=config.antigravity.default_model,
            vram=vram, local_bridge=local_bridge, local_fast=local_fast,
        )
        stop = Event()
        notifications = Thread(target=app.deliver_notifications, args=(stop,), daemon=True) if push else None
        catalog_watcher = Thread(target=app.watch_catalog, args=(stop,), name="matt-catalog-watcher", daemon=True)
        with ThreadingHTTPServer(("127.0.0.1", port), handler(app, token)) as server:
            print(f"M.A.T.T. en 127.0.0.1:{port} (STT: {app.stt_info()['engine']}, TTS: {app.tts_info()['engine']})", flush=True)
            catalog_watcher.start()
            if notifications:
                notifications.start()
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                stop.set()
                app.close_events()
                app.unload_voice()
                if notifications:
                    notifications.join(timeout=8)
                    if not notifications.is_alive():
                        push.close()


if __name__ == "__main__":
    main()
