"""Private client for a local Codex App Server over stdio."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import threading
import time
import tomllib


class AgentUnavailable(Exception):
    pass


class Disconnected(AgentUnavailable):
    pass


class UnconfirmedTurn(AgentUnavailable):
    pass


@dataclass(frozen=True)
class Completion:
    answer: str
    usage: int | None = None
    cached_input: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    rerouted_model: str | None = None


def launch_options():
    config = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    with config.open("rb") as stream:
        servers = tomllib.load(stream).get("mcp_servers", {})
    options = ["--disable", "plugins", "-c", 'sandbox_mode="read-only"',
               "-c", 'approval_policy="on-request"', "-c", 'approvals_reviewer="auto_review"']
    for server in servers:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", server):
            raise AgentUnavailable("The connector configuration does not allow automatic isolation.")
        options.extend(["-c", f"mcp_servers.{server}.enabled=false"])
    return options


class Codex:
    def __init__(self, executable, cwd):
        self.executable = executable
        self.cwd = cwd
        self.inbox = queue.Queue()
        self.counter = 0
        self.deadline = time.monotonic() + 20
        self.process = None

    def __enter__(self):
        self.process = subprocess.Popen(
            [self.executable, "app-server", "--listen", "stdio://", *launch_options()],
            cwd=self.cwd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", bufsize=1)
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.call("initialize", {
                "clientInfo": {"name": "jarvis_personal", "version": "0.1.0"},
                "capabilities": {"experimentalApi": True},
            })
            self.send({"method": "initialized"})
            self.deadline = time.monotonic() + 240
            return self
        except BaseException:
            self.__exit__()
            raise

    def __exit__(self, *exc):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.process.terminate()  # Only the stdio server opened by this client.
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        finally:
            self.process.stdout.close()

    def _read(self):
        try:
            for line in self.process.stdout:
                self.inbox.put(json.loads(line))
        except (OSError, ValueError):
            pass
        finally:
            self.inbox.put(None)

    def send(self, message):
        try:
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except OSError as error:
            raise Disconnected("The connection to the local Codex server was lost.") from error

    def receive(self):
        try:
            event = self.inbox.get(timeout=max(0, self.deadline - time.monotonic()))
        except queue.Empty as error:
            raise Disconnected("Codex has not confirmed the result.") from error
        if event is None:
            raise Disconnected("The local Codex server is unavailable.")
        if "id" in event and "method" in event:
            method = event["method"]
            if method in {"item/commandExecution/requestApproval", "item/fileChange/requestApproval"}:
                self.send({"id": event["id"], "result": {"decision": "decline"}})
            else:
                self.send({"id": event["id"], "error": {"code": -32601, "message": "This interaction is unavailable in read-only mode."}})
            return {}
        return event

    def call(self, method, params, observe=None):
        self.counter += 1
        request_id = self.counter
        self.send({"id": request_id, "method": method, "params": params})
        while True:
            event = self.receive()
            if event.get("id") == request_id:
                if "error" in event:
                    raise AgentUnavailable("Codex rejected the request. Check the server and model on the paired computer.")
                return event["result"]
            if observe:
                observe(event)

    def list_threads(self):
        self.deadline = time.monotonic() + 4
        account = self.call("account/read", {"refreshToken": False}).get("account") or {}
        if account.get("type") != "chatgpt":
            return
        params = {
            "limit": 200, "sortKey": "updated_at", "modelProviders": ["openai"],
            "sourceKinds": ["cli", "vscode", "appServer", "exec"], "useStateDbOnly": True,
        }
        seen = set()
        while True:
            self.deadline = time.monotonic() + 4
            page = self.call("thread/list", params)
            yield from page.get("data", [])
            cursor = page.get("nextCursor")
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                return
            seen.add(cursor)
            params["cursor"] = cursor

    def rename_thread(self, thread, title):
        self.deadline = time.monotonic() + 5
        account = self.call("account/read", {"refreshToken": False}).get("account") or {}
        if account.get("type") != "chatgpt":
            raise AgentUnavailable("Could not verify the Codex account for this rename.")
        self.call("thread/name/set", {"threadId": thread, "name": title})
        actual = self.call("thread/read", {"threadId": thread, "includeTurns": False}).get("thread") or {}
        if actual.get("id") != thread or actual.get("name") != title:
            raise AgentUnavailable("Codex did not confirm the renamed thread.")

    def run(self, *, thread, model, effort, fast, text, remember, on_progress=None):
        def emit(step):
            if on_progress is not None:
                try:
                    on_progress(step)
                except Exception:
                    pass

        emit("Verifying Codex account & limits…")
        account = self.call("account/read", {"refreshToken": False}).get("account") or {}
        if account.get("type") != "chatgpt":
            raise AgentUnavailable("Connect Codex to your ChatGPT subscription to use Jarvis.")
        limits = self.call("account/rateLimits/read", {})
        if not ordinary_usage_available(limits):
            raise AgentUnavailable("Codex has not confirmed available included usage. Check your allowance before retrying.")
        boundary = {
            "cwd": self.cwd, "approvalPolicy": "on-request",
            "approvalsReviewer": "auto_review",
        }
        if thread:
            emit("Resuming Codex thread…")
            self.call("thread/resume", {"threadId": thread, "sandbox": "read-only", **boundary})
        else:
            emit("Opening Codex thread…")
            opened = self.call("thread/start", {"sandbox": "read-only", "model": model, **boundary})
            thread = opened["thread"]["id"]
            remember(thread)
        try:
            return self._turn(thread, model, effort, fast, text, boundary, emit=emit)
        except Disconnected as error:
            raise UnconfirmedTurn("Codex may have received the request. Check its session before retrying.") from error

    def _turn(self, thread, model, effort, fast, text, boundary, emit=None):
        def report(step):
            if emit is not None:
                emit(step)

        notices = []
        report("Thinking…")
        started = self.call("turn/start", {
            "threadId": thread, "input": [{"type": "text", "text": text}],
            "model": model, "effort": effort,
            "sandboxPolicy": {"type": "readOnly", "networkAccess": False},
            "serviceTierForTurn": "priority" if fast else "default", **boundary,
        }, notices.append)
        turn = started["turn"]["id"]
        answers = []
        accounting = {}
        token_start = {}
        rerouted_model = None
        last_step = "Thinking…"

        def report_once(step):
            nonlocal last_step
            if step and step != last_step:
                last_step = step
                report(step)

        for event in _events(notices, self.receive):
            params = event.get("params", {})
            if params.get("threadId") != thread:
                continue
            method = event.get("method")
            if method == "turn/completed" and params.get("turn", {}).get("id") == turn:
                if params["turn"]["status"] != "completed":
                    raise AgentUnavailable("Codex ended the turn without completing it. Check its session.")
                if not answers:
                    raise AgentUnavailable("Codex finished without returning text for the app.")
                return Completion("\n\n".join(answers), rerouted_model=rerouted_model, **accounting)
            if params.get("turnId") != turn:
                continue
            if method == "model/rerouted":
                target = params.get("toModel")
                if isinstance(target, str) and re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", target):
                    rerouted_model = target
            if method == "item/started":
                item = params.get("item", {})
                kind = item.get("type")
                if kind == "commandExecution":
                    cmd = item.get("command") or item.get("cmd")
                    if isinstance(cmd, list):
                        cmd = " ".join(str(part) for part in cmd[:3])
                    if isinstance(cmd, str) and cmd.strip():
                        short = " ".join(cmd.strip().split())[:42]
                        report_once(f"Running: {short}")
                    else:
                        report_once("Inspecting workspace…")
                elif kind in ("fileRead", "fileSearch", "grep"):
                    report_once("Reading repository files…")
                elif kind == "reasoning":
                    report_once("Reasoning…")
                elif kind == "agentMessage":
                    report_once("Writing reply…")
                elif kind in ("mcpToolCall", "webSearch"):
                    report_once("Querying tools…")
            elif method == "item/agentMessage/delta":
                report_once("Writing reply…")
            if method == "item/completed":
                item = params.get("item", {})
                if item.get("type") == "agentMessage" and isinstance(item.get("text"), str):
                    answers.append(item["text"])
                    report_once("Finalizing reply…")
            if method == "thread/tokenUsage/updated":
                token_usage = params.get("tokenUsage", {})
                last, total = token_usage.get("last") or {}, token_usage.get("total") or {}
                fields = {"usage": "totalTokens", "cached_input": "cachedInputTokens",
                          "input_tokens": "inputTokens", "output_tokens": "outputTokens"}
                for name, key in fields.items():
                    cumulative, increment = total.get(key), last.get(key)
                    if type(cumulative) is int and cumulative >= 0:
                        if type(increment) is int and 0 <= increment <= cumulative:
                            token_start.setdefault(name, cumulative - increment)
                        if name in token_start and cumulative >= token_start[name]:
                            accounting[name] = max(accounting.get(name, 0), cumulative - token_start[name])
                    elif name not in token_start and type(increment) is int and increment >= 0:
                        accounting[name] = increment


def _events(buffer, receive):
    yield from buffer
    while True:
        yield receive()


def ordinary_usage_available(limits):
    if limits.get("ordinaryUsageAllowed") is False:
        return False
    buckets = limits.get("rateLimitsByLimitId") or {}
    snapshot = buckets.get("codex") or limits.get("rateLimits") or {}
    if snapshot.get("rateLimitReachedType") not in (None, ""):
        return False
    windows = [snapshot[key] for key in ("primary", "secondary") if snapshot.get(key) is not None]
    return bool(windows) and all(
        isinstance(window, dict)
        and type(window.get("usedPercent")) in (int, float)
        and 0 <= window["usedPercent"] < 100
        and type(window.get("resetsAt")) in (int, float)
        and window["resetsAt"] > time.time()
        for window in windows
    )
