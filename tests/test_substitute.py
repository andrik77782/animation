"""T3: тести на чисту функцiю substitute з 03_comfy_runner.py (запис через importlib).

Мережi/GPU/ComfyUI не чiпаємо: iмпорт модуля мережi не робить (requests iмпортується,
але запити лише всерединi функцiй, якi ми не викличемо).

Один тест позначений @unittest.expectedFailure — вiн ловить реальну помилку:
у вбудований плейсхолдер значення вставляється без екранування, тому
json.loads падає, якщо значення мiстить лапки. Виправлення — задача T4.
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


runner = _load("runner_under_test", "03_comfy_runner.py")
substitute = runner.substitute


class TestSubstituteTypePreservation(unittest.TestCase):
    def test_number_keeps_its_type(self):
        out = substitute({"a": "{{N}}"}, {"N": 5})
        self.assertEqual(out, {"a": 5})
        self.assertIsInstance(out["a"], int)


class TestSubstituteEmbedded(unittest.TestCase):
    def test_embedded_placeholder_plain_value(self):
        out = substitute({"b": "x {{S}} y"}, {"S": "hi"})
        self.assertEqual(out, {"b": "x hi y"})


class TestSubstituteUnfilled(unittest.TestCase):
    def test_unfilled_placeholder_raises(self):
        with self.assertRaises(RuntimeError):
            substitute({"c": "{{MISSING}}"}, {})


class TestSubstituteEscaping(unittest.TestCase):
    @unittest.expectedFailure   # ловимо реальну помилку; правка у T4
    def test_embedded_placeholder_value_with_quotes(self):
        value = 'вiн сказав "стоп"'
        out = substitute({"b": "x {{S}} y"}, {"S": value})
        self.assertEqual(out, {"b": "x " + value + " y"})


if __name__ == "__main__":
    unittest.main()
