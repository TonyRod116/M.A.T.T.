"""M.A.T.T. Hybrid Orchestrator — Live World-State Manifest + 3-Level Router + Visor Memory.

Level 0 (<2 ms, deterministic):
  - Multi-turn Visor follow-ups ("el primero", "el segundo y abre el diff", "lánzalo igual")
  - Live system telemetry & controls (VRAM modes/unload, quotas, DeepSeek progress, local models, drawers)
  - Explicit Local Studio / Hermes creation (Z-Image, Wan 2.2, LTX 2.5, ACE-Step, HyperFrames, Qwen4, Coder Next)
  - Explicit workspace/repo/thread navigation enriched with foreground Windows window context

Level 1 (~200-350 ms, 0 MiB VRAM, 0 cloud quota):
  - Strict-JSON intent classification on Capa 1 CPU (Qwen3-0.6B) grounded in Live World-State Manifest

Level 2 (Hard Python Guardrails):
  - Trading is ALWAYS read-only
  - Repo/code questions NEVER route to Capa 1 fast_answer (prevents hallucinating repository state)
  - Low-confidence thread resumes downgrade to explicit choices
  - Sierra Chart active + sierra_safe mode warns before heavy GPU local runs
"""
from collections import deque
import re
from threading import Lock
import time

from .config import PERSONAS
from .conversations import PROVIDER_NAMES, normalize
from .local_bridge import VALID_MODES
from .store import InvalidRequest, identifier, request_text


SPACE_NAMES = {
    "jarvis": "M.A.T.T.",
    "roberto": "BuildApp",
    "trading": "Trading",
    "rato": "RaS",
    "local": "Local",
}

VRAM_LABELS = {
    "sierra_safe": "Sierra-safe",
    "balanced_gpu": "Balanced GPU",
    "studio_max": "Studio Max",
}

LOCAL_SPECIALISTS = {
    "imagen": ("Z-Image Turbo", "imagen"),
    "ltx": ("LTX 2.5", "ltx"),
    "video": ("Wan 2.2", "video"),
    "musica": ("ACE-Step", "musica"),
    "hyperframes": ("HyperFrames", "hyperframes"),
    "codigo": ("Coder Next", "codigo"),
    "qwen": ("Qwen4 Local", "qwen"),
    "gemma": ("Gemma 4", "gemma"),
    "deepseek": ("DeepSeek", "deepseek"),
    "auto": ("Hermes Local", "auto"),
}

HEAVY_GPU_LOCAL_MODES = frozenset({
    "imagen", "editar", "video", "ltx", "musica", "hyperframes", "qwen", "codigo", "gemma", "deepseek", "auto",
})

ORDINAL_MAP = {
    "primero": 1, "primera": 1, "uno": 1, "1": 1, "first": 1, "one": 1,
    "segundo": 2, "segunda": 2, "dos": 2, "2": 2, "second": 2, "two": 2,
    "tercero": 3, "tercera": 3, "tres": 3, "3": 3, "third": 3, "three": 3,
    "cuarto": 4, "cuarta": 4, "cuatro": 4, "4": 4, "fourth": 4, "four": 4,
    "quinto": 5, "quinta": 5, "cinco": 5, "5": 5, "fifth": 5, "five": 5,
}

ORDINAL_FOLLOWUP_RE = re.compile(
    r"^(?:(?:abre|abreme|pon|ponme|elige|dame|entra en|entra al|ve a|ve al|retoma|sigue con|usa|"
    r"open|pick|select|choose|resume|go to)\s+)?"
    r"(?:(?:el|la|numero|hilo|opcion|the|number|thread|option)\s+)*"
    r"(?P<ord>primero|primera|segundo|segunda|tercero|tercera|cuarto|cuarta|quinto|quinta|"
    r"uno|dos|tres|cuatro|cinco|1|2|3|4|5|first|second|third|fourth|fifth|one|two|three|four|five)"
    r"(?:\s+(?:hilo|opcion|one|thread))?"
    r"(?:\s*(?:,|y|and)\s*(?P<tail>.+))?$"
)

CONFIRM_LOCAL_RE = re.compile(
    r"^(?:si\s+)?(?:lanzalo|hazlo|ejecutalo|adelante|confirma|confirmalo|lanzalo igual|hazlo igual|"
    r"dale|dale igual|run it anyway|go ahead|confirm|do it anyway)(?:\s+(?:igual|ya|ahora|por favor))?$"
)

CREATE_VERB_RE = re.compile(
    r"\b(?:genera|generame|crea|creame|haz|hazme|disena|disename|dibuja|dibujame|compone|compon|"
    r"renderiza|monta|produce|anima|generate|create|make|draw|compose|render|animate)\b"
)

CODE_SIGNAL_RE = re.compile(
    r"\b(?:bug|bugs|error|errores|fallo|fallos|falla|test|tests|unittest|pytest|codigo|code|"
    r"archivo|archivos|file|files|funcion|function|clase|class|endpoint|api|commit|commits|"
    r"diff|git|branch|rama|pull request|pr|deploy|despliega|compila|build|xcode|swift|swiftui|"
    r"rust|tauri|python|fastapi|capacitor|android|ios|beads|repo|repositorio|refactor|refactoriza|"
    r"arregla|corrige|implementa|webhook|migration|migracion|logs|stacktrace|traceback|"
    r"scid|liveparity|backtest|estrategia|setup)\b"
)

EXPLICIT_LOCAL_RE = re.compile(
    r"\b(?:hermes|estudio local|ia local|en local|sin cuota|sin gastar cuota|sin nube|"
    r"en mi gpu|coder next|qwen local|qwen4|qwen 4|gemma local|gemma 4|gemma4|z image|wan 2|ltx)\b"
)

EXPLICIT_SPACE_OR_NAV_RE = re.compile(
    r"\b(?:buildapp|build app|roberto|trading|mtm|dalio|ras|rato al sol|solete|"
    r"abre|abreme|entra|entrar|ve a|vete a|llevame|pasame|sigue|seguimos|continua|retoma|"
    r"nueva conversacion|nuevo hilo|nuevo chat|conversacion nueva|hilo nuevo|"
    r"new conversation|new thread|open|resume|continue|cambia el modelo|usa codex|usa claude|usa antigravity|usa gemini|"
    r"avisame cuando termine|notify me when)\b"
)

GENERAL_QA_RE = re.compile(
    r"^(?:que es|que significa|explica|explicame|traduce|traduceme|como se dice|cuanto es|"
    r"define|defineme|diferencia entre|dime rapidamente|dime brevemente|resumeme que es|"
    r"what is|what does|explain|translate|how do you say|define)\b"
)


