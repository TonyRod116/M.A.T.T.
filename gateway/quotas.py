"""Quota normalization, subscription route planning, and model/effort validation."""
from dataclasses import dataclass
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import math
import re
import subprocess
import time

from .codex import AgentUnavailable
from .conversations import PROVIDER_NAMES, normalize
from .store import InvalidRequest


MODELS = {"gpt-6-luna", "gpt-5.6-terra", "gpt-6.1-terra", "gpt-6-sol", "gpt-6.1-sol",
          "gpt-6.2-sol", "gpt-6-astra", "gpt-6.2-astra"}
FAST_MODELS = MODELS - {"gpt-5.6-terra"}
EFFORTS = {"low", "medium", "high", "xhigh", "max", "ultra"}
CLAUDE_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5"}
CLAUDE_EFFORTS = EFFORTS - {"ultra"}
ANTIGRAVITY_MODELS = {
    "gemini-4-neon-xhigh", "gemini-4-neon-high", "gemini-4-neon",
    "gemini-4-carbon-medium", "gemini-4-carbon", "gemini-4-hydrogen",
}
ANTIGRAVITY_EFFORTS = {"low", "medium", "high", "xhigh"}
LOCAL_MODELS = {
    "auto", "rapido", "mini", "qwen", "arq", "codigo", "gemma",
    "imagen", "editar", "video", "ltx", "hablar", "musica", "hyperframes", "deepseek",
}
QUOTA_ORIGINS = {
    "codex": {"codex_official_cli"},
    "claude": {"claude_official_cli", "claude_official_statusline", "claude_browser"},
    "gemini": {"gemini_agy_statusline"},
}


def validate_preferences(provider, settings):
    models = (
        MODELS if provider == "openai"
        else CLAUDE_MODELS if provider == "claude"
        else ANTIGRAVITY_MODELS if provider == "gemini"
        else LOCAL_MODELS if provider == "local"
        else set()
    )
    efforts = (
        EFFORTS if provider == "openai"
        else CLAUDE_EFFORTS if provider == "claude"
        else ANTIGRAVITY_EFFORTS if provider == "gemini"
        else {"local"} if provider == "local"
        else set()
    )
    for key, allowed in (("model", models), ("effort", efforts)):
        if key in settings:
            value = settings[key]
            if not isinstance(value, str) or value not in allowed | {"auto"}:
                raise InvalidRequest(f"This {key} is unavailable for {PROVIDER_NAMES[provider]}. "
                                     "Start a new conversation to use a different provider.")
            if value == "auto":
                settings[key] = None
    return settings


@dataclass(frozen=True)
class Decision:
    model: str
    effort: str
    category: str | None = None
    reason: str | None = None
    quota_at_start: float | None = None
    provider: str = "openai"


def route(command, cwd, text, remaining=None, *, personal_claude=None, model=None, effort=None):
    options = [*command, "--stdin", "--repo", str(cwd), "--surface", "jarvis"]
    if remaining is not None:
        options.extend(["--remaining-quota", str(remaining)])
    if personal_claude is not None:
        options.extend(["--personal-claude-quota", str(personal_claude)])
    if model is not None:
        options.extend(["--model", model])
    if effort is not None:
        options.extend(["--effort", effort])
    receipt = subprocess.run(options, input=text, text=True, capture_output=True, timeout=15)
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


def plan_request(command, cwd, text, quotas, fast, *, personal_claude=False, model=None, effort=None, _route=None):
    router = _route or route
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
        decision = router(command, cwd, text, remaining, personal_claude=claude_remaining)
        if decision.provider == "openai" and remaining is None:
            raise AgentUnavailable("Codex usage is unconfirmed.")
        return decision
    if model is None and effort is None:
        return router(command, cwd, text, remaining)
    return router(command, cwd, text, remaining, model=model, effort=effort)


def decide_claude(quotas, text, *, model=None, effort=None):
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
    model = model or ("claude-opus-5-5" if opus else "claude-sonnet-5-5")
    explicit = re.search(r"\besfuerzo (bajo|medio|alto|maximo|xhigh|max)\b", wording)
    if effort is None:
        effort = ({"bajo": "low", "medio": "medium", "alto": "high", "maximo": "max"}.get(
            explicit[1], explicit[1]) if explicit else
            "high" if model == "claude-opus-5-5" and complex_task else "medium")
    category = "explicit" if requested or explicit else "complex" if complex_task else "routine"
    return Decision(model, effort, category, "continuidad_claude", remaining, "claude")


def decide_antigravity(quotas, text, *, model=None, effort=None, default_model=None):
    row = next((row for row in quotas if row["provider"] == "gemini"), {})
    stamp = row.get("observed_at")
    windows = {entry["label"]: entry["remaining"] for entry in row.get("windows", ())}
    if not stamp or not windows or not 0 <= time.time() - stamp <= 7 * 86400:
        raise AgentUnavailable("Antigravity needs a recent included quota reading before sending.")
    remaining = min(windows.values())
    if remaining <= 0:
        raise AgentUnavailable("The included Antigravity allowance is exhausted.")
    wording = normalize(text)
    if re.search(r"\b(?:con|usa|utiliza|modelo) (?:codex|claude|opus|sonnet)\b", wording):
        raise AgentUnavailable("Start a new conversation to switch providers.")
    picked_model = model or default_model
    if not picked_model:
        if re.search(r"\bcarbon\b", wording):
            picked_model = "gemini-4-carbon-medium"
        elif re.search(r"\bhydrogen\b", wording):
            picked_model = "gemini-4-hydrogen"
        elif re.search(r"\bneon\b", wording) and re.search(r"\b(?:xhigh|maximo|max)\b", wording):
            picked_model = "gemini-4-neon-xhigh"
        else:
            picked_model = "gemini-4-neon-high" if remaining > 20 else "gemini-4-carbon-medium"
    picked_effort = effort or ("xhigh" if "xhigh" in picked_model else "high" if "neon" in picked_model else "medium")
    return Decision(picked_model, picked_effort, "explicit" if model else "routine",
                    "antigravity_acp", remaining, "gemini")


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
