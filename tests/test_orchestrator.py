"""30-Case Golden Set & HTTP Integration Tests for M.A.T.T. Hybrid Orchestrator (matt-0bh)."""
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Thread
import time
import unittest
import uuid

from gateway.config import Paths
from gateway.http_api import handler
from gateway.local_fast import LocalFastLLM
from gateway.orchestrator import VisorMemory, build_world_manifest, infer_window_context
from gateway.quotas import Decision
from gateway.server import Gateway
from gateway.store import Store
from gateway.vram import GPUStats, VRAMArbiter


class _StubLocalBridge:
    def __init__(self, *, available=True, hermes=True, busy=False, deepseek_pct=35.2):
        self._available = available
        self._hermes = hermes
        self._busy = busy
        self._deepseek_pct = deepseek_pct
        self.results_dir = None

    def configured(self):
        return True

    def is_busy(self):
        return self._busy

    def status(self):
        if not self._available:
            return {"configured": True, "available": False, "hermes": False, "busy": False, "models": {}}
        models = {
            "imagen": {"key": "imagen", "name": "Z-Image Turbo", "ready": True, "state": "ok"},
            "video": {"key": "video", "name": "Wan 2.2", "ready": True, "state": "ok"},
            "ltx": {"key": "ltx", "name": "LTX 2.5", "ready": True, "state": "ok"},
            "musica": {"key": "musica", "name": "ACE Music Flash", "ready": True, "state": "ok"},
            "hyperframes": {"key": "hyperframes", "name": "HyperFrames", "ready": True, "state": "ok"},
            "qwen": {"key": "qwen", "name": "Qwen4 35B A3B", "ready": True, "state": "ok"},
            "codigo": {"key": "codigo", "name": "Coder Next", "ready": True, "state": "ok"},
            "gemma": {"key": "gemma", "name": "Gemma 4", "ready": True, "state": "ok"},
            "deepseek": {"key": "deepseek", "name": "DeepSeek 4.1", "ready": False, "state": "downloading"},
        }
        return {
            "configured": True,
            "available": True,
            "hermes": self._hermes,
            "busy": self._busy,
            "ready_count": 8,
            "total_count": 9,
            "deepseek": {
                "state": "downloading",
                "progress_pct": self._deepseek_pct,
                "done_gb": 84.1,
                "total_gb": 239.0,
                "remaining_gb": 154.9,
            },
            "models": models,
        }


def _make_test_gateway(tmp: Path, *, local_fast=None, local_bridge=None, vram_mode="sierra_safe"):
    for name in ("matt", "buildapp", "trading", "ras"):
        (tmp / name).mkdir(exist_ok=True)
    paths = Paths(
        jarvis=tmp / "matt",
        roberto=tmp / "buildapp",
        trading=tmp / "trading",
        rato=tmp / "ras",
    )
    store = Store(tmp / "state.db")
    now = int(time.time())
    c_build_1 = str(uuid.uuid4())
    c_build_2 = str(uuid.uuid4())
    c_trade_1 = str(uuid.uuid4())
    c_ras_1 = str(uuid.uuid4())
    c_matt_1 = str(uuid.uuid4())
    store.add_conversation(c_build_1, "roberto", "BuildApp v1.5.2 login auth", "gemini", "agy-1", str(paths.roberto), now - 30)
    store.add_conversation(c_build_2, "roberto", "BuildApp video player bug", "openai", "codex-2", str(paths.roberto), now - 60)
    store.add_conversation(c_trade_1, "trading", "AMT MM2 runner audit", "openai", "codex-3", str(paths.trading), now - 90)
    store.add_conversation(c_ras_1, "rato", "RaS reserva de pistas", "claude", "claude-4", str(paths.rato), now - 120)
    store.add_conversation(c_matt_1, "jarvis", "M.A.T.T. arquitectura visor", "openai", "codex-5", str(paths.jarvis), now - 150)

    quotas_fn = lambda: [
        {"provider": "codex", "observed_at": time.time(), "windows": [{"label": "5H", "remaining": 86.0}, {"label": "WEEK", "remaining": 64.0}]},
        {"provider": "claude", "observed_at": time.time(), "windows": [{"label": "5H", "remaining": 91.0}]},
        {"provider": "gemini", "observed_at": time.time(), "windows": [{"label": "WEEK", "remaining": 78.0}]},
    ]
    vram = VRAMArbiter(
        mode=vram_mode,
        headroom_mb=4096,
        gpu_probe=lambda: GPUStats("NVIDIA GeForce RTX 5070 Ti", 16303, 3900, 12403, time.time()),
    )
    decide_fn = lambda *_a, **_kw: Decision("gpt-5.4", "medium", "openai", "stub", None, "stub")
    gw = Gateway(
        store=store,
        paths=paths,
        decide=decide_fn,
        agent=None,
        quotas=quotas_fn,
        vram=vram,
        local_bridge=local_bridge if local_bridge is not None else _StubLocalBridge(),
        local_fast=local_fast,
    )
    ids = {
        "build_1": c_build_1,
        "build_2": c_build_2,
        "trade_1": c_trade_1,
        "ras_1": c_ras_1,
        "matt_1": c_matt_1,
    }
    return gw, ids


