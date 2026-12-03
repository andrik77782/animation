# -*- coding: utf-8 -*-
"""T5: тести на парсер .env та обв'язки mentor_mcp.py (без ключа й мережi).

Парсер перевiряється на тимчасовому фaйлi; iмпорт mentor_mcp офлайн (OpenAI()
конструюється без запитiв, mcp-декоратор теж).
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import mentor_mcp  # noqa: E402


def write_env(text):
    fd, path = tempfile.mkstemp(suffix=".env", text=True)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return path


class TestParseEnvKey(unittest.TestCase):
    def test_exact_key(self):
        p = write_env("OTHER=x\nGEMINI_API_KEY=secret123\n")
        try:
            self.assertEqual(mentor_mcp.parse_env_key(p), "secret123")
        finally:
            os.unlink(p)

    def test_similar_key_does_not_match(self):
        # грубий парсер ловив GEMINI_API_KEY_OLD — тепер нi
        p = write_env("GEMINI_API_KEY_OLD=wrong\n")
        try:
            self.assertEqual(mentor_mcp.parse_env_key(p), "")
        finally:
            os.unlink(p)

    def test_similar_key_before_real_one(self):
        p = write_env("GEMINI_API_KEY_OLD=wrong\nGEMINI_API_KEY=right\n")
        try:
            self.assertEqual(mentor_mcp.parse_env_key(p), "right")
        finally:
            os.unlink(p)

    def test_comments_and_blank_lines_skipped(self):
        p = write_env("# GEMINI_API_KEY=commented\n\n   \nGEMINI_API_KEY=real\n")
        try:
            self.assertEqual(mentor_mcp.parse_env_key(p), "real")
        finally:
            os.unlink(p)

    def test_export_prefix(self):
        p = write_env("export GEMINI_API_KEY=exported\n")
        try:
            self.assertEqual(mentor_mcp.parse_env_key(p), "exported")
        finally:
            os.unlink(p)

    def test_quoted_values(self):
        p = write_env('GEMINI_API_KEY="dq"\n')
        try:
            self.assertEqual(mentor_mcp.parse_env_key(p), "dq")
        finally:
            os.unlink(p)
        p = write_env("GEMINI_API_KEY='sq'\n")
        try:
            self.assertEqual(mentor_mcp.parse_env_key(p), "sq")
        finally:
            os.unlink(p)

    def test_missing_file(self):
        self.assertEqual(mentor_mcp.parse_env_key(str(ROOT / "__no_such_env__.file__")), "")

    def test_bom_file_first_line_key(self):
        # T5-ф2: файл з BOM (Notepad/деякі редактори на Windows), ключ на першому
        # рядку — utf-8-sig його бачить; сирий utf-8 повертаб '' (тихий збій)
        p = write_env("\ufeffGEMINI_API_KEY=bomkey\n")
        try:
            self.assertEqual(mentor_mcp.parse_env_key(p), "bomkey")
        finally:
            os.unlink(p)

    def test_inline_comment_absorbed(self):
        # Документуючий тест фактичної поведiнки: inline-коментар поглинається у
        # значення (KEY=x # c -> 'x # c'); iнструкцiя обрiзання не вимагала.
        p = write_env("GEMINI_API_KEY=x # c\n")
        try:
            self.assertEqual(mentor_mcp.parse_env_key(p), "x # c")
        finally:
            os.unlink(p)


class TestModelLadder(unittest.TestCase):
    def test_default_list_untouched(self):
        # T5.2: дефолтний список лишаємо без змiн — тест-якiр вiд випадкової правки
        saved = os.environ.pop("MENTOR_MODELS", None)
        try:
            self.assertEqual(mentor_mcp.model_ladder(), mentor_mcp.MODELS)
            self.assertEqual(len(mentor_mcp.MODELS), 5)
        finally:
            if saved is not None:
                os.environ["MENTOR_MODELS"] = saved

    def test_env_override(self):
        saved = os.environ.get("MENTOR_MODELS")
        os.environ["MENTOR_MODELS"] = "model-a, model-b ,model-c"
        try:
            self.assertEqual(mentor_mcp.model_ladder(), ["model-a", "model-b", "model-c"])
        finally:
            if saved is None:
                del os.environ["MENTOR_MODELS"]
            else:
                os.environ["MENTOR_MODELS"] = saved


class TestClassifyError(unittest.TestCase):
    class Fake(Exception):
        status_code = None

    def _mk(self, status, msg):
        e = self.Fake(msg)
        e.status_code = status
        return e

    def test_auth(self):
        self.assertEqual(mentor_mcp.classify_error(self._mk(401, "Unauthorized")), "авторизація")
        self.assertEqual(mentor_mcp.classify_error(self.Fake("invalid api key provided")), "авторизація")

    def test_quota(self):
        self.assertEqual(mentor_mcp.classify_error(self._mk(429, "Too Many Requests")), "квота")
        self.assertEqual(mentor_mcp.classify_error(self.Fake("Quota resource has exhausted")), "квота")

    def test_not_found(self):
        self.assertEqual(mentor_mcp.classify_error(self._mk(404, "models/gemini-x is not found for API")),
                       "модель не знайдена")

    def test_other(self):
        self.assertEqual(mentor_mcp.classify_error(self.Fake("connection reset by peer")), "інше")

    def test_status_wins_over_text(self):
        # T5-ф1: реальнi кейси Gemini — статус має вирiшувати, текст не перебиває
        self.assertEqual(mentor_mcp.classify_error(self._mk(429, "Quota exceeded on your API key")), "квота")
        self.assertEqual(mentor_mcp.classify_error(self._mk(404, "permission denied-ish body")), "модель не знайдена")


class TestTruncateLimit(unittest.TestCase):
    def test_limit_is_sane(self):
        self.assertEqual(mentor_mcp.MAX_CODE_CHARS, 40_000)

    def test_project_root_untrusted_reads_root(self):
        # чужий шлях -> читаємо PROJECT_GOAL.md з ROOT (не порожнiй результат)
        txt = mentor_mcp.read_project_goal("Z:\\кудись\\інший_проєкт")
        self.assertTrue(txt)
        self.assertNotEqual(txt, "Файл PROJECT_GOAL.md не знайдено.")


if __name__ == "__main__":
    unittest.main()