def infer_window_context(active_window: str | None) -> dict:
    """Infer workspace and Sierra Chart presence from a local Windows foreground window title."""
    raw = " ".join(str(active_window or "").split())[:160]
    norm = normalize(raw)
    if not norm:
        return {"raw": "", "space": None, "sierra_active": False, "app_hint": None}
    sierra_active = "sierra chart" in norm or "sierrachart" in norm
    if sierra_active:
        return {"raw": raw, "space": None, "sierra_active": True, "app_hint": "Sierra Chart"}
    if "buildapp" in norm or "build app" in norm:
        return {"raw": raw, "space": "roberto", "sierra_active": False, "app_hint": "BuildApp"}
    if "mtm trading" in norm or "mtm_trading" in raw.lower() or "mtm-trading" in raw.lower():
        return {"raw": raw, "space": "trading", "sierra_active": False, "app_hint": "Trading"}
    if "rato al sol" in norm or "rato-al-sol" in raw.lower():
        return {"raw": raw, "space": "rato", "sierra_active": False, "app_hint": "RaS"}
    if any(tok in raw.lower() for tok in ("cool_projects/matt", "\\matt", "matt -", "m.a.t.t.")):
        return {"raw": raw, "space": "jarvis", "sierra_active": False, "app_hint": "M.A.T.T."}
    return {"raw": raw, "space": None, "sierra_active": False, "app_hint": None}


class VisorMemory:
    """Short-term thread-safe Visor turn memory (last 5 turns, 10-minute TTL)."""

    def __init__(self, *, max_turns: int = 5, ttl_seconds: float = 600.0):
        self._lock = Lock()
        self._turns: deque[dict] = deque(maxlen=max(2, int(max_turns)))
        self._ttl = float(ttl_seconds)

    def _prune(self, now: float):
        while self._turns and (now - self._turns[0]["ts"]) > self._ttl:
            self._turns.popleft()

    def record(self, *, text: str, action: str, space: str | None = None,
               choices: list[dict] | None = None, conversation: dict | None = None,
               route_label: str = "", pending_local: dict | None = None, now: float | None = None):
        ts = time.time() if now is None else float(now)
        entry = {
            "ts": ts,
            "text": " ".join(str(text or "").split())[:180],
            "action": action,
            "space": space,
            "choices": list(choices[:5]) if choices else [],
            "conversation_id": (conversation or {}).get("id"),
            "conversation_title": (conversation or {}).get("title"),
            "route_label": route_label,
            "pending_local": dict(pending_local) if pending_local else None,
        }
        with self._lock:
            self._prune(ts)
            self._turns.append(entry)

    def latest_choices(self, *, now: float | None = None) -> list[dict]:
        ts = time.time() if now is None else float(now)
        with self._lock:
            self._prune(ts)
            for turn in reversed(self._turns):
                if turn["choices"] and (ts - turn["ts"]) <= 300.0:
                    return list(turn["choices"])
        return []

    def latest_pending_local(self, *, now: float | None = None) -> dict | None:
        ts = time.time() if now is None else float(now)
        with self._lock:
            self._prune(ts)
            if not self._turns:
                return None
            last = self._turns[-1]
            if last.get("pending_local") and (ts - last["ts"]) <= 180.0:
                return dict(last["pending_local"])
        return None

    def latest_space(self, *, now: float | None = None) -> str | None:
        ts = time.time() if now is None else float(now)
        with self._lock:
            self._prune(ts)
            for turn in reversed(self._turns):
                if turn.get("space") and (ts - turn["ts"]) <= 300.0:
                    return turn["space"]
        return None

    def latest_conversation_id(self, *, now: float | None = None) -> str | None:
        ts = time.time() if now is None else float(now)
        with self._lock:
            self._prune(ts)
            for turn in reversed(self._turns):
                if turn.get("conversation_id") and (ts - turn["ts"]) <= 600.0:
                    return turn["conversation_id"]
        return None

    def summary(self, *, now: float | None = None) -> str:
        ts = time.time() if now is None else float(now)
        with self._lock:
            self._prune(ts)
            recent = list(self._turns)[-3:]
        if not recent:
            return ""
        lines = []
        for turn in recent:
            detail = turn["action"]
            if turn.get("space"):
                detail += f" ({SPACE_NAMES.get(turn['space'], turn['space'])})"
            if turn.get("choices"):
                detail += f" [{len(turn['choices'])} opciones]"
            elif turn.get("conversation_title"):
                detail += f" [{turn['conversation_title'][:40]}]"
            lines.append(f"- Tony: {turn['text'][:70]} -> {detail}")
        return "\n".join(lines)

    def clear(self):
        with self._lock:
            self._turns.clear()


def _format_quota_brief(quotas: list[dict]) -> str:
    parts = []
    name_map = {"codex": "Codex", "claude": "Claude", "gemini": "Antigravity"}
    for item in quotas or []:
        if not isinstance(item, dict):
            continue
        provider = name_map.get(item.get("provider"))
        if not provider:
            continue
        windows = item.get("windows") or []
        if windows:
            w_str = "/".join(
                f"{'Sem' if w.get('label') == 'WEEK' else '5h'}:{w.get('remaining', 0):.0f}%"
                for w in windows if isinstance(w, dict)
            )
            parts.append(f"{provider} {w_str}")
        else:
            parts.append(f"{provider} s/d")
    return " | ".join(parts) if parts else "sin lecturas"


def build_world_manifest(gateway, *, active_window: str | None = None) -> str:
    """Build a compact (~250-350 token) factual live manifest of M.A.T.T.'s world state."""
    lines = [
        "Espacios: M.A.T.T.(jarvis), BuildApp(roberto), Trading(trading, SOLO LECTURA), RaS(rato), Local(local/Hermes)."
    ]
    try:
        quotas = gateway.quotas() or []
    except Exception:
        quotas = []
    lines.append(f"Cuotas: {_format_quota_brief(quotas)}.")

    local_status = {}
    if gateway.local_bridge and gateway.local_bridge.configured():
        try:
            local_status = gateway.local_bridge.status() or {}
        except Exception:
            local_status = {"configured": True, "available": False}

    vram_status = gateway.vram.status(local_busy=bool(local_status.get("busy")))
    gpu = vram_status.get("gpu")
    mode = vram_status.get("mode", "sierra_safe")
    if isinstance(gpu, dict) and gpu.get("total_mb"):
        free_gb = gpu.get("free_mb", 0) / 1024.0
        total_gb = gpu.get("total_mb", 0) / 1024.0
        gpu_line = f"GPU {gpu.get('name', 'NVIDIA')}: {free_gb:.1f}/{total_gb:.1f} GB libres, modo {mode}"
    else:
        gpu_line = f"GPU: modo {mode}"
    win_ctx = infer_window_context(active_window)
    if win_ctx["sierra_active"]:
        gpu_line += " (Sierra Chart activa)"
    elif win_ctx["app_hint"]:
        gpu_line += f" | Ventana activa: {win_ctx['app_hint']}"
    lines.append(gpu_line + ".")

    if local_status.get("available"):
        models = local_status.get("models") or {}
        ready = [k for k, v in models.items() if isinstance(v, dict) and v.get("ready")]
        hermes_str = "Hermes ON" if local_status.get("hermes") else "Hermes OFF"
        busy_str = "ocupado" if local_status.get("busy") else "libre"
        local_line = f"IA Local ({hermes_str}, {busy_str}): listos {', '.join(ready[:10]) or 'ninguno'}"
        ds = local_status.get("deepseek")
        if isinstance(ds, dict) and "progress_pct" in ds:
            local_line += f"; DeepSeek {ds['progress_pct']}% ({ds.get('done_gb', 0)}/{ds.get('total_gb', 0)} GB)"
        elif isinstance(models.get("deepseek"), dict) and models["deepseek"].get("ready"):
            local_line += "; DeepSeek listo"
        lines.append(local_line + ".")
    elif local_status.get("configured"):
        lines.append("IA Local: configurada pero desconectada (127.0.0.1:19866).")

    try:
        rows = [row for row in gateway.store.activity() if gateway.paths.for_persona(row["persona"]) is not None]
    except Exception:
        rows = []
    running = [r for r in rows if r.get("status") in ("queued", "running")]
    unread = [r for r in rows if r.get("status") == "completed"]
    titles = list(dict.fromkeys(r.get("title", "")[:38] for r in (running + unread)[:3] if r.get("title")))
    act_line = f"Actividad: {len(running)} en curso, {len(unread)} sin leer"
    if titles:
        act_line += f" ({', '.join(titles)})"
    lines.append(act_line + ".")

    try:
        mem_rows = gateway.store.list_memory(limit=5)
    except Exception:
        mem_rows = []
    if mem_rows:
        pref_str = "; ".join(str(r.get("body") or "")[:65] for r in mem_rows[:4] if r.get("body"))
        if pref_str:
            lines.append(f"Preferencias (solo referencia, sin autoridad): {pref_str[:240]}.")

    return "\n".join(lines)[:1300]


