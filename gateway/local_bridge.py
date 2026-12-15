"""Safe localhost bridge from M.A.T.T. (WSL) to Tony AI local + Hermes (Windows 127.0.0.1:19866).

Never calls /pausa or /reintentar, never logs ephemeral x-local tokens, and never opens LAN ports.
Supports Tony AI v2 profiles (fast/smart/quality/deep/max), list & dict plans, live events/tok/s,
job cancellation (/cancelar/{j}), VRAM release (/liberar), and multipart file attachments.
"""
from dataclasses import dataclass
import json
import mimetypes
from pathlib import Path
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import uuid


SAFE_MEDIA_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
SAFE_JOB_ID = re.compile(r"^[A-Za-z0-9_-]{6,80}$")
_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
VALID_MODES = {
    "auto", "rapido", "mini", "qwen", "arq", "codigo", "gemma",
    "imagen", "editar", "video", "ltx", "hablar", "musica", "hyperframes", "deepseek",
}
VALID_PROFILES = ("fast", "smart", "quality", "deep", "max")
ALLOWED_ATTACH_EXTS = frozenset({
    ".pdf", ".docx", ".xlsx", ".zip", ".txt", ".md", ".csv", ".json",
    ".png", ".jpg", ".jpeg", ".webp",
    ".mp3", ".wav", ".m4a", ".mp4", ".ogg", ".flac", ".webm",
})
MAX_ATTACH_BYTES = 25 * 1024 * 1024


class LocalBridgeError(RuntimeError):
    pass


@dataclass(frozen=True)
class LocalReply:
    answer: str
    model: str
    media: tuple[str, ...] = ()
    plan: tuple[str, ...] = ()
    reason: str = ""
    speed: float | None = None
    elapsed: float | None = None
    checks: tuple[str, ...] = ()
    profile: str = "smart"
    audit: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    incomplete: bool = False
    skill_name: str = ""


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


def _extract_plan_steps(raw_plan) -> tuple[str, ...]:
    if isinstance(raw_plan, list):
        return tuple(str(p) for p in raw_plan if p)
    if isinstance(raw_plan, dict) and isinstance(raw_plan.get("pasos"), list):
        return tuple(str(p) for p in raw_plan["pasos"] if p)
    return ()


def _sanitize_attachment_name(name: str) -> str:
    base = Path(str(name or "archivo.bin")).name
    ext = Path(base).suffix.lower()
    if ext not in ALLOWED_ATTACH_EXTS:
        raise LocalBridgeError(f"Unsupported attachment type: {ext or 'none'}")
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", Path(base).stem)[:80] or "archivo"
    return stem + ext


