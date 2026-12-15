"""Tests for Tony AI bridge v2, persistent voice memory, sanitized incidents, and offline Office/PDF exports."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Event, Thread
import time
import unittest
import uuid
import zipfile

from gateway.config import Paths
from gateway.diagnostics import IncidentTracker, sanitize_detail
from gateway.documents import export_document
from gateway.http_api import handler
from gateway.local_bridge import LocalAIBridge
from gateway.orchestrator import build_world_manifest
from gateway.quotas import Decision
from gateway.server import Gateway
from gateway.store import Store
from gateway.vram import GPUStats, VRAMArbiter


class TonyBridgeV2Tests(unittest.TestCase):
    def test_bridge_v2_profiles_list_plan_attachments_cancel_and_vram_release(self):
        fake_token = "99887766554433221100aabbccddeeff"
        seen = {"chat_bodies": [], "cancelled": [], "released": 0}
        poll_count = {"n": 0}

        class MockTonyV2(BaseHTTPRequestHandler):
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
                        "hermes": True, "busy": False, "active": "qwen",
                        "models": {"qwen": {"name": "Qwen4", "ready": True, "state": "ok", "context": 131072}},
                    }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/tarea/jobv2_done":
                    poll_count["n"] += 1
                    payload = {
                        "finished": poll_count["n"] >= 2,
                        "status": "Revisión crítica · Qwen4" if poll_count["n"] == 1 else "Listo",
                        "plan": ["arq", "codigo"],
                        "reason": "Diseño seguido de implementación",
                        "profile": "deep",
                        "model": "codigo",
                        "speed": 52.4,
                        "elapsed": 6.1,
                        "checks": ["OK · sintaxis Python"],
                        "audit": ["Auditor mini · cumple · Formato — JSON y código validados"],
                        "warnings": ["Revisión incompleta. Se conserva el borrador."],
                        "incomplete": True,
                        "skill_name": "buildapp-marketing",
                        "answer": "Implementación revisada en modo profundo.",
                        "events": [[0.5, "Planificando · Qwen4"], [2.2, "Revisión crítica · Qwen4"]],
                    }
                    body = json.dumps(payload).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/tarea/jobv2_hang":
                    body = json.dumps({"finished": False, "status": "Generando", "plan": ["qwen"]}).encode()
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
                raw = self.rfile.read(length) if length else b""
                if self.path == "/liberar":
                    seen["released"] += 1
                    out = b"true"
                elif self.path.startswith("/cancelar/"):
                    seen["cancelled"].append(self.path.rsplit("/", 1)[1])
                    out = b"true"
                elif self.path == "/chat":
                    text_body = raw.decode("utf-8", errors="ignore")
                    seen["chat_bodies"].append(text_body)
                    job_id = "jobv2_hang" if "HANG" in text_body else "jobv2_done"
                    out = json.dumps(job_id).encode()
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), MockTonyV2)
        port = srv.server_address[1]
        Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                sample = Path(tmp) / "informe.pdf"
                sample.write_bytes(b"%PDF-1.4 fake payload")
                bridge = LocalAIBridge(f"http://127.0.0.1:{port}", via_windows=False)

                progress = []
                got_ids = []
                reply = bridge.run_chat(
                    "Analiza este informe en modo profundo",
                    chat_id="c-1",
                    mode="auto",
                    profile="deep",
                    project="jarvis",
                    project_name="M.A.T.T.",
                    file_path=sample,
                    on_progress=progress.append,
                    on_job_id=got_ids.append,
                    poll_interval=0.02,
                )
                self.assertEqual(got_ids, ["jobv2_done"])
                self.assertEqual(reply.model, "codigo")
                self.assertEqual(reply.profile, "deep")
                self.assertEqual(reply.plan, ("arq", "codigo"))
                self.assertEqual(reply.speed, 52.4)
                self.assertIn("OK · sintaxis Python", reply.checks)
                self.assertTrue(reply.incomplete)
                self.assertEqual(reply.skill_name, "buildapp-marketing")
                self.assertTrue(any("Auditor mini" in a for a in reply.audit))
                self.assertTrue(any("Revisión incompleta" in w for w in reply.warnings))
                self.assertTrue(any("arq → codigo" in p for p in progress))
                self.assertIn('name="profile"\r\n\r\ndeep', seen["chat_bodies"][0])
                self.assertIn('filename="informe.pdf"', seen["chat_bodies"][0])

                # Cancellation propagates to POST /cancelar/{job_id}
                cancel_ev = Event()
                cancel_ev.set()
                with self.assertRaises(Exception):
                    bridge.run_chat("HANG task", chat_id="c-2", cancel_event=cancel_ev, poll_interval=0.02)
                self.assertIn("jobv2_hang", seen["cancelled"])

                # VRAM release calls POST /liberar
                rel = bridge.release_memory()
                self.assertTrue(rel["ok"])
                self.assertEqual(seen["released"], 1)
        finally:
            srv.shutdown()
            srv.server_close()


class MemoryIncidentsDocumentsTests(unittest.TestCase):
    def test_sanitize_detail_redacts_secrets_and_paths(self):
        raw = "Bearer secret_token_1234567890 failed at /home/alice/private/key.pem and C:\\Users\\Alice\\file.txt sk-abcdef1234567890"
        clean = sanitize_detail(raw)
        self.assertNotIn("secret_token_1234567890", clean)
        self.assertNotIn("/home/alice", clean)
        self.assertNotIn("C:\\Users\\Alice", clean)
        self.assertNotIn("sk-abcdef", clean)
        self.assertIn("[REDACTED_TOKEN]", clean)
        self.assertIn("[LOCAL_PATH]", clean)
        self.assertIn("[WIN_PATH]", clean)

    def test_offline_documents_export_all_four_formats(self):
        md = (
            "# Informe Trimestral\n\n"
            "Resumen ejecutivo con acentos: áéíóúüñ ¡Listo!\n\n"
            "## Resultados\n\n"
            "| Área | Latencia | Ahorro |\n"
            "|---|---|---|\n"
            "| Voz | 280 | 45 |\n"
            "| Orquestador | 41 | 60 |\n\n"
            "- Punto clave uno\n"
            "- Punto clave dos\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "exports"
            for fmt in ("pdf", "docx", "xlsx", "pptx"):
                res = export_document(out_dir, fmt=fmt, title="Resumen M.A.T.T.", content=md)
                self.assertTrue(res["ok"])
                self.assertEqual(res["format"], fmt)
                target = out_dir / res["name"]
                self.assertTrue(target.is_file())
                self.assertGreater(target.stat().st_size, 500)
                if fmt == "pdf":
                    raw = target.read_bytes()
                    self.assertTrue(raw.startswith(b"%PDF-1.4"))
                    self.assertIn(b"%%EOF", raw)
                else:
                    with zipfile.ZipFile(target) as zf:
                        names = set(zf.namelist())
                        self.assertIn("[Content_Types].xml", names)
                        if fmt == "docx":
                            self.assertIn("word/document.xml", names)
                        elif fmt == "xlsx":
                            self.assertIn("xl/worksheets/sheet1.xml", names)
                            xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
                            self.assertIn("SUM(", xml)
                        elif fmt == "pptx":
                            self.assertIn("ppt/slides/slide1.xml", names)
                            self.assertIn("ppt/slides/slide2.xml", names)

    def test_http_memory_incidents_attach_export_and_voice_commands(self):
        class StubBridge:
            results_dir = None

            def __init__(self):
                self.released = 0

            def configured(self):
                return True

            def is_busy(self):
                return False

            def status(self):
                return {
                    "configured": True, "available": True, "hermes": True, "busy": False,
                    "ready_count": 6, "total_count": 6,
                    "models": {"qwen": {"key": "qwen", "name": "Qwen4", "ready": True, "state": "ok"}},
                }

            def release_memory(self):
                self.released += 1
                return {"ok": True}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for d in ("matt", "buildapp", "trading", "ras"):
                (root / d).mkdir()
            paths = Paths(jarvis=root / "matt", roberto=root / "buildapp", trading=root / "trading", rato=root / "ras")
            store = Store(root / "state.db")
            cid = str(uuid.uuid4())
            store.add_conversation(cid, "jarvis", "Análisis de arquitectura", "openai", "t-1", str(paths.jarvis), int(time.time()))
            jid = str(uuid.uuid4())
            store.submit(jid, "jarvis", "Resume la arquitectura", False, cid)
            from gateway.codex import Completion
            store.set_job(jid, "completed", completion=Completion("# Arquitectura\n\n| Capa | Latencia |\n|---|---|\n| Nivel 0 | 40 |\n| Capa 1 | 280 |", usage=10))

            bridge = StubBridge()
            vram = VRAMArbiter(mode="balanced_gpu", gpu_probe=lambda: GPUStats("RTX 5070 Ti", 16303, 3500, 12803, time.time()))
            gw = Gateway(
                store=store, paths=paths,
                decide=lambda *_a, **_kw: Decision("gpt-5.4", "medium", "openai", "stub", None, "stub"),
                agent=None, quotas=lambda: [], vram=vram, local_bridge=bridge,
            )
            token = "test-v2-token-0123456789abcdef"
            srv = ThreadingHTTPServer(("127.0.0.1", 0), handler(gw, token))
            port = srv.server_address[1]
            Thread(target=srv.serve_forever, daemon=True).start()
            try:
                def req_json(method, path, body=None, extra_headers=None, raw_bytes=None):
                    conn = HTTPConnection("127.0.0.1", port, timeout=5)
                    hdrs = {"Authorization": f"Bearer {token}"}
                    if extra_headers:
                        hdrs.update(extra_headers)
                    if raw_bytes is not None:
                        data = raw_bytes
                    elif body is not None:
                        hdrs["Content-Type"] = "application/json"
                        data = json.dumps(body).encode("utf-8")
                    else:
                        data = None
                    conn.request(method, path, data, hdrs)
                    resp = conn.getresponse()
                    raw = resp.read()
                    conn.close()
                    return resp.status, raw

                # 1. Voice "Recuerda que..." persists memory and appears in Live World Manifest
                code, raw = req_json("POST", "/v1/orchestrate", {"text": "Recuerda que prefiero respuestas breves en español"})
                self.assertEqual(code, 200)
                plan = json.loads(raw)
                self.assertEqual(plan["systemAction"], "memory_saved")
                manifest = build_world_manifest(gw)
                self.assertIn("prefiero respuestas breves", manifest)
                self.assertIn("sin autoridad", manifest)

                # 2. Voice read memory
                code, raw = req_json("POST", "/v1/orchestrate", {"text": "¿Qué recuerdas de mí?"})
                self.assertEqual(code, 200)
                self.assertIn("respuestas breves", json.loads(raw)["answer"])

                # 3. Switching to Sierra-safe calls bridge.release_memory()!
                code, raw = req_json("POST", "/v1/vram/mode", {"mode": "sierra_safe"})
                self.assertEqual(code, 200)
                self.assertEqual(bridge.released, 1)
                self.assertIn("local_ai", json.loads(raw)["unloaded"])

                # 4. Voice local quality profile ("en modo profundo")
                code, raw = req_json("POST", "/v1/orchestrate", {"text": "Usa Qwen local en modo profundo para revisar este texto"})
                self.assertEqual(code, 200)
                loc = json.loads(raw)
                self.assertEqual(loc["action"], "local_studio")
                self.assertEqual(loc["local_profile"], "deep")
                self.assertIn("Profundo", loc["route_label"])

                # 4b. Voice BuildApp vertical ad shortcut -> injects /buildapp-marketing + routes to Cine/HyperFrames
                code, raw = req_json("POST", "/v1/orchestrate", {"text": "Crea un anuncio vertical de 20 segundos para BuildApp con locución"})
                self.assertEqual(code, 200)
                ad = json.loads(raw)
                self.assertEqual(ad["action"], "local_studio")
                self.assertEqual(ad["local_mode"], "hyperframes")
                self.assertEqual(ad["skill"], "buildapp-marketing")
                self.assertTrue(ad["instruction"].startswith("/buildapp-marketing "))
                self.assertIn("BuildApp Marketing", ad["route_label"])

                # 4c. Negative guard: bug mentioning "anuncio" in BuildApp stays in BuildApp code!
                code, raw = req_json("POST", "/v1/orchestrate", {"text": "Revisa el bug del anuncio en BuildApp"})
                self.assertEqual(code, 200)
                self.assertNotEqual(json.loads(raw)["action"], "local_studio")

                # 5. Voice export active thread to PDF & fetch exported binary
                code, raw = req_json("POST", "/v1/orchestrate", {"text": "Expórtame esto a PDF", "focus": cid})
                self.assertEqual(code, 200)
                exp = json.loads(raw)
                self.assertEqual(exp["systemAction"], "export_document")
                exp_url = exp["export"]["url"]
                code, pdf_bytes = req_json("GET", exp_url)
                self.assertEqual(code, 200)
                self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))

                # Path traversal rejected
                code, _ = req_json("GET", "/v1/exports/../../etc/passwd")
                self.assertEqual(code, 404)

                # 6. Binary attachment upload
                code, raw = req_json(
                    "POST", "/v1/local/attach",
                    extra_headers={"Content-Type": "application/octet-stream", "X-Filename": "demo.pdf"},
                    raw_bytes=b"%PDF-1.4 demo",
                )
                self.assertEqual(code, 200)
                att = json.loads(raw)
                self.assertTrue(att["ok"])
                self.assertTrue(att["id"].endswith(".pdf"))

                # 7. Incidents log & sanitized copyable report
                gw.incidents.record("local_bridge", "test_stage", RuntimeError("Bearer abcdef1234567890 failed on /home/user/secret"))
                code, raw = req_json("GET", "/v1/incidents")
                self.assertEqual(code, 200)
                inc_data = json.loads(raw)
                self.assertEqual(len(inc_data["incidents"]), 1)
                self.assertNotIn("abcdef1234567890", inc_data["report_text"])
                self.assertNotIn("/home/user", inc_data["report_text"])

                code, _ = req_json("POST", "/v1/incidents/clear", {})
                self.assertEqual(code, 200)
                code, raw = req_json("GET", "/v1/incidents")
                self.assertEqual(len(json.loads(raw)["incidents"]), 0)

                # 8. Local job with Resultado parcial records warn incident + appends Auditoría local
                from gateway.local_bridge import LocalReply
                class AuditStubBridge(StubBridge):
                    def run_chat(self, *_a, **_kw):
                        return LocalReply(
                            answer="**Resultado parcial**\n\n• Movimiento mínimo\n\nMontaje listo.",
                            model="hyperframes",
                            media=("ad-demo.mp4",),
                            audit=("Plano 1 · cumple · Escena — Encuadre correcto",),
                            warnings=("Más de dos tercios de las muestras tienen movimiento mínimo.",),
                            incomplete=True,
                            skill_name="buildapp-marketing",
                        )

                gw.local_bridge = AuditStubBridge()
                loc_cid = str(uuid.uuid4())
                gw.create_conversation({"id": loc_cid, "persona": "jarvis", "provider": "local", "model": "hyperframes", "title": "Anuncio BuildApp"})
                loc_jid = str(uuid.uuid4())
                gw.submit({"id": loc_jid, "persona": "jarvis", "text": "/buildapp-marketing crea anuncio", "fast": False, "conversation": loc_cid})
                for _ in range(40):
                    row = gw.store.get(loc_jid)
                    if row and row["status"] == "completed":
                        break
                    time.sleep(0.05)
                row = gw.store.get(loc_jid)
                self.assertEqual(row["status"], "completed")
                self.assertIn("Auditoría local (buildapp-marketing)", row["answer"])
                self.assertIn("Plano 1 · cumple", row["answer"])
                self.assertIn("Resultado parcial", row["route_reason"] or "")
                inc_after = gw.list_incidents()["incidents"]
                self.assertEqual(len(inc_after), 1)
                self.assertEqual(inc_after[0]["severity"], "warn")
                self.assertIn("movimiento mínimo", inc_after[0]["detail"])

                # 9. GET /v1/conversations?include_local=1 exposes local_ai flag and local threads for iOS
                code, raw = req_json("GET", "/v1/conversations?include_local=1")
                self.assertEqual(code, 200)
                lib = json.loads(raw)
                self.assertTrue(lib.get("local_ai"))
                self.assertTrue(any(c["id"] == loc_cid and c["provider"] == "local" for c in lib["conversations"]))
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
