"""Local session metadata. Only registered projects can be surfaced on the phone."""
import json
from pathlib import Path
import re
import sqlite3
import subprocess
from threading import Lock
import time
from urllib.parse import unquote, urlparse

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


def project_for(cwd, roots):
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return None
    location = Path(cwd).resolve()
    for root in sorted(roots, key=lambda p: len(p.parts), reverse=True):
        if location.is_relative_to(root):
            return roots[root]
    return None


def claude_projects(home, roots):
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
    for updated, file in sorted(entries, reverse=True)[:180]:
        try:
            yield from claude_metadata(file, roots, int(updated))
        except OSError:
            continue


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
            ORDER BY last_modified_time DESC LIMIT 100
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
        self.roots = {}
        self.next_scan = 0
        self.lock = Lock()

    def persona_for(self, cwd):
        return project_for(cwd, self.roots)

    def refresh(self, remember):
        if time.monotonic() < self.next_scan:
            return
        with self.lock:
            if time.monotonic() < self.next_scan:
                return
            self.roots = paths_for_projects(self.paths)
            for source in (self.codex_sessions, self.claude_sessions, self.gemini_sessions):
                try:
                    for session in source():
                        remember(session)
                except (AgentUnavailable, OSError, ValueError, sqlite3.Error):
                    continue
            self.next_scan = time.monotonic() + 25

    def claude_sessions(self):
        return claude_projects(self.home, self.roots)

    def gemini_sessions(self):
        return antigravity_sessions(self.home, self.roots)

    def codex_sessions(self):
        client = self.agent(self.paths.jarvis)
        client.deadline = time.monotonic() + 3
        with client as agent:
            for row in agent.list_threads():
                thread, cwd = row.get("id"), row.get("cwd")
                persona = project_for(cwd, self.roots)
                title = row.get("name") or row.get("preview")
                if persona and SESSION_ID.fullmatch(thread or "") and isinstance(title, str) and title.strip():
                    yield Session("openai", thread, persona, str(Path(cwd).resolve()),
                                  title_for(title), row.get("updatedAt") or 0)
