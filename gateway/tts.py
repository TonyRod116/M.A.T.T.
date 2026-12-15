"""Multi-backend local text-to-speech: Qwen3-TTS (Studio GPU), Kokoro-82M (Balanced), Piper (Lite CPU)."""
from collections import OrderedDict
import gc
import io
import logging
import re
from pathlib import Path
from threading import Lock, Thread, Timer
import wave

from .config import DEFAULT_KOKORO_VOICES, DEFAULT_PIPER_VOICES, DEFAULT_QWEN3_STYLES
from .whisper import VoiceError


MAX_SPEECH_CHARS = 1600
KOKORO_LANG = {"es": "es", "en": "en-us"}
QWEN3_LANG = {"es": "Spanish", "en": "English"}


def clean_for_speech(text: str) -> str:
    """Strip Markdown noise so TTS reads clean prose instead of syntax punctuation."""
    cleaned = re.sub(r"```[\s\S]*?```", " code block omitted. ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"[*_~#>]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:MAX_SPEECH_CHARS]


def split_sentences(text: str, max_chunk: int = 240) -> list[str]:
    """Split cleaned text into crisp spoken sentences for low-latency playback pipelining."""
    cleaned = clean_for_speech(text)
    if not cleaned:
        return []
    raw_parts = re.split(r"(?<=[.!?…])\s+", cleaned)
    chunks: list[str] = []
    current = ""
    for part in raw_parts:
        part = part.strip()
        if not part:
            continue
        if len(part) > max_chunk:
            if current:
                chunks.append(current)
                current = ""
            words = part.split()
            buf = ""
            for word in words:
                candidate = f"{buf} {word}".strip()
                if len(candidate) > max_chunk and buf:
                    chunks.append(buf)
                    buf = word
                else:
                    buf = candidate
            if buf:
                chunks.append(buf)
            continue
        if not current:
            current = part
        elif len(current) + 1 + len(part) <= max_chunk and len(current) < 70:
            current = f"{current} {part}"
        else:
            chunks.append(current)
            current = part
    if current:
        chunks.append(current)
    return chunks


def encode_wav(samples, sample_rate: int) -> bytes:
    """Convert float32 [-1, 1] or int16 mono audio samples into a standard WAV payload."""
    try:
        import numpy as np
        arr = np.asarray(samples)
        if arr.ndim > 1:
            arr = arr.reshape(-1)
        if arr.dtype != np.int16:
            arr = np.clip(arr, -1.0, 1.0)
            arr = (arr * 32767.0).astype(np.int16)
        pcm = arr.tobytes()
    except ImportError:
        from array import array
        pcm_arr = array("h", (max(-32767, min(32767, int(round(float(x) * 32767.0)))) for x in samples))
        pcm = pcm_arr.tobytes()
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setparams((1, 2, int(sample_rate), 0, "NONE", "not compressed"))
        wav.writeframes(pcm)
    return buffer.getvalue()


class KokoroTTS:
    """Resident Kokoro-82M ONNX synthesizer (<500 MB) with automatic idle unload."""

    def __init__(self, directory: Path, *, voices=None, speed=1.05, idle_unload_seconds=300,
                 acquire_timeout=10.0, loader=None):
        self.directory = directory
        self.model_path = directory / "kokoro-v1.0.onnx"
        self.voices_path = directory / "voices-v1.0.bin"
        self.voices = voices or DEFAULT_KOKORO_VOICES
        self.speed = min(1.6, max(0.6, float(speed)))
        self.idle_unload_seconds = max(0, int(idle_unload_seconds))
        self.acquire_timeout = max(0.0, float(acquire_timeout))
        self._loader = loader
        self._engine = None
        self._timer = None
        self._warming = False
        self._load_lock = Lock()
        self._cache: OrderedDict[tuple, bytes] = OrderedDict()
        self._cache_lock = Lock()
        self.slot = Lock()

    def available(self) -> bool:
        if self._loader is not None:
            return True
        if not (self.model_path.is_file() and self.voices_path.is_file()):
            return False
        try:
            import kokoro_onnx  # noqa: F401
            return True
        except ImportError:
            return False

    def info(self) -> dict:
        return {
            "available": self.available(),
            "engine": "kokoro-82m" if self.available() else "none",
            "model": "kokoro-v1.0.onnx" if self.available() else None,
            "device": "cpu/onnx" if self.available() else None,
            "warm": self._engine is not None,
            "voices": self.voices if self.available() else {},
        }

    def voice_for(self, persona: str, language: str) -> str:
        lang = language if language in KOKORO_LANG else "en"
        lang_map = self.voices.get(lang) or DEFAULT_KOKORO_VOICES[lang]
        return lang_map.get(persona) or lang_map["jarvis"]

    def _ensure_loaded(self):
        if self._engine is not None:
            return self._engine
        with self._load_lock:
            if self._engine is not None:
                return self._engine
            if self._loader is not None:
                self._engine = self._loader(self.model_path, self.voices_path)
                return self._engine
            from kokoro_onnx import Kokoro
            self._engine = Kokoro(str(self.model_path), str(self.voices_path))
            return self._engine

    def warm(self) -> bool:
        """Pre-load Kokoro-82M (0 MiB VRAM) in a background thread so replies speak immediately."""
        if self._engine is not None or self._warming or not self.available():
            return False
        self._warming = True

        def _runner():
            try:
                self._ensure_loaded()
                self._schedule_unload()
            except Exception as error:
                logging.getLogger(__name__).warning(
                    "M.A.T.T. Kokoro background warm failed (%s): %s",
                    type(error).__name__,
                    error,
                )
            finally:
                self._warming = False

        Thread(target=_runner, daemon=True, name="matt-tts-warm").start()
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
                self._engine = None
                gc.collect()
            finally:
                self._load_lock.release()
        finally:
            self.slot.release()

    def synthesize(self, text: str, *, persona: str = "jarvis", language: str = "es", speed: float | None = None) -> bytes:
        if not self.available():
            raise VoiceError("Kokoro TTS is unavailable on the paired computer.", 503)
        if not isinstance(text, str) or "\x00" in text:
            raise VoiceError("Invalid speech text.", 400)
        cleaned = clean_for_speech(text)
        if not cleaned:
            raise VoiceError("No readable text provided.", 400)
        if language not in KOKORO_LANG:
            raise VoiceError("Unsupported speech language.", 400)
        voice = self.voice_for(persona, language)
        rate = self.speed if speed is None else min(1.6, max(0.6, float(speed)))
        cache_key = (voice, KOKORO_LANG[language], round(rate, 2), cleaned) if len(cleaned) <= 160 else None
        if cache_key is not None:
            with self._cache_lock:
                cached = self._cache.get(cache_key)
                if cached is not None:
                    self._cache.move_to_end(cache_key)
                    return cached
        acquired = self.slot.acquire(blocking=False) if self.acquire_timeout <= 0 else self.slot.acquire(timeout=self.acquire_timeout)
        if not acquired:
            raise VoiceError("The computer is synthesizing another reply. Try again shortly.", 429)
        try:
            engine = self._ensure_loaded()
            samples, sample_rate = engine.create(cleaned, voice=voice, speed=rate, lang=KOKORO_LANG[language])
            wav_bytes = encode_wav(samples, sample_rate)
            self._schedule_unload()
            if cache_key is not None:
                with self._cache_lock:
                    self._cache[cache_key] = wav_bytes
                    while len(self._cache) > 48:
                        self._cache.popitem(last=False)
            return wav_bytes
        except VoiceError:
            raise
        except Exception:
            raise VoiceError("The computer could not synthesize speech.", 503) from None
        finally:
            self.slot.release()


class Qwen3TTS:
    """Studio-tier Qwen3-TTS synthesizer (expressive es-ES & English on 12+ GB CUDA GPUs)."""

    def __init__(self, cache_dir: Path, *, model="Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
                 model_path: Path | None = None, styles=None, idle_unload_seconds=300,
                 acquire_timeout=10.0, loader=None):
        self.cache_dir = cache_dir
        self.model_name = model
        self.model_path = model_path
        self.styles = styles or DEFAULT_QWEN3_STYLES
        self.idle_unload_seconds = max(0, int(idle_unload_seconds))
        self.acquire_timeout = max(0.0, float(acquire_timeout))
        self._loader = loader
        self._engine = None
        self._timer = None
        self._warming = False
        self._load_lock = Lock()
        self.slot = Lock()

    def available(self) -> bool:
        if self._loader is not None:
            return True
        try:
            import qwen_tts  # noqa: F401
            import torch
            return torch.cuda.is_available()
        except ImportError:
            return False

    def info(self) -> dict:
        return {
            "available": self.available(),
            "engine": "qwen3-tts" if self.available() else "none",
            "model": self.model_name if self.available() else None,
            "device": "cuda" if self.available() else None,
        }

    def style_for(self, persona: str, language: str) -> str:
        lang = language if language in QWEN3_LANG else "en"
        lang_map = self.styles.get(lang) or DEFAULT_QWEN3_STYLES[lang]
        return lang_map.get(persona) or lang_map["jarvis"]

    def _ensure_loaded(self):
        if self._engine is not None:
            return self._engine
        if self._loader is not None:
            self._engine = self._loader(self.model_name, self.cache_dir)
            return self._engine
        import torch
        from qwen_tts import Qwen3TTSModel
        source = str(self.model_path) if (self.model_path is not None and self.model_path.is_dir()) else self.model_name
        kwargs = {
            "device_map": "cuda:0",
            "dtype": torch.bfloat16,
        }
        if source == self.model_name:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            kwargs["cache_dir"] = str(self.cache_dir)
        self._engine = Qwen3TTSModel.from_pretrained(source, **kwargs)
        return self._engine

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
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._engine = None
            try:
                import torch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except ImportError:
                pass
        finally:
            self.slot.release()

    def synthesize(self, text: str, *, persona: str = "jarvis", language: str = "es", speed: float | None = None) -> bytes:
        if not self.available():
            raise VoiceError("Qwen3-TTS is unavailable on the paired computer.", 503)
        if not isinstance(text, str) or "\x00" in text:
            raise VoiceError("Invalid speech text.", 400)
        cleaned = clean_for_speech(text)
        if not cleaned:
            raise VoiceError("No readable text provided.", 400)
        if language not in QWEN3_LANG:
            raise VoiceError("Unsupported speech language.", 400)
        acquired = self.slot.acquire(blocking=False) if self.acquire_timeout <= 0 else self.slot.acquire(timeout=self.acquire_timeout)
        if not acquired:
            raise VoiceError("The computer is synthesizing another reply. Try again shortly.", 429)
        try:
            engine = self._ensure_loaded()
            instruct = self.style_for(persona, language)
            if hasattr(engine, "generate_voice_design"):
                wavs, sample_rate = engine.generate_voice_design(
                    text=cleaned,
                    language=QWEN3_LANG[language],
                    instruct=instruct,
                )
            else:
                wavs, sample_rate = engine.generate_custom_voice(
                    text=cleaned,
                    language=QWEN3_LANG[language],
                    instruct=instruct,
                )
            samples = wavs[0] if isinstance(wavs, (list, tuple)) else wavs
            self._schedule_unload()
            return encode_wav(samples, sample_rate)
        except VoiceError:
            raise
        except Exception as error:
            logging.getLogger(__name__).warning("M.A.T.T. Qwen3-TTS error (%s)", type(error).__name__)
            raise VoiceError("The computer could not synthesize speech.", 503) from None
        finally:
            self.slot.release()


class PiperTTS:
    """Lite CPU-only ONNX synthesizer with dedicated es_ES and en_US voices (0 VRAM)."""

    def __init__(self, directory: Path, *, voices=None, idle_unload_seconds=300,
                 acquire_timeout=10.0, loader=None):
        self.directory = directory
        self.voices = voices or DEFAULT_PIPER_VOICES
        self.idle_unload_seconds = max(0, int(idle_unload_seconds))
        self.acquire_timeout = max(0.0, float(acquire_timeout))
        self._loader = loader
        self._loaded = {}
        self._timer = None
        self.slot = Lock()

    def _model_path(self, language: str) -> Path:
        filename = self.voices.get(language) or DEFAULT_PIPER_VOICES.get(language, DEFAULT_PIPER_VOICES["en"])
        return self.directory / filename

    def available(self) -> bool:
        if self._loader is not None:
            return True
        if not any(self._model_path(lang).is_file() for lang in ("es", "en")):
            return False
        try:
            import piper  # noqa: F401
            return True
        except ImportError:
            return False

    def info(self) -> dict:
        return {
            "available": self.available(),
            "engine": "piper" if self.available() else "none",
            "model": ", ".join(sorted(self.voices.values())) if self.available() else None,
            "device": "cpu" if self.available() else None,
        }

    def _ensure_voice(self, language: str):
        if language in self._loaded:
            return self._loaded[language]
        model_file = self._model_path(language)
        if self._loader is not None:
            voice = self._loader(model_file)
            self._loaded[language] = voice
            return voice
        if not model_file.is_file():
            raise VoiceError(f"Piper model missing for {language}.", 503)
        from piper.voice import PiperVoice
        voice = PiperVoice.load(str(model_file))
        self._loaded[language] = voice
        return voice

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
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._loaded.clear()
            gc.collect()
        finally:
            self.slot.release()

    def synthesize(self, text: str, *, persona: str = "jarvis", language: str = "es", speed: float | None = None) -> bytes:
        if not self.available():
            raise VoiceError("Piper TTS is unavailable on the paired computer.", 503)
        if not isinstance(text, str) or "\x00" in text:
            raise VoiceError("Invalid speech text.", 400)
        cleaned = clean_for_speech(text)
        if not cleaned:
            raise VoiceError("No readable text provided.", 400)
        if language not in ("es", "en"):
            raise VoiceError("Unsupported speech language.", 400)
        acquired = self.slot.acquire(blocking=False) if self.acquire_timeout <= 0 else self.slot.acquire(timeout=self.acquire_timeout)
        if not acquired:
            raise VoiceError("The computer is synthesizing another reply. Try again shortly.", 429)
        try:
            voice = self._ensure_voice(language)
            buffer = io.BytesIO()
            with wave.open(buffer, "wb") as wav:
                voice.synthesize_wav(cleaned, wav)
            self._schedule_unload()
            return buffer.getvalue()
        except VoiceError:
            raise
        except Exception:
            raise VoiceError("The computer could not synthesize speech.", 503) from None
        finally:
            self.slot.release()


class AutoTTS:
    """Selects the preferred available local TTS backend (Qwen3-TTS -> Kokoro-82M -> Piper)."""

    def __init__(self, *, qwen3=None, kokoro=None, piper=None, backend="auto"):
        self.engines = {"qwen3": qwen3, "kokoro": kokoro, "piper": piper}
        self.backend = backend

    def _active(self):
        if self.backend == "none":
            return None
        if self.backend in self.engines:
            engine = self.engines[self.backend]
            return engine if engine and engine.available() else None
        for key in ("qwen3", "kokoro", "piper"):
            engine = self.engines.get(key)
            if engine and engine.available():
                return engine
        return None

    def available(self) -> bool:
        return self._active() is not None

    def info(self) -> dict:
        engine = self._active()
        if engine is not None:
            return engine.info()
        return {"available": False, "engine": "none", "model": None, "device": None}

    def synthesize(self, text: str, *, persona: str = "jarvis", language: str = "es", speed: float | None = None) -> bytes:
        engine = self._active()
        if engine is None:
            raise VoiceError("No local text-to-speech engine is installed on the paired computer.", 503)
        return engine.synthesize(text, persona=persona, language=language, speed=speed)

    def warm(self) -> bool:
        engine = self._active()
        if engine is not None and callable(getattr(engine, "warm", None)):
            return bool(engine.warm())
        return False

    def unload(self):
        for engine in self.engines.values():
            if engine is not None and callable(getattr(engine, "unload", None)):
                engine.unload()
