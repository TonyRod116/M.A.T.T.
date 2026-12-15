import io
import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from types import SimpleNamespace
import uuid
import wave

from gateway.catalog import SessionCatalog
from gateway.codex import Completion
from gateway.config import load_config, resolve_paths
from gateway.pairing import issue, list_devices, paired_device, redeem, revoke_device
from gateway.profiles import HardwareInfo, detect_hardware, recommend_profile, write_profile_config
from gateway.server import Decision, Gateway, Paths, Store, handler, normalize_quotas
from gateway.setup_wizard import create_web_handler
from gateway.tts import AutoTTS, KokoroTTS, PiperTTS, Qwen3TTS, clean_for_speech, split_sentences
from gateway.whisper import AutoSTT, FasterWhisperSTT, VoiceError, Whisper


def sample_wav(samples=b"\xe8\x03" * 8000, *, rate=16000):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        stream.writeframes(samples)
    return buffer.getvalue()


class FakeWhisperModel:
    def __init__(self):
        self.calls = []

    def transcribe(self, audio, **kwargs):
        self.calls.append(kwargs)
        return [SimpleNamespace(text=" Hola Dalio, abre OR30. ")], SimpleNamespace(language="es")


class FakeKokoro:
    def __init__(self):
        self.calls = []

    def create(self, text, *, voice, speed, lang):
        self.calls.append((text, voice, speed, lang))
        return [0.0, 0.25, -0.25, 0.1] * 600, 24000


