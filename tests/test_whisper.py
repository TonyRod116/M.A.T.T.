import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

from gateway.whisper import Whisper, VoiceError


def wav(samples=b"\xe8\x03" * 8000, *, rate=16000):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as stream:
        stream.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        stream.writeframes(samples)
    return buffer.getvalue()


class WhisperTests(unittest.TestCase):
    def test_runs_one_cpu_process_with_auto_language_and_removes_audio(self):
        with TemporaryDirectory() as directory:
            engine = Whisper(Path(directory))
            for path in (engine.binary, engine.model):
                path.touch()
            engine.binary.chmod(0o700)

            def finish(command, **options):
                self.assertIn("-ng", command)
                self.assertEqual(command[command.index("-l") + 1], "auto")
                self.assertEqual(command[command.index("-ac") + 1], "256")
                self.assertEqual(options["timeout"], 30)
                audio = Path(command[command.index("-f") + 1])
                with wave.open(str(audio)) as stream:
                    self.assertEqual(stream.getframerate(), 16000)
                audio.with_suffix(".json").write_text(json.dumps({
                    "result": {"language": "es"}, "transcription": [{"text": " Abre MATT. "}],
                }))
                return None

            with patch("gateway.whisper.subprocess.run", side_effect=finish) as run:
                self.assertEqual(engine.transcribe(wav()), {"language": "es", "text": "Abre MATT."})
                audio = Path(run.call_args.args[0][run.call_args.args[0].index("-f") + 1])
                self.assertFalse(audio.parent.exists())

    def test_rejects_non_audio_wrong_sample_rate_silence_and_long_audio(self):
        with TemporaryDirectory() as directory:
            engine = Whisper(Path(directory))
            with patch.object(engine, "available", return_value=True), patch("gateway.whisper.subprocess.run") as run:
                for data in (b"not a wave", wav(rate=44100), wav(b"\0\0" * 8000),
                             wav(b"\xe8\x03" * 480001), wav()[:-10]):
                    with self.subTest(length=len(data)), self.assertRaises(VoiceError):
                        engine.transcribe(data)
                run.assert_not_called()

    def test_refuses_parallel_recordings(self):
        with TemporaryDirectory() as directory:
            engine = Whisper(Path(directory))
            with patch.object(engine, "available", return_value=True), engine.slot:
                with self.assertRaises(VoiceError) as failure:
                    engine.transcribe(wav())
                self.assertEqual(failure.exception.status, 429)
