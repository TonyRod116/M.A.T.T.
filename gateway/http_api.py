"""Private HTTP API handler with safe request logging, SSE live updates, STT, and TTS."""
from http.server import BaseHTTPRequestHandler
import hmac
import html
import json
import logging
import mimetypes
from pathlib import Path
import queue
import re
import time
from urllib.parse import parse_qs, urlsplit

from .config import PERSONAS
from .documents import SAFE_EXPORT_NAME
from .local_bridge import MAX_ATTACH_BYTES, SAFE_MEDIA_NAME
from .quotas import ANTIGRAVITY_MODELS, CLAUDE_MODELS, LOCAL_MODELS, MODELS
from .store import InvalidRequest
from .whisper import MAX_WAV_BYTES, VoiceError


logger = logging.getLogger("matt.http")


def handler(gateway, token):
    from .pairing import paired_device, redeem
    pair_dir = Path(__file__).parent
    desktop_dir = pair_dir / "desktop"
    gallery = pair_dir.parent / "preview" / "icons"

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(8)

        def log_message(self, *_):
            pass

        def _log_request(self, code, started):
            path = self.path.split("?", 1)[0]
            logger.info("%s %s -> %d (%.1fms)", self.command, path, code, (time.monotonic() - started) * 1000)

        def reply(self, code, value, *, started=None):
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
            if started is not None:
                self._log_request(code, started)

        def reply_audio(self, data, *, started=None):
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass
            if started is not None:
                self._log_request(200, started)

        def _is_loopback(self):
            addr = (self.client_address[0] or "") if self.client_address else ""
            if addr not in ("127.0.0.1", "::1"):
                return False
            host = (self.headers.get("Host") or "").strip().lower()
            port = self.server.server_port
            return host in (f"127.0.0.1:{port}", f"localhost:{port}", "127.0.0.1", "localhost")

        def _origin_allowed(self):
            origin = self.headers.get("Origin")
            if not origin:
                return True
            if not self._is_loopback():
                return False
            port = self.server.server_port
            return origin.strip().lower() in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

        def authenticated(self, *, allow_query_token=False):
            supplied = self.headers.get("Authorization", "").encode("utf-8")
            if not supplied and allow_query_token and self._is_loopback():
                query = parse_qs(urlsplit(self.path).query)
                qtok = (query.get("token") or [""])[0]
                if qtok:
                    supplied = ("Bearer " + qtok).encode("utf-8")
            if not self._origin_allowed() or not (
                hmac.compare_digest(supplied, b"Bearer " + token.encode("ascii"))
                or paired_device(gateway.store.file.parent.resolve(), supplied)
            ):
                self.reply(401, {"error": "Unauthorized connection."})
                return False
            return True

        def serve_desktop_html(self):
            if not self._is_loopback():
                self.reply(403, {"error": "M.A.T.T. Desktop is restricted to localhost."})
                return
            index_path = desktop_dir / "index.html"
            if not index_path.is_file():
                self.reply(404, {"error": "Desktop UI not installed."})
                return
            raw = index_path.read_text(encoding="utf-8")
            rendered = raw.replace("__MATT_LOCAL_TOKEN__", html.escape(token, quote=True)).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(rendered)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; media-src 'self' blob:; img-src 'self' data: blob:; "
                "style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.end_headers()
            try:
                self.wfile.write(rendered)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            started = time.monotonic()
            parsed = urlsplit(self.path)
            route_path = parsed.path
            query = parse_qs(parsed.query)
            if route_path in ("/desktop", "/desktop/"):
                self.serve_desktop_html()
                return
            if route_path in ("/desktop/desktop.css", "/desktop/desktop.js"):
                if not self._is_loopback():
                    self.reply(403, {"error": "M.A.T.T. Desktop is restricted to localhost."}, started=started)
                    return
                name = route_path.rsplit("/", 1)[1]
                mime = "text/css; charset=utf-8" if name.endswith(".css") else "text/javascript; charset=utf-8"
                self.serve_asset(desktop_dir / name, mime)
                return
            page = {"/pair": ("pair-phone.html", "text/html; charset=utf-8"),
                    "/pair.js": ("pair.js", "text/javascript"), "/pair.css": ("pair.css", "text/css")}.get(route_path)
            if page:
                self.serve_asset(pair_dir / page[0], page[1])
                return
            if route_path.startswith("/icons/"):
                name = route_path[len("/icons/"):]
                if name in ("", "dial/"):
                    name += "index.html"
                if re.fullmatch(r"(?:(?:dial/)?index\.html|gallery\.(?:css|js)|art/(?:0[1-9]|10)\.webp|dial/art/D(?:0[1-9]|10)\.webp)", name):
                    mime = {"html": "text/html; charset=utf-8", "css": "text/css", "js": "text/javascript",
                            "webp": "image/webp"}[name.rsplit(".", 1)[1]]
                    self.serve_asset(gallery / name, mime)
                else:
                    self.reply(404, {"error": "Not found."}, started=started)
                return
            allow_q = (
                route_path in ("/v1/events",)
                or route_path.startswith("/v1/local/file/")
                or route_path.startswith("/v1/exports/")
            )
            if not self.authenticated(allow_query_token=allow_q):
                return
            stt = gateway.stt_info()
            tts = gateway.tts_info()
            whisper_available = stt["available"]
            if route_path == "/v1/health":
                self.reply(200, {"ok": True, "whisper": whisper_available, "stt": stt, "tts": tts}, started=started)
            elif route_path == "/v1/diagnostics":
                self.reply(200, gateway.diagnostics(), started=started)
            elif route_path == "/v1/system":
                self.reply(200, gateway.system_info(), started=started)
            elif route_path == "/v1/memory":
                scope = (query.get("scope") or [""])[0] or None
                self.reply(200, gateway.list_memory(scope=scope), started=started)
            elif route_path == "/v1/incidents":
                self.reply(200, gateway.list_incidents(), started=started)
            elif route_path == "/v1/status":
                self.reply(200, {
                    "quotas": gateway.quotas(),
                    "whisper": whisper_available,
                    "stt": stt,
                    "tts": tts,
                    "antigravity_acp": gateway.antigravity is not None,
                    "vram": gateway.vram.status(),
                    "models": {
                        "openai": sorted(MODELS),
                        "claude": sorted(CLAUDE_MODELS),
                        "gemini": sorted(ANTIGRAVITY_MODELS),
                        "local": sorted(LOCAL_MODELS),
                    },
                }, started=started)
            elif route_path == "/v1/events":
                gateway.warm_voice()
                self.stream_events()
            elif route_path in ("/v1/conversations", "/v1/conversations/all"):
                include_local = (query.get("include_local") or ["0"])[0] in ("1", "true", "yes")
                result = {
                    "conversations": gateway.list_conversations(
                        full=route_path.endswith("/all"),
                        include_local=include_local,
                    ),
                    "whisper": whisper_available,
                    "stt": stt,
                    "tts": tts,
                    "antigravity_acp": gateway.antigravity is not None,
                    "local_ai": bool(gateway.local_bridge and gateway.local_bridge.configured()),
                }
                if gateway.catalog:
                    result["repositories"] = gateway.catalog.repositories()
                self.reply(200, result, started=started)
            elif re.fullmatch(r"/v1/conversations/[a-f0-9-]{36}/diff", route_path):
                ident = route_path.split("/")[3]
                diff = gateway.git_diff(ident)
                if diff is None:
                    self.reply(404, {"error": "The conversation is unavailable."}, started=started)
                else:
                    self.reply(200, diff, started=started)
            elif re.fullmatch(r"/v1/conversations/[a-f0-9-]{36}", route_path):
                ident = route_path.rsplit("/", 1)[1]
                row = gateway.store.conversation(ident)
                if row and gateway.paths.for_persona(row["persona"]) is not None:
                    jobs = gateway.store.conversation_history(ident)
                    payload = {
                        "conversation": gateway.label_conversation(row),
                        "jobs": jobs,
                    }
                    if not jobs:
                        preview = gateway.conversation_preview(row)
                        if preview:
                            payload["preview"] = preview
                    self.reply(200, payload, started=started)
                else:
                    self.reply(404, {"error": "The conversation is unavailable."}, started=started)
            elif route_path.startswith("/v1/local/file/"):
                name = route_path[len("/v1/local/file/"):]
                results_dir = gateway.local_bridge.results_dir if gateway.local_bridge else None
                if not results_dir or not SAFE_MEDIA_NAME.fullmatch(name):
                    self.reply(404, {"error": "File unavailable."}, started=started)
                    return
                candidate = (results_dir / name).resolve()
                if candidate.parent != results_dir.resolve() or not candidate.is_file():
                    self.reply(404, {"error": "File unavailable."}, started=started)
                    return
                mime = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
                self.serve_asset(candidate, mime)
            elif route_path.startswith("/v1/exports/"):
                name = route_path[len("/v1/exports/"):]
                exports_dir = gateway.exports_dir
                if not SAFE_EXPORT_NAME.fullmatch(name):
                    self.reply(404, {"error": "Export unavailable."}, started=started)
                    return
                candidate = (exports_dir / name).resolve()
                if candidate.parent != exports_dir.resolve() or not candidate.is_file():
                    self.reply(404, {"error": "Export unavailable."}, started=started)
                    return
                mime = {
                    ".pdf": "application/pdf",
                    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                }.get(candidate.suffix.lower(), "application/octet-stream")
                self.serve_asset(candidate, mime)
            elif route_path.startswith("/v1/history/") and route_path[12:] in PERSONAS:
                self.reply(200, {"jobs": gateway.store.recent(route_path[12:])}, started=started)
            elif re.fullmatch(r"/v1/jobs/[a-f0-9-]{36}", route_path):
                job = gateway.store.get(route_path[9:])
                self.reply(200 if job else 404, job or {"error": "Request not found."}, started=started)
            else:
                self.reply(404, {"error": "Endpoint unavailable."}, started=started)

        def stream_events(self):
            self.connection.settimeout(None)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            inbox = gateway.subscribe_events()
            try:
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                while not gateway.shutdown_event.is_set():
                    try:
                        event_name, payload = inbox.get(timeout=15)
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        continue
                    if event_name is None:
                        return
                    frame = f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()
                    self.wfile.write(frame)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                gateway.unsubscribe_events(inbox)

        def serve_asset(self, path, mime):
            if not path.is_file():
                self.reply(404, {"error": "Not found."})
                return
            body = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            started = time.monotonic()
            if self.path == "/v1/pair":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if self.headers.get_content_type() != "application/json" or not 1 <= length <= 256:
                        raise ValueError
                    value = json.loads(self.rfile.read(length))
                    if not isinstance(value, dict) or set(value) != {"ticket"}:
                        raise ValueError
                    credential = redeem(gateway.store.file.parent, value["ticket"], self.headers.get("Origin"))
                    if not credential:
                        raise ValueError
                except (ValueError, TimeoutError):
                    self.reply(403, {"error": "This QR has expired or was already used. Open a new one on the computer."}, started=started)
                    return
                self.reply(200, {"token": credential}, started=started)
                return
            if not self.authenticated():
                return
            if self.path == "/v1/transcribe":
                self.transcribe(started)
                return
            if self.path == "/v1/speak":
                self.speak(started)
                return
            if self.path == "/v1/voice/warm":
                self.reply(200, gateway.warm_voice(), started=started)
                return
            if self.path == "/v1/voice/unload":
                self.reply(200, gateway.unload_voice(), started=started)
                return
            if self.path == "/v1/local/attach":
                self.attach_local_file(started)
                return
            if re.fullmatch(r"/v1/jobs/[a-f0-9-]{36}/cancel", self.path):
                ident = self.path.split("/")[3]
                job = gateway.cancel(ident)
                if job is None:
                    self.reply(404, {"error": "Request not found."}, started=started)
                else:
                    self.reply(200, job, started=started)
                return
            actions = {"/v1/jobs": (202, gateway.submit),
                       "/v1/conversations": (201, gateway.create_conversation),
                       "/v1/notifications": (200, gateway.register_notifications),
                       "/v1/notifications/watch": (200, gateway.watch_notification),
                       "/v1/conversations/seen": (200, gateway.mark_seen),
                       "/v1/resolve": (200, gateway.resolve),
                       "/v1/orchestrate": (200, gateway.orchestrate),
                       "/v1/fast/backchannel": (200, gateway.fast_backchannel),
                       "/v1/fast/chat": (200, gateway.fast_chat),
                       "/v1/memory": (200, gateway.save_memory),
                       "/v1/memory/delete": (200, gateway.delete_memory),
                       "/v1/incidents/clear": (200, gateway.clear_incidents),
                       "/v1/documents/export": (200, gateway.export_document),
                       "/v1/vram/mode": (200, lambda payload: gateway.set_vram_mode(payload.get("mode")))}
            if self.path not in actions:
                self.reply(404, {"error": "Endpoint unavailable."}, started=started)
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 1 <= length <= 20000:
                    raise InvalidRequest("Request not accepted.")
                value = json.loads(self.rfile.read(length))
                if not isinstance(value, dict):
                    raise InvalidRequest("Invalid request.")
                status, action = actions[self.path]
                self.reply(status, action(value), started=started)
            except InvalidRequest as error:
                self.reply(400, {"error": str(error)}, started=started)
            except (ValueError, TimeoutError):
                self.reply(400, {"error": "Invalid request."}, started=started)

        def transcribe(self, started):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "audio/wav" or not 44 <= length <= MAX_WAV_BYTES:
                    raise VoiceError("Expected a WAV recording of at most 30 seconds.")
                if gateway.whisper is None or not gateway.whisper.available():
                    raise VoiceError("Whisper is unavailable on the paired computer.", 503)
                data = self.rfile.read(length)
                if len(data) != length:
                    raise VoiceError("The recording did not arrive in full.")
                self.reply(200, gateway.whisper.transcribe(data), started=started)
            except VoiceError as error:
                if error.status >= 500:
                    gateway.incidents.record("stt", "transcribe", error)
                    logger.warning("PC dictation failed: HTTP %s after %.1f s. %s",
                                   error.status, time.monotonic() - started, error)
                self.reply(error.status, {"error": str(error)}, started=started)
            except (ValueError, TimeoutError):
                self.reply(400, {"error": "The recording did not arrive in full."}, started=started)

        def speak(self, started):
            try:
                if gateway.tts is None or not gateway.tts.available():
                    raise VoiceError("Kokoro TTS is unavailable on the paired computer.", 503)
                length = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 1 <= length <= 8192:
                    raise VoiceError("Invalid speech request.", 400)
                value = json.loads(self.rfile.read(length))
                if not isinstance(value, dict) or set(value) - {"persona", "language", "speed"} != {"text"}:
                    raise VoiceError("Invalid speech request.", 400)
                persona = value.get("persona", "jarvis")
                if not isinstance(persona, str) or persona not in PERSONAS:
                    raise VoiceError("Unknown assistant.", 400)
                language = value.get("language", "es")
                speed = value.get("speed")
                if speed is not None and type(speed) not in (int, float):
                    raise VoiceError("Invalid speech speed.", 400)
                wav_data = gateway.tts.synthesize(value["text"], persona=persona, language=language, speed=speed)
                self.reply_audio(wav_data, started=started)
            except VoiceError as error:
                if error.status >= 500:
                    gateway.incidents.record("tts", "speak", error)
                self.reply(error.status, {"error": str(error)}, started=started)
            except (ValueError, TimeoutError):
                self.reply(400, {"error": "Invalid speech request."}, started=started)

        def attach_local_file(self, started):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 1 <= length <= MAX_ATTACH_BYTES:
                    raise InvalidRequest("Attachment must be between 1 byte and 25 MB.")
                filename = self.headers.get("X-Filename") or "archivo.bin"
                data = self.rfile.read(length)
                if len(data) != length:
                    raise InvalidRequest("Attachment upload was incomplete.")
                self.reply(200, gateway.save_local_attachment(filename, data), started=started)
            except InvalidRequest as error:
                self.reply(400, {"error": str(error)}, started=started)
            except (ValueError, TimeoutError):
                self.reply(400, {"error": "Invalid attachment upload."}, started=started)

    return Handler