class ConfigAndStoreTests(unittest.TestCase):
    def test_config_loads_defaults_and_optional_toml_without_requiring_buildapp(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state"
            state.mkdir()
            default_cfg = load_config(state)
            self.assertEqual(default_cfg.port, 8794)
            self.assertEqual(default_cfg.stt.model, "large-v3-turbo")
            self.assertEqual(default_cfg.tts.backend, "auto")

            paths = resolve_paths(root / "home", state, default_cfg)
            self.assertTrue(paths.jarvis.is_dir())
            self.assertIsNone(paths.roberto)

            custom_project = root / "my-app"
            custom_project.mkdir()
            (state / "config.toml").write_text(
                f'[server]\nport = 8900\n\n[workspaces]\nroberto = "{custom_project}"\n\n'
                '[voice.stt]\nmodel = "small"\ndevice = "cpu"\n\n'
                '[voice.tts]\nspeed = 1.15\n[voice.tts.voices.es]\njarvis = "ef_dora"\n'
            )
            cfg = load_config(state)
            self.assertEqual(cfg.port, 8900)
            self.assertEqual(cfg.stt.model, "small")
            self.assertEqual(cfg.stt.device, "cpu")
            self.assertEqual(cfg.tts.speed, 1.15)
            self.assertEqual(cfg.tts.voices["es"]["jarvis"], "ef_dora")
            resolved = resolve_paths(root / "home", state, cfg)
            self.assertEqual(resolved.roberto, custom_project.resolve())

    def test_store_enables_wal_mode(self):
        with TemporaryDirectory() as directory:
            db_path = Path(directory) / "jobs.sqlite"
            Store(db_path)
            with sqlite3.connect(db_path) as db:
                mode = db.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")


class VoiceEngineTests(unittest.TestCase):
    def test_faster_whisper_keeps_model_resident_and_supports_unload(self):
        with TemporaryDirectory() as directory:
            created = []

            def loader(model_name, device, compute_type, cache_dir):
                model = FakeWhisperModel()
                created.append((model_name, device, compute_type, cache_dir))
                return model

            stt = FasterWhisperSTT(Path(directory), model="large-v3-turbo", device="cpu",
                                   compute_type="int8", idle_unload_seconds=0, loader=loader)
            first = stt.transcribe(sample_wav())
            second = stt.transcribe(sample_wav())
            self.assertEqual(first, {"language": "es", "text": "Hola Dalio, abre OR30.", "engine": "faster-whisper"})
            self.assertEqual(second["text"], first["text"])
            self.assertEqual(len(created), 1)
            stt.unload()
            stt.transcribe(sample_wav())
            self.assertEqual(len(created), 2)

    def test_faster_whisper_warm_preloads_without_blocking_transcribe_with_429(self):
        with TemporaryDirectory() as directory:
            started = threading.Event()
            finish_load = threading.Event()
            loads = []
            model = FakeWhisperModel()

            def slow_loader(model_name, device, compute_type, cache_dir):
                loads.append(model_name)
                started.set()
                finish_load.wait(2)
                return model

            stt = FasterWhisperSTT(Path(directory), model="large-v3-turbo", device="cpu",
                                   compute_type="int8", idle_unload_seconds=0, loader=slow_loader)
            self.assertTrue(stt.warm())
            self.assertFalse(stt.warm())
            self.assertTrue(started.wait(2))
            result = {}

            def run_transcribe():
                result["out"] = stt.transcribe(sample_wav())

            worker = threading.Thread(target=run_transcribe)
            worker.start()
            time.sleep(0.05)
            finish_load.set()
            worker.join(timeout=3)
            self.assertEqual(result["out"]["text"], "Hola Dalio, abre OR30.")
            self.assertEqual(len(loads), 1)

    def test_auto_stt_falls_back_when_primary_unavailable(self):
        with TemporaryDirectory() as directory:
            primary = FasterWhisperSTT(Path(directory))
            fallback = Whisper(Path(directory))
            auto = AutoSTT(primary, fallback, backend="whisper-cpp")
            self.assertFalse(auto.available())
            self.assertEqual(auto.info()["engine"], "none")

    def test_kokoro_tts_cleans_markdown_and_outputs_valid_wav(self):
        with TemporaryDirectory() as directory:
            fake = FakeKokoro()
            tts = KokoroTTS(Path(directory), speed=1.1, idle_unload_seconds=0, acquire_timeout=0, loader=lambda *_: fake)
            cleaned = clean_for_speech("Check `server.py` and **BuildApp**.\n```py\nprint(1)\n```")
            self.assertNotIn("`", cleaned)
            self.assertNotIn("**", cleaned)
            wav_bytes = tts.synthesize("Hola **Tony**, todo listo.", persona="rato", language="es")
            with wave.open(io.BytesIO(wav_bytes), "rb") as stream:
                self.assertEqual((stream.getnchannels(), stream.getsampwidth(), stream.getframerate()), (1, 2, 24000))
                self.assertGreater(stream.getnframes(), 0)
            self.assertEqual(fake.calls[0][1], "ef_dora")
            self.assertEqual(fake.calls[0][3], "es")

            # Short repeated phrase returns instantly from cache without re-running synthesis.
            cached_wav = tts.synthesize("Hola **Tony**, todo listo.", persona="rato", language="es")
            self.assertEqual(cached_wav, wav_bytes)
            self.assertEqual(len(fake.calls), 1)

            with tts.slot:
                with self.assertRaises(VoiceError) as err:
                    tts.synthesize("Concurrent test", language="en")
                self.assertEqual(err.exception.status, 429)


class PairingDeviceManagementTests(unittest.TestCase):
    def test_list_and_revoke_paired_devices(self):
        with TemporaryDirectory() as directory:
            state = Path(directory)
            origin = "https://pc.example.ts.net:9443"
            link1, _ = issue(state, origin)
            cred1 = redeem(state, link1.split("#")[1], origin)
            link2, _ = issue(state, origin)
            cred2 = redeem(state, link2.split("#")[1], origin)
            devices = list_devices(state)
            self.assertEqual(len(devices), 2)
            self.assertTrue(paired_device(state, ("Bearer " + cred1).encode()))

            removed = revoke_device(state, devices[0])
            self.assertEqual(removed, 1)
            self.assertEqual(len(list_devices(state)), 1)

            removed_all = revoke_device(state, "all")
            self.assertEqual(removed_all, 1)
            self.assertEqual(list_devices(state), [])
            self.assertFalse(paired_device(state, ("Bearer " + cred2).encode()))


class UpgradedHTTPEndpointsTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.home = root / "home"
        self.home.mkdir()
        self.paths = Paths(root / "jarvis", root / "roberto", root / "trading", root / "rato")
        for p in (self.paths.jarvis, self.paths.roberto, self.paths.trading, self.paths.rato):
            p.mkdir(parents=True, exist_ok=True)
        self.gate = threading.Event()
        self.release = threading.Event()

        class BlockingAgent:
            def __init__(agent_self, cwd):
                agent_self.cwd = cwd
                agent_self.process = None

            def __enter__(agent_self):
                return agent_self

            def __exit__(agent_self, *exc):
                pass

            def run(agent_self, *, thread, model, effort, fast, text, remember):
                self.gate.set()
                self.release.wait(5)
                return Completion("done", usage=10)

        self.fake_stt = FasterWhisperSTT(root / "stt", device="cpu", idle_unload_seconds=0,
                                         loader=lambda *_: FakeWhisperModel())
        self.fake_tts = KokoroTTS(root / "tts", idle_unload_seconds=0, loader=lambda *_: FakeKokoro())
        self.catalog = SessionCatalog(self.home, self.paths, BlockingAgent)
        self.gateway = Gateway(
            Store(root / "jobs.sqlite"), self.paths,
            lambda *_: Decision("gpt-6.2-sol", "medium", "routine"),
            BlockingAgent,
            lambda: normalize_quotas({}),
            catalog=self.catalog,
            whisper=self.fake_stt,
            tts=self.fake_tts,
        )
        self.addCleanup(self.gateway.worker.shutdown)
        self.token = "b" * 43
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler(self.gateway, self.token))
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.gateway.close_events)
        self.addCleanup(self.release.set)

    def request(self, method, path, body=None, content_type="application/json"):
        client = HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Authorization": "Bearer " + self.token}
        payload = None
        if body is not None:
            headers["Content-Type"] = content_type
            payload = json.dumps(body).encode() if content_type == "application/json" else body
        try:
            client.request(method, path, payload, headers)
            with client.getresponse() as resp:
                raw = resp.read()
                return resp.status, resp.getheader("Content-Type", ""), raw
        finally:
            client.close()

    def test_health_status_and_kokoro_speak_endpoint(self):
        status, _, raw = self.request("GET", "/v1/health")
        self.assertEqual(status, 200)
        health = json.loads(raw)
        self.assertTrue(health["ok"])
        self.assertEqual(health["stt"]["engine"], "faster-whisper")
        self.assertEqual(health["tts"]["engine"], "kokoro-82m")

        status, _, raw = self.request("GET", "/v1/status")
        self.assertEqual(status, 200)
        info = json.loads(raw)
        self.assertIn("openai", info["models"])
        self.assertIn("claude", info["models"])
        self.assertTrue(info["tts"]["available"])

        status, ctype, wav_data = self.request("POST", "/v1/speak", {
            "text": "Hola desde M.A.T.T.", "persona": "jarvis", "language": "es",
        })
        self.assertEqual((status, ctype), (200, "audio/wav"))
        self.assertTrue(wav_data.startswith(b"RIFF"))
        self.assertIsNotNone(self.fake_tts._engine)

        status, _, raw = self.request("POST", "/v1/voice/warm", {})
        self.assertEqual(status, 200)
        warmed = json.loads(raw)
        self.assertTrue(warmed["ok"])

        status, _, raw = self.request("GET", "/v1/diagnostics")
        self.assertEqual(status, 200)
        diag = json.loads(raw)
        self.assertTrue(diag["ok"])
        self.assertTrue(diag["gateway"]["ok"])
        self.assertEqual(diag["voice"]["stt"]["engine"], "faster-whisper")
        self.assertEqual(diag["voice"]["tts"]["engine"], "kokoro-82m")
        self.assertEqual({p["id"] for p in diag["providers"]}, {"openai", "claude", "gemini"})

        status, _, raw = self.request("POST", "/v1/voice/unload", {})
        self.assertEqual(status, 200)
        unloaded = json.loads(raw)
        self.assertTrue(unloaded["ok"])
        self.assertEqual(set(unloaded["unloaded"]), {"stt", "tts"})
        self.assertIsNone(self.fake_tts._engine)

    def test_cancel_queued_job_and_sse_events(self):
        conv_id = str(uuid.uuid4())
        self.gateway.store.add_conversation(conv_id, "roberto", "BuildApp test", "openai")

        sse_received = []

        def listen_sse():
            conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
            conn.request("GET", "/v1/events", headers={"Authorization": "Bearer " + self.token})
            resp = conn.getresponse()
            while True:
                line = resp.fp.readline()
                if not line:
                    break
                decoded = line.decode().strip()
                if decoded.startswith("data: "):
                    sse_received.append(json.loads(decoded[6:]))
                    if any(item.get("status") == "cancelled" for item in sse_received):
                        break
            conn.close()

        listener = threading.Thread(target=listen_sse, daemon=True)
        listener.start()
        time.sleep(0.08)

        first = str(uuid.uuid4())
        second = str(uuid.uuid4())
        self.assertEqual(self.request("POST", "/v1/jobs", {
            "id": first, "persona": "roberto", "text": "Run first", "fast": False, "conversation": conv_id,
        })[0], 202)
        self.assertTrue(self.gate.wait(2))
        status, _, raw = self.request("GET", f"/v1/jobs/{first}")
        self.assertEqual(status, 200)
        running_job = json.loads(raw)
        self.assertEqual(running_job["status"], "running")
        self.assertTrue(running_job.get("progress"))
        status, _, raw = self.request("GET", "/v1/conversations")
        self.assertEqual(status, 200)
        conv_row = next(c for c in json.loads(raw)["conversations"] if c["id"] == conv_id)
        self.assertTrue(conv_row.get("progress"))
        self.assertEqual(self.request("POST", "/v1/jobs", {
            "id": second, "persona": "roberto", "text": "Queued second", "fast": False, "conversation": conv_id,
        })[0], 202)

        status, _, raw = self.request("POST", f"/v1/jobs/{second}/cancel")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["status"], "cancelled")
        self.release.set()
        listener.join(timeout=3)
        self.assertTrue(any(item["id"] == second and item["status"] == "cancelled" for item in sse_received))

    def test_native_claude_preview_returned_when_conversation_has_no_matt_jobs(self):
        session_id = str(uuid.uuid4())
        encoded = re.sub(r"[^a-zA-Z0-9-]", "-", str(self.paths.roberto.resolve()))
        project_dir = self.home / ".claude/projects" / encoded
        project_dir.mkdir(parents=True)
        (project_dir / f"{session_id}.jsonl").write_text("\n".join([
            json.dumps({"sessionId": session_id, "type": "user", "cwd": str(self.paths.roberto),
                        "message": {"content": "Check Apple login flow"}}),
            json.dumps({"sessionId": session_id, "type": "assistant", "cwd": str(self.paths.roberto),
                        "message": {"content": [{"type": "text", "text": "All 3 iOS screens pass."}]}}),
        ]) + "\n")
        conv_id = str(uuid.uuid4())
        self.gateway.store.add_conversation(conv_id, "roberto", "Apple login", "claude", session_id, str(self.paths.roberto))
        status, _, raw = self.request("GET", f"/v1/conversations/{conv_id}")
        self.assertEqual(status, 200)
        payload = json.loads(raw)
        self.assertEqual(payload["jobs"], [])
        self.assertEqual(len(payload["preview"]), 2)
        self.assertEqual(payload["preview"][0]["role"], "user")
        self.assertIn("Apple login", payload["preview"][0]["text"])


