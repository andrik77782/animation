# -*- coding: utf-8 -*-
"""R5: тести на чисту функцiю 04_assemble.background_problem (гейт фону).

Модуль кроку не є пакетом (і починається з цифри), тому завантаження через
importlib.util.spec_from_file_location (як у tests/test_media.py). Сама функцiя
чиста: їй передають злiпок входiв, хеш графа i бажану тривалiсть — без файлової
системи, мережi та ComfyUI. Вертає None (фон свiжий) або людське повідомлення.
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


asm = _load("assemble_under_test", "04_assemble.py")
media = _load("media_for_background_gate_test", "tools/media.py")

CUR_SHA = "a" * 64
OTHER_SHA = "b" * 64
WANT = 17.208


def fresh(**over):
    """Злiпок у свiжому форматi: усi поля збiгаються з контрактом 03."""
    m = {"kind": "background_music", "graph_sha256": CUR_SHA,
         "prompt": media.MUSIC_PROMPT, "seed": media.MUSIC_SEED, "duration": WANT}
    m.update(over)
    return m


class TestFreshMeta(unittest.TestCase):
    """a) свiжий meta -> None."""

    def test_fresh_meta_returns_none(self):
        self.assertIsNone(asm.background_problem(fresh(), CUR_SHA, WANT))

    def test_duration_rounding_within_tolerance_is_none(self):
        self.assertIsNone(asm.background_problem(fresh(duration=17.2084), CUR_SHA, 17.208))


class TestGraphSha(unittest.TestCase):
    """b) iнший graph_sha256 -> повiдомлення з iменем графа."""

    def test_other_graph_sha_is_reported(self):
        msg = asm.background_problem(fresh(graph_sha256=OTHER_SHA), CUR_SHA, WANT)
        self.assertIsNotNone(msg)
        self.assertIn(asm.AUDIO_GRAPH.name, msg)

    def test_missing_graph_sha_is_reported(self):
        self.assertIsNotNone(asm.background_problem({"duration": WANT}, CUR_SHA, WANT))


class TestDuration(unittest.TestCase):
    """c) duration з формули: 17.208 проти 17.208 -> None, 17.000 -> повiдомлення."""

    def test_exact_match_is_none(self):
        self.assertIsNone(asm.background_problem(fresh(duration=17.208), CUR_SHA, 17.208))

    def test_mismatch_is_reported(self):
        msg = asm.background_problem(fresh(duration=17.000), CUR_SHA, 17.208)
        self.assertIsNotNone(msg)
        self.assertIn("03_comfy_runner.py", msg)

    def test_none_duration_gives_message_not_exception(self):
        self.assertIsNotNone(asm.background_problem(fresh(duration=None), CUR_SHA, WANT))

    def test_non_numeric_duration_gives_message_not_exception(self):
        for bad in ["abc", "", "17,208", [17.208], {}]:
            with self.subTest(duration=bad):
                self.assertIsNotNone(asm.background_problem(fresh(duration=bad), CUR_SHA, WANT))

    def test_missing_duration_counts_as_zero_and_is_reported(self):
        m = fresh()
        del m["duration"]
        self.assertIsNotNone(asm.background_problem(m, CUR_SHA, WANT))


class TestPromptSeed(unittest.TestCase):
    """d) iнший prompt / iнший seed -> повiдомлення; legacy без них -> None."""

    def test_other_prompt_is_reported(self):
        self.assertIsNotNone(asm.background_problem(fresh(prompt="techno banger"), CUR_SHA, WANT))

    def test_other_seed_is_reported(self):
        self.assertIsNotNone(asm.background_problem(fresh(seed=7), CUR_SHA, WANT))

    def test_legacy_meta_without_prompt_and_seed_is_none(self):
        m = {"graph_sha256": CUR_SHA, "duration": WANT}
        self.assertIsNone(asm.background_problem(m, CUR_SHA, WANT))


class TestContractConstants(unittest.TestCase):
    """Контракт музики живе в tools/media.py — обидва кроки беруть його звiтти."""

    def test_constants_values(self):
        self.assertEqual(media.MUSIC_SEED, 42)
        self.assertIn("ukulele", media.MUSIC_PROMPT)

    def test_runner_reads_constants_from_media(self):
        runner = (ROOT / "03_comfy_runner.py").read_text(encoding="utf-8-sig")
        self.assertIn("MUSIC_PROMPT = media.MUSIC_PROMPT", runner)
        self.assertIn("media.MUSIC_SEED", runner)
        self.assertNotIn("MUSIC_PROMPT = (", runner)


if __name__ == "__main__":
    unittest.main()