class OrchestratorUnitTests(unittest.TestCase):
    def test_window_context_inference_and_sierra_detection(self):
        self.assertEqual(infer_window_context("BuildApp_monorepo - Visual Studio Code")["space"], "roberto")
        self.assertEqual(infer_window_context("MTM_Trading - Cursor")["space"], "trading")
        self.assertEqual(infer_window_context("rato-al-sol - VS Code")["space"], "rato")
        self.assertEqual(infer_window_context("Matt - Antigravity")["space"], "jarvis")
        sierra = infer_window_context("Sierra Chart 2714 - NQH26.scid")
        self.assertTrue(sierra["sierra_active"])
        self.assertIsNone(sierra["space"])
        self.assertIsNone(infer_window_context("Google Chrome")["space"])

    def test_live_world_manifest_is_compact_factual_and_secret_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            gw, _ = _make_test_gateway(Path(tmp))
            manifest = build_world_manifest(gw, active_window="BuildApp_monorepo - Visual Studio Code")
            self.assertLessEqual(len(manifest), 1100)
            self.assertIn("Trading(trading, SOLO LECTURA)", manifest)
            self.assertIn("Codex 5h:86%/Sem:64%", manifest)
            self.assertIn("RTX 5070 Ti", manifest)
            self.assertIn("DeepSeek 35.2%", manifest)
            self.assertIn("Hermes ON", manifest)
            self.assertIn("Ventana activa: BuildApp", manifest)
            self.assertNotIn("/mnt/", manifest)
            self.assertNotIn("Bearer", manifest)

    def test_visor_memory_ttl_and_max_turns(self):
        mem = VisorMemory(max_turns=3, ttl_seconds=60.0)
        base = 1000.0
        mem.record(text="abre BuildApp", action="browse", space="roberto",
                   choices=[{"id": "1", "title": "Hilo A"}, {"id": "2", "title": "Hilo B"}], now=base)
        self.assertEqual(len(mem.latest_choices(now=base + 10)), 2)
        self.assertEqual(mem.latest_space(now=base + 10), "roberto")
        self.assertIn("BuildApp", mem.summary(now=base + 10))
        # Expired after TTL
        self.assertEqual(mem.latest_choices(now=base + 700), [])
        self.assertEqual(mem.summary(now=base + 700), "")


