# -*- coding: utf-8 -*-
"""Юніт-тести для tools/ask_coder.py (без виклику реального LLM чи GPU)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import ask_coder  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return res.stdout.strip()


class TestFindOpencodeBin(unittest.TestCase):
    def test_explicit_file_preferred(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "opencode-cli.exe"
            exe.write_text("stub", encoding="utf-8")
            self.assertEqual(ask_coder.find_opencode_bin(str(exe)), str(exe))

    def test_missing_raises(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENCODE_BIN", None)
            with mock.patch("ask_coder.shutil.which", return_value=None), \
                 mock.patch("ask_coder._default_opencode_candidates", return_value=[Path("/no/such/opencode.exe")]):
                with self.assertRaises(FileNotFoundError):
                    ask_coder.find_opencode_bin()


class TestGitCheckpointAndIgnore(unittest.TestCase):
    def _init_repo(self, tmp: Path) -> Path:
        _git(tmp, "init")
        _git(tmp, "config", "user.name", "Test")
        _git(tmp, "config", "user.email", "test@example.com")
        (tmp / "README.md").write_text("init\n", encoding="utf-8")
        _git(tmp, "add", "README.md")
        _git(tmp, "commit", "-m", "init")
        return tmp

    def test_ensure_media_ignored_fails_when_missing(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._init_repo(Path(td))
            (repo / ".gitignore").write_text("logs/*\n", encoding="utf-8")
            with self.assertRaises(RuntimeError) as ctx:
                ask_coder.ensure_media_ignored(repo)
            self.assertIn("audio", str(ctx.exception))
            self.assertIn("videos", str(ctx.exception))

    def test_checkpoint_commits_code_and_ignores_heavy_media(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._init_repo(Path(td))
            (repo / ".gitignore").write_text(
                "\n".join(f"{d}/" for d in ask_coder.HEAVY_MEDIA_DIRS) + "\n",
                encoding="utf-8",
            )
            (repo / "videos").mkdir()
            (repo / "videos" / "scene_0.mp4").write_bytes(b"\x00" * 16)
            (repo / "code.py").write_text("print('ok')\n", encoding="utf-8")

            created, sha = ask_coder.git_checkpoint(repo)
            self.assertTrue(created)
            self.assertTrue(sha)

            tracked = _git(repo, "ls-files")
            self.assertIn("code.py", tracked)
            self.assertNotIn("videos/scene_0.mp4", tracked)

            # Повторний виклик на чистому дереві не створює зайвого коміту
            created2, sha2 = ask_coder.git_checkpoint(repo)
            self.assertFalse(created2)
            self.assertEqual(sha, sha2)


class TestBuildAndRunOpencode(unittest.TestCase):
    def test_build_cmd(self):
        cmd = ask_coder.build_opencode_cmd("C:/bin/opencode-cli.exe", "TASK_SPEC.md", agent="build", model="m1")
        self.assertEqual(
            cmd,
            ["C:/bin/opencode-cli.exe", "run", "--auto", "--agent", "build", "--model", "m1", "Прочитай TASK_SPEC.md і виконай"],
        )

    def test_build_cmd_defaults_to_build_agent(self):
        args = ask_coder.parse_args([])
        self.assertEqual(args.agent, "build")
        cmd = ask_coder.build_opencode_cmd("C:/bin/opencode-cli.exe")
        self.assertEqual(
            cmd,
            ["C:/bin/opencode-cli.exe", "run", "--auto", "--agent", "build", "Прочитай TASK_SPEC.md і виконай"],
        )

    def test_run_opencode_utf8_and_devnull_stdin(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            log_path = root / "logs" / "run.log"
            script = (
                "import os, sys; "
                "assert os.environ.get('PYTHONUTF8') == '1'; "
                "data = sys.stdin.read(); "
                "assert data == ''; "
                "print('Привіт UTF-8')"
            )
            rc = ask_coder.run_opencode([sys.executable, "-c", script], root, timeout=15, log_path=log_path)
            self.assertEqual(rc, 0)
            self.assertIn("Привіт UTF-8", log_path.read_text(encoding="utf-8"))

    def test_run_opencode_timeout_kills_process(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            log_path = root / "logs" / "timeout.log"
            rc = ask_coder.run_opencode(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                root,
                timeout=1,
                log_path=log_path,
            )
            self.assertEqual(rc, 124)
            self.assertIn("TIMEOUT", log_path.read_text(encoding="utf-8"))


class TestEnsureLlamaAndMain(unittest.TestCase):
    def test_ensure_llama_server_calls_handoff_and_health(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "tools").mkdir()
            (root / "tools" / "gpu_handoff.ps1").write_text("# stub\n", encoding="utf-8")
            fake_proc = subprocess.CompletedProcess([], 0, stdout="ok", stderr="")
            with mock.patch("ask_coder.subprocess.run", return_value=fake_proc) as m_run, \
                 mock.patch("ask_coder.check_llama_health", return_value=True):
                ask_coder.ensure_llama_server(root)
            args = m_run.call_args[0][0]
            self.assertIn("-EnsureLlm", args)

    def test_ensure_llama_server_raises_when_unhealthy(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "tools").mkdir()
            (root / "tools" / "gpu_handoff.ps1").write_text("# stub\n", encoding="utf-8")
            fake_proc = subprocess.CompletedProcess([], 0, stdout="", stderr="")
            with mock.patch("ask_coder.subprocess.run", return_value=fake_proc), \
                 mock.patch("ask_coder.check_llama_health", return_value=False):
                with self.assertRaises(RuntimeError):
                    ask_coder.ensure_llama_server(root)

    def test_main_returns_2_if_spec_missing(self):
        rc = ask_coder.main(["--spec", "__NO_SUCH_SPEC__.md"])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
