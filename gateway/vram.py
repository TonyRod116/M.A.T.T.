"""Shared GPU VRAM arbiter for RTX 5070 Ti / multi-app setups (Sierra Chart + local AI + M.A.T.T.)."""
from dataclasses import asdict, dataclass
from pathlib import Path
import shutil
import subprocess
from threading import Lock
import time


VRAM_MODES = ("sierra_safe", "balanced_gpu", "studio_max")

MODE_DESCRIPTIONS = {
    "sierra_safe": "0 VRAM for Capa 1, gentle GPU guardrails for Sierra Chart and multi-monitor use.",
    "balanced_gpu": "Fast CUDA Whisper Turbo + Kokoro TTS (0 VRAM) when GPU headroom is free.",
    "studio_max": "Max voice fidelity (Whisper Turbo / Qwen3-TTS on GPU) with coordinated unload.",
}


@dataclass(frozen=True)
class GPUStats:
    name: str
    total_mb: int
    used_mb: int
    free_mb: int
    observed_at: float

    def to_dict(self) -> dict:
        return asdict(self)


def _find_nvidia_smi() -> str | None:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    wsl_candidate = Path("/usr/lib/wsl/lib/nvidia-smi")
    return str(wsl_candidate) if wsl_candidate.is_file() else None


def query_gpu(timeout: float = 2.0) -> GPUStats | None:
    """Read current NVIDIA VRAM usage safely without touching CUDA context."""
    binary = _find_nvidia_smi()
    if not binary:
        return None
    try:
        result = subprocess.run(
            [binary, "--query-gpu=name,memory.total,memory.used,memory.free", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    first = result.stdout.strip().splitlines()[0]
    parts = [part.strip() for part in first.split(",")]
    if len(parts) < 4:
        return None
    try:
        return GPUStats(
            name=parts[0],
            total_mb=int(float(parts[1])),
            used_mb=int(float(parts[2])),
            free_mb=int(float(parts[3])),
            observed_at=time.time(),
        )
    except ValueError:
        return None


class VRAMArbiter:
    """Coordinates GPU headroom between M.A.T.T. voice engines, desktop apps, and local AI workloads."""

    def __init__(self, mode: str = "sierra_safe", *, headroom_mb: int = 4096, gpu_probe=None):
        self._lock = Lock()
        self._mode = mode if mode in VRAM_MODES else "sierra_safe"
        self.headroom_mb = max(512, int(headroom_mb))
        self._probe = gpu_probe or query_gpu
        self._last_stats: GPUStats | None = None
        self._last_probe_at = 0.0

    @property
    def mode(self) -> str:
        with self._lock:
            return self._mode

    def set_mode(self, mode: str) -> str:
        clean = str(mode or "").strip().lower()
        if clean not in VRAM_MODES:
            raise ValueError(f"Unsupported VRAM mode: {mode}. Use one of {', '.join(VRAM_MODES)}.")
        with self._lock:
            self._mode = clean
            return self._mode

    def gpu_stats(self, *, fresh: bool = False) -> GPUStats | None:
        now = time.monotonic()
        with self._lock:
            if not fresh and self._last_stats is not None and now - self._last_probe_at < 3.0:
                return self._last_stats
        stats = self._probe()
        with self._lock:
            self._last_stats = stats
            self._last_probe_at = time.monotonic()
        return stats

    def can_use_gpu(self, required_mb: int = 1500, *, local_busy: bool = False) -> bool:
        """Decide whether an optional M.A.T.T. engine may allocate GPU VRAM right now."""
        mode = self.mode
        stats = self.gpu_stats(fresh=True)
        if stats is None:
            return False
        if local_busy and mode != "studio_max":
            return False
        reserve = self.headroom_mb if mode == "sierra_safe" else 2048 if mode == "balanced_gpu" else 1024
        return stats.free_mb >= (required_mb + reserve)

    def preferred_stt_device(self, configured: str = "auto", *, local_busy: bool = False) -> str:
        if configured == "cpu":
            return "cpu"
        if self.mode == "sierra_safe":
            # Keep Sierra Chart & multi-monitor GPU headroom untouched when VRAM is tight or local AI is busy.
            return "cuda" if self.can_use_gpu(required_mb=1800, local_busy=local_busy) else "cpu"
        if configured == "cuda":
            return "cuda" if self.can_use_gpu(required_mb=1200, local_busy=local_busy) else "cpu"
        return "cuda" if self.can_use_gpu(required_mb=1500, local_busy=local_busy) else "cpu"

    def prepare_for_heavy_local(self, unload_callback=None) -> dict:
        """Unload M.A.T.T. voice VRAM before handing the GPU to a heavy local LLM/ComfyUI task."""
        unloaded = None
        if callable(unload_callback):
            unloaded = unload_callback()
        stats = self.gpu_stats(fresh=True)
        return {
            "mode": self.mode,
            "unloaded": unloaded,
            "gpu": stats.to_dict() if stats else None,
        }

    def status(self, *, local_busy: bool = False) -> dict:
        stats = self.gpu_stats(fresh=False)
        mode = self.mode
        return {
            "mode": mode,
            "description": MODE_DESCRIPTIONS[mode],
            "available_modes": list(VRAM_MODES),
            "headroom_mb": self.headroom_mb,
            "local_busy": bool(local_busy),
            "gpu": stats.to_dict() if stats else None,
            "gpu_available_for_voice": self.can_use_gpu(required_mb=1800, local_busy=local_busy) if stats else False,
        }
