"""T3: тести на parse_prompts з 02_generate_images.py на РЕАЛЬНОМУ promts.txt.

Мережi/GPU не чiпаємо: модуль iмпортується з фактичного шляху, мережевi виклики
лише всерединi функцiй, якi ми не запускаємо (PIL i requests доступнi у venv).
parse_prompts() читає ROOT/promts.txt — ROOT рахується вiд файлу модуля, тому
iмпорт через importlib дає той самий файл, що i пайплайн.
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


gen = _load("gen_under_test", "02_generate_images.py")

HEROES = ["hero1", "hero2", "hero3", "hero4"]
SCENES = ["scene_0", "scene_1", "scene_2", "scene_3", "scene_4"]


class TestParsePrompts(unittest.TestCase):
    def setUp(self):
        self.assertTrue((ROOT / "promts.txt").exists(), "promts.txt не знайдено")
        self.style, self.heroes, self.scenes = gen.parse_prompts()

    def test_style_suffix_not_empty(self):
        self.assertTrue(self.style.strip(), "стильовий суфiкс порожнiй")

    def test_four_heroes(self):
        self.assertEqual(sorted(self.heroes), HEROES)
        for h in HEROES:
            with self.subTest(hero=h):
                self.assertTrue(self.heroes[h].strip(), f"{h}: опис порожнiй")

    def test_scenes_present(self):
        for s in SCENES:
            with self.subTest(scene=s):
                self.assertIn(s, self.scenes)
                heroes, prompt = self.scenes[s]
                self.assertTrue(heroes, f"{s}: немає списку героїв")
                self.assertTrue(prompt.strip(), f"{s}: порожнiй промпт")

    def test_scene_heroes_resolve_to_table(self):
        for s in SCENES:
            for h in self.scenes[s][0]:
                with self.subTest(scene=s, hero=h):
                    self.assertIn(h, self.heroes, f"{s} посилається на невідомого героя {h}")


if __name__ == "__main__":
    unittest.main()
