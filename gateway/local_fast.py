"""Capa 1 — Instant M.A.T.T. local CPU model (Qwen3 0.6B, 0 MB VRAM, ~200–400ms warm).

Handles instant spoken backchannel replies, short voice summaries, and optional fast routing
suggestions without touching GPU VRAM (safe alongside Sierra Chart and ComfyUI) and without
spending cloud subscription tokens.
"""
import atexit
import json
import logging
from pathlib import Path
import re
import shutil
import socket
import subprocess
from threading import Lock, Thread, Timer
import time
import urllib.error
import urllib.request


logger = logging.getLogger("matt.local_fast")
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

THINK_RE = re.compile(r"<think>[\s\S]*?</think>\s*", re.IGNORECASE)


def _strip_thinking(text: str) -> str:
    cleaned = THINK_RE.sub("", text or "")
    if "<think>" in cleaned:
        cleaned = cleaned.split("<think>", 1)[0]
    return " ".join(cleaned.strip().split())


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _find_windows_curl() -> str | None:
    found = shutil.which("curl.exe")
    if found:
        return found
    candidate = Path("/mnt/c/Windows/System32/curl.exe")
    return str(candidate) if candidate.is_file() else None


def _to_server_path(path: Path, is_windows_exe: bool) -> str:
    text = str(path)
    if is_windows_exe and text.startswith("/mnt/") and len(text) > 7 and text[6] == "/":
        drive = text[5].upper()
        rest = text[7:].replace("/", "\\")
        return f"{drive}:\\{rest}"
    return text


def deterministic_backchannel(text: str, *, persona: str = "jarvis", language: str = "es",
                              action_hint: str | None = None) -> str:
    """Zero-latency (<1ms) warm fallback used if Capa 1 is cold or disabled."""
    spaces = {"jarvis": "M.A.T.T.", "roberto": "BuildApp", "trading": "Trading", "rato": "RaS"}
    space = spaces.get(persona, "M.A.T.T.")
    if language == "en":
        if action_hint == "search":
            return f"On it, Tony. Checking {space} now."
        if action_hint == "local":
            return "Running that locally on your PC, Tony."
        if action_hint == "antigravity":
            return "Routing that to Antigravity now, Tony."
        return "Copy that, Tony. Working on it now."
    if action_hint == "search":
        return f"Enseguida Tony, busco ese hilo en {space}."
    if action_hint == "local":
        return "Marchando en local en tu PC, Tony."
    if action_hint == "antigravity":
        return "Se lo paso ahora mismo a Antigravity, Tony."
    return "Recibido Tony, me pongo con ello ahora mismo."


