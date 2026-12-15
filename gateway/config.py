"""Gateway configuration loading with safe defaults, voice profiles, and optional config.toml."""
from dataclasses import dataclass, field
from pathlib import Path
import tomllib


PERSONAS = {
    "jarvis": ("Jarvis", "General", "Be calm, concise and lightly dry. Lead with the conclusion and a practical next step."),
    "roberto": ("Roberto", "BuildApp", "Be hands-on and precise. Explain the current state and supporting evidence."),
    "trading": ("Dalio", "MTM Trading", "Start with evidence and call out assumptions. Explain documentation and code. Keep brokerage, market data, research data, campaigns and live execution outside this scope."),
    "rato": ("Solete", "Rato al Sol", "Be warm and practical. Explain product, design and code decisions concretely."),
}

DEFAULT_KOKORO_VOICES = {
    "es": {
        "jarvis": "em_alex",
        "roberto": "em_santa",
        "trading": "em_alex",
        "rato": "ef_dora",
    },
    "en": {
        "jarvis": "bm_george",
        "roberto": "am_michael",
        "trading": "bm_daniel",
        "rato": "af_heart",
    },
}

DEFAULT_QWEN3_STYLES = {
    "es": {
        "jarvis": "Voz masculina de España (castellano peninsular), serena, cercana, clara y ligeramente seca, ritmo natural.",
        "roberto": "Voz masculina de España (castellano peninsular), directa, energética y precisa, ritmo ágil.",
        "trading": "Voz masculina de España (castellano peninsular), grave, pausada, sobria y analítica.",
        "rato": "Voz femenina de España (castellano peninsular), cálida, luminosa y amable, ritmo fluido.",
    },
    "en": {
        "jarvis": "Calm, warm, articulate British male voice with a subtly dry tone and steady natural cadence.",
        "roberto": "Clear, crisp, hands-on male voice with a slightly brisk, confident engineering delivery.",
        "trading": "Measured, composed, deep male voice with a sober analytical cadence.",
        "rato": "Warm, bright, approachable female voice with an upbeat natural conversational rhythm.",
    },
}

DEFAULT_PIPER_VOICES = {
    "es": "es_ES-davefx-medium.onnx",
    "en": "en_US-lessac-medium.onnx",
}


@dataclass(frozen=True)
class Paths:
    jarvis: Path
    roberto: Path | None = None
    trading: Path | None = None
    rato: Path | None = None

    def for_persona(self, persona):
        return getattr(self, persona, None)


@dataclass(frozen=True)
class STTConfig:
    backend: str = "auto"
    model: str = "large-v3-turbo"
    model_path: Path | None = None
    device: str = "auto"
    compute_type: str = "int8"
    idle_unload_seconds: int = 300


@dataclass(frozen=True)
class TTSConfig:
    backend: str = "auto"
    idle_unload_seconds: int = 300
    speed: float = 1.05
    qwen3_model: str = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
    qwen3_model_path: Path | None = None
    voices: dict[str, dict[str, str]] = field(default_factory=lambda: {
        lang: dict(mapping) for lang, mapping in DEFAULT_KOKORO_VOICES.items()
    })
    qwen3_styles: dict[str, dict[str, str]] = field(default_factory=lambda: {
        lang: dict(mapping) for lang, mapping in DEFAULT_QWEN3_STYLES.items()
    })
    piper_voices: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_PIPER_VOICES))


@dataclass(frozen=True)
class LocalAIConfig:
    vram_mode: str = "sierra_safe"
    vram_headroom_mb: int = 4096
    bridge_url: str | None = None
    bridge_via_windows: bool | None = None
    results_dir: Path | None = None
    fast_llm_enabled: bool = True
    fast_llm_model: Path | None = None
    fast_llm_server: Path | None = None
    fast_llm_threads: int = 8
    fast_llm_idle_unload_seconds: int = 600
    embeddings_path: Path | None = None


@dataclass(frozen=True)
class AntigravityConfig:
    enabled: bool = True
    binary: Path | None = None
    allow_edits_personas: tuple[str, ...] = ()
    default_model: str | None = None


