"""Antigravity ACP client (`agy acp --stdio`) for M.A.T.T.

Follows the ACP JSON-RPC stdio contract verified on agy 1.5.31:
- Strips GEMINI_API_KEY / GOOGLE_API_KEY from child env so turns stay on the included Google subscription.
- Enforces --sandbox and read-only permission denial for MTM Trading (and by default unless explicitly authorized).
- Resumes existing native Antigravity session IDs via session/resume (with session/load fallback) and streams
  live tool/thought progress through on_progress.
"""
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
from threading import Thread
import time

from .codex import AgentUnavailable, Completion, UnconfirmedTurn


ANTIGRAVITY_MODELS = {
    "gemini-4-neon-xhigh",
    "gemini-4-neon-high",
    "gemini-4-neon",
    "gemini-4-carbon-medium",
    "gemini-4-carbon",
    "gemini-4-hydrogen",
}

READ_ONLY_TOOLS = {
    "read_file", "view_file", "list_dir", "find_by_name", "grep_search",
    "read", "glob", "grep", "ls", "search",
}


def find_agy_binary(configured: Path | None = None) -> str | None:
    if configured is not None and configured.is_file():
        return str(configured)
    home_bin = Path.home() / ".local/bin/agy"
    if home_bin.is_file():
        return str(home_bin)
    return shutil.which("agy")


def _sanitized_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI"):
        env.pop(key, None)
    return env


def _pick_permission_option(options: list[dict], *, allow: bool) -> str | None:
    if not isinstance(options, list):
        return None
    target_kinds = ("allow_once", "allow") if allow else ("reject_once", "reject", "deny")
    for kind in target_kinds:
        for opt in options:
            if isinstance(opt, dict) and str(opt.get("kind") or "").lower() == kind and opt.get("optionId"):
                return str(opt["optionId"])
    for opt in options:
        if not isinstance(opt, dict) or not opt.get("optionId"):
            continue
        label = str(opt.get("name") or opt.get("kind") or "").lower()
        if allow and ("allow" in label or "approve" in label):
            return str(opt["optionId"])
        if not allow and ("reject" in label or "deny" in label or "cancel" in label):
            return str(opt["optionId"])
    return None


def _is_read_only_permission(params: dict) -> bool:
    tool_call = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
    kind = str(tool_call.get("kind") or "").lower()
    if kind in ("read", "search", "fetch"):
        return True
    title = str(tool_call.get("title") or tool_call.get("name") or "").lower()
    return any(title == name or title.startswith(name + " ") for name in READ_ONLY_TOOLS)


def _extract_usage(payload: dict) -> tuple[int | None, int | None, int | None, int | None]:
    if not isinstance(payload, dict):
        return None, None, None, None
    meta = payload.get("_meta") if isinstance(payload.get("_meta"), dict) else {}
    usage = (
        payload.get("usage")
        or meta.get("usage")
        or (meta.get("antigravity") or {}).get("turnUsage")
        or {}
    )
    if not isinstance(usage, dict):
        return None, None, None, None
    inp = usage.get("inputTokens") if isinstance(usage.get("inputTokens"), int) else usage.get("input_tokens")
    out = usage.get("outputTokens") if isinstance(usage.get("outputTokens"), int) else usage.get("output_tokens")
    cached = usage.get("cachedInputTokens") if isinstance(usage.get("cachedInputTokens"), int) else usage.get("cached_input_tokens")
    total = usage.get("totalTokens") if isinstance(usage.get("totalTokens"), int) else usage.get("total_tokens")
    if total is None and isinstance(inp, int) and isinstance(out, int):
        total = inp + out
    return total, cached, inp, out


