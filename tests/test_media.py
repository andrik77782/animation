"""T3: тести на чисту функцiю media.ltx_frames (формула кадрiв LTX, AGENTS.md роздiл 2).

Модуль у tools/ не є пакетом — тому завантаження через importlib.util.spec_from_file_location.
Мережi/GPU/ComfyUI не потрiбнi: media iмпортує важкi залежностi лише всерединi функцiй.
"""
import importlib.util
import unittest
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


if __name__ == "__main__":
    unittest.main()