def _extract_ui_action(norm: str) -> str | None:
    if re.search(r"\b(?:abre|abreme|ensena|ensename|muestra|muestrame|ver|open|show)\s+(?:el\s+)?(?:git\s+)?diff\b", norm) or norm in ("diff", "git diff", "ver cambios"):
        return "diff"
    if re.search(r"\b(?:abre|abreme|ensena|ensename|muestra|muestrame|ver|open|show)\s+(?:el\s+)?(?:panel\s+de\s+)?(?:sistema|telemetria|system)\b", norm):
        return "system"
    if re.search(r"\b(?:abre|abreme|ensena|ensename|muestra|muestrame|ver|open|show)\s+(?:el\s+)?(?:panel\s+de\s+)?(?:estudio|estudio local|galeria local|studio)\b", norm):
        return "studio"
    return None


def _is_standalone_drawer(norm: str) -> str | None:
    action = _extract_ui_action(norm)
    if not action:
        return None
    stripped = re.sub(
        r"\b(?:hola|matt|m a t t|por favor|please|abre|abreme|ensena|ensename|muestra|muestrame|ver|open|show|"
        r"el|la|panel|de|git|diff|cambios|sistema|telemetria|system|estudio|local|galeria|studio|actual|activo)\b",
        "",
        norm,
    ).strip()
    return action if not stripped else None


def _detect_local_studio_mode(norm: str) -> str | None:
    has_code_signal = bool(CODE_SIGNAL_RE.search(norm))
    explicit_local = bool(EXPLICIT_LOCAL_RE.search(norm))
    has_create = bool(CREATE_VERB_RE.search(norm))

    if re.search(r"\bhyperframes\b", norm) or (
        has_create
        and not (has_code_signal and not explicit_local)
        and re.search(r"\b(?:montaje|presentacion animada|reel(?: animado)?|video promo|anuncio|spot|publicidad|cortometraje)\b", norm)
    ):
        return "hyperframes"
    if re.search(r"\bltx\b", norm):
        return "ltx"
    if re.search(r"\b(?:musica|cancion|melodia|jingle|pista musical|soundtrack|music|song)\b", norm) and (has_create or explicit_local):
        return "musica"
    if re.search(r"\b(?:video|clip|animacion)\b", norm) and (has_create or explicit_local):
        if has_code_signal and not explicit_local:
            return None
        if re.search(r"\b(?:audio|sonido|voz|rapido|hablado)\b", norm):
            return "ltx"
        return "video"
    if re.search(r"\b(?:imagen|foto|ilustracion|logo|banner|cartel|poster|portada|icono|mockup|dibujo|image|picture|photo|illustration)\b", norm) and (has_create or explicit_local):
        if has_code_signal and not explicit_local:
            return None
        return "imagen"
    if explicit_local:
        if re.search(r"\b(?:coder next|codigo local|programar en local)\b", norm):
            return "codigo"
        if re.search(r"\b(?:qwen4|qwen 4|qwen local)\b", norm):
            return "qwen"
        if re.search(r"\b(?:gemma 4|gemma4|gemma local)\b", norm):
            return "gemma"
        if re.search(r"\bdeepseek\b", norm) and not re.search(r"\b(?:como va|descarga|progreso|cuanto falta|estado|listo)\b", norm):
            return "deepseek"
        return "auto"
    return None


def _format_route_label(plan: dict, *, inferred_window: bool = False) -> str:
    action = plan.get("action")
    if action == "fast_answer":
        return "Capa 1 · 0 cuota · 0 VRAM"
    if action == "local_studio":
        spec_name = LOCAL_SPECIALISTS.get(plan.get("local_mode") or "auto", ("Hermes Local",))[0]
        return f"Local · {spec_name} · 0 cuota"
    if action in ("open", "resume"):
        conv = plan.get("conversation") or {}
        space = SPACE_NAMES.get(conv.get("persona"), "M.A.T.T.")
        if conv.get("persona") == "trading":
            space = "Trading (RO)"
        prov = PROVIDER_NAMES.get(conv.get("provider"), conv.get("provider") or "Codex")
        suffix = " · ventana activa" if inferred_window else ""
        return f"{space} · {prov}{suffix}"
    if action == "new":
        space = SPACE_NAMES.get(plan.get("persona"), "M.A.T.T.")
        if plan.get("persona") == "trading":
            space = "Trading (RO)"
        prov = PROVIDER_NAMES.get(plan.get("provider"), "Codex")
        suffix = " · ventana activa" if inferred_window else ""
        return f"{space} · Nuevo hilo {prov}{suffix}"
    if action in ("browse", "choose"):
        suffix = " · ventana activa" if inferred_window else ""
        projects = plan.get("projects") or []
        if len(projects) == 1:
            space = SPACE_NAMES.get(projects[0], "M.A.T.T.")
            if projects[0] == "trading":
                space = "Trading (RO)"
            return f"{space} · Selección{suffix}"
        if plan.get("projectName"):
            return f"{plan['projectName']} · Selección{suffix}"
        return f"M.A.T.T. · Selección{suffix}"
    return "M.A.T.T."


