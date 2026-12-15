"""Hardware auto-detection and adaptive voice installation profiles for M.A.T.T."""
from dataclasses import asdict, dataclass
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tomllib


@dataclass(frozen=True)
class HardwareInfo:
    os_name: str
    arch: str
    cpu_cores: int
    ram_gb: float
    gpu_name: str | None = None
    vram_mb: int = 0
    compute_capability: str | None = None
    is_blackwell: bool = False
    is_apple_silicon: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ProfileSpec:
    id: str
    name: str
    tagline: str
    target_hardware: str
    disk_estimate: str
    vram_estimate: str
    stt_backend: str
    stt_model: str
    stt_device: str
    stt_compute_type: str
    tts_backend: str
    tts_model: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


PROFILES: dict[str, ProfileSpec] = {
    "minimal": ProfileSpec(
        id="minimal",
        name="Minimal",
        tagline="Zero extra downloads. Uses iPhone on-device dictation and Apple voices.",
        target_hardware="Any PC / VPS / minimal disk",
        disk_estimate="0 MB",
        vram_estimate="0 GB VRAM",
        stt_backend="none",
        stt_model="",
        stt_device="cpu",
        stt_compute_type="int8",
        tts_backend="none",
    ),
    "lite": ProfileSpec(
        id="lite",
        name="Lite (CPU)",
        tagline="Fast bilingual voice on CPU without needing a dedicated GPU.",
        target_hardware="CPU-only laptops, Linux desktops, VPS (6+ GB RAM)",
        disk_estimate="~400 MB",
        vram_estimate="0 GB VRAM",
        stt_backend="faster-whisper",
        stt_model="small",
        stt_device="cpu",
        stt_compute_type="int8",
        tts_backend="piper",
        tts_model="es_ES-davefx-medium / en_US-lessac-medium",
    ),
    "balanced": ProfileSpec(
        id="balanced",
        name="Balanced",
        tagline="Sub-second Spanglish dictation + ultra-fast Kokoro-82M voice.",
        target_hardware="4–8 GB NVIDIA GPU (e.g. GTX 1650 / RTX 3050) or Apple Silicon",
        disk_estimate="~1.5 GB",
        vram_estimate="~2.5 GB VRAM",
        stt_backend="faster-whisper",
        stt_model="large-v3-turbo",
        stt_device="auto",
        stt_compute_type="int8",
        tts_backend="kokoro",
        tts_model="kokoro-v1.0.onnx",
    ),
    "studio": ProfileSpec(
        id="studio",
        name="Studio",
        tagline="Instant FP16 dictation + expressive Qwen3-TTS voices in es-ES & English.",
        target_hardware="12+ GB NVIDIA GPU (e.g. RTX 5070 Ti / 4070 Ti Super / 3090)",
        disk_estimate="~5.5 GB",
        vram_estimate="~5.5 GB VRAM",
        stt_backend="faster-whisper",
        stt_model="large-v3-turbo",
        stt_device="cuda",
        stt_compute_type="float16",
        tts_backend="qwen3",
        tts_model="Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
    ),
}

PROFILE_ORDER = ("minimal", "lite", "balanced", "studio")


def _detect_ram_gb() -> float:
    try:
        if hasattr(os, "sysconf") and "SC_PAGE_SIZE" in os.sysconf_names and "SC_PHYS_PAGES" in os.sysconf_names:
            total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
            return round(total / (1024 ** 3), 1)
    except (OSError, ValueError):
        pass
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for line in meminfo.read_text(errors="ignore").splitlines():
            if line.startswith("MemTotal:"):
                kb = int(line.split()[1])
                return round(kb / (1024 ** 2), 1)
    return 8.0


def _parse_blackwell(gpu_name: str | None, compute_cap: str | None) -> bool:
    if compute_cap:
        match = re.match(r"^(\d+)\.(\d+)$", compute_cap.strip())
        if match and int(match[1]) >= 12:
            return True
    if gpu_name and re.search(r"\bRTX\s*50\d{2}\b|\bBlackwell\b", gpu_name, re.I):
        return True
    return False