class AntigravityACP:
    """One-shot JSON-RPC stdio client for `agy acp` (supports cancellation via self.process)."""

    def __init__(self, binary: str, cwd: str, *, sandbox: bool = True, allow_edits: bool = False):
        self.binary = binary
        self.cwd = cwd
        self.sandbox = bool(sandbox)
        self.allow_edits = bool(allow_edits) and not self.sandbox
        self.process = None
        self._next_id = 0
        self._incoming = queue.Queue()
        self._reader_done = False

    def __enter__(self):
        cmd = [self.binary, "acp", "--stdio", "--process-per-session", "--disable-telemetry"]
        if self.sandbox:
            cmd.append("--sandbox")
        try:
            self.process = subprocess.Popen(
                cmd,
                cwd=self.cwd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env=_sanitized_env(),
            )
        except OSError as error:
            raise AgentUnavailable("Antigravity CLI (agy) could not start on the paired computer.") from error
        Thread(target=self._read_stdout, daemon=True, name="matt-agy-stdout").start()
        return self

    def __exit__(self, *_):
        proc = self.process
        self.process = None
        if proc is not None:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        proc.kill()
                        proc.wait(timeout=2)
                    except (OSError, subprocess.TimeoutExpired):
                        pass

    def _read_stdout(self):
        proc = self.process
        try:
            while proc is not None and proc.stdout is not None:
                line = proc.stdout.readline()
                if not line:
                    break
                text = line.strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    self._incoming.put(msg)
        finally:
            self._reader_done = True
            self._incoming.put(None)

    def _send(self, payload: dict):
        if self.process is None or self.process.stdin is None or self.process.poll() is not None:
            raise UnconfirmedTurn("Antigravity closed the connection unexpectedly.")
        try:
            self.process.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
        except OSError as error:
            raise UnconfirmedTurn("Could not deliver request to Antigravity.") from error

    def _handle_server_request(self, msg: dict, *, on_progress=None):
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        if method == "session/request_permission":
            allow = self.allow_edits or _is_read_only_permission(params)
            options = params.get("options") or []
            option_id = _pick_permission_option(options, allow=allow)
            if callable(on_progress) and not allow:
                on_progress("Blocked write permission (read-only mode)…")
            if option_id:
                result = {"outcome": {"outcome": "selected", "optionId": option_id}}
            else:
                result = {"outcome": {"outcome": "cancelled"}}
            self._send({"jsonrpc": "2.0", "id": req_id, "result": result})
            return
        self._send({
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not supported by M.A.T.T.: {method}"},
        })

    def _call(self, method: str, params: dict, *, timeout: float = 180.0,
              on_update=None, on_progress=None) -> dict:
        self._next_id += 1
        call_id = self._next_id
        self._send({"jsonrpc": "2.0", "id": call_id, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise UnconfirmedTurn("Antigravity timed out before confirming the turn.")
            try:
                msg = self._incoming.get(timeout=min(1.0, remaining))
            except queue.Empty:
                if self.process is not None and self.process.poll() is not None and self._reader_done:
                    raise UnconfirmedTurn("Antigravity exited before confirming the turn.")
                continue
            if msg is None:
                raise UnconfirmedTurn("Antigravity ended the stream before replying.")
            if "method" in msg and "id" in msg:
                self._handle_server_request(msg, on_progress=on_progress)
                continue
            if "method" in msg and "id" not in msg:
                if msg.get("method") == "session/update" and callable(on_update):
                    on_update(msg.get("params") or {})
                continue
            if msg.get("id") == call_id:
                if "error" in msg and msg["error"] is not None:
                    err = msg["error"]
                    text = err.get("message") if isinstance(err, dict) else str(err)
                    code = err.get("code") if isinstance(err, dict) else None
                    raise RuntimeError(f"ACP error {code}: {text}")
                return msg.get("result") if isinstance(msg.get("result"), dict) else {}

    def run(self, *, thread: str | None, model: str | None, effort: str | None,
            text: str, remember=None, on_progress=None, timeout: float = 180.0) -> Completion:
        if callable(on_progress):
            on_progress("Connecting to Antigravity ACP…")
        try:
            init = self._call(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {
                        "fs": {"readTextFile": False, "writeTextFile": False},
                        "terminal": False,
                    },
                    "clientInfo": {"name": "M.A.T.T.", "version": "0.1.0"},
                },
                timeout=20.0,
                on_progress=on_progress,
            )
        except RuntimeError as error:
            raise AgentUnavailable(f"Antigravity ACP handshake failed: {error}") from error

        caps = init.get("agentCapabilities") if isinstance(init.get("agentCapabilities"), dict) else {}
        sess_caps = caps.get("sessionCapabilities") if isinstance(caps.get("sessionCapabilities"), dict) else {}
        can_resume = sess_caps.get("resume") is not None
        can_load = bool(caps.get("loadSession"))

        def open_session() -> tuple[str, dict]:
            if thread:
                if can_resume:
                    res = self._call("session/resume", {"sessionId": thread, "cwd": self.cwd, "mcpServers": []},
                                     timeout=30.0, on_progress=on_progress)
                    return str(res.get("sessionId") or thread), res
                if can_load:
                    res = self._call("session/load", {"sessionId": thread, "cwd": self.cwd, "mcpServers": []},
                                     timeout=30.0, on_progress=on_progress)
                    return str(res.get("sessionId") or thread), res
                raise AgentUnavailable("Antigravity ACP does not support resuming sessions.")
            res = self._call("session/new", {"cwd": self.cwd, "mcpServers": []},
                             timeout=30.0, on_progress=on_progress)
            sid = res.get("sessionId")
            if not isinstance(sid, str) or not sid:
                raise AgentUnavailable("Antigravity did not return a session identifier.")
            return sid, res

        try:
            session_id, session_res = open_session()
        except RuntimeError as error:
            lowered = str(error).lower()
            if "auth" in lowered or "login" in lowered or "unauthenticated" in lowered:
                try:
                    self._call("authenticate", {"methodId": "oauth-personal"}, timeout=20.0, on_progress=on_progress)
                    session_id, session_res = open_session()
                except RuntimeError as auth_err:
                    raise AgentUnavailable("Antigravity requires an active Google login (`agy login`).") from auth_err
            elif thread:
                raise AgentUnavailable(f"Could not resume Antigravity session {thread[:8]}: {error}") from error
            else:
                raise AgentUnavailable(f"Could not start Antigravity session: {error}") from error

        if callable(remember):
            remember(session_id)

        models_state = session_res.get("models") if isinstance(session_res.get("models"), dict) else {}
        active_model = models_state.get("currentModelId")
        if model and model != active_model:
            try:
                self._call("session/set_model", {"sessionId": session_id, "modelId": model},
                           timeout=15.0, on_progress=on_progress)
                active_model = model
            except RuntimeError:
                pass

        chunks: list[str] = []
        last_step = [None]

        def handle_update(params: dict):
            meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
            if meta.get("isReplay"):
                return
            update = params.get("update") if isinstance(params.get("update"), dict) else {}
            kind = update.get("sessionUpdate")
            if kind == "agent_message_chunk":
                content = update.get("content") if isinstance(update.get("content"), dict) else {}
                piece = content.get("text")
                if isinstance(piece, str):
                    chunks.append(piece)
                if callable(on_progress) and last_step[0] != "Writing reply…":
                    last_step[0] = "Writing reply…"
                    on_progress("Writing reply…")
            elif kind == "agent_thought_chunk":
                if callable(on_progress) and last_step[0] != "Thinking…":
                    last_step[0] = "Thinking…"
                    on_progress("Thinking…")
            elif kind in ("tool_call", "tool_call_update"):
                title = update.get("title") or update.get("name") or "tool"
                step = f"Antigravity: {str(title)[:80]}"
                if callable(on_progress) and last_step[0] != step:
                    last_step[0] = step
                    on_progress(step)

        if callable(on_progress):
            on_progress("Sending to Antigravity…")
        try:
            prompt_res = self._call(
                "session/prompt",
                {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]},
                timeout=timeout,
                on_update=handle_update,
                on_progress=on_progress,
            )
        except RuntimeError as error:
            lowered = str(error).lower()
            if "quota" in lowered or "limit" in lowered or "429" in lowered:
                raise AgentUnavailable("Antigravity included quota limit reached.") from error
            raise UnconfirmedTurn(f"Antigravity did not confirm the turn: {error}") from error

        answer = "".join(chunks).strip()
        if not answer:
            # Some ACP implementations include final text on the prompt response directly.
            fallback_text = prompt_res.get("text") or prompt_res.get("output")
            if isinstance(fallback_text, str):
                answer = fallback_text.strip()
        if not answer:
            raise UnconfirmedTurn("Antigravity completed without returning a readable reply.")

        total, cached, inp, out = _extract_usage(prompt_res)
        rerouted = active_model if (isinstance(active_model, str) and model and active_model != model) else None
        return Completion(
            answer=answer,
            usage=total,
            cached_input=cached,
            input_tokens=inp,
            output_tokens=out,
            rerouted_model=rerouted,
        )