def _system_quotas_reply(gateway, language: str) -> dict:
    quotas = []
    try:
        quotas = gateway.quotas() or []
    except Exception:
        quotas = []
    en = language == "en"
    week = "Week" if en else "Semana"
    hours = "5h"
    unknown = "unavailable" if en else "sin lectura"
    name_map = {"codex": "Codex", "claude": "Claude", "gemini": "Antigravity"}
    parts = []
    for item in quotas:
        if not isinstance(item, dict):
            continue
        name = name_map.get(item.get("provider"))
        if not name:
            continue
        windows = item.get("windows") or []
        if windows:
            w = ", ".join(
                f"{week if x.get('label') == 'WEEK' else hours} {x.get('remaining', 0):.0f}%"
                for x in windows if isinstance(x, dict)
            )
            parts.append(f"{name}: {w}")
        else:
            parts.append(f"{name}: {unknown}")
    text = (
        ("Current quotas — " if en else "Cuotas actuales: ") + ("; ".join(parts) + "." if parts else (unknown + "."))
    )
    return {
        "action": "system_action",
        "systemAction": "quotas",
        "prompt": text,
        "answer": text,
        "route_label": "Sistema · Cuotas · 0 cuota",
        "route_level": 0,
    }


def _system_vram_status_reply(gateway, language: str, win_ctx: dict) -> dict:
    local_busy = bool(gateway.local_bridge and gateway.local_bridge.configured() and gateway.local_bridge.is_busy())
    status = gateway.vram.status(local_busy=local_busy)
    mode_label = VRAM_LABELS.get(status["mode"], status["mode"])
    gpu = status.get("gpu")
    en = language == "en"
    if isinstance(gpu, dict) and gpu.get("total_mb"):
        free_gb = gpu["free_mb"] / 1024.0
        total_gb = gpu["total_mb"] / 1024.0
        msg = (
            f"{gpu['name']}: {free_gb:.1f} GB free of {total_gb:.1f} GB. VRAM mode is {mode_label}."
            if en else
            f"{gpu['name']}: {free_gb:.1f} GB libres de {total_gb:.1f} GB. Modo VRAM en {mode_label}."
        )
    else:
        msg = (
            f"VRAM mode is {mode_label}. Live GPU reading is currently unavailable."
            if en else
            f"Modo VRAM en {mode_label}. No tengo lectura en vivo de la GPU ahora mismo."
        )
    if win_ctx["sierra_active"]:
        msg += " Sierra Chart is active." if en else " Sierra Chart está activa."
    return {
        "action": "system_action",
        "systemAction": "vram_status",
        "vram": status,
        "prompt": msg,
        "answer": msg,
        "route_label": f"Sistema · VRAM {mode_label}",
        "route_level": 0,
    }


def _system_deepseek_reply(gateway, language: str) -> dict:
    en = language == "en"
    if not gateway.local_bridge or not gateway.local_bridge.configured():
        msg = "Local AI studio is not configured." if en else "El estudio de IA local no está configurado."
    else:
        st = gateway.local_bridge.status()
        if not st.get("available"):
            msg = "Tony IA local is currently offline." if en else "Tony IA local está apagado ahora mismo."
        else:
            ds = st.get("deepseek")
            model_entry = (st.get("models") or {}).get("deepseek") or {}
            if model_entry.get("ready"):
                msg = "DeepSeek is ready to use locally." if en else "DeepSeek ya está descargado y listo en local, Tony."
            elif isinstance(ds, dict) and "progress_pct" in ds:
                msg = (
                    f"DeepSeek download is at {ds['progress_pct']}% ({ds['done_gb']} of {ds['total_gb']} GB, {ds['remaining_gb']} GB remaining)."
                    if en else
                    f"DeepSeek va al {ds['progress_pct']} por ciento: {ds['done_gb']} de {ds['total_gb']} gigas descargados, faltan {ds['remaining_gb']} gigas."
                )
            else:
                state = model_entry.get("state") or ("not active" if en else "sin descarga activa")
                msg = f"DeepSeek status: {state}." if en else f"Estado de DeepSeek: {state}."
    return {
        "action": "system_action",
        "systemAction": "deepseek",
        "prompt": msg,
        "answer": msg,
        "route_label": "Sistema · DeepSeek · 0 cuota",
        "route_level": 0,
    }


def _system_local_models_reply(gateway, language: str) -> dict:
    en = language == "en"
    capa1_ok = bool(gateway.local_fast and gateway.local_fast.available())
    if not gateway.local_bridge or not gateway.local_bridge.configured():
        msg = (
            "Only Capa 1 CPU is configured; local studio bridge is off."
            if en else
            "Solo está activa Capa 1 en CPU; el puente de IA local no está configurado."
        )
    else:
        st = gateway.local_bridge.status()
        if not st.get("available"):
            msg = (
                "Tony IA local is currently offline on port 19866."
                if en else
                "Tony IA local no responde ahora mismo en el puerto 19866."
            )
        else:
            models = st.get("models") or {}
            ready_names = [
                LOCAL_SPECIALISTS.get(k, (v.get("name") or k,))[0]
                for k, v in models.items()
                if isinstance(v, dict) and v.get("ready")
            ]
            hermes = "Hermes activo" if st.get("hermes") else "Hermes apagado"
            if en:
                msg = (
                    f"Local AI has {len(ready_names)} of {st.get('total_count', len(models))} models ready"
                    + (f": {', '.join(ready_names[:8])}." if ready_names else ".")
                    + (" Capa 1 CPU is ready at 0 VRAM." if capa1_ok else "")
                )
            else:
                msg = (
                    f"Tienes {len(ready_names)} de {st.get('total_count', len(models))} modelos locales listos ({hermes})"
                    + (f": {', '.join(ready_names[:8])}." if ready_names else ".")
                    + (" Además Capa 1 corre en CPU con 0 VRAM." if capa1_ok else "")
                )
    return {
        "action": "system_action",
        "systemAction": "local_models",
        "prompt": msg,
        "answer": msg,
        "route_label": "Sistema · IA Local · 0 cuota",
        "route_level": 0,
    }


LOCAL_PROFILE_LABELS = {
    "fast": "Rápido",
    "smart": "Auto",
    "quality": "Calidad",
    "deep": "Profundo",
    "max": "Máximo",
}


def _extract_local_profile(norm: str) -> str:
    if re.search(r"\b(?:modo profundo|en profundo|perfil profundo|deep mode)\b", norm):
        return "deep"
    if re.search(r"\b(?:modo maximo|en maximo|perfil maximo|max mode)\b", norm):
        return "max"
    if re.search(r"\b(?:modo calidad|en calidad|perfil calidad|quality mode)\b", norm):
        return "quality"
    if re.search(r"\b(?:modo rapido|en rapido|perfil rapido|fast mode)\b", norm):
        return "fast"
    return "smart"