def _detect_nvidia_gpu(runner=subprocess.check_output):
    smi = shutil.which("nvidia-smi") or ("/usr/lib/wsl/lib/nvidia-smi" if Path("/usr/lib/wsl/lib/nvidia-smi").is_file() else None)
    if not smi:
        return None, 0, None
    try:
        out = runner(
            [smi, "--query-gpu=name,memory.total,compute_cap", "--format=csv,noheader,nounits"],
            text=True,
            timeout=5,
            stderr=subprocess.DEVNULL,
        ).strip()
        if not out:
            return None, 0, None
        first = out.splitlines()[0]
        parts = [part.strip() for part in first.split(",")]
        name = parts[0] if len(parts) > 0 and parts[0] else None
        vram = int(float(parts[1])) if len(parts) > 1 and parts[1].replace(".", "", 1).isdigit() else 0
        cap = parts[2] if len(parts) > 2 and parts[2] and parts[2] != "[N/A]" else None
        return name, vram, cap
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, 0, None


def detect_hardware(gpu_runner=subprocess.check_output) -> HardwareInfo:
    os_name = platform.system()
    arch = platform.machine().lower()
    cores = os.cpu_count() or 4
    ram_gb = _detect_ram_gb()
    gpu_name, vram_mb, cap = _detect_nvidia_gpu(runner=gpu_runner)
    is_blackwell = _parse_blackwell(gpu_name, cap)
    is_apple_silicon = os_name == "Darwin" and arch in ("arm64", "aarch64")
    return HardwareInfo(
        os_name=os_name,
        arch=arch,
        cpu_cores=cores,
        ram_gb=ram_gb,
        gpu_name=gpu_name,
        vram_mb=vram_mb,
        compute_capability=cap,
        is_blackwell=is_blackwell,
        is_apple_silicon=is_apple_silicon,
    )


def recommend_profile(hw: HardwareInfo) -> str:
    if hw.vram_mb >= 11500:
        return "studio"
    if hw.vram_mb >= 3500 or (hw.is_apple_silicon and hw.ram_gb >= 14):
        return "balanced"
    if hw.ram_gb >= 6:
        return "lite"
    return "minimal"


def _toml_str(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _serialize_toml_section(lines: list[str], prefix: str, data: dict):
    scalars = [(k, v) for k, v in data.items() if not isinstance(v, dict)]
    tables = [(k, v) for k, v in data.items() if isinstance(v, dict)]
    if prefix and scalars:
        lines.append(f"[{prefix}]")
    for key, value in scalars:
        if isinstance(value, bool):
            lines.append(f"{key} = {'true' if value else 'false'}")
        elif isinstance(value, (int, float)):
            lines.append(f"{key} = {value}")
        elif isinstance(value, str):
            lines.append(f"{key} = {_toml_str(value)}")
        elif isinstance(value, list):
            items = ", ".join(_toml_str(str(x)) for x in value)
            lines.append(f"{key} = [{items}]")
    if prefix and scalars:
        lines.append("")
    for key, sub in tables:
        sub_prefix = f"{prefix}.{key}" if prefix else key
        _serialize_toml_section(lines, sub_prefix, sub)


def write_profile_config(state: Path, profile_id: str, *, config_path: Path | None = None) -> Path:
    if profile_id not in PROFILES:
        raise ValueError(f"Unknown profile: {profile_id}")
    spec = PROFILES[profile_id]
    path = config_path or (state / "config.toml")
    existing = {}
    if path.is_file():
        with path.open("rb") as stream:
            existing = tomllib.load(stream)

    voice = dict(existing.get("voice") or {})
    voice["profile"] = spec.id
    stt = dict(voice.get("stt") or {})
    stt["backend"] = spec.stt_backend
    if spec.stt_model:
        stt["model"] = spec.stt_model
    stt["device"] = spec.stt_device
    stt["compute_type"] = spec.stt_compute_type
    stt.setdefault("idle_unload_seconds", 300)
    voice["stt"] = stt

    tts = dict(voice.get("tts") or {})
    tts["backend"] = spec.tts_backend
    if spec.tts_model and spec.tts_backend == "qwen3":
        tts["qwen3_model"] = spec.tts_model
    tts.setdefault("idle_unload_seconds", 300)
    tts.setdefault("speed", 1.05)
    voice["tts"] = tts
    existing["voice"] = voice

    lines = ["# M.A.T.T. gateway configuration (generated/updated by matt setup)", ""]
    _serialize_toml_section(lines, "", existing)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text("\n".join(lines).rstrip() + "\n")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)
    return path
