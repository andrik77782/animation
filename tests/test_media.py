"""T3: тести на чисту функцiю media.ltx_frames (формула кадрiв LTX, AGENTS.md роздiл 2).
Додатково R3: media.pcm_sha256 — хеш PCM-даних WAV (зліпок входів кроків 03/03b/04).

Модуль у tools/ не є пакетом — тому завантаження через importlib.util.spec_from_file_location.
Мережi/GPU/ComfyUI не потрiбнi: media iмпортує важкi залежностi лише всерединi функцiй.
"""
import hashlib
import importlib.util
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name, relpath):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / relpath))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


media = _load("media_under_test", "tools/media.py")

# Реальнi значення з логiв прогону (24 fps): 3.708 c -> 89, 2.708 c -> 65, 3.375 c -> 81.
KNOWN = [(2.95, 89), (1.925, 65), (2.8, 81)]


class TestLtxFramesKnown(unittest.TestCase):
    def test_known_values_from_logs(self):
        for duration, expected in KNOWN:
            with self.subTest(duration=duration):
                self.assertEqual(media.ltx_frames(duration), expected)


class TestLtxFramesInvariants(unittest.TestCase):
    def test_twenty_durations_rule_8k_plus_1_and_cover_duration(self):
        n = 20
        for i in range(n):
            duration = round(0.5 + i * (11.5 / (n - 1)), 3)   # 0.5 ... 12.0
            frames = media.ltx_frames(duration)
            with self.subTest(duration=duration, frames=frames):
                self.assertEqual(frames % 8, 1, "правило 8*k+1 порушено")
                self.assertGreaterEqual(frames / 24, duration + 0.5)


class TestPcmSha256(unittest.TestCase):
    """R3: media.pcm_sha256 — той самий хеш PCM, що 01 пише у scenes.json."""

    def test_pcm_sha256_matches_hashlib_over_known_pcm(self):
        pcm = bytes(range(256)) * 7                 # 1792 baitiv = 896 semaativ PCM16
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "scene_0.wav"
            with wave.open(str(path), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(22050)
                wf.writeframes(pcm)
            self.assertEqual(media.pcm_sha256(path), hashlib.sha256(pcm).hexdigest())


if __name__ == "__main__":
    unittest.main()
