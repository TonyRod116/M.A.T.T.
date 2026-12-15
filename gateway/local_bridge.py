"""Safe localhost bridge from M.A.T.T. (WSL) to Tony IA local + Hermes (Windows 127.0.0.1:19866).

Never calls /pausa or /reintentar, never logs ephemeral x-local tokens, and never opens LAN ports.
"""
from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid


SAFE_MEDIA_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
VALID_MODES = {
    "auto", "rapido", "mini", "qwen", "arq", "codigo", "gemma",
    "imagen", "editar", "video", "ltx", "hablar", "musica", "hyperframes", "deepseek",
}


class LocalBridgeError(RuntimeError):
    pass


@dataclass(frozen=True)
class LocalReply:
    answer: str
    model: str
    media: tuple[str, ...] = ()
    plan: dict | None = None


def _is_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        return False


def _find_windows_curl() -> str | None:
    found = shutil.which("curl.exe")
    if found:
        return found
    candidate = Path("/mnt/c/Windows/System32/curl.exe")
    return str(candidate) if candidate.is_file() else None


class LocalAIBridge:
    """Talks to Tony IA local (app.py + Hermes coordinador) over localhost or WSL curl.exe relay."""

    def __init__(self, base_url: str | None = None, *, via_windows: bool | None = None,
                 curl_binary: str | None = None, results_dir: Path | None = None):
        self.base_url = (base_url or "").rstrip("/")
        if via_windows is None:
            self.via_windows = bool(self.base_url) and _is_wsl() and _find_windows_curl() is not None
        else:
            self.via_windows = bool(via_windows)
        self.curl_binary = curl_binary or (_find_windows_curl() if self.via_windows else None)
        self.results_dir = results_dir

    def configured(self) -> bool:
        return bool(self.base_url)

    def _http_get(self, path: str, *, timeout: float = 3.0) -> bytes:
        if not self.base_url:
            raise LocalBridgeError("Local AI bridge is not configured.")
        url = f"{self.base_url}{path}"
        if self.via_windows:
            binary = self.curl_binary or _find_windows_curl()
            if not binary:
                raise LocalBridgeError("Windows curl.exe relay is unavailable.")
            try:
                proc = subprocess.run(
                    [binary, "--noproxy", "*", "-sS", "--fail", "--max-time", str(max(1, int(timeout))), url],
                    capture_output=True,
                    timeout=timeout + 2.0,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                raise LocalBridgeError("Tony IA local is unreachable on Windows localhost.") from error
            if proc.returncode != 0:
                raise LocalBridgeError("Tony IA local did not respond.")
            return proc.stdout
        try:
            with _NO_PROXY_OPENER.open(url, timeout=timeout) as response:
                return response.read()
        except (OSError, urllib.error.URLError) as error:
            raise LocalBridgeError("Tony IA local is unreachable.") from error

    def _http_post_form(self, path: str, fields: dict[str, str], *, token: str, timeout: float = 15.0) -> bytes:
        if not self.base_url:
            raise LocalBridgeError("Local AI bridge is not configured.")
        url = f"{self.base_url}{path}"
        if self.via_windows:
            binary = self.curl_binary or _find_windows_curl()
            if not binary:
                raise LocalBridgeError("Windows curl.exe relay is unavailable.")
            cmd = [
                binary, "--noproxy", "*", "-sS", "--fail", "--max-time", str(max(2, int(timeout))),
                "-X", "POST",
                "-H", f"x-local: {token}",
            ]
            for key, value in fields.items():
                cmd += ["--form-string", f"{key}={value}"]
            cmd.append(url)
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=timeout + 3.0, check=False)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise LocalBridgeError("Could not send request to Tony IA local.") from error
            if proc.returncode != 0:
                raise LocalBridgeError("Tony IA local rejected the request.")
            return proc.stdout

        boundary = f"----MattLocalBridge{uuid.uuid4().hex}"
        chunks = []
        for key, value in fields.items():
            chunks.append(
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
                f"{value}\r\n"
            )
        chunks.append(f"--{boundary}--\r\n")
        payload = "".join(chunks).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "x-local": token,
            },
            method="POST",
        )
        try:
            with _NO_PROXY_OPENER.open(request, timeout=timeout) as response:
                return response.read()
        except (OSError, urllib.error.URLError) as error:
            raise LocalBridgeError("Could not reach Tony IA local.") from error

    def _fetch_token(self) -> str:
        html_bytes = self._http_get("/", timeout=3.0)
        html_text = html_bytes.decode("utf-8", errors="ignore")
        match = re.search(r"token='([a-f0-9]{16,128})'", html_text)
        if not match:
            raise LocalBridgeError("Could not acquire local session token from Tony IA local.")
        return match.group(1)

    def status(self) -> dict:
        if not self.configured():
            return {"configured": False, "available": False, "hermes": False, "busy": False, "models": {}}
        try:
            raw = self._http_get("/estado", timeout=3.0)
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except (LocalBridgeError, ValueError):
            return {
                "configured": True,
                "available": False,
                "hermes": False,
                "busy": False,
                "models": {},
                "ready_count": 0,
                "total_count": 0,
            }
        models_raw = data.get("models") if isinstance(data.get("models"), dict) else {}
        models = {}
        ready_count = 0
        deepseek_summary = None
        for key, entry in models_raw.items():
            if not isinstance(entry, dict):
                continue
            is_ready = bool(entry.get("ready"))
            if is_ready:
                ready_count += 1
            item = {
                "key": key,
                "name": str(entry.get("name") or key),
                "ready": is_ready,
                "state": str(entry.get("state") or ""),
                "test": str(entry.get("test") or ""),
            }
            done = entry.get("done")
            total = entry.get("total")
            if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total > 0 and not is_ready:
                pct = round(min(100.0, max(0.0, 100.0 * done / total)), 1)
                item["progress_pct"] = pct
                item["done_gb"] = round(done / 1e9, 2)
                item["total_gb"] = round(total / 1e9, 2)
                if key == "deepseek":
                    deepseek_summary = {
                        "state": item["state"],
                        "progress_pct": pct,
                        "done_gb": item["done_gb"],
                        "total_gb": item["total_gb"],
                        "remaining_gb": round(max(0.0, total - done) / 1e9, 2),
                    }
            models[key] = item
        return {
            "configured": True,
            "available": True,
            "url": self.base_url,
            "hermes": bool(data.get("hermes")),
            "busy": bool(data.get("busy")),
            "ready_count": ready_count,
            "total_count": len(models),
            "deepseek": deepseek_summary,
            "models": models,
        }

    def is_busy(self) -> bool:
        if not self.configured():
            return False
        return bool(self.status().get("busy"))

    def run_chat(self, prompt: str, *, chat_id: str, mode: str = "auto",
                 on_progress=None, poll_interval: float = 1.0, timeout: float = 300.0) -> LocalReply:
        clean_mode = (mode or "auto").strip().lower()
        if clean_mode not in VALID_MODES:
            raise LocalBridgeError(f"Unsupported local mode: {clean_mode}")
        clean_prompt = (prompt or "").strip()
        if not clean_prompt:
            raise LocalBridgeError("Empty prompt.")
        token = self._fetch_token()
        if callable(on_progress):
            on_progress("Connecting to Tony IA local & Hermes…")
        raw_job = self._http_post_form(
            "/chat",
            {"chat": chat_id, "mode": clean_mode, "prompt": clean_prompt},
            token=token,
            timeout=15.0,
        )
        job_id = json.loads(raw_job.decode("utf-8", errors="replace"))
        if not isinstance(job_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{6,80}", job_id):
            raise LocalBridgeError("Unexpected job id from Tony IA local.")

        deadline = time.monotonic() + timeout
        last_step = None
        while time.monotonic() < deadline:
            raw_state = self._http_get(f"/tarea/{job_id}", timeout=5.0)
            state = json.loads(raw_state.decode("utf-8", errors="replace"))
            if not isinstance(state, dict):
                raise LocalBridgeError("Unexpected task payload from Tony IA local.")
            step = state.get("status") or state.get("step")
            plan = state.get("plan") if isinstance(state.get("plan"), dict) else None
            if plan and not step and isinstance(plan.get("pasos"), list):
                step = "Hermes: " + " → ".join(str(p) for p in plan["pasos"])
            if step and step != last_step and callable(on_progress):
                last_step = step
                on_progress(str(step)[:140])
            if state.get("finished"):
                if state.get("error"):
                    raise LocalBridgeError(str(state["error"]))
                media_raw = state.get("media")
                media: list[str] = []
                if isinstance(media_raw, str) and SAFE_MEDIA_NAME.fullmatch(media_raw):
                    media.append(media_raw)
                elif isinstance(media_raw, list):
                    for item in media_raw:
                        if isinstance(item, str) and SAFE_MEDIA_NAME.fullmatch(item):
                            media.append(item)
                return LocalReply(
                    answer=str(state.get("answer") or "").strip(),
                    model=str(state.get("model") or clean_mode),
                    media=tuple(media),
                    plan=plan,
                )
            time.sleep(poll_interval)
        raise LocalBridgeError("Tony IA local timed out while completing the task.")

    def recent_results(self, limit: int = 12) -> list[dict]:
        """List recent generated media outputs from the configured local results directory safely."""
        if self.results_dir is None or not self.results_dir.is_dir():
            return []
        entries = []
        try:
            for item in self.results_dir.iterdir():
                if not item.is_file() or not SAFE_MEDIA_NAME.fullmatch(item.name):
                    continue
                stat = item.stat()
                entries.append({
                    "name": item.name,
                    "ext": item.suffix.lower().lstrip("."),
                    "size_bytes": stat.st_size,
                    "updated": int(stat.st_mtime),
                })
        except OSError:
            return []
        entries.sort(key=lambda row: row["updated"], reverse=True)
        return entries[:limit]
