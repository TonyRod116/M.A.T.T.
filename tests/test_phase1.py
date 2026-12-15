"""Tests for Phase 1: VRAM arbiter, Local AI bridge, Capa 1 fast LLM, Antigravity ACP, and M.A.T.T. Desktop HTTP."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest
import uuid

from gateway.antigravity import AntigravityACP, _sanitized_env
from gateway.codex import Completion
from gateway.config import Paths, load_config
from gateway.http_api import handler
from gateway.local_bridge import LocalAIBridge
from gateway.local_fast import LocalFastLLM
from gateway.quotas import Decision, decide_antigravity
from gateway.server import Gateway
from gateway.store import Store
from gateway.vram import GPUStats, VRAMArbiter


class Phase1ConfigAndVRAMTests(unittest.TestCase):
    def test_config_loads_local_ai_antigravity_and_never_allows_trading_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config.toml"
            cfg.write_text(
                """
[voice.stt]
model_path = "/tmp/fake-whisper"
[voice.tts]
qwen3_model_path = "/tmp/fake-qwen3"
[local_ai]
vram_mode = "balanced_gpu"
vram_headroom_mb = 3072
bridge_url = "http://127.0.0.1:19866"
fast_llm_threads = 6
[antigravity]
enabled = true
allow_edits_personas = ["trading", "roberto", "jarvis"]
default_model = "gemini-4-neon-high"
""",
                encoding="utf-8",
            )
            loaded = load_config(root, cfg)
            self.assertEqual(loaded.stt.model_path, Path("/tmp/fake-whisper").resolve())
            self.assertEqual(loaded.tts.qwen3_model_path, Path("/tmp/fake-qwen3").resolve())
            self.assertEqual(loaded.local_ai.vram_mode, "balanced_gpu")
            self.assertEqual(loaded.local_ai.vram_headroom_mb, 3072)
            self.assertEqual(loaded.local_ai.bridge_url, "http://127.0.0.1:19866")
            self.assertEqual(loaded.local_ai.fast_llm_threads, 6)
            # Trading MUST be stripped even if manually listed in config.toml.
            self.assertNotIn("trading", loaded.antigravity.allow_edits_personas)
            self.assertEqual(loaded.antigravity.allow_edits_personas, ("roberto", "jarvis"))

    def test_vram_arbiter_protects_sierra_chart_and_coordinates_unload(self):
        stats = [GPUStats("RTX 5070 Ti", 16303, 12500, 3803, time.time())]
        arbiter = VRAMArbiter(mode="sierra_safe", headroom_mb=4096, gpu_probe=lambda: stats[0])
        # Tight free VRAM (3803 MB < 1800 + 4096): defers Whisper to CPU!
        self.assertEqual(arbiter.preferred_stt_device("auto"), "cpu")
        self.assertFalse(arbiter.can_use_gpu(1800))

        # Plenty of free VRAM (13500 MB), idle local AI -> CUDA allowed
        stats[0] = GPUStats("RTX 5070 Ti", 16303, 2803, 13500, time.time())
        self.assertEqual(arbiter.preferred_stt_device("auto", local_busy=False), "cuda")
        # If local AI studio is busy -> sierra_safe defers to CPU
        self.assertEqual(arbiter.preferred_stt_device("auto", local_busy=True), "cpu")

        unloaded = []
        prep = arbiter.prepare_for_heavy_local(lambda: unloaded.append("ok") or ["stt", "tts"])
        self.assertEqual(unloaded, ["ok"])
        self.assertEqual(prep["unloaded"], ["stt", "tts"])

        arbiter.set_mode("studio_max")
        self.assertEqual(arbiter.mode, "studio_max")
        with self.assertRaises(ValueError):
            arbiter.set_mode("invalid_mode")


class LocalFastAndBridgeTests(unittest.TestCase):
    def test_local_fast_strips_thinking_and_rejects_echo_questions(self):
        replies = iter([
            "<think>plan</think> Enseguida Tony, busco el hilo de BuildApp.",
            "¿Qué hilo quieres ver?",
            "<think>ok</think> Un worktree permite tener varias ramas abiertas a la vez.",
            "2",
        ])
        llm = LocalFastLLM(responder=lambda _s, _u, _m: next(replies))
        bc1 = llm.backchannel("Ábreme BuildApp", persona="roberto", language="es", action_hint="search")
        self.assertEqual(bc1["source"], "capa1")
        self.assertIn("BuildApp", bc1["text"])

        # Question response falls back cleanly to deterministic acknowledgement.
        bc2 = llm.backchannel("¿Cómo van los tests?", persona="roberto", language="es", action_hint="search")
        self.assertEqual(bc2["source"], "deterministic")
        self.assertNotIn("?", bc2["text"])

        qr = llm.quick_reply("¿Qué es un worktree?", persona="jarvis", language="es")
        self.assertIn("worktree", qr["text"])
        self.assertEqual(qr["vram_mb"], 0)

        idx = llm.suggest_thread("revisa login", [{"title": "Auth API"}, {"title": "Apple login"}])
        self.assertEqual(idx, 1)

    def test_local_bridge_status_chat_and_safe_results(self):
        fake_token = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
        received = []

        class MockTonyHandler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                if self.path == "/":
                    body = f"<script>const token='{fake_token}';</script>".encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/estado":
                    body = json.dumps({
                        "hermes": True,
                        "busy": False,
                        "models": {
                            "rapido": {"name": "Qwen3 0.6B", "ready": True, "state": "Verificado", "test": "OK"},
                            "deepseek": {"name": "DeepSeek 4.1", "ready": False, "state": "Descargando", "done": 81_500_000_000, "total": 292_170_000_000},
                        },
                    }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/tarea/job123456":
                    body = json.dumps({
                        "finished": True,
                        "model": "mini",
                        "answer": "Montaje generado en local.",
                        "media": "demo-output.mp4",
                        "plan": {"pasos": ["mini", "hyperframes"]},
                    }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            def do_POST(self):
                if self.headers.get("x-local") != fake_token:
                    self.send_response(403)
                    self.end_headers()
                    return
                length = int(self.headers.get("Content-Length", "0"))
                received.append(self.rfile.read(length).decode("utf-8", errors="ignore"))
                body = json.dumps("job123456").encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with tempfile.TemporaryDirectory() as tmp:
            results_dir = Path(tmp) / "Resultados"
            results_dir.mkdir()
            (results_dir / "demo-output.mp4").write_bytes(b"fake-mp4")
            (results_dir / ".hidden").write_bytes(b"ignore")

            server = ThreadingHTTPServer(("127.0.0.1", 0), MockTonyHandler)
            port = server.server_address[1]
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                bridge = LocalAIBridge(f"http://127.0.0.1:{port}", via_windows=False, results_dir=results_dir)
                st = bridge.status()
                self.assertTrue(st["available"])
                self.assertTrue(st["hermes"])
                self.assertEqual(st["ready_count"], 1)
                self.assertEqual(st["deepseek"]["progress_pct"], 27.9)

                steps = []
                reply = bridge.run_chat("Crea intro", chat_id="chat-1", mode="auto",
                                        on_progress=steps.append, poll_interval=0.05)
                self.assertEqual(reply.model, "mini")
                self.assertEqual(reply.media, ("demo-output.mp4",))
                self.assertIn("Montaje generado", reply.answer)
                self.assertTrue(any("Hermes:" in s for s in steps))

                recent = bridge.recent_results()
                self.assertEqual([r["name"] for r in recent], ["demo-output.mp4"])
            finally:
                server.shutdown()
                server.server_close()


class AntigravityACPAndDesktopHTTPTests(unittest.TestCase):
    def _write_fake_agy(self, directory: Path) -> Path:
        script = directory / "fake_agy.py"
        script.write_text(
            f"""#!{sys.executable}
