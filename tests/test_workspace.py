"""P1: тести на tools/workspace.py — резолв робочої теки (корінь репо або епізод).

Модуль у tools/ не є пакетом — тому завантаження через importlib.util.spec_from_file_location
(як у tests/test_media.py). Мережі/GPU не потрібні: усе крутиться у tempfile.TemporaryDirectory
і прибирається за собою.
"""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent


def _load(name, relpath):
    spec = importlib.util.spec_from_file_location(name, str(ROOT / relpath))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


workspace = _load("workspace_under_test", "tools/workspace.py")
run_pipeline = _load("run_pipeline_under_test", "run_pipeline.py")


class TestResolveDefault(unittest.TestCase):
    """1) resolve() без аргументів і без ANIM_EPISODE -> корінь репо, series=None."""

    def test_resolve_default_is_repo_root(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            ws = workspace.resolve()
        self.assertEqual(ws.root, workspace.REPO_ROOT)
        self.assertIsNone(ws.series)


class TestResolveEpisode(unittest.TestCase):
    """2) Тека епізоду: series піднімається по series.json, characters_dir = series/characters."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        base = Path(self._tmp.name)
        (base / "demo").mkdir()
        (base / "demo" / "episodes").mkdir()
        (base / "demo" / "episodes" / "e01").mkdir()
        self.series_dir = base / "demo"
        self.episode_dir = base / "demo" / "episodes" / "e01"
        (self.series_dir / "series.json").write_text("{}", encoding="utf-8")
        (self.episode_dir / "episode.json").write_text("{}", encoding="utf-8")

    def test_resolve_episode_finds_series(self):
        ws = workspace.resolve(str(self.episode_dir))
        self.assertEqual(ws.root, self.episode_dir.resolve())
        self.assertEqual(ws.series, self.series_dir.resolve())
        self.assertEqual(ws.characters_dir, self.series_dir / "characters")

    def test_env_var_used_without_explicit(self):
        with mock.patch.dict(os.environ, {"ANIM_EPISODE": str(self.episode_dir)}):
            ws = workspace.resolve()
        self.assertEqual(ws.root, self.episode_dir.resolve())
        self.assertEqual(ws.series, self.series_dir.resolve())


class TestExpectedScenes(unittest.TestCase):
    """3–4) expected_scenes(): episode.json > poem.txt > default."""

    def _ws(self, base: Path):
        (base).mkdir(parents=True, exist_ok=True)
        return workspace.Workspace(base)

    def test_episode_json_beats_poem(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ws = self._ws(base)
            (base / "episode.json").write_text(json.dumps({"scenes": 4}), encoding="utf-8")
            (base / "poem.txt").write_text("рядок один\n\nрядок два\n", encoding="utf-8")
            self.assertEqual(ws.expected_scenes(), 4)

    def test_poem_without_episode_json(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ws = self._ws(base)
            (base / "poem.txt").write_text("один\nдва\nтри\n", encoding="utf-8")
            self.assertEqual(ws.expected_scenes(), 3)

    def test_default_without_episode_json_and_poem(self):
        with tempfile.TemporaryDirectory() as td:
            ws = self._ws(Path(td))
            self.assertEqual(ws.expected_scenes(), 5)
            self.assertEqual(ws.expected_scenes(default=7), 7)


class TestInputPath(unittest.TestCase):
    """5) input_path(): епізод > франшиза > репо; інакше root/name."""

    def test_input_path_priority(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "repo"
            repo.mkdir()
            series = base / "demo"
            episode = base / "demo" / "episodes" / "e01"
            episode.mkdir(parents=True)
            (series / "series.json").write_text("{}", encoding="utf-8")
            with mock.patch.object(workspace, "REPO_ROOT", repo):
                ws = workspace.resolve(str(episode))
                # ніде -> fallback root/voices.json
                self.assertEqual(ws.input_path("voices.json"), episode / "voices.json")
                # франшиза перекриває fallback
                (series / "voices.json").write_text("{}", encoding="utf-8")
                self.assertEqual(ws.input_path("voices.json"), series / "voices.json")
                # епізод перекриває франшизу
                (episode / "voices.json").write_text("{}", encoding="utf-8")
                self.assertEqual(ws.input_path("voices.json"), episode / "voices.json")


class TestExpectedArtifacts(unittest.TestCase):
    """6) run_pipeline.expected_artifacts на тимчасовому workspace з 3 сценами."""

    def test_expected_artifacts_with_three_scenes(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / "scenes.json").write_text(
                json.dumps([{"id": 0}, {"id": 1}, {"id": 2}]), encoding="utf-8")
            (base / "promts.txt").write_text(
                "[georgie] хлопець у сорочці\n"
                "[scene_0] перша сцена\n"
                "[scene_1] друга сцена\n"
                "[scene_2] третя сцена\n"
                "[motion_0] камера повільно наїжджає\n"
                "[motion_1] статичний план\n"
                "[motion_2] рух вгору\n", encoding="utf-8")
            ws = workspace.Workspace(base)
            expected = run_pipeline.expected_artifacts(ws)
            self.assertIn("characters/georgie.png", expected["02_images"])
            for i in range(3):
                self.assertIn(f"images/scene_{i}.png", expected["02_images"])
            self.assertEqual(len(expected["03b_lipsync"]), 3)
            self.assertEqual(expected["03b_lipsync"],
                             ["videos/scene_0_lipsync.mp4",
                              "videos/scene_1_lipsync.mp4",
                              "videos/scene_2_lipsync.mp4"])


if __name__ == "__main__":
    unittest.main()