class GoldenSet30Tests(unittest.TestCase):
    """30-Case Golden Set covering Level 0, Level 1, Level 2 guardrails, memory, and window context."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.capa1_calls = []

        def stub_responder(system_prompt, user_prompt, _max_tokens):
            self.capa1_calls.append((system_prompt, user_prompt))
            low = user_prompt.lower()
            if "clasificador de intenciones" in system_prompt.lower():
                if "delta neutral" in low or "traduceme" in low:
                    return json.dumps({"intent": "fast_answer", "space": None, "local_mode": None, "thread_index": 0, "confidence": 0.94})
                if "endpoint de login" in low:
                    # Deliberately wrong LLM proposal to prove Level 2 guardrail overrides it!
                    return json.dumps({"intent": "fast_answer", "space": None, "local_mode": None, "thread_index": 0, "confidence": 0.92})
                if "duda ambigua" in low:
                    return json.dumps({"intent": "resume_thread", "space": "roberto", "local_mode": None, "thread_index": 1, "confidence": 0.45})
                if "tema de autenticacion" in low:
                    return json.dumps({"intent": "resume_thread", "space": "roberto", "local_mode": None, "thread_index": 1, "confidence": 0.91})
                if "jingle pegadizo" in low:
                    return json.dumps({"intent": "local_studio", "space": "local", "local_mode": "musica", "thread_index": 0, "confidence": 0.89})
                return json.dumps({"intent": "clarify", "space": None, "local_mode": None, "thread_index": 0, "confidence": 0.3})
            # quick_reply response
            return "Delta neutral significa que la sensibilidad neta al precio del subyacente es cercana a cero."

        self.llm = LocalFastLLM(responder=stub_responder)
        self.gw, self.ids = _make_test_gateway(self.root, local_fast=self.llm)

    def tearDown(self):
        self._tmp.cleanup()

    def test_golden_30_cases(self):
        gw = self.gw

        # --- Cases 1-10: Level 0 System Telemetry & Controls (0 AI calls!) ---
        # 1. Switch VRAM to Balanced GPU
        r1 = gw.orchestrate({"text": "Pon VRAM en modo Balanced GPU"})
        self.assertEqual(r1["action"], "system_action")
        self.assertEqual(r1["vram_mode"], "balanced_gpu")
        self.assertEqual(gw.vram.mode, "balanced_gpu")

        # 2. Switch VRAM to Studio Max
        r2 = gw.orchestrate({"text": "Activa el modo Studio Max de VRAM"})
        self.assertEqual(r2["action"], "system_action")
        self.assertEqual(r2["vram_mode"], "studio_max")

        # 3. Switch VRAM back to Sierra-safe
        r3 = gw.orchestrate({"text": "Pon VRAM en Sierra-safe"})
        self.assertEqual(r3["action"], "system_action")
        self.assertEqual(r3["vram_mode"], "sierra_safe")
        self.assertIn("Sierra-safe", r3["route_label"])

        # 4. Unload VRAM
        r4 = gw.orchestrate({"text": "Libera la VRAM ahora"})
        self.assertEqual(r4["action"], "system_action")
        self.assertEqual(r4["systemAction"], "vram_unload")

        # 5. Live GPU status query
        r5 = gw.orchestrate({"text": "¿Cuánta VRAM queda en la GPU?"})
        self.assertEqual(r5["action"], "system_action")
        self.assertEqual(r5["systemAction"], "vram_status")
        self.assertIn("5070 Ti", r5["answer"])

        # 6. Live quotas query
        r6 = gw.orchestrate({"text": "¿Cómo van las cuotas?"})
        self.assertEqual(r6["action"], "system_action")
        self.assertEqual(r6["systemAction"], "quotas")
        self.assertIn("86%", r6["answer"])
        self.assertIn("91%", r6["answer"])
        self.assertIn("78%", r6["answer"])

        # 7. DeepSeek download progress query
        r7 = gw.orchestrate({"text": "¿Cómo va la descarga de DeepSeek?"})
        self.assertEqual(r7["action"], "system_action")
        self.assertEqual(r7["systemAction"], "deepseek")
        self.assertIn("35.2", r7["answer"])

        # 8. Local models readiness query
        r8 = gw.orchestrate({"text": "¿Qué modelos locales tengo listos?"})
        self.assertEqual(r8["action"], "system_action")
        self.assertEqual(r8["systemAction"], "local_models")
        self.assertIn("8 de 9", r8["answer"])

        # 9. Running / unread activity query
        r9 = gw.orchestrate({"text": "¿Qué está corriendo?"})
        self.assertEqual(r9["action"], "system_action")
        self.assertEqual(r9["systemAction"], "activity")

        # 10. Standalone UI drawer open (Diff)
        r10 = gw.orchestrate({"text": "Ábreme el diff"})
        self.assertEqual(r10["action"], "system_action")
        self.assertEqual(r10["ui_action"], "diff")

        # Verify ZERO Capa 1 calls spent on Cases 1-10
        self.assertEqual(len(self.capa1_calls), 0)

        # --- Cases 11-18: Level 0 Local Studio & Hermes + Negative Code Test ---
        # 11. Image generation -> Z-Image Turbo
        r11 = gw.orchestrate({"text": "Genera una imagen de un casco minimalista futurista"})
        self.assertEqual(r11["action"], "local_studio")
        self.assertEqual(r11["local_mode"], "imagen")
        self.assertIn("Z-Image Turbo", r11["route_label"])

        # 12. Video with audio -> LTX 2.5
        r12 = gw.orchestrate({"text": "Crea un vídeo corto con audio de un cohete despegando"})
        self.assertEqual(r12["action"], "local_studio")
        self.assertEqual(r12["local_mode"], "ltx")
        self.assertIn("LTX 2.5", r12["route_label"])

        # 13. Video without audio -> Wan 2.2
        r13 = gw.orchestrate({"text": "Genera un vídeo de olas del mar al atardecer"})
        self.assertEqual(r13["action"], "local_studio")
        self.assertEqual(r13["local_mode"], "video")
        self.assertIn("Wan 2.2", r13["route_label"])

        # 14. Music -> ACE-Step
        r14 = gw.orchestrate({"text": "Compón una canción electrónica relajada"})
        self.assertEqual(r14["action"], "local_studio")
        self.assertEqual(r14["local_mode"], "musica")

        # 15. HyperFrames montage
        r15 = gw.orchestrate({"text": "Hazme un montaje con HyperFrames para la demo"})
        self.assertEqual(r15["action"], "local_studio")
        self.assertEqual(r15["local_mode"], "hyperframes")

        # 16. Local coding specialist -> Coder Next
        r16 = gw.orchestrate({"text": "Usa Coder Next para refactorizar esta función en local"})
        self.assertEqual(r16["action"], "local_studio")
        self.assertEqual(r16["local_mode"], "codigo")

        # 17. Hermes automatic local
        r17 = gw.orchestrate({"text": "Pídele a Hermes que resuma mis notas sin gastar cuota"})
        self.assertEqual(r17["action"], "local_studio")
        self.assertEqual(r17["local_mode"], "auto")

        # 18. NEGATIVE guard: bug mentioning "vídeo" in BuildApp MUST route to BuildApp, NOT Local Studio!
        r18 = gw.orchestrate({"text": "Revisa el bug del reproductor de vídeo en BuildApp"})
        self.assertNotEqual(r18["action"], "local_studio")
        self.assertIn("BuildApp", r18["route_label"])

        # --- Cases 19-22: Multi-turn Visor Memory & Sierra Chart Protection ---
        # 19. Open BuildApp -> returns choices & stores them in VisorMemory
        r19 = gw.orchestrate({"text": "Abre BuildApp"})
        self.assertEqual(r19["action"], "browse")
        self.assertGreaterEqual(len(r19["choices"]), 2)
        second_id = r19["choices"][1]["id"]

        # 20. Follow-up: "el segundo y ábreme el diff" -> opens thread #2 + diff drawer!
        r20 = gw.orchestrate({"text": "El segundo y ábreme el diff"})
        self.assertEqual(r20["action"], "open")
        self.assertEqual(r20["conversation"]["id"], second_id)
        self.assertEqual(r20["ui_action"], "diff")

        # 21. Follow-up with work instruction: "el primero y revisa los tests" -> resumes thread #1
        first_id = r19["choices"][0]["id"]
        r21 = gw.orchestrate({"text": "El primero y revisa los tests"})
        self.assertEqual(r21["action"], "resume")
        self.assertEqual(r21["conversation"]["id"], first_id)
        self.assertIn("revisa los tests", r21["instruction"])

        # 22. Sierra Chart active + sierra_safe warns before GPU local video, then "lánzalo igual" confirms!
        r22a = gw.orchestrate({
            "text": "Genera un vídeo con LTX de prueba",
            "activeWindow": "Sierra Chart 2714 - NQH26",
        })
        self.assertEqual(r22a["action"], "report")
        self.assertTrue(r22a.get("sierra_guard"))
        r22b = gw.orchestrate({
            "text": "Lánzalo igual",
            "activeWindow": "Sierra Chart 2714 - NQH26",
        })
        self.assertEqual(r22b["action"], "local_studio")
        self.assertEqual(r22b["local_mode"], "ltx")

        # --- Cases 23-25: Foreground Window Awareness & Trading Read-Only ---
        # 23. VS Code BuildApp foreground -> code question auto-scopes to BuildApp
        r23 = gw.orchestrate({
            "text": "¿Por qué falla el test de login?",
            "activeWindow": "BuildApp_monorepo - Visual Studio Code",
        })
        self.assertEqual(r23.get("inferred_space"), "roberto")
        self.assertIn("BuildApp", r23["route_label"])
        self.assertIn("ventana activa", r23["route_label"])

        # 24. Cursor MTM_Trading foreground -> Trading (RO) + read_only=True
        r24 = gw.orchestrate({
            "text": "Revisa el runner audit y sus tests",
            "activeWindow": "MTM_Trading - Cursor",
        })
        self.assertEqual(r24.get("inferred_space"), "trading")
        self.assertTrue(r24.get("read_only"))
        self.assertIn("Trading (RO)", r24["route_label"])

        # 25. Explicit drawer System & Studio
        r25a = gw.orchestrate({"text": "Abre el panel de sistema"})
        self.assertEqual(r25a["ui_action"], "system")
        r25b = gw.orchestrate({"text": "Abre el estudio local"})
        self.assertEqual(r25b["ui_action"], "studio")

        # --- Cases 26-30: Level 1 Strict-JSON Classifier + Level 2 Hard Guardrails ---
        # 26. General QA -> Level 1 fast_answer grounded in live manifest (0 quota, 0 VRAM)
        r26 = gw.orchestrate({"text": "¿Qué significa delta neutral?"})
        self.assertEqual(r26["action"], "fast_answer")
        self.assertEqual(r26["vram_mb"], 0)
        self.assertEqual(r26["route_label"], "Capa 1 · 0 cuota · 0 VRAM")
        self.assertIn("Delta neutral", r26["answer"])

        # 27. Guardrail 1: Code/endpoint question NEVER answered by Capa 1 even if LLM proposes fast_answer
        r27 = gw.orchestrate({"text": "¿Por qué tarda tanto el endpoint de login?"})
        self.assertNotEqual(r27["action"], "fast_answer")

        # 28. Guardrail 2: Low-confidence resume_thread (0.45 < 0.72) downgrades to explicit choices
        r28 = gw.orchestrate({"text": "Tengo una duda ambigua sobre ayer"})
        self.assertEqual(r28["action"], "choose")
        self.assertTrue(r28.get("choices"))

        # 29. High-confidence resume_thread (0.91 >= 0.72) resumes candidate #1 directly
        r29 = gw.orchestrate({"text": "Vamos con el tema de autenticacion de ayer"})
        self.assertEqual(r29["action"], "resume")
        self.assertIn("conversation", r29)
        self.assertEqual(r29["route_level"], 1)

        # 30. Guardrail 3: Explicit Trading request is ALWAYS marked read_only + Trading (RO)
        r30 = gw.orchestrate({"text": "Trading revisa el runner audit"})
        self.assertTrue(r30.get("read_only"))
        self.assertIn("Trading (RO)", r30["route_label"])


class OrchestratorHTTPTests(unittest.TestCase):
    def test_http_orchestrate_fast_chat_and_resolve_compat(self):
        with tempfile.TemporaryDirectory() as tmp:
            seen_prompts = []

            def responder(sys_p, usr_p, _m):
                seen_prompts.append(sys_p)
                return "Respuesta grounded en manifiesto real."

            gw, _ = _make_test_gateway(Path(tmp), local_fast=LocalFastLLM(responder=responder))
            token = "test-orchestrator-token-0123456789"
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler(gw, token))
            port = server.server_address[1]
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def post(path, payload, auth=True):
                    conn = HTTPConnection("127.0.0.1", port, timeout=5)
                    hdrs = {"Content-Type": "application/json"}
                    if auth:
                        hdrs["Authorization"] = f"Bearer {token}"
                    conn.request("POST", path, json.dumps(payload).encode("utf-8"), hdrs)
                    resp = conn.getresponse()
                    body = json.loads(resp.read().decode("utf-8"))
                    conn.close()
                    return resp.status, body

                # 401 without auth
                code, _ = post("/v1/orchestrate", {"text": "cuotas"}, auth=False)
                self.assertEqual(code, 401)

                # 400 invalid payload
                code, _ = post("/v1/orchestrate", {"text": "cuotas", "evil": 1})
                self.assertEqual(code, 400)

                # 200 live quotas over /v1/orchestrate
                code, data = post("/v1/orchestrate", {"text": "¿Cómo van las cuotas?"})
                self.assertEqual(code, 200)
                self.assertEqual(data["action"], "system_action")
                self.assertIn("route_label", data)
                self.assertIn("86%", data["answer"])

                # 200 /v1/fast/chat injects real world manifest into Capa 1 system prompt
                code, fast = post("/v1/fast/chat", {"text": "¿Cuánta VRAM tengo?", "persona": "jarvis"})
                self.assertEqual(code, 200)
                self.assertIn("RTX 5070 Ti", seen_prompts[-1])
                self.assertIn("DeepSeek 35.2%", seen_prompts[-1])

                # 200 /v1/resolve remains 100% backward compatible for iPhone build 13
                code, res = post("/v1/resolve", {"text": "Abre BuildApp", "speak": True})
                self.assertEqual(code, 200)
                self.assertEqual(res["action"], "browse")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