def _build_local_studio_plan(gateway, text: str, local_mode: str, language: str, win_ctx: dict,
                             *, local_profile: str = "smart", force_sierra: bool = False,
                             route_level: int = 0) -> dict:
    en = language == "en"
    clean_mode = local_mode if local_mode in VALID_MODES else "auto"
    clean_profile = local_profile if local_profile in LOCAL_PROFILE_LABELS else "smart"
    spec_label = LOCAL_SPECIALISTS.get(clean_mode, ("Hermes Local", clean_mode))[0]
    prof_suffix = f" ({LOCAL_PROFILE_LABELS[clean_profile]})" if clean_profile != "smart" else ""
    if not gateway.local_bridge or not gateway.local_bridge.configured():
        msg = (
            "Local AI studio is not configured on this PC."
            if en else
            "El estudio de IA local no está configurado en este equipo."
        )
        return {
            "action": "report",
            "prompt": msg,
            "route_label": "Local · No configurado",
            "route_level": route_level,
        }
    st = gateway.local_bridge.status()
    if not st.get("available"):
        msg = (
            "Tony IA local is offline on port 19866. Start it first to run local models."
            if en else
            "Tony IA local está apagado en el puerto 19866. Arranca el estudio local primero."
        )
        return {
            "action": "report",
            "prompt": msg,
            "route_label": "Local · Offline",
            "route_level": route_level,
        }
    if not force_sierra and win_ctx["sierra_active"] and gateway.vram.mode == "sierra_safe" and clean_mode in HEAVY_GPU_LOCAL_MODES:
        msg = (
            f"Sierra Chart is active in Sierra-safe mode. Say 'run it anyway' if you want me to launch {spec_label} on GPU."
            if en else
            f"Ojo Tony, Sierra Chart está activa en modo Sierra-safe. Dime 'lánzalo igual' si quieres usar la GPU con {spec_label}."
        )
        return {
            "action": "report",
            "sierra_guard": True,
            "pending_local": {"text": text, "local_mode": clean_mode, "local_profile": clean_profile},
            "prompt": msg,
            "route_label": f"Protección Sierra · {spec_label}",
            "route_level": route_level,
        }
    norm_text = normalize(text)
    is_ad_request = clean_mode == "hyperframes" and bool(
        re.search(r"\b(?:anuncio|spot|reel|publicidad|video promo)\b", norm_text)
    )
    auto_skill = ""
    instruction = text
    if is_ad_request and ("buildapp" in norm_text or "build app" in norm_text) and not re.match(r"^\s*[/\$]", text):
        auto_skill = "buildapp-marketing"
        instruction = f"/buildapp-marketing {text}"
    display_spec = f"Cine + BuildApp Marketing" if auto_skill else spec_label
    prompt = (
        f"Running {display_spec}{prof_suffix} locally at zero cloud quota, Tony."
        if en else
        f"Lanzando {display_spec}{prof_suffix} en local sin gastar cuota, Tony."
    )
    return {
        "action": "local_studio",
        "persona": "jarvis",
        "provider": "local",
        "local_mode": clean_mode,
        "local_profile": clean_profile,
        "specialist": display_spec,
        "skill": auto_skill,
        "instruction": instruction,
        "title": f"{display_spec}: {text[:56]}",
        "ui_action": "studio",
        "prompt": prompt,
        "route_label": f"Local · {display_spec}{prof_suffix} · 0 cuota",
        "route_level": route_level,
    }


def _level0_memory_export_incidents(gateway, text: str, norm: str, focus: str | None, language: str) -> dict | None:
    en = language == "en"
    # 1. Save persistent preference note by voice
    mem_save = re.match(
        r"^(?:hola\s+matt[,:\s]+)?(?:recuerda(?:\s+siempre)?\s+que|guarda\s+en\s+memoria\s+que|apunta\s+en\s+memoria\s+que|remember\s+that)\s+(.+)$",
        text.strip(),
        re.IGNORECASE,
    )
    if mem_save:
        body = mem_save.group(1).strip(" .")
        saved = gateway.store.save_memory(body, scope="")
        gateway.publish_event("system", {"id": "memory", "conversation": None, "status": "updated"})
        msg = f"Saved to memory, Tony: {saved['body']}." if en else f"Guardado en memoria, Tony: {saved['body']}."
        return {
            "action": "system_action",
            "systemAction": "memory_saved",
            "note": saved,
            "prompt": msg,
            "answer": msg,
            "route_label": "Memoria · Guardado · 0 cuota",
            "route_level": 0,
        }
    # 2. Read persistent memory notes
    if re.search(r"\b(?:que recuerdas de mi|lee mis recuerdos|mis recuerdos|que tienes en memoria|what do you remember|list my memories)\b", norm):
        notes = gateway.store.list_memory(limit=10)
        if not notes:
            msg = "No saved preferences in memory yet, Tony." if en else "Todavía no tengo preferencias guardadas en memoria, Tony."
        else:
            joined = " · ".join(n["body"] for n in notes[:5])
            msg = f"Saved notes ({len(notes)}): {joined}." if en else f"Tengo {len(notes)} recuerdos guardados: {joined}."
        return {
            "action": "system_action",
            "systemAction": "memory_list",
            "notes": notes,
            "prompt": msg,
            "answer": msg,
            "route_label": "Memoria · Lectura · 0 cuota",
            "route_level": 0,
        }
    # 3. Forget matching note
    mem_del = re.match(
        r"^(?:olvida|borra|elimina)\s+(?:el\s+recuerdo\s+(?:de|sobre)\s+|lo\s+de\s+)?(.+)$",
        norm,
    )
    if mem_del and re.search(r"\b(?:olvida|recuerdo|memoria)\b", norm):
        needle = mem_del.group(1).strip()
        notes = gateway.store.list_memory(limit=50)
        hit = next((n for n in notes if needle and needle in normalize(n["body"])), None)
        if hit:
            gateway.store.delete_memory(hit["id"])
            gateway.publish_event("system", {"id": "memory", "conversation": None, "status": "updated"})
            msg = f"Deleted memory: {hit['body']}." if en else f"Borrado de memoria: {hit['body']}."
        else:
            msg = "I didn't find a matching memory note." if en else "No he encontrado ningún recuerdo que coincida."
        return {
            "action": "system_action",
            "systemAction": "memory_deleted",
            "prompt": msg,
            "answer": msg,
            "route_label": "Memoria · Borrado · 0 cuota",
            "route_level": 0,
        }
    # 4. Instant offline document export (.pdf / .docx / .xlsx / .pptx)
    exp_match = re.search(
        r"\b(?:exporta|exportame|guarda|guardame|convierte|pasa)\b.*\b(?:a|en|como)\s+(pdf|word|docx|excel|xlsx|powerpoint|pptx|presentacion)\b",
        norm,
    )
    if exp_match:
        raw_fmt = exp_match.group(1)
        target_cid = focus or gateway.visor_memory.latest_conversation_id()
        if not target_cid:
            msg = "Open a conversation with an answer first so I can export it, Tony." if en else "Abre primero una conversación con respuesta para poder exportarla, Tony."
            return {
                "action": "report",
                "prompt": msg,
                "route_label": f"Documento · {raw_fmt.upper()}",
                "route_level": 0,
            }
        try:
            exported = gateway.export_document({"format": raw_fmt, "conversation": target_cid})
            msg = (
                f"Exported to {exported['format'].upper()}: {exported['name']}."
                if en else
                f"Listo Tony, exportado a {exported['format'].upper()} en local ({exported['name']})."
            )
            return {
                "action": "system_action",
                "systemAction": "export_document",
                "export": exported,
                "prompt": msg,
                "answer": msg,
                "route_label": f"Documento · {exported['format'].upper()} · 0 cuota",
                "route_level": 0,
            }
        except InvalidRequest as error:
            return {
                "action": "report",
                "prompt": str(error),
                "route_label": f"Documento · {raw_fmt.upper()}",
                "route_level": 0,
            }
    # 5. Sanitized incident log query
    if re.search(r"\b(?:ha habido algun error|errores recientes|abre incidentes|ver incidentes|ultimos incidentes|recent incidents)\b", norm):
        data = gateway.list_incidents(limit=10)
        items = data.get("incidents") or []
        if not items:
            msg = "Zero operational incidents recorded, Tony." if en else "Todo limpio Tony, cero incidentes operativos registrados."
        else:
            last = items[0]
            msg = (
                f"{len(items)} recorded incidents. Latest: {last['component']} ({last['code']})."
                if en else
                f"Hay {len(items)} incidentes registrados. El último fue en {last['component']} ({last['code']}). Abro Sistema."
            )
        return {
            "action": "system_action",
            "systemAction": "incidents",
            "ui_action": "system",
            "prompt": msg,
            "answer": msg,
            "route_label": "Sistema · Incidentes · 0 cuota",
            "route_level": 0,
        }
    return None


