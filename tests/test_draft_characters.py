# -*- coding: utf-8 -*-
"""C1: тести на parse_draft / build_variant_prompt з 05_generate_characters.py.

Тестують РЕАЛЬНИЙ чернетка.txt, а не вигаданий формат: англійський промт там
приклеєний до рядка «Фішка:» без пробілу (після крапки), тож парсинг шукає останню
кириличну літеру. Мережі/GPU не потрібні — parse_draft, build_variant_prompt і
variant_seed чисті; read_index/merge_index/write_json_atomic/build_contact_sheet —
працюють лише з tempdir (PIL викликаємо тестом (f)). Мережі/GPU ніде не потрібні.

Модуль кроку не є пакетом (і починається з цифри), тому завантаження через
importlib.util.spec_from_file_location (як у tests/test_media.py).
"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent


def _load(name, relpath):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / relpath))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gen = _load("gen_characters_under_test", "05_generate_characters.py")

DRAFT = ROOT / "чернетка.txt"

# slug -> ключове слово тварини, яке мусить лишитися в промті будь-якого варіанта.
SLUG_KEYWORDS = {
    "georgie": "giraffe",
    "elly": "elephant",
    "tygo": "tiger",
    "bobby": "hippo",
}


# slug -> останнє слово «Фiшки»: парсинг мусить залишити його ПОВНИМ.
FEATURE_TAIL = {
    "georgie": "кабіни",
    "elly": "вода",
    "tygo": "ззаду",
    "bobby": "бегемота",
}


def _parse():
    return gen.parse_draft(DRAFT)


class TestParseDraft(unittest.TestCase):
    def setUp(self):
        self.assertTrue(DRAFT.exists(), "чернетка.txt не знайдено")
        self.style, self.chars = _parse()
        self.by_slug = {c["slug"]: c for c in self.chars}

    def test_exactly_four_heroes(self):
        self.assertEqual(len(self.chars), 4, "у чернетка.txt має бути рівно 4 герої")

    def test_slugs(self):
        self.assertEqual(sorted(self.by_slug), sorted(SLUG_KEYWORDS))

    def test_prompt_contains_animal_keyword(self):
        for slug, kw in SLUG_KEYWORDS.items():
            with self.subTest(slug=slug):
                self.assertIn(kw, self.by_slug[slug]["prompt"].lower())

    def test_fields_not_empty(self):
        for c in self.chars:
            with self.subTest(slug=c["slug"]):
                for field in ("title_uk", "title_en", "feature", "name", "prompt"):
                    self.assertTrue(str(c[field]).strip(), f"{c['slug']}: поле {field} порожнє")

    def test_style_has_marker_and_no_ar(self):
        self.assertIn("cute hybrid animal-vehicle character", self.style)
        self.assertNotIn("--ar", self.style)

    def test_prompt_has_no_ar_left(self):
        for c in self.chars:
            with self.subTest(slug=c["slug"]):
                self.assertNotIn("--ar", c["prompt"])

    def test_style_not_duplicated_into_prompt(self):
        # усі 4 промти вже несуть стиль -> глобальний стиль дописувати не треба
        for c in self.chars:
            with self.subTest(slug=c["slug"]):
                self.assertTrue(any(m in c["prompt"] for m in gen.STYLE_MARKERS),
                                f"{c['slug']}: у промті немає маркера стилю")

    def test_feature_keeps_the_whole_last_word(self):
        # «Фішка: …кабіни.Cute …» — остання кирилична лiтера належить feature
        for slug, tail in FEATURE_TAIL.items():
            with self.subTest(slug=slug):
                feature = self.by_slug[slug]["feature"]
                self.assertTrue(feature.endswith(tail), feature)
                # фiшка повнiстю українська: англiйський промт не просочується в неї
                self.assertNotRegex(feature, "[A-Za-z]")
                self.assertRegex(feature, "[а-яіїєґА-ЯІЇЄҐ]$")

    def test_prompt_is_the_english_part_only(self):
        # «Фішка» не повинна залишити кирилицю в промті (вона приклеєна без пробілу)
        for c in self.chars:
            with self.subTest(slug=c["slug"]):
                self.assertFalse(gen.CYRILLIC_RE.search(c["prompt"]),
                                 f"{c['slug']}: у промті залишилася кирилиця")


class TestApplyStyle(unittest.TestCase):
    """Глобальний стиль дописується через кому — і лише коли його ще немає в промтi."""

    def test_style_is_appended_with_a_comma_separator(self):
        self.assertEqual(gen.apply_style("some prompt", "cute style"), "some prompt, cute style")

    def test_marker_already_present_leaves_prompt_untouched(self):
        self.assertEqual(gen.apply_style("prompt with 3D cartoon style", "cute style"),
                         "prompt with 3D cartoon style")

    def test_marker_other_form_leaves_prompt_untouched(self):
        self.assertEqual(
            gen.apply_style("prompt with cute hybrid animal-vehicle character", "cute style"),
            "prompt with cute hybrid animal-vehicle character")

    def test_empty_style_changes_nothing(self):
        self.assertEqual(gen.apply_style("some prompt", ""), "some prompt")


class TestVariantPrompts(unittest.TestCase):
    def setUp(self):
        self.style, self.chars = _parse()

    def test_ten_variants_give_ten_distinct_prompts(self):
        for c in self.chars:
            prompts = [gen.build_variant_prompt(c, i) for i in range(10)]
            with self.subTest(slug=c["slug"]):
                self.assertEqual(len(prompts), 10)
                self.assertEqual(len(set(prompts)), 10, "10 варіантів мають різні промти")

    def test_every_prompt_keeps_framing_or_closeup(self):
        for c in self.chars:
            for i in range(10):
                p = gen.build_variant_prompt(c, i)
                with self.subTest(slug=c["slug"], variant=i + 1):
                    self.assertTrue("front three-quarter view" in p or "close-up portrait" in p, p)

    def test_identity_keyword_survives_every_variant(self):
        for c in self.chars:
            kw = SLUG_KEYWORDS[c["slug"]]
            for i in range(10):
                with self.subTest(slug=c["slug"], variant=i + 1):
                    self.assertIn(kw, gen.build_variant_prompt(c, i).lower())

    def test_seeds_unique_within_hero(self):
        for c in self.chars:
            seeds = [gen.variant_seed(c, i) for i in range(10)]
            with self.subTest(slug=c["slug"]):
                self.assertEqual(len(set(seeds)), 10)
                self.assertEqual(seeds[0], 42 + c["index"] * 100_000)

    def test_variants_beyond_ten_are_concept_variations(self):
        slug, directive = gen.variant_spec(10)
        self.assertEqual(slug, "concept_11")
        self.assertIn("concept variation 11", directive)

    def test_no_glued_words_or_double_commas(self):
        # прибираємо фразу ракурса — список не повинен злипатися в одне слово
        for c in self.chars:
            for i in range(10):
                p = gen.build_variant_prompt(c, i)
                with self.subTest(slug=c["slug"], variant=i + 1):
                    self.assertNotIn(", ,", p)
                    self.assertNotIn("  ", p)
                    self.assertFalse(p.endswith(","))

    def test_variant_filename_pattern(self):
        self.assertEqual(gen.variant_filename(0, "classic"), "variant_01_classic.png")


class TestModuleHelpers(unittest.TestCase):
    """C2: merge/read index, порожнiй --only, directive попереду, геометрiя sheet, seed.

    Усе офлайн: файловi тести — у tempdir, мережi/GPU не чiпаємо.
    """

    def setUp(self):
        self.style, self.chars = _parse()
        self.by_slug = {c["slug"]: c for c in self.chars}

    # (a)
    def test_only_empty_slug_list_dies_and_duplicates_collapse(self):
        with self.assertRaises(SystemExit):
            gen.filter_characters(self.chars, ",")
        with self.assertRaises(SystemExit):
            gen.filter_characters(self.chars, " , ")
        self.assertEqual(len(gen.filter_characters(self.chars, "georgie,georgie")), 1)

    # (b)
    def test_variant_directive_stands_before_the_base_prompt(self):
        hero = self.chars[0]
        p = gen.build_variant_prompt(hero, 0)
        self.assertTrue(p.startswith("front three-quarter view"), p)
        self.assertIn(SLUG_KEYWORDS[hero["slug"]], p.lower())
        self.assertIn(hero["title_en"].split()[0].lower(), p.lower())
        # directive варiанта має бути першим i для фактурного варiанта
        pm = gen.build_variant_prompt(hero, 3)
        self.assertTrue(pm.startswith("front three-quarter view, soft matte paint finish"), pm)

    # (c)
    def test_seeds_unique_across_all_heroes(self):
        seeds = [gen.variant_seed(c, i) for c in self.chars for i in range(10)]
        self.assertEqual(len(seeds), 40)
        self.assertEqual(len(set(seeds)), 40, "seed-и не повиннi колiзувати мiж героями")

    # (d)
    def test_read_index_tolerates_missing_and_broken_files(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            self.assertEqual(gen.read_index(td / "nope.json"), {})
            broken = td / "broken.json"
            broken.write_text("{це не json,,,", encoding="utf-8")
            self.assertEqual(gen.read_index(broken), {})
            notalist = td / "notalist.json"
            notalist.write_text(json.dumps({"characters": {"georgie": []}}), encoding="utf-8")
            self.assertEqual(gen.read_index(notalist), {})
            good = td / "good.json"
            good.write_text(json.dumps({"characters": [{"slug": "elly", "n": 7}]},
                                       ensure_ascii=False), encoding="utf-8")
            self.assertEqual(gen.read_index(good), {"elly": {"slug": "elly", "n": 7}})

    def test_merge_index_keeps_heroes_this_run_didnt_touch(self):
        georgie, elly = {"georgie": {"slug": "georgie"}}, {"elly": {"slug": "elly"}}
        merged = gen.merge_index(georgie, elly)
        self.assertEqual([c["slug"] for c in merged], ["georgie", "elly"])
        self.assertEqual(gen.merge_index({"georgie": {"n": 1}}, {"georgie": {"n": 2}}), [{"n": 2}])

    # (e)
    def test_write_json_atomic_leaves_no_tmp_behind(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "index.json"
            gen.write_json_atomic(target, {"ok": True})
            self.assertTrue(target.exists())
            self.assertEqual(list(Path(td).glob("*.tmp")), [])
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True})

    # (f)
    def test_contact_sheet_geometry_and_missing_cells(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            a, b = td / "a.png", td / "b.png"
            Image.new("RGB", (64, 64), (10, 20, 30)).save(a)
            Image.new("RGB", (64, 64), (30, 20, 10)).save(b)
            out = td / "sheet.png"
            gen.build_contact_sheet([("classic", a), ("chunky", b), ("sleek", None)], out)
            self.assertTrue(out.exists())
            with Image.open(out) as im:
                self.assertEqual(im.size, (5 * 512, 2 * 512), "3 клiтинки -> 5x2 з мiнiмум 2 рядкiв")
            self.assertEqual(list(td.glob("*.tmp.png")), [], "тимчасовий PNG прибирається у finally")

    # (g)
    def test_hero_without_an_english_prompt_dies(self):
        with tempfile.TemporaryDirectory() as td:
            draft = Path(td) / "draft.txt"
            draft.write_text(
                ", cute hybrid animal-vehicle character, 3D cartoon style\n"
                "\n"
                "• Герой 9: Нова Машина (New Vehicle). Ім'я: Хтось — Someone\n"
                "• Герой 10: Інша Машина (Other Vehicle). Ім'я: Інший — Other\n"
                "Фішка: щось цим самим рядком.Cute animal-vehicle character with big expressive eyes on the roof\n",
                encoding="utf-8")
            with self.assertRaises(SystemExit):
                gen.parse_draft(draft)


if __name__ == "__main__":
    unittest.main()