class LocalFastLLM:
    """Resident CPU-only llama-server for Qwen3-0.6B (0 MiB VRAM, ~600 MiB RAM, idle auto-unload)."""

    def __init__(self, model_path: Path | None = None, server_binary: Path | None = None, *,
                 enabled: bool = True, threads: int = 8, ctx_size: int = 2048,
                 idle_unload_seconds: int = 600, responder=None):
        self.model_path = model_path
        self.server_binary = server_binary
        self.enabled = bool(enabled)
        self.threads = max(2, min(16, int(threads)))
        self.ctx_size = max(512, min(4096, int(ctx_size)))
        self.idle_unload_seconds = max(0, int(idle_unload_seconds))
        self._responder = responder
        self._lock = Lock()
        self._proc = None
        self._port = None
        self._warming = False
        self._timer = None
        self._last_latency_ms = None
        atexit.register(self.unload)

    def available(self) -> bool:
        if not self.enabled:
            return False
        if self._responder is not None:
            return True
        return bool(
            self.model_path is not None
            and self.server_binary is not None
            and self.model_path.is_file()
            and self.server_binary.is_file()
        )

    def is_warm(self) -> bool:
        if self._responder is not None:
            return True
        with self._lock:
            return self._proc is not None and self._proc.poll() is None and self._port is not None

    def info(self) -> dict:
        return {
            "available": self.available(),
            "enabled": self.enabled,
            "warm": self.is_warm(),
            "warming": self._warming,
            "device": "cpu",
            "vram_mb": 0,
            "model": self.model_path.name if self.model_path else ("mock" if self._responder else None),
            "last_latency_ms": self._last_latency_ms,
        }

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
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            proc, self._proc, self._port = self._proc, None, None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                except OSError:
                    pass

    def _is_windows_exe(self) -> bool:
        return self.server_binary is not None and self.server_binary.name.lower().endswith(".exe")

    def _http_get_ok(self, port: int) -> bool:
        url = f"http://127.0.0.1:{port}/health"
        if self._is_windows_exe():
            binary = _find_windows_curl()
            if not binary:
                return False
            try:
                proc = subprocess.run([binary, "--noproxy", "*", "-sf", "--max-time", "1", url], capture_output=True, timeout=2.0, check=False)
                return proc.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                return False
        try:
            with _NO_PROXY_OPENER.open(url, timeout=0.6) as response:
                return response.status == 200
        except (OSError, urllib.error.URLError):
            return False

    def _http_post_json(self, port: int, payload: bytes, timeout: float) -> dict | None:
        url = f"http://127.0.0.1:{port}/v1/chat/completions"
        if self._is_windows_exe():
            binary = _find_windows_curl()
            if not binary:
                return None
            try:
                proc = subprocess.run(
                    [binary, "--noproxy", "*", "-sS", "--fail", "--max-time", str(max(2, int(timeout))),
                     "-H", "Content-Type: application/json", "--data-binary", "@-", url],
                    input=payload,
                    capture_output=True,
                    timeout=timeout + 2.0,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                return None
            if proc.returncode != 0:
                return None
            try:
                return json.loads(proc.stdout.decode("utf-8", errors="replace"))
            except ValueError:
                return None
        request = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with _NO_PROXY_OPENER.open(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8", errors="replace"))
        except (OSError, urllib.error.URLError, ValueError):
            return None

    def _ensure_started(self, wait_seconds: float = 12.0) -> int | None:
        if not self.available() or self._responder is not None:
            return None
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._port is not None:
                return self._port
            port = _free_port()
            is_win = self._is_windows_exe()
            cmd = [
                str(self.server_binary),
                "-m", _to_server_path(self.model_path, is_win),
                "-ngl", "0",
                "-c", str(self.ctx_size),
                "-t", str(self.threads),
                "--host", "127.0.0.1",
                "--port", str(port),
                "--no-webui",
                "--reasoning-budget", "0",
            ]
            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(self.server_binary.parent),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError as error:
                logger.warning("Capa 1 llama-server launch failed: %s", error)
                return None
            self._proc = proc
            self._port = port

        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                self.unload()
                return None
            if self._http_get_ok(port):
                self._schedule_unload()
                return port
            time.sleep(0.15)
        self.unload()
        return None

    def warm(self) -> bool:
        if not self.available() or self.is_warm() or self._warming:
            return False
        self._warming = True

        def _runner():
            try:
                self._ensure_started(wait_seconds=15.0)
            finally:
                self._warming = False

        Thread(target=_runner, daemon=True, name="matt-capa1-warm").start()
        return True

    def _chat(self, system_prompt: str, user_prompt: str, *, max_tokens: int = 48,
              temperature: float = 0.2, timeout: float = 3.5, require_warm: bool = False,
              json_mode: bool = False) -> str | None:
        if not self.available():
            return None
        started = time.monotonic()
        if self._responder is not None:
            raw = self._responder(system_prompt, user_prompt, max_tokens)
            self._last_latency_ms = round((time.monotonic() - started) * 1000)
            return _strip_thinking(str(raw)) if raw else None
        if require_warm and not self.is_warm():
            self.warm()
            return None
        port = self._ensure_started(wait_seconds=max(4.0, timeout))
        if port is None:
            return None
        body = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt + " /no_think"},
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        payload = json.dumps(body).encode("utf-8")
        data = self._http_post_json(port, payload, timeout=timeout)
        if not isinstance(data, dict):
            return None
        self._schedule_unload()
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return None
        content = (choices[0].get("message") or {}).get("content", "")
        cleaned = _strip_thinking(content)
        self._last_latency_ms = round((time.monotonic() - started) * 1000)
        return cleaned or None

    def backchannel(self, text: str, *, persona: str = "jarvis", language: str = "es",
                    action_hint: str | None = None) -> dict:
        """Ultra-fast natural spoken acknowledgement while heavier search/routing runs."""
        fallback = deterministic_backchannel(text, persona=persona, language=language, action_hint=action_hint)
        if not self.available():
            return {"text": fallback, "source": "deterministic", "latency_ms": 0}
        spaces = {"jarvis": "M.A.T.T.", "roberto": "BuildApp", "trading": "Trading", "rato": "RaS"}
        space = spaces.get(persona, "M.A.T.T.")
        if language == "en":
            system = (
                f"You are M.A.T.T., Tony's personal system assistant (workspace: {space}). Reply with ONE short statement (max 12 words) "
                "confirming you are looking into Tony's request right now. Never ask a question and never repeat the prompt verbatim.\n"
                "Example user: Check login tests -> Example reply: On it, Tony. Checking the login tests now."
            )
        else:
            system = (
                f"Eres M.A.T.T., el asistente personal de Tony (espacio: {space}). Responde con UNA sola afirmación breve (máximo 12 palabras) "
                "en español de España diciendo que ya te pones a buscarlo o comprobarlo. Nunca hagas preguntas ni repitas la pregunta.\n"
                "Ejemplo usuario: ¿Cómo van los tests de login? -> Ejemplo respuesta: Enseguida Tony, compruebo los tests de login ahora mismo."
            )
        started = time.monotonic()
        reply = self._chat(system, text[:240], max_tokens=24, temperature=0.25, timeout=1.4, require_warm=True)
        if reply and 6 <= len(reply) <= 140 and "?" not in reply and "¿" not in reply:
            return {"text": reply, "source": "capa1", "latency_ms": round((time.monotonic() - started) * 1000)}
        return {"text": fallback, "source": "deterministic", "latency_ms": round((time.monotonic() - started) * 1000)}

    def quick_reply(self, text: str, *, persona: str = "jarvis", language: str = "es",
                    manifest: str | None = None) -> dict | None:
        """Direct zero-quota answer for quick conversational questions, grounded in live system manifest."""
        if not self.available():
            return None
        lang_rule = "English" if language == "en" else "español de España"
        spaces = {"jarvis": "M.A.T.T.", "roberto": "BuildApp", "trading": "Trading", "rato": "RaS"}
        space = spaces.get(persona, "M.A.T.T.")
        context_block = f"\nEstado real del sistema M.A.T.T.:\n{manifest[:1400]}\n" if manifest else ""
        system = (
            f"Eres M.A.T.T. (espacio {space}), asistente personal de Tony. Responde en {lang_rule}, "
            "directo, claro y sin relleno (máximo 3 frases). Usa únicamente los datos reales del estado del sistema si te preguntan por modelos, cuotas o GPU; "
            "si necesitas leer código o archivos de un repositorio, dilo claramente sin inventar."
            + context_block
        )
        started = time.monotonic()
        reply = self._chat(system, text[:800], max_tokens=160, temperature=0.25, timeout=8.0, require_warm=False)
        if not reply:
            return None
        return {
            "text": reply,
            "model": self.model_path.name if self.model_path else "capa1",
            "latency_ms": round((time.monotonic() - started) * 1000),
            "vram_mb": 0,
        }

    def classify_intent(self, text: str, *, manifest: str, candidates: list[dict] | None = None,
                        memory_summary: str | None = None) -> dict | None:
        """Strict-JSON Level-1 intent classification on CPU (0 MiB VRAM, 0 cloud quota)."""
        if not self.available():
            return None
        cand_lines = []
        for idx, row in enumerate((candidates or [])[:5], 1):
            cand_lines.append(
                f"{idx}. {str(row.get('title') or '')[:70]} [{row.get('persona', '')}/{row.get('provider', '')}]"
            )
        cands_block = "\nHilos candidatos:\n" + "\n".join(cand_lines) if cand_lines else ""
        mem_block = f"\nContexto reciente del Visor:\n{memory_summary[:350]}" if memory_summary else ""
        system = (
            "Eres el clasificador de intenciones de M.A.T.T. Devuelve SOLO un objeto JSON válido con estas claves exactas:\n"
            '{"intent":"fast_answer|local_studio|resume_thread|open_or_new|system_action|clarify",'
            '"space":"jarvis|roberto|trading|rato|local|null",'
            '"local_mode":"auto|imagen|video|ltx|musica|hyperframes|qwen|codigo|gemma|null",'
            '"thread_index":0,"confidence":0.0}\n'
            "Reglas:\n"
            "- fast_answer: dudas generales, traducciones, definiciones, preguntas cortas que NO requieren leer archivos ni ejecutar código en un repo.\n"
            "- local_studio: crear imagen, vídeo, música, montaje HyperFrames o pedir explícitamente IA local/privada.\n"
            "- resume_thread: continuar un hilo candidato concreto (indica thread_index 1..5).\n"
            "- open_or_new: trabajar en código, tests, bugs, commits o abrir un espacio/repo.\n"
            "- system_action: cuotas, VRAM, GPU, DeepSeek, estado del sistema o abrir paneles.\n"
            "- clarify: solo si es imposible decidir.\n"
            f"Estado:\n{manifest[:1100]}{cands_block}{mem_block}"
        )
        raw = self._chat(
            system,
            text[:360],
            max_tokens=96,
            temperature=0.0,
            timeout=2.2,
            require_warm=True,
            json_mode=True,
        )
        if not raw:
            return None
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            parsed = json.loads(raw[start : end + 1])
        except ValueError:
            return None
        if not isinstance(parsed, dict):
            return None
        intent = str(parsed.get("intent") or "").strip().lower()
        if intent not in ("fast_answer", "local_studio", "resume_thread", "open_or_new", "system_action", "clarify"):
            return None
        space = parsed.get("space")
        if space not in ("jarvis", "roberto", "trading", "rato", "local"):
            space = None
        local_mode = parsed.get("local_mode")
        if local_mode not in ("auto", "imagen", "video", "ltx", "musica", "hyperframes", "qwen", "codigo", "gemma"):
            local_mode = None
        try:
            thread_index = int(parsed.get("thread_index") or 0)
        except (TypeError, ValueError):
            thread_index = 0
        try:
            confidence = max(0.0, min(1.0, float(parsed.get("confidence") or 0.0)))
        except (TypeError, ValueError):
            confidence = 0.0
        return {
            "intent": intent,
            "space": space,
            "local_mode": local_mode,
            "thread_index": thread_index,
            "confidence": confidence,
        }

    def summarize_for_voice(self, answer: str, *, language: str = "es") -> str | None:
        if not self.available() or len(answer) < 180:
            return None
        lang_rule = "English" if language == "en" else "español de España"
        system = (
            f"Resume esta respuesta técnica en 1 o 2 frases cortas habladas en {lang_rule} para Tony. "
            "Omite bloques de código, rutas largas y markdown. Máximo 30 palabras."
        )
        return self._chat(system, answer[:1800], max_tokens=60, temperature=0.15, timeout=3.0, require_warm=True)

    def suggest_thread(self, text: str, rows: list[dict]) -> int | None:
        """Rank a shortlist of candidate threads on CPU (never auto-executes, only suggests)."""
        if not self.available() or not rows or len(rows) > 8:
            return None
        listing = "\n".join(
            f"{idx + 1}. {row.get('title', '')[:80]} [{row.get('project') or row.get('persona', '')}]"
            for idx, row in enumerate(rows)
        )
        system = (
            "Elige el número (1..N) del hilo que mejor encaja con la petición del usuario, "
            "o responde 0 si hay duda. Responde SOLO con el dígito."
        )
        reply = self._chat(system, f"Petición: {text[:240]}\nHilos:\n{listing}",
                           max_tokens=4, temperature=0.0, timeout=2.5, require_warm=True)
        if not reply:
            return None
        match = re.search(r"\b(\d+)\b", reply)
        if not match:
            return None
        choice = int(match.group(1))
        return choice - 1 if 1 <= choice <= len(rows) else None
