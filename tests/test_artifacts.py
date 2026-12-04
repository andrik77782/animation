"""R1: тести на tools/artifacts.py — sidecar-метаданi свiжостi артефактiв.

Модуль у tools/ не є пакетом — тому завантаження через
importlib.util.spec_from_file_location (як у tests/test_media.py).
Мережi/GPU/ComfyUI не потрiбнi: модуль суто локальний (hashlib/json/os), тож
усi випадки крутяться у tempfile.TemporaryDirectory i прибираються за собою.
"""
import hashlib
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


artifacts = _load("artifacts_under_test", "tools/artifacts.py")

INPUTS = {"prompt": "hero walks", "seed": 42, "fps": 24}


class TestMetaPath(unittest.TestCase):
    """a) i b): sidecar лежить поруч, <stem>.meta.json."""

    def test_meta_path_image_png(self):
        self.assertEqual(artifacts.meta_path(Path("images/scene_0.png")),
                         Path("images/scene_0.meta.json"))

    def test_meta_path_video_mp4(self):
        self.assertEqual(artifacts.meta_path(Path("videos/scene_0_lipsync.mp4")),
                         Path("videos/scene_0_lipsync.meta.json"))


class TestFreshness(unittest.TestCase):
    """c)-h): свiжiсть = збiг канонiчного злiпка входiв i хеша самого файла."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.artifact = self.root / "scene_0.png"
        self.artifact.write_bytes(b"\x89PNG fake payload\n")

    def test_write_meta_then_is_fresh(self):
        meta_file = artifacts.write_meta(self.artifact, INPUTS)
        self.assertEqual(meta_file, artifacts.meta_path(self.artifact))
        self.assertTrue(meta_file.exists())
        meta = artifacts.read_meta(self.artifact)
        self.assertIsNotNone(meta)
        self.assertEqual(meta["artifact"], self.artifact.name)
        self.assertEqual(meta["artifact_sha256"],
                         hashlib.sha256(self.artifact.read_bytes()).hexdigest())
        self.assertEqual(meta["inputs"], artifacts.canonical_inputs(INPUTS))
        self.assertTrue(artifacts.is_fresh(self.artifact, INPUTS))

    def test_changed_artifact_content_is_not_fresh(self):
        artifacts.write_meta(self.artifact, INPUTS)
        self.assertTrue(artifacts.is_fresh(self.artifact, INPUTS))
        self.artifact.write_bytes(b"\x89PNG rewritten payload\n")
        self.assertFalse(artifacts.is_fresh(self.artifact, INPUTS))

    def test_changed_inputs_is_not_fresh(self):
        artifacts.write_meta(self.artifact, INPUTS)
        self.assertTrue(artifacts.is_fresh(self.artifact, INPUTS))
        self.assertFalse(artifacts.is_fresh(self.artifact, dict(INPUTS, seed=43)))

    def test_missing_meta_is_not_fresh(self):
        # файл є, sidecar-а немає -> «продовжуємо, бо файл існує» більше не працює
        self.assertIsNone(artifacts.read_meta(self.artifact))
        self.assertFalse(artifacts.is_fresh(self.artifact, INPUTS))

    def test_corrupt_meta_json_is_not_fresh(self):
        artifacts.write_meta(self.artifact, INPUTS)
        artifacts.meta_path(self.artifact).write_text("{not json at all", encoding="utf-8")
        self.assertIsNone(artifacts.read_meta(self.artifact))
        self.assertFalse(artifacts.is_fresh(self.artifact, INPUTS))

    def test_non_dict_meta_json_is_not_fresh(self):
        artifacts.write_meta(self.artifact, INPUTS)
        artifacts.meta_path(self.artifact).write_text("[1, 2, 3]", encoding="utf-8")
        self.assertIsNone(artifacts.read_meta(self.artifact))
        self.assertFalse(artifacts.is_fresh(self.artifact, INPUTS))

    def test_key_order_in_inputs_does_not_matter(self):
        reordered = {"fps": 24, "seed": 42, "prompt": "hero walks"}
        self.assertEqual(artifacts.canonical_inputs(INPUTS), artifacts.canonical_inputs(reordered))
        artifacts.write_meta(self.artifact, reordered)
        self.assertTrue(artifacts.is_fresh(self.artifact, INPUTS))
        self.assertTrue(artifacts.is_fresh(self.artifact, reordered))


if __name__ == "__main__":
    unittest.main()
