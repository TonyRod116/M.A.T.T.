"""Sanitized operational incident recorder and copyable diagnostic report for M.A.T.T.

Strictly strips tokens, secrets, API keys, transcripts, and personal filesystem paths so
copied diagnostic reports are safe to share or inspect without leaking private data.
"""
from datetime import datetime, timezone
import re
import time
import uuid


_REDACT_PATTERNS = (
    (re.compile(r"(?i)\b(?:bearer|x-local|token|apikey|api_key)\s*[:= ]\s*[A-Za-z0-9._-]{8,}"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\bAIza[A-Za-z0-9_-]{16,}\b"), "[REDACTED_KEY]"),
    (re.compile(r"\b[0-9a-fA-F]{32,}\b"), "[REDACTED_HEX]"),
    (re.compile(r"[A-Za-z]:\\[^\s\"'<>|]+"), "[WIN_PATH]"),
    (re.compile(r"/(?:home|mnt|Users)/[^\s\"'<>|]+"), "[LOCAL_PATH]"),
)

_HINTS = {
    "stt": "Comprueba que Faster-Whisper esté caliente en /v1/diagnostics y que haya margen en VRAM o CPU.",
    "tts": "Comprueba Kokoro-82M / Piper en el panel Sistema; si falló la GPU prueba liberar VRAM.",
    "capa1": "Verifica que llama-server de Capa 1 CPU pueda arrancar en 127.0.0.1 sin proxy.",
    "local_bridge": "Asegúrate de que Tony AI local esté encendido en 127.0.0.1:19866 y no esté saturado.",
    "antigravity": "Comprueba cuota oficial de Antigravity y que `agy` responda en el entorno WSL.",
    "codex": "Verifica la sesión de Codex y la frescura de la cuota incluida en Sistema.",
    "claude": "Verifica acceso de primera parte de Claude y cuota incluida activa.",
    "vram": "Cambia la política a Sierra-safe o pulsa Liberar VRAM (0 MiB).",
    "documents": "Comprueba que la conversación tenga contenido legible antes de exportar.",
    "http": "Revisa el estado de matt-local.service y la conexión local.",
}


def sanitize_detail(text: str, *, max_len: int = 220) -> str:
    cleaned = " ".join(str(text or "").split())
    for pattern, replacement in _REDACT_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned[:max_len]


class IncidentTracker:
    """Persists the last 100 sanitized operational incidents and builds copyable reports."""

    def __init__(self, store):
        self.store = store

    def record(self, component: str, stage: str, error, *, severity: str = "error") -> dict:
        clean_comp = str(component or "http").strip().lower()[:32]
        clean_sev = "warn" if str(severity).lower() == "warn" else "error"
        clean_stage = sanitize_detail(stage or "runtime", max_len=96)
        code = type(error).__name__ if isinstance(error, BaseException) else str(error or "Error")[:48]
        detail = sanitize_detail(str(error) if error else code, max_len=220)
        hint = _HINTS.get(clean_comp, _HINTS["http"])
        item = {
            "id": "INC-" + uuid.uuid4().hex[:8].upper(),
            "created_at": int(time.time()),
            "component": clean_comp,
            "severity": clean_sev,
            "stage": clean_stage,
            "code": sanitize_detail(code, max_len=48),
            "detail": detail or code,
            "hint": hint,
        }
        try:
            self.store.record_incident(item)
        except Exception:
            pass
        return item

    def list(self, limit: int = 30) -> list[dict]:
        try:
            return self.store.list_incidents(limit=limit)
        except Exception:
            return []

    def clear(self):
        try:
            self.store.clear_incidents()
        except Exception:
            pass

    def format_report(self, *, diagnostics_snapshot: dict | None = None, limit: int = 20) -> str:
        items = self.list(limit=limit)
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        lines = [
            f"# M.A.T.T. Diagnostic Report ({now_iso})",
            "Sanitized report: no tokens, transcripts, quotas, or local paths included.",
        ]
        if isinstance(diagnostics_snapshot, dict):
            gw = diagnostics_snapshot.get("gateway") or {}
            vram = diagnostics_snapshot.get("vram") or {}
            voice = diagnostics_snapshot.get("voice") or {}
            stt = voice.get("stt") or {}
            tts = voice.get("tts") or {}
            lb = diagnostics_snapshot.get("local_bridge") or {}
            lines.append(
                f"- Gateway uptime: {gw.get('uptime_seconds', 0)}s | active_jobs: {gw.get('active_jobs', 0)} | sse: {gw.get('sse_clients', 0)}"
            )
            lines.append(
                f"- Voice: STT={stt.get('engine', 'none')}({stt.get('device', '-')}) | TTS={tts.get('engine', 'none')}"
            )
            lines.append(
                f"- VRAM mode: {vram.get('mode', 'unknown')} | Local bridge: {'online' if lb.get('available') else 'offline'}"
            )
        lines.append("")
        if not items:
            lines.append("No recorded operational incidents.")
            return "\n".join(lines)
        lines.append(f"## Recent Incidents ({len(items)})")
        for row in items:
            ts = datetime.fromtimestamp(row["created_at"], timezone.utc).strftime("%H:%M:%S UTC")
            lines.append(
                f"- [{row['id']}] {ts} | {row['severity'].upper()} | {row['component']} · {row['stage']} ({row['code']}): {row['detail']}"
            )
        return "\n".join(lines)
