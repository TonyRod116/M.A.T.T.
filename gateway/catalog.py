"""Local session metadata for configured workspaces and Git repos under ~/code."""
import json
import os
from collections import Counter
from pathlib import Path
import re
import sqlite3
import subprocess
from threading import Lock, Thread
import time
from urllib.parse import unquote, urlparse
import uuid

from .codex import AgentUnavailable
from .conversations import Session, title_for


SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def paths_for_projects(paths):
    roots = {}
    for persona in ("jarvis", "roberto", "trading", "rato"):
        root = paths.for_persona(persona)
        if root is None:
            continue
        roots[root.resolve()] = persona
        if persona == "jarvis":
            continue
        try:
            result = subprocess.run(["git", "-C", str(root), "worktree", "list", "--porcelain", "-z"],
                                    capture_output=True, text=True, timeout=2, check=True)
            for part in result.stdout.split("\0"):
                if part.startswith("worktree "):
                    roots[Path(part.removeprefix("worktree ")).resolve()] = persona
        except (OSError, subprocess.SubprocessError):
            pass
    return roots


def root_for(cwd, roots):
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return None
    try:
        location = Path(cwd).resolve()
    except (OSError, RuntimeError):
        return None
    return next((root for root in (location, *location.parents) if root in roots), None)


def project_for(cwd, roots):
    return roots.get(root_for(cwd, roots))


def git_roots(base):
    for location, directories, files in os.walk(base, followlinks=False):
        root = Path(location)
        if ".git" in files or ".git" in directories:
            yield root
            if root != base:
                directories.clear()
                continue
        if len(root.relative_to(base).parts) >= 4:
            directories.clear()
            continue
        directories[:] = [name for name in directories
                          if not name.startswith(".") and name not in
                          ("node_modules", "__pycache__", "vendor", "build", "dist", "coverage")]


def repo_id(root):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"matt:repo:{root}"))


def _extract_claude_text(content):
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return " ".join(
            item.get("text", "").strip()
            for item in content
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
        ).strip()
    return ""


def claude_preview(home, roots, thread, limit=4):
    """Read-only tail preview of recent user/assistant turns from a local Claude JSONL session."""
    if not SESSION_ID.fullmatch(thread or ""):
        return []
    base = home / ".claude/projects"
    allowed = tuple(re.sub(r"[^a-zA-Z0-9-]", "-", str(root)) for root in roots)
    if not allowed or not base.is_dir():
        return []
    target = None
    for directory in base.iterdir():
        if directory.is_symlink() or not directory.is_dir():
            continue
        if not any(directory.name == name or directory.name.startswith(name + "-") for name in allowed):
            continue
        candidate = directory / f"{thread}.jsonl"
        if candidate.is_file() and not candidate.is_symlink():
            target = candidate
            break
    if target is None:
        return []
    turns = []
    try:
        with target.open("rb") as stream:
            size = target.stat().st_size
            if size > 512_000:
                stream.seek(size - 512_000)
                stream.readline()
            for _ in range(400):
                line = stream.readline(131073)
                if not line:
                    break
                if len(line) > 131072:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict) or row.get("sessionId") != thread or row.get("isSidechain") or row.get("isMeta"):
                    continue
                kind = row.get("type")
                if kind not in ("user", "assistant"):
                    continue
                message = row.get("message")
                text = _extract_claude_text(message.get("content") if isinstance(message, dict) else None)
                if not text or text.lstrip().startswith("<"):
                    continue
                turns.append({"role": kind, "text": text[:600]})
    except OSError:
        return []
    return turns[-max(1, min(limit, 8)):]


def claude_projects(home, roots, cache=None):
    base = home / ".claude/projects"
    allowed = tuple(re.sub(r"[^a-zA-Z0-9-]", "-", str(root)) for root in roots)
    if not allowed or not base.is_dir():
        return
    entries = []
    for directory in base.iterdir():
        if directory.is_symlink() or not directory.is_dir():
            continue
        if not any(directory.name == name or directory.name.startswith(name + "-") for name in allowed):
            continue
        for file in directory.glob("*.jsonl"):
            if not file.is_symlink() and SESSION_ID.fullmatch(file.stem):
                try:
                    entries.append((file.stat().st_mtime, file))
                except OSError:
                    continue
    fresh = {}
    for updated, file in sorted(entries, reverse=True):
        try:
            cached = cache.get(file) if cache is not None else None
            records = cached[1] if cached and cached[0] == updated else tuple(claude_metadata(file, roots, int(updated)))
            fresh[file] = updated, records
            yield from records
        except OSError:
            continue
    if cache is not None:
        cache.clear()
        cache.update(fresh)


def claude_metadata(file, roots, updated):
    cwd, title = None, None
    with file.open("rb") as stream:
        for _ in range(96):
            line = stream.readline(131073)
            if not line:
                break
            if len(line) > 131072:
                break
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("sessionId") != file.stem or row.get("isSidechain"):
                continue
            if row.get("type") in ("custom-title", "ai-title"):
                title = row.get("customTitle") or row.get("aiTitle") or row.get("title") or title
            if row.get("type") != "user" or row.get("isMeta"):
                continue
            if cwd is None and project_for(row.get("cwd"), roots):
                cwd = row["cwd"]
            message = row.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if isinstance(content, list):
                content = " ".join(item.get("text", "") for item in content
                                   if isinstance(item, dict) and item.get("type") == "text"
                                   and isinstance(item.get("text"), str))
            if not title and isinstance(content, str) and content.strip() and not content.lstrip().startswith("<"):
                title = content
            if cwd and title and row.get("type") == "user":
                yield Session("claude", file.stem, project_for(cwd, roots), str(Path(cwd).resolve()),
                              title_for(title) if isinstance(title, str) else "Claude conversation", updated)
                return