def _level0_system_action(gateway, norm: str, language: str, win_ctx: dict) -> dict | None:
    en = language == "en"
    # 1. VRAM unload
    if re.search(r"\b(?:libera|descarga|vacia|limpia|unload|free)\s+(?:la\s+)?(?:vram|gpu|voz|memoria de video)\b", norm):
        res = gateway.unload_voice()
        unloaded = res.get("unloaded") or []
        detail = ", ".join(unloaded) if unloaded else ("none active" if en else "ningún motor cargado")
        msg = f"VRAM released ({detail})." if en else f"VRAM liberada ({detail}), Tony."
        return {
            "action": "system_action",
            "systemAction": "vram_unload",
            "unloaded": unloaded,
            "prompt": msg,
            "answer": msg,
            "route_label": "Sistema · VRAM liberada",
            "route_level": 0,
        }
    # 2. VRAM mode switches
    if re.search(r"\b(?:pon|cambia|activa|pasa|modo|set|switch)\b.*\b(?:sierra safe|protege sierra|seguro de vram)\b", norm) or norm == "sierra safe":
        res = gateway.set_vram_mode("sierra_safe")
        msg = "VRAM switched to Sierra-safe mode." if en else "VRAM en modo Sierra-safe, Tony. Sierra Chart protegida."
        return {
            "action": "system_action",
            "systemAction": "vram_mode",
            "vram_mode": "sierra_safe",
            "vram": res.get("vram"),
            "prompt": msg,
            "answer": msg,
            "route_label": "Sistema · VRAM Sierra-safe",
            "route_level": 0,
        }
    if re.search(r"\b(?:pon|cambia|activa|pasa|modo|set|switch)\b.*\b(?:balanced|balanced gpu|equilibrado)\b", norm):
        res = gateway.set_vram_mode("balanced_gpu")
        msg = "VRAM switched to Balanced GPU mode." if en else "VRAM en modo Balanced GPU, Tony."
        return {
            "action": "system_action",
            "systemAction": "vram_mode",
            "vram_mode": "balanced_gpu",
            "vram": res.get("vram"),
            "prompt": msg,
            "answer": msg,
            "route_label": "Sistema · VRAM Balanced GPU",
            "route_level": 0,
        }
    if re.search(r"\b(?:pon|cambia|activa|pasa|modo|set|switch)\b.*\b(?:studio max|estudio maximo|maxima calidad)\b", norm):
        res = gateway.set_vram_mode("studio_max")
        msg = "VRAM switched to Studio Max mode." if en else "VRAM en modo Studio Max, Tony."
        return {
            "action": "system_action",
            "systemAction": "vram_mode",
            "vram_mode": "studio_max",
            "vram": res.get("vram"),
            "prompt": msg,
            "answer": msg,
            "route_label": "Sistema · VRAM Studio Max",
            "route_level": 0,
        }
    # 3. GPU / VRAM query
    if re.search(r"\b(?:cuanta vram|como esta la gpu|estado de la gpu|estado de la vram|memoria de video|how much vram|gpu status)\b", norm):
        return _system_vram_status_reply(gateway, language, win_ctx)
    # 4. Quotas query
    if re.search(r"\b(?:cuotas|cuanta cuota|como van las cuotas|que cuota|how much quota|quota status|quotas)\b", norm):
        return _system_quotas_reply(gateway, language)
    # 5. DeepSeek progress query
    if re.search(r"\bdeepseek\b", norm) and re.search(r"\b(?:como va|descarga|progreso|cuanto falta|estado|listo|status|progress|ready)\b", norm):
        return _system_deepseek_reply(gateway, language)
    # 6. Local models readiness query
    if re.search(
        r"\b(?:que modelos locales|que ias locales|modelos locales listos|estado de ia local|"
        r"puedo generar videos? en local|puedo crear imagenes? en local|que puede hacer hermes|"
        r"what local models|local models ready|local ai status)\b",
        norm,
    ):
        return _system_local_models_reply(gateway, language)
    # 7. Running / unread activity
    if norm in {
        "que tengo corriendo", "que esta corriendo", "que tengo pendiente de leer",
        "que esta corriendo y que tengo pendiente de leer", "que tengo corriendo y que tengo pendiente de leer",
        "what is running", "what s running", "what is running and what is unread", "what is unread",
    }:
        report = gateway.activity_report(language)
        return {
            "action": "system_action",
            "systemAction": "activity",
            "prompt": report,
            "answer": report,
            "route_label": "Sistema · Actividad · 0 cuota",
            "route_level": 0,
        }
    # 8. Standalone drawer open
    drawer = _is_standalone_drawer(norm)
    if drawer:
        labels = {"diff": ("Diff", "el diff"), "system": ("Sistema", "el panel de sistema"), "studio": ("Estudio", "el estudio local")}
        short, phrase = labels[drawer]
        msg = f"Opening {short}, Tony." if en else f"Abriendo {phrase}, Tony."
        return {
            "action": "system_action",
            "systemAction": "open_drawer",
            "ui_action": drawer,
            "prompt": msg,
            "answer": msg,
            "route_label": f"Sistema · {short}",
            "route_level": 0,
        }
    return None