import json, os, sys

# Verify paid API key env vars were stripped by M.A.T.T.
assert "GEMINI_API_KEY" not in os.environ, "GEMINI_API_KEY leaked!"
assert "GOOGLE_API_KEY" not in os.environ, "GOOGLE_API_KEY leaked!"

sandbox = "--sandbox" in sys.argv
sessions = {{}}

def send(obj):
    sys.stdout.write(json.dumps(obj) + "\\n")
    sys.stdout.flush()

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {{}}
    if method == "initialize":
        send({{"jsonrpc": "2.0", "id": mid, "result": {{
            "protocolVersion": 1,
            "agentCapabilities": {{"loadSession": True, "sessionCapabilities": {{"resume": {{}}}}}},
        }}}})
    elif method == "session/new":
        sid = "agy-session-001"
        sessions[sid] = []
        send({{"jsonrpc": "2.0", "id": mid, "result": {{"sessionId": sid, "models": {{"currentModelId": "gemini-4-neon-high"}}}}}})
    elif method == "session/resume":
        sid = params["sessionId"]
        send({{"jsonrpc": "2.0", "id": mid, "result": {{"sessionId": sid, "models": {{"currentModelId": "gemini-4-neon-high"}}}}}})
    elif method == "session/set_model":
        send({{"jsonrpc": "2.0", "id": mid, "result": {{}}}})
    elif method == "session/prompt":
        sid = params["sessionId"]
        # Send replay chunk (must be ignored), a write permission check, tool progress, and reply chunk.
        send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
            "sessionId": sid, "_meta": {{"isReplay": True}},
            "update": {{"sessionUpdate": "agent_message_chunk", "content": {{"type": "text", "text": "OLD-REPLAY"}}}},
        }}}})
        send({{"jsonrpc": "2.0", "id": 999, "method": "session/request_permission", "params": {{
            "toolCall": {{"kind": "write", "title": "edit_file"}},
            "options": [{{"optionId": "allow_1", "kind": "allow_once"}}, {{"optionId": "deny_1", "kind": "reject_once"}}],
        }}}})
        perm_reply = json.loads(sys.stdin.readline())
        picked = perm_reply["result"]["outcome"].get("optionId")
        send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
            "sessionId": sid,
            "update": {{"sessionUpdate": "tool_call", "title": "read_file"}},
        }}}})
        send({{"jsonrpc": "2.0", "method": "session/update", "params": {{
            "sessionId": sid,
            "update": {{"sessionUpdate": "agent_message_chunk", "content": {{"type": "text", "text": f"ACP-OK sandbox={{sandbox}} perm={{picked}} sid={{sid}}"}}}},
        }}}})
        send({{"jsonrpc": "2.0", "id": mid, "result": {{
            "stopReason": "end_turn",
            "usage": {{"inputTokens": 40, "outputTokens": 12, "cachedInputTokens": 10, "totalTokens": 52}},
        }}}})
