"""On-demand local speech-to-text (faster-whisper resident GPU/CPU + whisper.cpp fallback)."""
from array import array
import ctypes
import gc
import io
import json
import logging
import os
from pathlib import Path
import site
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock, Thread, Timer
import wave


RATE = 16000
MAX_FRAMES = RATE * 30
MAX_WAV_BYTES = 2 * MAX_FRAMES + 4096
VOCABULARY = "M.A.T.T., Jarvis, Roberto, Dalio, Solete, Codex, Claude, Antigravity, Opus, Sonnet, Astra, Sol, Terra, Luna, BuildApp, MTM Trading, Rato al Sol, OR30."
SUPPORTED_LANGUAGES = {"en", "es"}


class VoiceError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def pcm_from_wav(data):
    try:
        with wave.open(io.BytesIO(data), "rb") as wav:
            frames = wav.getnframes()
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, RATE):
                raise VoiceError("Expected 16 kHz mono WAV audio.")
            if not RATE // 4 <= frames <= MAX_FRAMES:
                raise VoiceError("Record between a quarter second and 30 seconds.")
            pcm = wav.readframes(frames)
            if len(pcm) != frames * 2:
                raise VoiceError("The recording did not arrive in full.")
    except (wave.Error, EOFError, ValueError):
        raise VoiceError("The recording could not be read.") from None
    samples = array("h", pcm)
    if sys.byteorder == "big":
        samples.byteswap()
    if max(max(samples), -min(samples)) < 300:
        raise VoiceError("No speech was picked up. Try again.")
    # Keep a quarter second of padding around the speech for language detection.
    block_size = RATE // 25
    active = [start for start in range(0, len(samples), block_size)
              if any(abs(sample) >= 300 for sample in samples[start:start + block_size])]
    first = max(0, active[0] - RATE // 4)
    last = min(len(samples), active[-1] + block_size + RATE // 4)
    return pcm[first * 2:last * 2]


def _pcm_to_float32(pcm):
    import numpy as np
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0


_CUDA_LIBS_LOADED = False


def _preload_cuda_libraries():
    """Preload pip-installed NVIDIA CUDA shared libs so CTranslate2 finds them via dlopen on Linux."""
    global _CUDA_LIBS_LOADED
    if _CUDA_LIBS_LOADED or sys.platform != "linux":
        return
    _CUDA_LIBS_LOADED = True
    candidates = []
    seen = set()
    for base in (*site.getsitepackages(), *sys.path):
        if not base:
            continue
        nvidia_dir = Path(base) / "nvidia"
        if nvidia_dir.is_dir() and str(nvidia_dir) not in seen:
            seen.add(str(nvidia_dir))
            candidates.append(nvidia_dir)
    if not candidates:
        return
    ordered_libs = (
        ("cublas", "libcublasLt.so.12"),
        ("cublas", "libcublas.so.12"),
        ("cuda_nvrtc", "libnvrtc.so.12"),
        ("cudnn", "libcudnn_ops.so.9"),
        ("cudnn", "libcudnn_cnn.so.9"),
        ("cudnn", "libcudnn.so.9"),
    )
    for nvidia_dir in candidates:
        for pkg, filename in ordered_libs:
            lib_path = nvidia_dir / pkg / "lib" / filename
            if lib_path.is_file():
                try:
                    ctypes.CDLL(str(lib_path), mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass


def _detect_cuda():
    try:
        _preload_cuda_libraries()
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


class FasterWhisperSTT:
    """Resident faster-whisper engine (large-v3-turbo INT8 on CUDA GTX 1650 or CPU)."""

    def __init__(self, cache_dir: Path, *, model="large-v3-turbo", model_path: Path | None = None,
                 device="auto", compute_type="int8", idle_unload_seconds=300, loader=None,
                 device_selector=None):
        self.cache_dir = cache_dir
        self.model_name = model
        self.model_path = model_path
        self.requested_device = device
        self.compute_type = compute_type
        self.idle_unload_seconds = max(0, int(idle_unload_seconds))
        self._loader = loader
        self._device_selector = device_selector
        self._model = None
        self._active_device = None
        self._timer = None
        self._warming = False
        self._load_lock = Lock()
        self.slot = Lock()

    def available(self):
        if self._loader is not None:
            return True
        try:
            import faster_whisper  # noqa: F401
            return True
        except ImportError:
            return False

    def info(self):
        return {
            "available": self.available(),
            "engine": "faster-whisper",
            "model": self.model_name,
            "device": self._active_device or self.requested_device,
            "warm": self._model is not None,
        }

    def _resolve_device(self):
        if callable(self._device_selector):
            picked = self._device_selector(self.requested_device)
            if picked in ("cuda", "cpu"):
                return picked
        if self.requested_device in ("cuda", "cpu"):
            return self.requested_device
        return "cuda" if _detect_cuda() else "cpu"

    def _create_whisper_model(self, cls, device, compute_type):
        kwargs = {
            "device": device,
            "compute_type": compute_type,
            "download_root": str(self.cache_dir),
            "cpu_threads": 6,
        }
        if self.model_path is not None and self.model_path.is_dir():
            return cls(str(self.model_path), local_files_only=True, **kwargs)
        try:
            return cls(self.model_name, local_files_only=True, **kwargs)
        except Exception:
            return cls(self.model_name, local_files_only=False, **kwargs)

    def _ensure_loaded(self):
        if self._model is not None:
            return self._model
        with self._load_lock:
            if self._model is not None:
                return self._model
            device = self._resolve_device()
            if self._loader is not None:
                self._model = self._loader(self.model_name, device, self.compute_type, self.cache_dir)
                self._active_device = device
                return self._model
            if device == "cuda":
                _preload_cuda_libraries()
            from faster_whisper import WhisperModel
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            try:
                self._model = self._create_whisper_model(WhisperModel, device, self.compute_type)
                self._active_device = device
            except Exception as error:
                if device == "cuda" and self.requested_device == "auto":
                    logging.getLogger(__name__).warning(
                        "M.A.T.T. faster-whisper CUDA unavailable (%s); falling back to CPU int8",
                        type(error).__name__,
                    )
                    self._model = self._create_whisper_model(WhisperModel, "cpu", "int8")
                    self._active_device = "cpu"
                else:
                    raise
            return self._model

    def warm(self):
        """Pre-load the STT model in a background thread so the first recording transcribes fast."""
        if self._model is not None or self._warming or not self.available():
            return False
        self._warming = True

        def _runner():
            try:
                self._ensure_loaded()
                self._schedule_unload()
            except Exception as error:
                logging.getLogger(__name__).warning(
                    "M.A.T.T. faster-whisper background warm failed (%s): %s",
                    type(error).__name__,
                    error,
                )
            finally:
                self._warming = False

        Thread(target=_runner, daemon=True, name="matt-stt-warm").start()
        return True

    def _schedule_unload(self):
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self.idle_unload_seconds > 0:
            timer = Timer(self.idle_unload_seconds, self.unload)
            timer.daemon = True
            timer.start()
            self._timer = timer

    def unload(self):
        if not self.slot.acquire(blocking=False):
            return
        try:
            if not self._load_lock.acquire(blocking=False):
                return
            try:
                if self._timer is not None:
                    self._timer.cancel()
                    self._timer = None
                self._model = None
                gc.collect()
            finally:
                self._load_lock.release()
        finally:
            self.slot.release()

    def transcribe(self, data):
        if not self.available():
            raise VoiceError("faster-whisper is unavailable on the paired computer.", 503)
        if not self.slot.acquire(blocking=False):
            raise VoiceError("The computer is transcribing another recording. Try again shortly.", 429)
        try:
            pcm = pcm_from_wav(data)
            model = self._ensure_loaded()
            audio = _pcm_to_float32(pcm) if self._loader is None else pcm
            segments, meta = model.transcribe(
                audio,
                beam_size=1,
                vad_filter=False,
                initial_prompt=VOCABULARY,
                condition_on_previous_text=False,
            )
            language = getattr(meta, "language", None)
            text = " ".join(segment.text.strip() for segment in segments if getattr(segment, "text", "").strip()).strip()
            if language not in SUPPORTED_LANGUAGES or not 1 <= len(text) <= 4000 or "\x00" in text:
                raise VoiceError("Could not recognize English or Spanish. Try a short sentence.")
            self._schedule_unload()
            return {"language": language, "text": text, "engine": "faster-whisper"}
        except VoiceError:
            raise
        except Exception as error:
            logging.getLogger(__name__).warning("M.A.T.T. faster-whisper error (%s): %s", type(error).__name__, error)
            raise VoiceError("The computer could not transcribe the recording.", 503) from None
        finally:
            self.slot.release()


class Whisper:
    """Legacy whisper.cpp CLI fallback (CPU, one-shot subprocess)."""

    def __init__(self, directory):
        self.directory = directory
        self.binary = directory / "whisper-cli"
        self.model = directory / "ggml-base-q5_1.bin"
        self.slot = Lock()

    def available(self):
        return self.binary.is_file() and os.access(self.binary, os.X_OK) and self.model.is_file()

    def info(self):
        return {
            "available": self.available(),
            "engine": "whisper-cpp",
            "model": self.model.name,
            "device": "cpu",
        }

    def transcribe(self, data):
        if not self.available():
            raise VoiceError("Whisper is unavailable on the paired computer.", 503)
        if not self.slot.acquire(blocking=False):
            raise VoiceError("The computer is transcribing another recording. Try again shortly.", 429)
        try:
            pcm = pcm_from_wav(data)
            # A Whisper encoder frame covers 20 ms. Give short clips a little leading context.
            audio_context = min(1500, max(256, (len(pcm) + 639) // 640 + 64))
            with TemporaryDirectory(prefix="recording-", dir=self.directory) as directory:
                audio = Path(directory) / "dictation.wav"
                output = audio.with_suffix("")
                with wave.open(str(audio), "wb") as wav:
                    wav.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                    wav.writeframes(pcm)
                subprocess.run([str(self.binary), "-m", str(self.model), "-f", str(audio),
                                "-ng", "-t", "4", "-l", "auto", "-bs", "2", "-sns", "-ac", str(audio_context),
                                "--prompt", VOCABULARY,
                                "-oj", "-of", str(output)], check=True, timeout=30,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                with output.with_suffix(".json").open() as stream:
                    result = json.load(stream)
                language = result["result"]["language"]
                text = " ".join(segment["text"].strip() for segment in result["transcription"]).strip()
                if language not in SUPPORTED_LANGUAGES or not 1 <= len(text) <= 4000 or "\x00" in text:
                    raise VoiceError("Could not recognize English or Spanish. Try a short sentence.")
                return {"language": language, "text": text}
        except subprocess.TimeoutExpired:
            raise VoiceError("Whisper took too long. Try a shorter recording.", 504) from None
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
            raise VoiceError("The computer could not transcribe the recording.", 503) from None
        finally:
            self.slot.release()


class AutoSTT:
    """Selects the preferred available local STT backend (faster-whisper first, then whisper.cpp)."""

    def __init__(self, primary, fallback=None, backend="auto"):
        self.primary = primary
        self.fallback = fallback
        self.backend = backend

    def _active(self):
        if self.backend == "none":
            return None
        if self.backend == "faster-whisper":
            return self.primary if self.primary and self.primary.available() else None
        if self.backend == "whisper-cpp":
            return self.fallback if self.fallback and self.fallback.available() else None
        if self.primary and self.primary.available():
            return self.primary
        if self.fallback and self.fallback.available():
            return self.fallback
        return None

    def available(self):
        return self._active() is not None

    def info(self):
        engine = self._active()
        if engine is not None:
            return engine.info()
        return {"available": False, "engine": "none", "model": None, "device": None}

    def transcribe(self, data):
        engine = self._active()
        if engine is None:
            raise VoiceError("No local speech recognition engine is installed on the paired computer.", 503)
        return engine.transcribe(data)

    def warm(self):
        engine = self._active()
        if engine is not None and callable(getattr(engine, "warm", None)):
            return bool(engine.warm())
        return False

    def unload(self):
        for engine in (self.primary, self.fallback):
            if engine is not None and callable(getattr(engine, "unload", None)):
                engine.unload()