@dataclass(frozen=True)
class GatewayConfig:
    port: int = 8794
    quota_url: str = "http://127.0.0.1:8787/snapshot"
    apns_topic: str = "com.tonirod.jarvispersonal"
    voice_profile: str = "auto"
    router_command: tuple[str, ...] | None = None
    codex_binary: Path | None = None
    workspaces: dict[str, Path] = field(default_factory=dict)
    stt: STTConfig = field(default_factory=STTConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)
    local_ai: LocalAIConfig = field(default_factory=LocalAIConfig)
    antigravity: AntigravityConfig = field(default_factory=AntigravityConfig)


def _expand(value):
    return Path(value).expanduser().resolve()


def load_config(state: Path, config_path: Path | None = None) -> GatewayConfig:
    path = config_path or (state / "config.toml")
    if not path.is_file():
        return GatewayConfig()
    with path.open("rb") as stream:
        raw = tomllib.load(stream)

    server = raw.get("server") or {}
    workspaces_raw = raw.get("workspaces") or {}
    voice_raw = raw.get("voice") or {}
    stt_raw = voice_raw.get("stt") or {}
    tts_raw = voice_raw.get("tts") or {}

    workspaces = {}
    for persona in PERSONAS:
        value = workspaces_raw.get(persona)
        if isinstance(value, str) and value.strip():
            workspaces[persona] = _expand(value.strip())

    voices = {lang: dict(mapping) for lang, mapping in DEFAULT_KOKORO_VOICES.items()}
    custom_voices = tts_raw.get("voices") or {}
    if isinstance(custom_voices, dict):
        for lang in ("es", "en"):
            lang_map = custom_voices.get(lang)
            if isinstance(lang_map, dict):
                for persona, voice_name in lang_map.items():
                    if persona in PERSONAS and isinstance(voice_name, str) and voice_name.strip():
                        voices[lang][persona] = voice_name.strip()

    qwen3_styles = {lang: dict(mapping) for lang, mapping in DEFAULT_QWEN3_STYLES.items()}
    custom_styles = tts_raw.get("qwen3_styles") or {}
    if isinstance(custom_styles, dict):
        for lang in ("es", "en"):
            lang_map = custom_styles.get(lang)
            if isinstance(lang_map, dict):
                for persona, style in lang_map.items():
                    if persona in PERSONAS and isinstance(style, str) and style.strip():
                        qwen3_styles[lang][persona] = style.strip()

    piper_voices = dict(DEFAULT_PIPER_VOICES)
    custom_piper = tts_raw.get("piper_voices") or {}
    if isinstance(custom_piper, dict):
        for lang in ("es", "en"):
            val = custom_piper.get(lang)
            if isinstance(val, str) and val.strip():
                piper_voices[lang] = val.strip()

    router_raw = server.get("router_command")
    router_command = (
        tuple(str(item) for item in router_raw)
        if isinstance(router_raw, list) and router_raw and all(isinstance(x, str) for x in router_raw)
        else None
    )
    codex_raw = server.get("codex_binary")
    codex_binary = _expand(codex_raw) if isinstance(codex_raw, str) and codex_raw.strip() else None

    stt_model_path_raw = stt_raw.get("model_path")
    stt_model_path = _expand(stt_model_path_raw) if isinstance(stt_model_path_raw, str) and stt_model_path_raw.strip() else None
    tts_qwen_path_raw = tts_raw.get("qwen3_model_path")
    tts_qwen_path = _expand(tts_qwen_path_raw) if isinstance(tts_qwen_path_raw, str) and tts_qwen_path_raw.strip() else None

    stt = STTConfig(
        backend=str(stt_raw.get("backend", "auto")).strip().lower(),
        model=str(stt_raw.get("model", "large-v3-turbo")).strip(),
        model_path=stt_model_path,
        device=str(stt_raw.get("device", "auto")).strip().lower(),
        compute_type=str(stt_raw.get("compute_type", "int8")).strip().lower(),
        idle_unload_seconds=max(0, int(stt_raw.get("idle_unload_seconds", 300))),
    )
    tts = TTSConfig(
        backend=str(tts_raw.get("backend", "auto")).strip().lower(),
        idle_unload_seconds=max(0, int(tts_raw.get("idle_unload_seconds", 300))),
        speed=min(1.6, max(0.6, float(tts_raw.get("speed", 1.05)))),
        qwen3_model=str(tts_raw.get("qwen3_model", "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign")).strip(),
        qwen3_model_path=tts_qwen_path,
        voices=voices,
        qwen3_styles=qwen3_styles,
        piper_voices=piper_voices,
    )

    local_raw = raw.get("local_ai") or {}
    def _opt_path(mapping, key):
        val = mapping.get(key)
        return _expand(val) if isinstance(val, str) and val.strip() else None

    bridge_via_raw = local_raw.get("bridge_via_windows")
    bridge_via = bridge_via_raw if isinstance(bridge_via_raw, bool) else None
    bridge_url_raw = local_raw.get("bridge_url")
    bridge_url = bridge_url_raw.strip() if isinstance(bridge_url_raw, str) and bridge_url_raw.strip() else None
    vram_mode = str(local_raw.get("vram_mode", "sierra_safe")).strip().lower()
    if vram_mode not in ("sierra_safe", "balanced_gpu", "studio_max"):
        vram_mode = "sierra_safe"
    local_ai = LocalAIConfig(
        vram_mode=vram_mode,
        vram_headroom_mb=max(512, int(local_raw.get("vram_headroom_mb", 4096))),
        bridge_url=bridge_url,
        bridge_via_windows=bridge_via,
        results_dir=_opt_path(local_raw, "results_dir"),
        fast_llm_enabled=bool(local_raw.get("fast_llm_enabled", True)),
        fast_llm_model=_opt_path(local_raw, "fast_llm_model"),
        fast_llm_server=_opt_path(local_raw, "fast_llm_server"),
        fast_llm_threads=max(2, min(16, int(local_raw.get("fast_llm_threads", 8)))),
        fast_llm_idle_unload_seconds=max(0, int(local_raw.get("fast_llm_idle_unload_seconds", 600))),
        embeddings_path=_opt_path(local_raw, "embeddings_path"),
    )

    agy_raw = raw.get("antigravity") or {}
    # MTM Trading is permanently read-only regardless of config.toml.
    allow_edits_raw = agy_raw.get("allow_edits_personas") or []
    allow_edits = tuple(
        str(p).strip().lower()
        for p in allow_edits_raw
        if isinstance(p, str) and str(p).strip().lower() in PERSONAS and str(p).strip().lower() != "trading"
    )
    default_agy_model = agy_raw.get("default_model")
    antigravity = AntigravityConfig(
        enabled=bool(agy_raw.get("enabled", True)),
        binary=_opt_path(agy_raw, "binary"),
        allow_edits_personas=allow_edits,
        default_model=default_agy_model.strip() if isinstance(default_agy_model, str) and default_agy_model.strip() else None,
    )
    return GatewayConfig(
        port=int(server.get("port", 8794)),
        quota_url=str(server.get("quota_url", "http://127.0.0.1:8787/snapshot")),
        apns_topic=str(server.get("apns_topic", "com.tonirod.jarvispersonal")),
        voice_profile=str(voice_raw.get("profile", "auto")).strip().lower(),
        router_command=router_command,
        codex_binary=codex_binary,
        workspaces=workspaces,
        stt=stt,
        tts=tts,
        local_ai=local_ai,
        antigravity=antigravity,
    )


def resolve_paths(home: Path, state: Path, config: GatewayConfig) -> Paths:
    workspace = config.workspaces.get("jarvis") or (state / "workspace")
    workspace.mkdir(parents=True, exist_ok=True)
    defaults = {
        "roberto": home / "code/BuildApp/BuildApp_monorepo",
        "trading": home / "code/Trading/MTM_Trading",
        "rato": home / "code/Cool_Projects/rato-al-sol",
    }
    resolved = {}
    for persona, default_path in defaults.items():
        candidate = config.workspaces.get(persona, default_path)
        if persona in config.workspaces:
            resolved[persona] = candidate if candidate.is_dir() else None
        else:
            resolved[persona] = candidate if (candidate / "AGENTS.md").is_file() else None
    return Paths(workspace, resolved["roberto"], resolved["trading"], resolved["rato"])