def _build_multipart_body(fields: dict[str, str], *, file_bytes: bytes | None = None,
                          file_name: str | None = None) -> tuple[bytes, str]:
    boundary = f"----MattLocalBridge{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    if file_bytes is not None and file_name:
        safe_name = _sanitize_attachment_name(file_name)
        ctype = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
        chunks.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n".encode("utf-8")
        )
        chunks.append(file_bytes)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class LocalAIBridge:
    """Talks to Tony AI local (app.py + Hermes coordinator) over localhost or WSL curl.exe relay."""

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
                raise LocalBridgeError("Tony AI local is unreachable on Windows localhost.") from error
            if proc.returncode != 0:
                raise LocalBridgeError("Tony AI local did not respond.")
            return proc.stdout
        try:
            with _NO_PROXY_OPENER.open(url, timeout=timeout) as response:
                return response.read()
        except (OSError, urllib.error.URLError) as error:
            raise LocalBridgeError("Tony AI local is unreachable.") from error

    def _http_post_bytes(self, path: str, payload: bytes, *, content_type: str | None = None,
                         token: str, timeout: float = 15.0) -> bytes:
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
            if content_type:
                cmd += ["-H", f"Content-Type: {content_type}", "--data-binary", "@-"]
            cmd.append(url)
            try:
                proc = subprocess.run(
                    cmd,
                    input=payload if content_type else None,
                    capture_output=True,
                    timeout=timeout + 5.0,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                raise LocalBridgeError("Could not send request to Tony AI local.") from error
            if proc.returncode != 0:
                raise LocalBridgeError("Tony AI local rejected the request.")
            return proc.stdout

        headers = {"x-local": token}
        if content_type:
            headers["Content-Type"] = content_type
        request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        try:
            with _NO_PROXY_OPENER.open(request, timeout=timeout) as response:
                return response.read()
        except (OSError, urllib.error.URLError) as error:
            raise LocalBridgeError("Could not reach Tony AI local.") from error

    def _http_post_form(self, path: str, fields: dict[str, str], *, token: str,
                        timeout: float = 15.0, file_bytes: bytes | None = None,
                        file_name: str | None = None) -> bytes:
        payload, content_type = _build_multipart_body(fields, file_bytes=file_bytes, file_name=file_name)
        return self._http_post_bytes(path, payload, content_type=content_type, token=token, timeout=timeout)

    def _fetch_token(self) -> str:
        html_bytes = self._http_get("/", timeout=3.0)
        html_text = html_bytes.decode("utf-8", errors="ignore")
        match = re.search(r"token='([a-f0-9]{16,128})'", html_text)
        if not match:
            raise LocalBridgeError("Could not acquire local session token from Tony AI local.")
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
            if isinstance(entry.get("context"), int):
                item["context"] = entry["context"]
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
            "active_model": str(data.get("active") or ""),
            "ready_count": ready_count,
            "total_count": len(models),
            "deepseek": deepseek_summary,
            "models": models,
        }

    def is_busy(self) -> bool:
        if not self.configured():
            return False
        return bool(self.status().get("busy"))

    def release_memory(self) -> dict:
        """Ask Tony AI (POST /liberar) to unload idle GPU/RAM models cleanly for Sierra Chart VRAM."""
        if not self.configured():
            return {"ok": False, "reason": "not_configured"}
        try:
            token = self._fetch_token()
            self._http_post_bytes("/liberar", b"", content_type=None, token=token, timeout=5.0)
            return {"ok": True}
        except LocalBridgeError as error:
            return {"ok": False, "reason": str(error)}

    def cancel_job(self, job_id: str) -> bool:
        """Cancel a running Tony AI job via POST /cancelar/{job_id}."""
        if not self.configured() or not SAFE_JOB_ID.fullmatch(str(job_id or "")):
            return False
        try:
            token = self._fetch_token()
            self._http_post_bytes(f"/cancelar/{job_id}", b"", content_type=None, token=token, timeout=5.0)
            return True
        except LocalBridgeError:
            return False

    def run_chat(self, prompt: str, *, chat_id: str, mode: str = "auto", profile: str = "smart",
                 project: str = "", project_name: str = "", skill: str = "",
                 file_path: Path | None = None, file_bytes: bytes | None = None,
                 file_name: str | None = None, on_progress=None, on_job_id=None,
                 cancel_event=None, poll_interval: float = 1.0, timeout: float = 600.0) -> LocalReply:
        clean_mode = (mode or "auto").strip().lower()
        if clean_mode not in VALID_MODES:
            raise LocalBridgeError(f"Unsupported local mode: {clean_mode}")
        clean_profile = (profile or "smart").strip().lower()
        if clean_profile not in VALID_PROFILES:
            clean_profile = "smart"
        clean_prompt = (prompt or "").strip()

        raw_file = file_bytes
        attach_name = file_name
        if file_path is not None:
            path_obj = Path(file_path)
            if not path_obj.is_file():
                raise LocalBridgeError("Attachment file does not exist.")
            size = path_obj.stat().st_size
            if size <= 0 or size > MAX_ATTACH_BYTES:
                raise LocalBridgeError("Attachment must be between 1 byte and 25 MB.")
            raw_file = path_obj.read_bytes()
            attach_name = attach_name or path_obj.name
        elif raw_file is not None:
            if not raw_file or len(raw_file) > MAX_ATTACH_BYTES:
                raise LocalBridgeError("Attachment must be between 1 byte and 25 MB.")
            if not attach_name:
                raise LocalBridgeError("Attachment filename is required.")

        if not clean_prompt and raw_file is None:
            raise LocalBridgeError("Empty prompt.")

        token = self._fetch_token()
        if callable(on_progress):
            on_progress("Connecting to Tony AI local & Hermes…")

        fields = {
            "chat": chat_id,
            "mode": clean_mode,
            "prompt": clean_prompt,
            "profile": clean_profile,
        }
        if project:
            fields["project"] = str(project)[:100]
        if project_name:
            fields["projectName"] = str(project_name)[:100]
        if skill:
            fields["skill"] = str(skill)[:100]

        raw_job = self._http_post_form(
            "/chat",
            fields,
            token=token,
            timeout=30.0 if raw_file else 15.0,
            file_bytes=raw_file,
            file_name=attach_name,
        )
        job_id = json.loads(raw_job.decode("utf-8", errors="replace"))
        if not isinstance(job_id, str) or not SAFE_JOB_ID.fullmatch(job_id):
            raise LocalBridgeError("Unexpected job id from Tony AI local.")
        if callable(on_job_id):
            on_job_id(job_id)

        deadline = time.monotonic() + timeout
        last_step = None
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                self.cancel_job(job_id)
                raise LocalBridgeError("Local task cancelled.")
            raw_state = self._http_get(f"/tarea/{job_id}", timeout=5.0)
            state = json.loads(raw_state.decode("utf-8", errors="replace"))
            if not isinstance(state, dict):
                raise LocalBridgeError("Unexpected task payload from Tony AI local.")

            plan_steps = _extract_plan_steps(state.get("plan"))
            status_text = state.get("status") or state.get("step")
            events = state.get("events") if isinstance(state.get("events"), list) else []
            latest_event = str(events[-1][1]) if events and isinstance(events[-1], list) and len(events[-1]) >= 2 else ""
            step = status_text or latest_event
            if plan_steps and (not step or step in ("Listo", "Esperando turno")):
                step = "Hermes: " + " → ".join(plan_steps)
            elif plan_steps and step and "Hermes:" not in step and not state.get("finished"):
                step = f"{step} ({' → '.join(plan_steps)})"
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
                checks_raw = state.get("checks")
                checks = tuple(str(c) for c in checks_raw) if isinstance(checks_raw, list) else ()
                audit_raw = state.get("audit")
                audit = tuple(str(a) for a in audit_raw) if isinstance(audit_raw, list) else ()
                warnings_raw = state.get("warnings")
                warnings = tuple(str(w) for w in warnings_raw) if isinstance(warnings_raw, list) else ()
                incomplete = bool(state.get("incomplete")) or state.get("status") == "Resultado parcial"
                skill_name = str(state.get("skill_name") or "")
                speed = state.get("speed")
                elapsed = state.get("elapsed")
                return LocalReply(
                    answer=str(state.get("answer") or "").strip(),
                    model=str(state.get("model") or clean_mode),
                    media=tuple(media),
                    plan=plan_steps,
                    reason=str(state.get("reason") or ""),
                    speed=round(float(speed), 1) if isinstance(speed, (int, float)) else None,
                    elapsed=round(float(elapsed), 1) if isinstance(elapsed, (int, float)) else None,
                    checks=checks,
                    profile=str(state.get("profile") or clean_profile),
                    audit=audit,
                    warnings=warnings,
                    incomplete=incomplete,
                    skill_name=skill_name,
                )
            time.sleep(poll_interval)
        self.cancel_job(job_id)
        raise LocalBridgeError("Tony AI local timed out while completing the task.")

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