def antigravity_sessions(home, roots):
    database = home / ".gemini/antigravity-cli/conversation_summaries.db"
    if not database.is_file():
        return
    with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0.5) as db:
        rows = db.execute("""
            SELECT conversation_id, title, workspace_uris, unixepoch(last_modified_time)
            FROM conversation_summaries WHERE parent_conversation_id='' AND killed=0
            ORDER BY last_modified_time DESC
        """).fetchall()
    for thread, title, workspace, updated in rows:
        if not SESSION_ID.fullmatch(thread or ""):
            continue
        try:
            uris = json.loads(workspace)
        except (ValueError, TypeError):
            continue
        if not isinstance(uris, list) or len(uris) != 1 or not isinstance(uris[0], str):
            continue
        uri = urlparse(uris[0])
        if uri.scheme != "file" or uri.netloc not in ("", "localhost"):
            continue
        cwd = unquote(uri.path)
        persona = project_for(cwd, roots)
        if persona and title:
            yield Session("gemini", thread, persona, str(Path(cwd).resolve()), title_for(title), updated or 0)


class SessionCatalog:
    def __init__(self, home, paths, agent):
        self.home = home
        self.paths = paths
        self.agent = agent
        self.repo_base = (home / "code").resolve()
        self.workspaces = self.discover_roots()
        self.next_scan = 0
        self.lock = Lock()
        self.claude_cache = {}
        self.indexed_sessions = {}

    def persona_for(self, cwd):
        workspace = self.describe(cwd)
        return workspace[0] if workspace else None

    def policy_root(self, cwd):
        return root_for(str(cwd), self.workspaces[0]) or cwd

    def discover_roots(self):
        roots = paths_for_projects(self.paths)
        repos = {}
        named = {
            "roberto": "BuildApp", "trading": "MTM Trading", "rato": "Rato al Sol",
        }
        matt = (self.repo_base / "Cool_Projects/Matt").resolve()
        for root in git_roots(self.repo_base):
            root = root.resolve()
            if not root.is_relative_to(self.repo_base):
                continue
            persona = roots.setdefault(root, "jarvis")
            if persona in named and root != self.paths.for_persona(persona).resolve():
                continue
            label = "M.A.T.T." if root == matt else named.get(persona, root.name)
            repos[root] = label
        duplicates = Counter(label.casefold() for label in repos.values())
        for root, label in repos.items():
            if duplicates[label.casefold()] > 1 and roots[root] == "jarvis" and root != matt:
                repos[root] = root.relative_to(self.repo_base).as_posix()
        return roots, repos

    def describe(self, cwd):
        roots, repos = self.workspaces
        root = root_for(cwd, roots)
        return (roots[root], repos.get(root)) if root is not None else None

    def repositories(self):
        roots, repos = self.workspaces
        return [{"id": repo_id(root), "name": label, "persona": roots[root]}
                for root, label in sorted(repos.items(), key=lambda item: (item[1].casefold(), item[0]))]

    def repository(self, ident):
        return next((root for root in self.workspaces[1] if repo_id(root) == ident), None)

    def refresh(self, remember, *, on_change=None):
        if time.monotonic() < self.next_scan or not self.lock.acquire(blocking=False):
            return
        if time.monotonic() < self.next_scan:
            self.lock.release()
            return
        try:
            Thread(target=self._refresh, args=(remember, on_change), name="matt-session-discovery", daemon=True).start()
        except RuntimeError:
            self.lock.release()
            raise

    def _refresh(self, remember, on_change=None):
        changed = False
        try:
            workspaces = self.discover_roots()
            if workspaces != self.workspaces:
                self.claude_cache.clear()
                self.indexed_sessions.clear()
                self.workspaces = workspaces
            for source in (self.codex_sessions, self.claude_sessions, self.gemini_sessions):
                try:
                    for session in source():
                        if self.indexed_sessions.get(session.id) != session:
                            remember(session)
                            self.indexed_sessions[session.id] = session
                            changed = True
                except (AgentUnavailable, OSError, ValueError, sqlite3.Error):
                    continue
        finally:
            self.next_scan = time.monotonic() + 45
            self.lock.release()
        if changed and on_change is not None:
            try:
                on_change()
            except Exception:
                pass

    def claude_sessions(self):
        return claude_projects(self.home, self.workspaces[0], self.claude_cache)

    def gemini_sessions(self):
        return antigravity_sessions(self.home, self.workspaces[0])

    def codex_sessions(self):
        client = self.agent(self.paths.jarvis)
        client.deadline = time.monotonic() + 15
        roots = self.workspaces[0]
        with client as agent:
            for row in agent.list_threads():
                thread, cwd = row.get("id"), row.get("cwd")
                persona = project_for(cwd, roots)
                title = row.get("name") or row.get("preview")
                if persona and SESSION_ID.fullmatch(thread or "") and isinstance(title, str) and title.strip():
                    yield Session("openai", thread, persona, str(Path(cwd).resolve()),
                                  title_for(title), row.get("updatedAt") or 0)

    def native_preview(self, provider, thread, limit=4):
        if provider == "claude":
            return claude_preview(self.home, self.workspaces[0], thread, limit=limit)
        return []