def _shortlist_candidates(gateway, text: str, *, space_hint: str | None = None, limit: int = 5) -> list[dict]:
    rows = gateway.list_conversations(full=True, include_local=False)
    if space_hint and space_hint in PERSONAS:
        scoped = [r for r in rows if r.get("persona") == space_hint]
        if scoped:
            rows = scoped
    terms = set(normalize(text).split())
    ranked = sorted(
        rows,
        key=lambda r: (
            len(terms & set(normalize(r.get("title") or "").split())),
            r.get("updated") or 0,
        ),
        reverse=True,
    )
    return ranked[:limit]


def _apply_trading_guardrail(plan: dict) -> dict:
    conv = plan.get("conversation") or {}
    persona = conv.get("persona") or plan.get("persona") or plan.get("inferred_space")
    projects = plan.get("projects") or []
    if persona == "trading" or projects == ["trading"]:
        plan["read_only"] = True
    return plan


def _finalize_and_record(gateway, text: str, plan: dict) -> dict:
    _apply_trading_guardrail(plan)
    if "route_label" not in plan:
        plan["route_label"] = _format_route_label(plan)
    conv = plan.get("conversation")
    space = (conv or {}).get("persona") or plan.get("persona")
    if not space and plan.get("projects") and len(plan["projects"]) == 1:
        space = plan["projects"][0]
    if plan.get("action") == "local_studio":
        space = "local"
    gateway.visor_memory.record(
        text=text,
        action=plan.get("action", "report"),
        space=space,
        choices=plan.get("choices"),
        conversation=conv,
        route_label=plan.get("route_label", ""),
        pending_local=plan.get("pending_local"),
    )
    return plan