class HardwareProfileAndMultiTTSTests(unittest.TestCase):
    def test_profile_recommendation_covers_all_hardware_tiers_and_blackwell(self):
        rtx5070ti = HardwareInfo("Linux", "x86_64", 20, 64.0, "NVIDIA GeForce RTX 5070 Ti", 16303, "12.0", True, False)
        gtx1650 = HardwareInfo("Linux", "x86_64", 12, 23.0, "NVIDIA GeForce GTX 1650", 4096, "7.5", False, False)
        mac_m3 = HardwareInfo("Darwin", "arm64", 12, 16.0, None, 0, None, False, True)
        cpu_box = HardwareInfo("Linux", "x86_64", 8, 16.0, None, 0, None, False, False)
        tiny_vps = HardwareInfo("Linux", "x86_64", 2, 2.0, None, 0, None, False, False)

        self.assertEqual(recommend_profile(rtx5070ti), "studio")
        self.assertEqual(recommend_profile(gtx1650), "balanced")
        self.assertEqual(recommend_profile(mac_m3), "balanced")
        self.assertEqual(recommend_profile(cpu_box), "lite")
        self.assertEqual(recommend_profile(tiny_vps), "minimal")

        detected = detect_hardware(gpu_runner=lambda *a, **kw: "NVIDIA GeForce RTX 5070 Ti, 16303, 12.0\n")
        self.assertTrue(detected.is_blackwell)
        self.assertEqual(detected.vram_mb, 16303)
        self.assertEqual(recommend_profile(detected), "studio")

    def test_write_profile_config_preserves_existing_workspaces(self):
        with TemporaryDirectory() as directory:
            state = Path(directory)
            (state / "config.toml").write_text('[workspaces]\nroberto = "/tmp/my-repo"\n')
            path = write_profile_config(state, "studio")
            cfg = load_config(state, path)
            self.assertEqual(cfg.voice_profile, "studio")
            self.assertEqual(cfg.stt.compute_type, "float16")
            self.assertEqual(cfg.tts.backend, "qwen3")
            self.assertEqual(cfg.workspaces["roberto"], Path("/tmp/my-repo").resolve())

    def test_qwen3_piper_auto_tts_and_sentence_splitting(self):
        chunks = split_sentences("Primera frase. Segunda frase suficientemente larga para ir aparte en el pipeline de audio. Tercera frase final.")
        self.assertGreaterEqual(len(chunks), 2)

        class FakeQwen3:
            def __init__(self):
                self.calls = []

            def generate_voice_design(self, *, text, language, instruct):
                self.calls.append((text, language, instruct))
                return [[0.0, 0.2, -0.2] * 400], 24000

        class FakePiperVoice:
            def synthesize_wav(self, text, wav_file):
                wav_file.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
                wav_file.writeframes(b"\x00\x01" * 400)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            fake_qwen = FakeQwen3()
            qwen = Qwen3TTS(root / "qwen", idle_unload_seconds=0, loader=lambda *_: fake_qwen)
            piper = PiperTTS(root / "piper", idle_unload_seconds=0, loader=lambda *_: FakePiperVoice())
            kokoro = KokoroTTS(root / "kokoro", idle_unload_seconds=0, loader=lambda *_: FakeKokoro())

            auto = AutoTTS(qwen3=qwen, kokoro=kokoro, piper=piper, backend="auto")
            self.assertEqual(auto.info()["engine"], "qwen3-tts")
            wav_qwen = auto.synthesize("Hola Tony, la 5070 Ti está lista.", persona="jarvis", language="es")
            self.assertTrue(wav_qwen.startswith(b"RIFF"))
            self.assertEqual(fake_qwen.calls[0][1], "Spanish")
            self.assertIn("España", fake_qwen.calls[0][2])

            piper_only = AutoTTS(qwen3=None, kokoro=None, piper=piper, backend="piper")
            self.assertEqual(piper_only.info()["engine"], "piper")
            wav_piper = piper_only.synthesize("Hola desde Piper.", persona="roberto", language="es")
            self.assertTrue(wav_piper.startswith(b"RIFF"))

            disabled = AutoTTS(qwen3=qwen, kokoro=kokoro, piper=piper, backend="none")
            self.assertFalse(disabled.available())

    def test_web_setup_wizard_serves_ui_enforces_csrf_and_writes_profile(self):
        with TemporaryDirectory() as directory:
            state = Path(directory)
            hw = HardwareInfo("Linux", "x86_64", 20, 64.0, "NVIDIA GeForce RTX 5070 Ti", 16303, "12.0", True, False)
            csrf = "test-setup-token-123"
            server = ThreadingHTTPServer(
                ("127.0.0.1", 0),
                create_web_handler(state, Path(__file__).resolve().parent.parent, hw, "studio", csrf),
            )
            port = server.server_port
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            try:
                conn = HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/")
                resp = conn.getresponse()
                html = resp.read().decode()
                self.assertEqual(resp.status, 200)
                self.assertIn("RTX 5070 Ti", html)
                self.assertIn("Studio", html)

                conn.request("POST", "/apply", json.dumps({"profile": "studio", "install": False}),
                             {"Content-Type": "application/json"})
                self.assertEqual(conn.getresponse().status, 403)

                conn.request("POST", "/apply", json.dumps({"profile": "studio", "install": False}),
                             {"Content-Type": "application/json", "X-Setup-Token": csrf})
                resp = conn.getresponse()
                data = json.loads(resp.read())
                self.assertEqual(resp.status, 200)
                self.assertTrue(data["ok"])
                self.assertEqual(load_config(state).voice_profile, "studio")
                conn.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)

    def test_control_status_and_unload_vram_against_running_gateway(self):
        from gateway.control import get_status, unload_vram
        with TemporaryDirectory() as directory:
            state = Path(directory)
            token = "c" * 43
            (state / "device-token").write_text(token)
            paths = Paths(state / "jarvis")
            paths.jarvis.mkdir()
            fake_tts = KokoroTTS(state / "tts", idle_unload_seconds=0, loader=lambda *_: FakeKokoro())
            fake_tts.synthesize("Warm up", language="en")
            self.assertIsNotNone(fake_tts._engine)
            gw = Gateway(
                Store(state / "jobs.sqlite"), paths,
                lambda *_: Decision("gpt-6.2-sol", "medium", "routine"),
                lambda cwd: None, lambda: normalize_quotas({}),
                tts=fake_tts,
            )
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler(gw, token))
            port = server.server_port
            (state / "config.toml").write_text(f"[server]\nport = {port}\n\n[voice]\nprofile = \"studio\"\n")
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            try:
                st = get_status(state)
                self.assertTrue(st["running"])
                self.assertEqual(st["profile"], "studio")
                res = unload_vram(state)
                self.assertTrue(res["ok"])
                self.assertIsNone(fake_tts._engine)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)
                gw.worker.shutdown()


if __name__ == "__main__":
    unittest.main()
