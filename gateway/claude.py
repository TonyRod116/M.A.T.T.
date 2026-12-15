"""First-party, tool-free Claude turns with verified included usage."""
from contextlib import nullcontext
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import fcntl

from .codex import AgentUnavailable, Completion, UnconfirmedTurn


def included_only(home, now=None):
    """Use the account-bound utilization already fetched by the official CLI."""
    now = time.time() if now is None else now
    try:
        with (home / ".claude.json").open("rb") as stream:
            raw = stream.read(16_000_001)
        if len(raw) > 16_000_000:
            return False
        data = json.loads(raw)
        cache = data["cachedUsageUtilization"]
        stamp = cache["fetchedAtMs"] / 1000
        account = cache["accountUuid"]
        return (bool(account) and account == data["oauthAccount"]["accountUuid"]
                and 0 <= now - stamp <= 180
                and cache["utilization"]["extra_usage"]["is_enabled"] is False)
    except (OSError, TypeError, KeyError, ValueError):
        return False


def _worker(home):
    path = home / "litellm/claude_worker.py"
    spec = importlib.util.spec_from_file_location("_jarvis_existing_claude_worker", path)
    if spec is None or spec.loader is None:
        raise AgentUnavailable("The local Claude verification tool could not be found.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def run_claude(home, text, model, effort, *, cwd=None, thread=None, expected=None):
    if not included_only(home):
        raise AgentUnavailable("Claude requires a recent usage reading with extra credits turned off.")
    worker = _worker(home)
    transport = worker.common()
    lock_dir = home / ".cache/ai-route"
    lock_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (lock_dir / "claude-worker.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise AgentUnavailable("Claude is already handling another local request.") from error
        try:
            auth = transport.subscription_status()
        except transport.SuperOutputError as error:
            raise AgentUnavailable("The official Claude client did not pass its local verification.") from error
        if (not auth["destination_verified"] or auth["auth_method"] != "claude.ai"
                or auth["api_provider"] != "firstParty" or not included_only(home)):
            raise AgentUnavailable("Included usage for the personal Claude account could not be verified.")
        cli = [
            auth["claude_path"], "-p", "--model", model, "--effort", effort, "--safe-mode",
            "--strict-mcp-config", "--permission-mode", "dontAsk", "--tools", "",
            "--disallowedTools", "mcp__*", "--disable-slash-commands", "--permission-prompts", "none",
            "--no-chrome", "--prompt-suggestions", "false", "--max-turns", "1",
            "--system-prompt", "Reply as the assistant named in the supplied context, in the language of the request. Do not use tools.",
            "--output-format", "stream-json", "--verbose",
        ]
        if expected:
            cli += ["--settings", '{"disableAllHooks":true}', "--system-prompt-snapshot", "off",
                    "--resume" if thread else "--session-id", expected]
        else:
            cli.append("--no-session-persistence")
        try:
            work = nullcontext(cwd) if expected else TemporaryDirectory(prefix="jarvis-claude-")
            with work as directory:
                receipt = transport._run_command(
                    cli, input_text=text, cwd=Path(directory), timeout_seconds=130,
                    idle_timeout_seconds=90, env=worker.environment(transport, model, effort, 1500),
                )
        except (OSError, subprocess.TimeoutExpired, transport.SuperOutputError) as error:
            raise UnconfirmedTurn("Claude may have received the request. Its result is unconfirmed.") from error
        if receipt.returncode:
            raise UnconfirmedTurn("Claude did not confirm the result. Check the original thread before retrying.")
        try:
            result = json.loads(receipt.stdout)
            if expected and result.get("session_id") != expected:
                raise ValueError("unexpected session")
            answer = worker.validate_result(transport, result, model)
        except (ValueError, TypeError, AttributeError) as error:
            raise UnconfirmedTurn("Claude did not confirm the model, reply or original session.") from error
        usage = result.get("usage", {})
        counts = [usage.get(key) for key in (
            "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens",
        )]
        if all(type(count) is int and count >= 0 for count in counts):
            return Completion(answer, sum(counts), counts[2], sum(counts[:3]), counts[3])
        return Completion(answer)