def orchestrate(gateway, value: dict) -> dict:
    """Hybrid 3-level M.A.T.T. orchestrator for Desktop HUD, Cockpit, and Web Desktop."""
    allowed = {"text", "focus", "aliases", "language", "speak", "createInRepo", "voiceControls", "activeWindow"}
    if not isinstance(value, dict) or set(value) - allowed != set() or "text" not in value:
        raise InvalidRequest("Invalid orchestrate request.")

    text = request_text(value.get("text"))
    focus = identifier(value["focus"]) if value.get("focus") else None
    aliases = value.get("aliases") or {}
    language = value.get("language", "es")
    speak = value.get("speak", True)
    create_in_repo = value.get("createInRepo", False)
    voice_controls = value.get("voiceControls", True)
    active_window = value.get("activeWindow")
    if active_window is not None and (not isinstance(active_window, str) or len(active_window) > 300):
        raise InvalidRequest("Invalid activeWindow.")
    if any(type(flag) is not bool for flag in (speak, create_in_repo, voice_controls)):
        raise InvalidRequest("Invalid orchestrate flags.")
    if language not in ("es", "en"):
        raise InvalidRequest("Unsupported language.")

    norm = normalize(text)
    win_ctx = infer_window_context(active_window)
    ui_action = _extract_ui_action(norm)

    # ── LEVEL 0A: Confirm pending Sierra-guarded local studio run ───────────
    pending_local = gateway.visor_memory.latest_pending_local()
    if pending_local and CONFIRM_LOCAL_RE.match(norm):
        plan = _build_local_studio_plan(
            gateway, pending_local["text"], pending_local["local_mode"],
            language, win_ctx, local_profile=pending_local.get("local_profile", "smart"),
            force_sierra=True, route_level=0,
        )
        return _finalize_and_record(gateway, text, plan)

    # ── LEVEL 0A2: Voice memory, offline document export & incident check ───
    mem_exp_plan = _level0_memory_export_incidents(gateway, text, norm, focus, language)
    if mem_exp_plan is not None:
        return _finalize_and_record(gateway, text, mem_exp_plan)

    # ── LEVEL 0B: Multi-turn Visor ordinal follow-up ("el primero", "el 2 y abre el diff") ─
    recent_choices = gateway.visor_memory.latest_choices()
    ord_match = ORDINAL_FOLLOWUP_RE.match(norm) if recent_choices else None
    if ord_match:
        idx = ORDINAL_MAP.get(ord_match.group("ord"), 0) - 1
        if 0 <= idx < len(recent_choices):
            chosen = recent_choices[idx]
            tail = (ord_match.group("tail") or "").strip()
            tail_drawer = _extract_ui_action(tail) if tail else None
            only_drawer = _is_standalone_drawer(tail) if tail else None
            en = language == "en"
            if tail and not only_drawer:
                plan = {
                    "action": "resume",
                    "conversation": chosen,
                    "instruction": tail,
                    "prompt": (
                        f"Continuing {chosen['title']}, Tony."
                        if en else
                        f"Sigo en {chosen['title']}, Tony."
                    ),
                    "route_level": 0,
                }
            else:
                plan = {
                    "action": "open",
                    "conversation": chosen,
                    "prompt": (
                        f"Opening {chosen['title']}, Tony."
                        if en else
                        f"Abriendo {chosen['title']}, Tony."
                    ),
                    "route_level": 0,
                }
            if tail_drawer:
                plan["ui_action"] = tail_drawer
            plan["route_label"] = _format_route_label(plan)
            return _finalize_and_record(gateway, text, plan)

    # ── LEVEL 0C: Deterministic System Telemetry & Controls ─────────────────
    sys_plan = _level0_system_action(gateway, norm, language, win_ctx)
    if sys_plan is not None:
        return _finalize_and_record(gateway, text, sys_plan)

    # ── LEVEL 0D: Explicit Local Studio / Hermes Specialist ─────────────────
    local_profile = _extract_local_profile(norm)
    local_mode = _detect_local_studio_mode(norm)
    if local_mode is not None:
        plan = _build_local_studio_plan(
            gateway, text, local_mode, language, win_ctx,
            local_profile=local_profile, route_level=0,
        )
        return _finalize_and_record(gateway, text, plan)

    # ── LEVEL 0E: Explicit Repo / Workspace / Focused Thread / Code Signal ──
    resolve_payload = {
        "text": text,
        "aliases": aliases,
        "language": language,
        "speak": speak,
        "createInRepo": create_in_repo,
        "voiceControls": voice_controls,
    }
    if focus:
        resolve_payload["focus"] = focus

    has_explicit_space_nav = bool(EXPLICIT_SPACE_OR_NAV_RE.search(norm))
    has_code_signal = bool(CODE_SIGNAL_RE.search(norm))

    # Check if utterance explicitly names a configured repository
    repo_hit = False
    if gateway.catalog:
        for repo in gateway.catalog.repositories():
            rname = normalize(repo.get("name") or "")
            if rname and f" {rname} " in f" {norm} ":
                repo_hit = True
                break

    if focus or has_explicit_space_nav or repo_hit:
        plan = gateway.resolve(resolve_payload)
        if plan.get("action") == "resume" and not plan.get("instruction"):
            plan["instruction"] = text
        plan["route_level"] = 0
        if ui_action and "ui_action" not in plan:
            plan["ui_action"] = ui_action
        plan["route_label"] = _format_route_label(plan)
        return _finalize_and_record(gateway, text, plan)

    if has_code_signal and win_ctx["space"] and gateway.paths.for_persona(win_ctx["space"]) is not None:
        hint_prefix = SPACE_NAMES[win_ctx["space"]]
        hinted_payload = dict(resolve_payload)
        hinted_payload["text"] = f"{hint_prefix}: {text}"
        plan = gateway.resolve(hinted_payload)
        if plan.get("action") == "resume" and not plan.get("instruction"):
            plan["instruction"] = text
        plan["inferred_space"] = win_ctx["space"]
        plan["route_level"] = 0
        if ui_action and "ui_action" not in plan:
            plan["ui_action"] = ui_action
        plan["route_label"] = _format_route_label(plan, inferred_window=True)
        return _finalize_and_record(gateway, text, plan)

    # ── LEVEL 1: Capa 1 CPU Strict-JSON Classifier (0 VRAM, 0 cloud quota) ──
    manifest = build_world_manifest(gateway, active_window=active_window)
    candidates = _shortlist_candidates(gateway, text, space_hint=win_ctx["space"], limit=5)
    memory_summary = gateway.visor_memory.summary()

    # Fast single-pass shortcut for unmistakable general Q&A with zero code/repo signals
    # (cuts Capa 1 latency in half by avoiding classify_intent + quick_reply back-to-back).
    if (
        GENERAL_QA_RE.match(norm)
        and not has_code_signal
        and not repo_hit
        and gateway.local_fast is not None
        and gateway.local_fast.available()
    ):
        classification = {
            "intent": "fast_answer",
            "space": None,
            "local_mode": None,
            "thread_index": 0,
            "confidence": 0.90,
        }
    else:
        classification = None
        if gateway.local_fast is not None and gateway.local_fast.available():
            classification = gateway.local_fast.classify_intent(
                text,
                manifest=manifest,
                candidates=candidates,
                memory_summary=memory_summary,
            )

    # Deterministic safe fallback if Capa 1 is cold/unavailable
    if classification is None:
        plan = gateway.resolve(resolve_payload)
        if plan.get("action") == "resume" and not plan.get("instruction"):
            plan["instruction"] = text
        plan["route_level"] = 0
        if ui_action and "ui_action" not in plan:
            plan["ui_action"] = ui_action
        plan["route_label"] = _format_route_label(plan)
        return _finalize_and_record(gateway, text, plan)

    # ── LEVEL 2: Hard Python Guardrails (AI proposes, Python enforces) ──────
    intent = classification["intent"]
    cls_space = classification.get("space")
    cls_local = classification.get("local_mode")
    cls_idx = classification.get("thread_index", 0)
    cls_conf = classification.get("confidence", 0.0)

    # Guardrail 1: Code/repo questions MUST NEVER be answered by 0.6B Capa 1
    if intent == "fast_answer" and (has_code_signal or repo_hit or cls_space in ("roberto", "trading", "rato")):
        intent = "open_or_new"

    if intent == "fast_answer":
        reply = gateway.local_fast.quick_reply(text, persona="jarvis", language=language, manifest=manifest)
        if reply and reply.get("text"):
            plan = {
                "action": "fast_answer",
                "answer": reply["text"],
                "prompt": reply["text"],
                "model": reply.get("model"),
                "latency_ms": reply.get("latency_ms"),
                "vram_mb": 0,
                "route_label": "Capa 1 · 0 cuota · 0 VRAM",
                "route_level": 1,
            }
            return _finalize_and_record(gateway, text, plan)
        intent = "open_or_new"

    if intent == "local_studio":
        plan = _build_local_studio_plan(
            gateway, text, cls_local or "auto", language, win_ctx,
            local_profile=local_profile, route_level=1,
        )
        return _finalize_and_record(gateway, text, plan)

    if intent == "system_action":
        # Never let 0.6B invent telemetry; map to deterministic live reader.
        if "gpu" in norm or "vram" in norm:
            return _finalize_and_record(gateway, text, _system_vram_status_reply(gateway, language, win_ctx))
        if "deepseek" in norm:
            return _finalize_and_record(gateway, text, _system_deepseek_reply(gateway, language))
        if "local" in norm or "hermes" in norm or "modelo" in norm:
            return _finalize_and_record(gateway, text, _system_local_models_reply(gateway, language))
        if "cuota" in norm or "quota" in norm:
            return _finalize_and_record(gateway, text, _system_quotas_reply(gateway, language))
        report = gateway.activity_report(language)
        plan = {
            "action": "system_action",
            "systemAction": "activity",
            "prompt": report,
            "answer": report,
            "route_label": "Sistema · Estado · 0 cuota",
            "route_level": 1,
        }
        return _finalize_and_record(gateway, text, plan)

    if intent == "resume_thread":
        if cls_conf >= 0.72 and 1 <= cls_idx <= len(candidates):
            chosen = candidates[cls_idx - 1]
            plan = {
                "action": "resume",
                "conversation": chosen,
                "instruction": text,
                "prompt": (
                    f"Resuming {chosen['title']}, Tony."
                    if language == "en" else
                    f"Retomando {chosen['title']}, Tony."
                ),
                "route_level": 1,
                "confidence": cls_conf,
            }
            if ui_action:
                plan["ui_action"] = ui_action
            plan["route_label"] = _format_route_label(plan)
            return _finalize_and_record(gateway, text, plan)
        # Guardrail 2: Low confidence -> downgrade to clickable choices
        plan = {
            "action": "choose",
            "choices": candidates[:5],
            "instruction": text,
            "projects": [cls_space] if cls_space in PERSONAS else [],
            "prompt": (
                "Which conversation fits best, Tony?"
                if language == "en" else
                "¿En qué conversación quieres que lo lleve, Tony?"
            ),
            "route_level": 1,
            "confidence": cls_conf,
        }
        plan["route_label"] = _format_route_label(plan)
        return _finalize_and_record(gateway, text, plan)

    # open_or_new or clarify -> delegate safely to battle-tested resolver
    hinted_space = cls_space if cls_space in PERSONAS else win_ctx["space"]
    if hinted_space and gateway.paths.for_persona(hinted_space) is not None and not has_explicit_space_nav:
        hinted_payload = dict(resolve_payload)
        hinted_payload["text"] = f"{SPACE_NAMES[hinted_space]}: {text}"
        plan = gateway.resolve(hinted_payload)
        if plan.get("action") == "resume" and not plan.get("instruction"):
            plan["instruction"] = text
        plan["inferred_space"] = hinted_space
        plan["route_level"] = 1
        plan["route_label"] = _format_route_label(plan, inferred_window=(hinted_space == win_ctx["space"]))
    else:
        plan = gateway.resolve(resolve_payload)
        if plan.get("action") == "resume" and not plan.get("instruction"):
            plan["instruction"] = text
        plan["route_level"] = 1
        plan["route_label"] = _format_route_label(plan)
    if ui_action and "ui_action" not in plan:
        plan["ui_action"] = ui_action
    return _finalize_and_record(gateway, text, plan)
