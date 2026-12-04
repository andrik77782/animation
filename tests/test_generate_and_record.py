"""R4: тести на 02_generate_images — generate_and_record, порядок рефів, arg_value.

Модуль кроку не є пакетом (і починається з цифри), тому завантаження через
importlib.util.spec_from_file_location (як у tests/test_media.py). Мережі/GPU не
потрібні: run_graph підміняємо своєю функцією, тож усі випадки крутяться у
tempfile.TemporaryDirectory і прибираються за собою.
"""
import ast
import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name, relpath):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / relpath))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = _load("gen_images_under_test", "02_generate_images.py")

INPUTS = {"kind": "keyframe", "scene": 0, "prompt": "hero walks", "seed": 42}


class TestGenerateAndRecord(unittest.TestCase):
    """a) generate_and_record = ЄДИНА точка: файл + sidecar свіжості разом."""

    def setUp(self):
        self._real_run_graph = gen.run_graph

    def tearDown(self):
        gen.run_graph = self._real_run_graph

    def test_writes_artifact_and_sidecar(self):
        def fake_run_graph(graph, expect):
            return Path(expect).write_bytes(b"png")

        gen.run_graph = fake_run_graph
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "scene_0.png"
            gen.generate_and_record({}, out, INPUTS)
            self.assertTrue(out.exists(), "generate_and_record не створив сам файл")
            self.assertTrue(gen.artifacts.meta_path(out).exists(),
                            "generate_and_record не написав sidecar")
            self.assertTrue(gen.artifacts.is_fresh(out, INPUTS))
            # інший зліпок входів -> вже не свіжий
            self.assertFalse(gen.artifacts.is_fresh(out, dict(INPUTS, seed=43)))

    def test_sidecar_matches_bytes_written_by_run_graph(self):
        """Sidecar хешує саме той байт-потік, який лишив run_graph, а не щось інше."""
        def fake_run_graph(graph, expect):
            return Path(expect).write_bytes(b"real payload")

        gen.run_graph = fake_run_graph
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "sheet.png"
            gen.generate_and_record({}, out, INPUTS)
            meta = gen.artifacts.read_meta(out)
            self.assertIsNotNone(meta)
            self.assertEqual(meta["artifact"], out.name)
            self.assertTrue(gen.artifacts.is_fresh(out, INPUTS))
            out.write_bytes(b"tampered payload")
            self.assertFalse(gen.artifacts.is_fresh(out, INPUTS))


class TestRefOrderIsPartOfFingerprint(unittest.TestCase):
    """b) порядок слотів входить у канонічний зліпок (перестановка героїв = stale)."""

    def test_reordered_refs_change_the_fingerprint(self):
        saved = gen.CHARACTERS_DIR
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "hero1.png").write_bytes(b"aaa")
            (root / "hero2.png").write_bytes(b"bbb")
            gen.CHARACTERS_DIR = root
            try:
                a = gen.keyframe_inputs(0, ["hero1", "hero2"], "p", 2, "multiref")["refs"]
                b = gen.keyframe_inputs(0, ["hero2", "hero1"], "p", 2, "multiref")["refs"]
                self.assertNotEqual(a, b, "refs має бути впорядкованим списком, а не dict")
                self.assertEqual([r["hero"] for r in a], ["hero1", "hero2"])
                self.assertEqual([r["hero"] for r in b], ["hero2", "hero1"])
            finally:
                gen.CHARACTERS_DIR = saved


class TestArgValue(unittest.TestCase):
    """c) прапорець без значення — зрозуміла помилка, а не IndexError."""

    def test_flag_without_value_exits(self):
        with self.assertRaises(SystemExit):
            gen.arg_value(["--refs"], "--refs")

    def test_flag_with_value(self):
        self.assertEqual(gen.arg_value(["--refs", "montage"], "--refs"), "montage")

    def test_absent_flag_is_none(self):
        self.assertIsNone(gen.arg_value(["--force"], "--refs"))


class TestMainRoutesThroughGenerateAndRecord(unittest.TestCase):
    """BLOCKER: у main не повинно залишитися голих run_graph(...) — тільки wrapper."""

    def test_main_has_no_bare_run_graph_calls(self):
        tree = ast.parse((ROOT / "02_generate_images.py").read_text(encoding="utf-8-sig"),
                         filename=str(ROOT / "02_generate_images.py"))
        main = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"]
        self.assertTrue(main, "у модулі 02 не знайшов main()")
        calls = [n for n in ast.walk(main[0])
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
        names = [n.func.id for n in calls]
        self.assertNotIn("run_graph", names, "main викликає run_graph напряму")
        wrappers = [n for n in calls if isinstance(n.func, ast.Name) and n.func.id == "generate_and_record"]
        self.assertTrue(wrappers, "у main немає жодного виклику generate_and_record")
        for node in wrappers:
            with self.subTest(lineno=node.lineno):
                self.assertEqual(len(node.args), 3, "generate_and_record(graph, out, inputs)")
                self.assertEqual(node.keywords, [])


if __name__ == "__main__":
    unittest.main()
