"""R2: тести на 01_generate_voice.publish_atomic — атомарна публікація tmp -> target.

Модуль кроку не є пакетом (і починається з цифри), тому завантаження через
importlib.util.spec_from_file_location (як у tests/test_media.py). Мережі/GPU не
потрібні: publish_atomic працює лише з локальними файлами, тож усі випадки
крутяться у tempfile.TemporaryDirectory і прибираються за собою.
"""
import ast
import importlib.util
import inspect
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name, relpath):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / relpath))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


voice = _load("voice_under_test", "01_generate_voice.py")


class TestPublishAtomicSuccess(unittest.TestCase):
    """a) успіх: target переписується з tmp, ні tmp, ні .bak не лишається."""

    def test_success_replaces_target_and_leaves_no_bak(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            tmp = root / ".scene_0.wav.tmp"
            target = root / "scene_0.wav"
            tmp.write_bytes(b"new")
            target.write_bytes(b"old")

            voice.publish_atomic([(tmp, target)])

            self.assertEqual(target.read_bytes(), b"new")
            self.assertFalse(tmp.exists())
            self.assertFalse((root / "scene_0.wav.bak").exists())

    def test_target_created_when_absent(self):
        """b) target не існував -> створюється з tmp, сторонніх файлів не лишається."""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            tmp = root / ".scene_1.wav.tmp"
            target = root / "scene_1.wav"
            tmp.write_bytes(b"new")
            self.assertFalse(target.exists())

            voice.publish_atomic([(tmp, target)])

            self.assertTrue(target.exists())
            self.assertEqual(target.read_bytes(), b"new")
            self.assertFalse(tmp.exists())
            self.assertFalse((root / "scene_1.wav.bak").exists())

    def test_several_pairs_all_published(self):
        """c) кілька пар -> опубліковані всі (scenes.json + wav-и однією публікацією)."""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            pairs = []
            for i in range(3):
                tmp = root / f".scene_{i}.wav.tmp"
                target = root / f"scene_{i}.wav"
                tmp.write_bytes(f"new{i}".encode())
                target.write_bytes(f"old{i}".encode())
                pairs.append((tmp, target))

            voice.publish_atomic(pairs)

            for i in range(3):
                with self.subTest(i=i):
                    self.assertEqual((root / f"scene_{i}.wav").read_bytes(), f"new{i}".encode())
                    self.assertFalse((root / f".scene_{i}.wav.tmp").exists())
                    self.assertFalse((root / f"scene_{i}.wav.bak").exists())


class TestPublishAtomicRollback(unittest.TestCase):
    """d) збій на другій парі: обидва target зі старим вмістом, .bak немає."""

    def test_failure_rolls_back_already_published_target(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            tmp1 = root / ".scene_0.wav.tmp"
            target1 = root / "scene_0.wav"
            tmp2 = root / ".scene_1.wav.tmp"          # навмисно не створюємо
            target2 = root / "scene_1.wav"
            tmp1.write_bytes(b"new0")
            target1.write_bytes(b"old0")
            target2.write_bytes(b"old1")

            with self.assertRaises(OSError):
                voice.publish_atomic([(tmp1, target1), (tmp2, target2)])

            # перша пара встигла опублікуватись -> відкат повертає старий вміст
            self.assertEqual(target1.read_bytes(), b"old0")
            self.assertEqual(target2.read_bytes(), b"old1")
            self.assertFalse((root / "scene_0.wav.bak").exists())
            self.assertFalse((root / "scene_1.wav.bak").exists())
            # tmp першої пари був переміщений у target і на відкаті прибраний
            self.assertFalse(tmp1.exists())


class TestCallSitesMatchSignature(unittest.TestCase):
    """Р2: сигнатура і місце виклику мають збігатися — py_compile цего не ловить.

    Клас помилки: write_full_dialogue отримав третій параметр (tmp_scene), а виклик
    у main лишився двохаргументним. Тому перевіряємо і сигнатуру, і всі
    виклики цієї функції в самому файлі через ast.
    """

    def test_write_full_dialogue_call_sites_match_signature(self):
        sig = inspect.signature(voice.write_full_dialogue)
        self.assertEqual(list(sig.parameters), ["count", "sample_rate", "tmp_scene"])

        src = ROOT / "01_generate_voice.py"
        tree = ast.parse(src.read_text(encoding="utf-8-sig"), filename=str(src))
        calls = [n for n in ast.walk(tree)
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                 and n.func.id == "write_full_dialogue"]
        self.assertTrue(calls, "у модулі 01 не знайшов жодного виклику write_full_dialogue")
        for node in calls:
            with self.subTest(lineno=node.lineno):
                self.assertEqual(len(node.args), 3,
                                 "виклик має передавати count, sample_rate, tmp_scene")
                self.assertEqual(node.keywords, [])
                sig.bind(*node.args)   # така сама перевірка аргументів, яку зробив би Python


if __name__ == "__main__":
    unittest.main()