""",
            encoding="utf-8",
        )
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        return script

    def test_antigravity_acp_strips_api_keys_denies_writes_in_sandbox_and_skips_replays(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_agy = self._write_fake_agy(root)
            old_key = os.environ.get("GEMINI_API_KEY")
            os.environ["GEMINI_API_KEY"] = "should-never-reach-agy"
            try:
                self.assertNotIn("GEMINI_API_KEY", _sanitized_env())
                remembered = []
                steps = []
                with AntigravityACP(str(fake_agy), str(root), sandbox=True, allow_edits=True) as client:
                    comp = client.run(
                        thread=None, model="gemini-4-neon-high", effort="high",
                        text="Hello", remember=remembered.append, on_progress=steps.append,
                    )
                self.assertEqual(remembered, ["agy-session-001"])
                self.assertIn("ACP-OK sandbox=True perm=deny_1", comp.answer)
                self.assertNotIn("OLD-REPLAY", comp.answer)
                self.assertEqual(comp.usage, 52)
                self.assertEqual(comp.cached_input, 10)
                self.assertTrue(any("read_file" in s for s in steps))
            finally:
                if old_key is None:
                    os.environ.pop("GEMINI_API_KEY", None)
                else:
                    os.environ["GEMINI_API_KEY"] = old_key

    def test_decide_antigravity_blocks_exhausted_or_missing_quota(self):
        now = time.time()
        fresh = [{"provider": "gemini", "observed_at": now, "windows": [{"label": "WEEK", "remaining": 80, "resets_at": now + 3600}]}]
        d = decide_antigravity(fresh, "revisa este archivo")
        self.assertEqual(d.provider, "gemini")
        self.assertEqual(d.model, "gemini-4-neon-high")

        zero = [{"provider": "gemini", "observed_at": now, "windows": [{"label": "WEEK", "remaining": 0, "resets_at": now + 3600}]}]
        with self.assertRaises(Exception):
            decide_antigravity(zero, "revisa")

    def test_desktop_endpoints_security_diff_antigravity_and_local_filtering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo_dir = root / "repo"
            repo_dir.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.test"], cwd=repo_dir, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)
            (repo_dir / "hello.txt").write_text("line1\n", encoding="utf-8")
            subprocess.run(["git", "add", "hello.txt"], cwd=repo_dir, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo_dir, check=True)
            (repo_dir / "hello.txt").write_text("line1\nline2\n", encoding="utf-8")

            fake_agy = self._write_fake_agy(root)
            results_dir = root / "Resultados"
            results_dir.mkdir()
            (results_dir / "clip.mp4").write_bytes(b"mp4bytes")

            now = time.time()
            quotas = lambda: [
                {"provider": "codex", "observed_at": now, "windows": [{"label": "WEEK", "remaining": 80, "resets_at": now + 3600}]},
                {"provider": "claude", "observed_at": now, "windows": [{"label": "WEEK", "remaining": 70, "resets_at": now + 3600}, {"label": "5H", "remaining": 70, "resets_at": now + 3600}]},
                {"provider": "gemini", "observed_at": now, "windows": [{"label": "WEEK", "remaining": 90, "resets_at": now + 3600}, {"label": "5H", "remaining": 85, "resets_at": now + 3600}]},
            ]
            local_fast = LocalFastLLM(responder=lambda _s, _u, _m: "Enseguida Tony, lo reviso ahora.")
            local_bridge = LocalAIBridge("http://127.0.0.1:19866", via_windows=False, results_dir=results_dir)
            vram = VRAMArbiter(mode="sierra_safe", gpu_probe=lambda: GPUStats("RTX 5070 Ti", 16303, 2500, 13803, now))
            agy_factory = lambda cwd, persona, allow_edits: AntigravityACP(
                str(fake_agy), str(cwd),
                sandbox=(persona == "trading" or not allow_edits),
                allow_edits=(persona != "trading" and allow_edits),
            )

            gw = Gateway(
                Store(root / "jobs.sqlite"),
                Paths(jarvis=repo_dir, roberto=repo_dir, trading=repo_dir),
                lambda cwd, text, fast: Decision("gpt-6.2-sol", "medium", "routine", "test", 80, "openai"),
                None,
                quotas,
                antigravity=agy_factory,
                antigravity_allow_edits=("trading", "roberto"),
                vram=vram,
                local_bridge=local_bridge,
                local_fast=local_fast,
            )
            token = "T" * 43
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler(gw, token))
            port = server.server_address[1]
            t = Thread(target=server.serve_forever, daemon=True)
            t.start()

            def req(method, path, body=None, extra_headers=None, auth=True):
                conn = HTTPConnection("127.0.0.1", port, timeout=5)
                hdrs = {"Host": f"127.0.0.1:{port}"}
                if auth:
                    hdrs["Authorization"] = f"Bearer {token}"
                data = None
                if body is not None:
                    hdrs["Content-Type"] = "application/json"
                    data = json.dumps(body).encode()
                if extra_headers:
                    hdrs.update(extra_headers)
                conn.request(method, path, data, hdrs)
                resp = conn.getresponse()
                raw = resp.read()
                conn.close()
                return resp.status, raw

            try:
                # 1. Desktop HTML served cleanly on localhost with injected token
                code, raw = req("GET", "/desktop", auth=False)
                self.assertEqual(code, 200)
                self.assertIn(token.encode(), raw)

                # 2. Same-origin localhost Origin is allowed; foreign Origin is strictly rejected (401)
                self.assertEqual(req("GET", "/v1/system", extra_headers={"Origin": f"http://127.0.0.1:{port}"})[0], 200)
                self.assertEqual(req("GET", "/v1/system", extra_headers={"Origin": "https://evil.example"})[0], 401)

                # 3. Create Antigravity thread in Trading -> MUST stay sandboxed read-only even though trading was passed!
                agy_cid = str(uuid.uuid4())
                code, _ = req("POST", "/v1/conversations", {
                    "id": agy_cid, "persona": "trading", "provider": "gemini", "title": "Trading check",
                })
                self.assertEqual(code, 201)
                jid = str(uuid.uuid4())
                code, _ = req("POST", "/v1/jobs", {
                    "id": jid, "persona": "trading", "text": "Comprueba config", "fast": False, "conversation": agy_cid,
                })
                self.assertEqual(code, 202)
                for _ in range(40):
                    _, raw = req("GET", f"/v1/jobs/{jid}")
                    job = json.loads(raw)
                    if job["status"] in ("completed", "failed", "interrupted"):
                        break
                    time.sleep(0.05)
                self.assertEqual(job["status"], "completed")
                self.assertIn("sandbox=True perm=deny_1", job["answer"])

                # 4. Local provider thread hidden from legacy iPhone /v1/conversations, visible with include_local=1
                loc_cid = str(uuid.uuid4())
                self.assertEqual(req("POST", "/v1/conversations", {
                    "id": loc_cid, "persona": "jarvis", "provider": "local", "model": "auto", "title": "Hermes local",
                })[0], 201)
                default_ids = [c["id"] for c in json.loads(req("GET", "/v1/conversations")[1])["conversations"]]
                desktop_ids = [c["id"] for c in json.loads(req("GET", "/v1/conversations?include_local=1")[1])["conversations"]]
                self.assertNotIn(loc_cid, default_ids)
                self.assertIn(loc_cid, desktop_ids)

                # 5. Git diff endpoint returns real repo patch
                code, raw = req("GET", f"/v1/conversations/{agy_cid}/diff")
                self.assertEqual(code, 200)
                diff = json.loads(raw)
                self.assertTrue(diff["is_git"])
                self.assertIn("+line2", diff["diff"])

                # 6. VRAM mode switch & Capa 1 endpoints
                code, raw = req("POST", "/v1/vram/mode", {"mode": "balanced_gpu"})
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(raw)["mode"], "balanced_gpu")
                code, raw = req("POST", "/v1/fast/backchannel", {"text": "Ábreme BuildApp", "persona": "roberto", "language": "es"})
                self.assertEqual(code, 200)
                self.assertIn("Enseguida", json.loads(raw)["text"])

                # 7. Safe local file serving + traversal rejection
                self.assertEqual(req("GET", f"/v1/local/file/clip.mp4?token={token}", auth=False)[0], 200)
                self.assertEqual(req("GET", f"/v1/local/file/../jobs.sqlite?token={token}", auth=False)[0], 404)
            finally:
                gw.close_events()
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
