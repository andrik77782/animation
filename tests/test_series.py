"""P2: тести на tools/series.py — CLI new / episode / lint / status.

Модуль завантажується через importlib.util.spec_from_file_location (як у
tests/test_workspace.py). Усі тести живуть у tempfile.TemporaryDirectory і
patch-ять REPO через mock — жодної мережі, GPU чи диска поза темпом.
"""
import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load(name, relpath):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / relpath))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


series = _load("series_under_test", "tools/series.py")


class SeriesTestBase(unittest.TestCase):
    """Загальна база: тимчасовий REPO + хелпери виклику main() із перехватом stdout."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name)
        self.patcher = mock.patch.object(series, "REPO", self.repo)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def run_main(self, argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = series.main(argv)
        return rc, buf.getvalue()

    def make_series(self, slug="chunky-friends"):
        rc, _ = self.run_main(["new", "Чанкі-Друзі", "--slug", slug])
        self.assertEqual(rc, 0)
        return self.repo / "series" / slug

    def make_episode(self, slug="chunky-friends", ep_slug="sadovyi-den",
                     scenes=5):
        self.make_series(slug)
        rc, _ = self.run_main(["episode", slug, "--number", "1",
                               "--slug", ep_slug, "--title", "Садовий день",
                               "--scenes", str(scenes)])
        self.assertEqual(rc, 0)
        return self.repo / "series" / slug / "episodes" / f"e01_{ep_slug}"


class TestNew(SeriesTestBase):
    """§3.1: new створює валідну серію; повторний new без --force падає."""

    def test_new_creates_series_and_cast(self):
        s_dir = self.make_series()
        sdata = json.loads((s_dir / "series.json").read_text(encoding="utf-8"))
        self.assertEqual(sdata["slug"], "chunky-friends")
        self.assertEqual(sdata["title"], "Чанкі-Друзі")
        self.assertEqual(sdata["fps"], 24)
        self.assertEqual(sdata["max_scene_sec"], 4.5)
        self.assertEqual(sdata["characters"], ["georgie", "elly", "tygo", "bobby"])
        self.assertTrue(sdata["style"].startswith(","))
        cast = json.loads((s_dir / "characters" / "cast.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(cast), ["bobby", "elly", "georgie", "tygo"])
        self.assertEqual(cast["tygo"]["voice"], "Mykyta")
        self.assertTrue((s_dir / "episodes").is_dir())

    def test_new_twice_without_force_dies(self):
        self.make_series()
        with self.assertRaises(SystemExit) as ctx:
            self.run_main(["new", "Ще раз", "--slug", "chunky-friends"])
        self.assertEqual(ctx.exception.code, 1)

    def test_new_invalid_slug_dies(self):
        with self.assertRaises(SystemExit) as ctx:
            self.run_main(["new", "X", "--slug", "Bad Slug"])
        self.assertEqual(ctx.exception.code, 1)


class TestEpisode(SeriesTestBase):
    """§3.2: episode створює eNN_slug з episode.json, poem.txt та promts.txt."""

    def test_episode_creates_skeleton(self):
        ep_dir = self.make_episode(scenes=3)
        self.assertTrue(ep_dir.is_dir())
        ep = json.loads((ep_dir / "episode.json").read_text(encoding="utf-8"))
        self.assertEqual(ep["number"], 1)
        self.assertEqual(ep["slug"], "sadovyi-den")
        self.assertEqual(ep["scenes"], 3)
        self.assertEqual(ep["status"], "planned")

    def test_episode_poem_has_n_lines(self):
        ep_dir = self.make_episode(scenes=3)
        lines = [l for l in (ep_dir / "poem.txt").read_text(encoding="utf-8").splitlines() if l.strip()]
        self.assertEqual(len(lines), 3)
        self.assertIn("наголоси", lines[0])

    def test_episode_promts_template(self):
        ep_dir = self.make_episode(scenes=2)
        text = (ep_dir / "promts.txt").read_text(encoding="utf-8")
        self.assertTrue(text.startswith(","))  # стиль першим рядком
        for hero in ("georgie", "elly", "tygo", "bobby"):
            self.assertIn(f"[{hero}]", text)
        for n in range(2):
            self.assertIn(f"[scene_{n}] heroes: georgie | prompt: (заповнити)", text)
            self.assertIn(f"[motion_{n}] (заповнити)", text)


class TestLint(SeriesTestBase):
    """§3.3–3.5: lint на ідеальному епізоді -> 0; ловить биті promts і довгі рядки."""

    def _perfect_episode(self, poem_lines=None, promts_lines=None, scenes=2):
        s_dir = self.make_series()
        ep_dir = s_dir / "episodes" / "e01_ok"
        ep_dir.mkdir(parents=True)
        (ep_dir / "episode.json").write_text(json.dumps(
            {"number": 1, "slug": "ok", "title": "Ок", "scenes": scenes,
             "status": "planned"}, ensure_ascii=False), encoding="utf-8")
        if poem_lines is None:
            poem_lines = [f"Короткий рядок {'а' * 3} про сонце." for _ in range(scenes)]
        (ep_dir / "poem.txt").write_text("\n".join(poem_lines) + "\n", encoding="utf-8")
        if promts_lines is None:
            promts_lines = [
                ", 3D cartoon render, cute --ar 16:9",
                "[georgie] Пацюк-довгожител у капелюсі",
                "[elly] Зайченя з великими вухами",
                "[tygo] Ведмеденя в шарфі",
                "[bobby] Пташка-дурничка",
                "[scene_0] heroes: georgie | prompt: сонячний сад",
                "[scene_1] heroes: elly | prompt: килимок",
                "[motion_0] медлена наїздка камерою",
                "[motion_1] стейтл-пан праворуч",
            ]
        (ep_dir / "promts.txt").write_text("\n".join(promts_lines) + "\n", encoding="utf-8")
        return ep_dir

    def test_lint_ok(self):
        self._perfect_episode()
        rc, out = self.run_main(["lint", "chunky-friends", "e01_ok"])
        self.assertEqual(rc, 0)
        self.assertIn("LINT OK", out)

    def test_lint_catches_broken_promts(self):
        self._perfect_episode(
            promts_lines=[
                ", style --ar 16:9",
                "[georgie] Пацюк",  # немає elly/tygo/bobby
                "[scene_0] heroes: georgie | prompt: сад",
                "[scene_1] | prompt: килимок",  # немає heroes:
                "[motion_0] наїздка",  # немає motion_1
            ])
        rc, out = self.run_main(["lint", "chunky-friends", "e01_ok"])
        self.assertEqual(rc, 1)
        self.assertIn("[elly]", out)
        self.assertIn("[motion_1]", out)
        self.assertIn("heroes:", out)

    def test_lint_syllable_heuristic(self):
        # склад = група голосних; апостроф/дефіс/пробіл розділяють склади
        long_line = "а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а"      # 27 складів -> fail
        warn_line = "а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а-а"            # 24 -> warn, exit 0
        self._perfect_episode(poem_lines=[warn_line, long_line])
        rc, out = self.run_main(["lint", "chunky-friends", "e01_ok"])
        self.assertEqual(rc, 1)
        self.assertIn("WARN", out)
        self.assertIn("> 26", out)

    def test_lint_after_voice(self):
        ep_dir = self._perfect_episode()
        s_dir = ep_dir.parent.parent
        (ep_dir / "scenes.json").write_text(json.dumps([
            {"id": 0, "duration": 2.9},
            {"id": 1, "duration": 5.2},
        ]), encoding="utf-8")
        rc, out = self.run_main(["lint", "chunky-friends", "e01_ok", "--after-voice"])
        self.assertEqual(rc, 1)
        self.assertIn("5.2", out)
        self.assertIn("сцена 1", out)


class TestPromote(SeriesTestBase):
    """§3: promote — варіанти -> locked-шлях characters/<hero>.png + sidecar meta."""

    def make_variants(self, slug="chunky-friends"):
        """Серія + тека variants з index.json у реальному форматі 05.

        Формат index.json (з characters/variants/index.json у репо):
        {"generated_at": ..., "graph_sha256": ...,
         "characters": [{"slug": "georgie", "name": ..., "title_uk": ...,
                         "variants": [{"file": "georgie/variant_01_classic.png",
                                        "variant": "classic", "seed": ..., "ok": true}]}]}
        """
        s_dir = self.make_series(slug)
        v_dir = s_dir / "characters" / "variants"
        v_dir.mkdir(parents=True)
        index = {
            "generated_at": "2026-12-04T00:00:00+00:00",
            "graph_sha256": "abc",
            "characters": [
                {
                    "slug": "georgie",
                    "name": "Жоржик — Georgie",
                    "title_uk": "Екскаватор-Жираф",
                    "variants": [{"file": "georgie/variant_01_classic.png",
                                  "variant": "classic", "seed": 100042, "ok": True}],
                },
            ],
        }
        (v_dir / "index.json").write_text(
            json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
        return s_dir, v_dir

    def test_promote_variant_copies_and_writes_meta(self):
        s_dir, v_dir = self.make_variants()
        src = v_dir / "georgie" / "variant_01_classic.png"
        src.parent.mkdir()
        src.write_bytes(b"PNGDATA")
        rc, out = self.run_main(["promote", "chunky-friends",
                                 "--variant", "georgie/variant_01_classic.png"])
        self.assertEqual(rc, 0)
        dst = s_dir / "characters" / "georgie.png"
        self.assertTrue(dst.is_file())
        self.assertEqual(dst.read_bytes(), b"PNGDATA")
        meta_path = s_dir / "characters" / "georgie.meta.json"
        self.assertTrue(meta_path.is_file())
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(meta["source_variant"], "georgie/variant_01_classic.png")
        self.assertIn("promoted_at", meta)
        self.assertIn("скопійовано", out)

    def test_promote_nothing_selected_and_no_index_dies(self):
        # Без --variant/--all: die з переліком героїв і варіантів.
        self.make_variants()
        with self.assertRaises(SystemExit) as ctx:
            self.run_main(["promote", "chunky-friends"])
        self.assertEqual(ctx.exception.code, 1)
        # Без index.json узагалі: die з підказкою «спочатку згенеруй варіанти (05)».
        s_dir, _ = self.make_variants("no-index-series")
        (s_dir / "characters" / "variants" / "index.json").unlink()
        with self.assertRaises(SystemExit) as ctx:
            self.run_main(["promote", "chunky-friends"])
        self.assertEqual(ctx.exception.code, 1)

    def test_promote_twice_without_force_skips(self):
        s_dir, v_dir = self.make_variants()
        src = v_dir / "georgie" / "variant_01_classic.png"
        src.parent.mkdir()
        src.write_bytes(b"FIRST")
        rc, _ = self.run_main(["promote", "chunky-friends", "--all"])
        self.assertEqual(rc, 0)
        src.write_bytes(b"SECOND")
        rc, out = self.run_main(["promote", "chunky-friends", "--all"])
        self.assertEqual(rc, 0)
        self.assertIn("пропущено", out)
        self.assertEqual((s_dir / "characters" / "georgie.png").read_bytes(), b"FIRST")

    def test_promote_all_is_deterministic_alphabetical(self):
        s_dir, v_dir = self.make_variants()
        hero_dir = v_dir / "georgie"
        hero_dir.mkdir()
        files = ["variant_01_classic.png", "variant_02_chunky.png"]
        for name, data in zip(files, (b"CLASSIC", b"CHUNKY")):
            (hero_dir / name).write_bytes(data)
        # index.json із навмисно переворотом порядку: --all мусить узяти ПЕРШИЙ
        # за алфавітом (classic), а не перший за списком.
        idx_path = v_dir / "index.json"
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        idx["characters"][0]["variants"] = [
            {"file": "georgie/variant_02_chunky.png", "variant": "chunky", "seed": 1, "ok": True},
            {"file": "georgie/variant_01_classic.png", "variant": "classic", "seed": 2, "ok": True},
        ]
        idx_path.write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
        rc, _ = self.run_main(["promote", "chunky-friends", "--all"])
        self.assertEqual(rc, 0)
        self.assertEqual((s_dir / "characters" / "georgie.png").read_bytes(), b"CLASSIC")
        meta = json.loads((s_dir / "characters" / "georgie.meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["source_variant"], "georgie/variant_01_classic.png")


class TestStatus(SeriesTestBase):
    """§3.6: status друкує наявні артефакти."""

    def test_status_shows_artifacts(self):
        ep_dir = self.make_episode()
        (ep_dir / "output").mkdir()
        (ep_dir / "output" / "cartoon.mp4").write_bytes(b"x")
        rc, out = self.run_main(["status", "chunky-friends"])
        self.assertEqual(rc, 0)
        self.assertIn("Чанкі-Друзі", out)
        self.assertIn("e01_sadovyi-den", out)
        self.assertIn("planned", out)
        self.assertIn("output:OK", out)
        self.assertIn("audio:MISSING", out)


class TestSeasonCollect(SeriesTestBase):
    """P4: collect (копія FINAL-рендерів + meta) і season (ffmpeg concat)."""

    def _make_rendered_episode(self, s_dir, ep_name):
        ep_dir = s_dir / "episodes" / ep_name
        (ep_dir / "output").mkdir(parents=True)
        (ep_dir / "output" / "cartoon.mp4").write_bytes(f"RENDER:{ep_name}".encode())
        return ep_dir

    # ------------------------------------------------------------ collect

    def test_collect_copies_cartoon_with_meta(self):
        s_dir = self.make_series()
        self._make_rendered_episode(s_dir, "e01_x")
        rc, out = self.run_main(["collect", "chunky-friends"])
        self.assertEqual(rc, 0)
        dst = s_dir / "output" / "e01_x.mp4"
        self.assertTrue(dst.is_file())
        self.assertEqual(dst.read_bytes(), b"RENDER:e01_x")
        meta_path = s_dir / "output" / "e01_x.meta.json"
        self.assertTrue(meta_path.is_file())
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(meta["inputs"]["episode"], "e01_x")
        self.assertTrue(meta["inputs"]["source"].endswith("e01_x/output/cartoon.mp4".replace("/", os.sep)))
        self.assertIn("artifact_sha256", meta)
        self.assertIn("скопійовано", out)

    def test_collect_repeat_without_force_skips(self):
        s_dir = self.make_series()
        ep_dir = self._make_rendered_episode(s_dir, "e01_x")
        rc, _ = self.run_main(["collect", "chunky-friends"])
        self.assertEqual(rc, 0)
        dst = s_dir / "output" / "e01_x.mp4"
        dst.write_bytes(b"FIRST")          # свідомо «зіпсувати» ціль
        (ep_dir / "output" / "cartoon.mp4").write_bytes(b"SECOND")
        rc, out = self.run_main(["collect", "chunky-friends"])
        self.assertEqual(rc, 0)            # всі пропущені — це не помилка
        self.assertIn("пропущено", out)
        self.assertEqual(dst.read_bytes(), b"FIRST")
        # --force перезаписує
        rc, _ = self.run_main(["collect", "chunky-friends", "--force"])
        self.assertEqual(rc, 0)
        self.assertEqual(dst.read_bytes(), b"SECOND")

    def test_collect_without_renders_dies(self):
        self.make_series()
        with self.assertRaises(SystemExit) as ctx:
            self.run_main(["collect", "chunky-friends"])
        self.assertEqual(ctx.exception.code, 1)

    # ------------------------------------------------------------- season

    def test_season_orders_episodes_and_writes_json(self):
        s_dir = self.make_series()
        out_dir = s_dir / "output"
        out_dir.mkdir()
        # Навмисно у зворотньому порядку створення: e02 першим на диску.
        (out_dir / "e02_b.mp4").write_bytes(b"EP02")
        (out_dir / "e01_a.mp4").write_bytes(b"EP01")

        captured = {}

        def fake_run(cmd, **kw):
            exe = Path(str(cmd[0])).name.lower()
            if exe.startswith("ffprobe"):
                if "format=duration" in cmd:
                    return mock.Mock(stdout="5.0\n", stderr="", returncode=0)
                return mock.Mock(
                    stdout=json.dumps({"streams": [
                        {"codec_name": "h264", "width": 1280,
                         "height": 720, "r_frame_rate": "24/1"}]}),
                    stderr="", returncode=0)
            # ffmpeg concat: list-file має вже існувати з правильним порядком.
            list_path = Path(cmd[cmd.index("-i") + 1])
            captured["list"] = list_path.read_text(encoding="utf-8")
            Path(cmd[-1]).write_bytes(b"SEASONDATA")
            return mock.Mock(stdout="", stderr="", returncode=0)

        with mock.patch.object(series.subprocess, "run", side_effect=fake_run), \
                mock.patch.object(series.media, "FFMPEG", "ffmpeg"), \
                mock.patch.object(series.media, "FFPROBE", "ffprobe"):
            rc, out = self.run_main(["season", "chunky-friends"])
        self.assertEqual(rc, 0)

        lines = [l for l in captured["list"].splitlines() if l.strip()]
        self.assertEqual(len(lines), 2)
        self.assertIn("e01_a.mp4", lines[0])   # e01 ПЕРШИЙ попереду e02
        self.assertIn("e02_b.mp4", lines[1])

        season = out_dir / "season.mp4"
        self.assertTrue(season.is_file())
        self.assertEqual(season.read_bytes(), b"SEASONDATA")

        sj = json.loads((out_dir / "season.json").read_text(encoding="utf-8"))
        self.assertEqual(sj["episodes"], ["e01_a", "e02_b"])
        self.assertFalse(sj["has_intro"])
        self.assertFalse(sj["has_outro"])
        self.assertEqual(len(sj["sha256"]), 64)
        self.assertEqual(sj["total_sec"], 10.0)   # 2 файли по 5.0 с з фейкового ffprobe
        self.assertIn("2 епізодів", out)


if __name__ == "__main__":
    unittest.main()
