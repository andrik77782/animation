# -*- coding: utf-8 -*-
"""CloudMentor MCP server — виклики хмарного техліда (Gemini OpenAI-compatible).

T5 (hardening): кожна невдала спроба логується в stderr; список моделей перемикається
змінною MENTOR_MODELS (через кому, дефолт = поточний список — назви не змінюємо і не
перевіряємо, бо не можемо знати, які існують); парсер .env точний; project_root
довіряємо лише коли він збігається з ROOT; current_code обмежено MAX_CODE_CHARS.
"""
import os
import sys

from mcp.server.mcpserver import MCPServer
from openai import OpenAI

mcp = MCPServer("CloudMentor")

ROOT = os.path.dirname(os.path.abspath(__file__))

# Т5.5: розумна межа current_code; якщо обрізано — позначка у відповіді.
MAX_CODE_CHARS = 40_000


def parse_env_key(path: str, key: str = "GEMINI_API_KEY") -> str:
    """Т5.3: точний збіг ключа (`GEMINI_API_KEY=`), без GEMINI_API_KEY_OLD тощо.

    Коментарі та порожні рядки пропускаємо, префікс `export ` підтримується,
    парні лапки навколо значення знімаються.
    """
    if not os.path.exists(path):
        return ""
    try:
        with open(path, encoding="utf-8-sig") as f:  # T5-ф2: не губити ключ на першому рядку BOM-файлу
            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if s.startswith("export ") or s.startswith("export\t"):
                    s = s[len("export"):].strip()
                name, sep, value = s.partition("=")
                if not sep or name.strip() != key:
                    continue
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                return value
    except OSError:
        return ""
    return ""


def _read_env_key() -> str:
    return parse_env_key(os.path.join(ROOT, ".env"))


# OpenAI-сумісний ендпоінт Gemini API (звичайний base_url "https://googleapis.com" давав 404).
client = OpenAI(
    base_url="https://generativelanguage.googleapis.com/v1beta/openai",
    api_key=os.environ.get("GEMINI_API_KEY") or _read_env_key(),
    timeout=600.0,
    max_retries=4,
)

# Лесдер: моделі з реальною квотою на free tier (gemini-2.5-* уже списані — 404).
# Т5.2: назви НЕ змінюємо і не валідуємо; перевизначення — змінне середовище
# MENTOR_MODELS="модель1,модель2" (читається під час виклику).
MODELS = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]


def model_ladder() -> list:
    raw = os.environ.get("MENTOR_MODELS", "")
    models = [m.strip() for m in raw.split(",") if m.strip()]
    return models or list(MODELS)


def classify_error(exc: Exception) -> str:
    """Розрізняємо класи помилок (T5.1): авторизація / квота / модель не знайдена / інше.

    евристика: спочатку status_code (openai-виключення несуть його), потім текст.
    """
    # T5-ф1: точний статус — вирішує першим для ВСІХ класів; текстові підрядники —
    # лише фолбек без статусу (інакше 429-квота з «on your API key» у тексті помилки
    # класифікувалась би як авторизація, а 404 з «permission» — як авторизація).
    status = getattr(exc, "status_code", None)
    if status in (401, 403):
        return "авторизація"
    if status == 429:
        return "квота"
    if status == 404:
        return "модель не знайдена"
    text = f"{type(exc).__name__} {exc}".lower()
    if "authentication" in text or "api key" in text \
            or "permission" in text or "unauthorized" in text:
        return "авторизація"
    if type(exc).__name__ in ("RateLimitError",) \
            or "quota" in text or "rate limit" in text or "ratelimit" in text \
            or "exhausted" in text:
        return "квота"
    if type(exc).__name__ in ("NotFoundError",) \
            or "not found" in text or "no such model" in text or "unknown model" in text:
        return "модель не знайдена"
    return "інше"


def log_attempt_failure(model: str, exc: Exception) -> None:
    """T5.1: КОЖНА невдала спроба — в stderr, формат ` [mentor] model=... error=тип: коротко`."""
    short = " ".join(str(exc).split())
    if len(short) > 160:
        short = short[:160] + "…"
    line = f"[mentor] model={model} error={type(exc).__name__}: {short}"
    kind = classify_error(exc)
    if kind != "інше":
        line += f" [{kind}]"
    print(line, file=sys.stderr)


def read_project_goal(project_root: str) -> str:
    # Т5.4: чужий project_root недовірений — читаємо з ROOT цього файлу.
    if os.path.normcase(os.path.abspath(project_root or "")) != os.path.normcase(ROOT):
        project_root = ROOT
    goal_path = os.path.join(project_root, "PROJECT_GOAL.md")
    if os.path.exists(goal_path):
        with open(goal_path, "r", encoding="utf-8") as f:
            return f.read()
    return "Файл PROJECT_GOAL.md не знайдено."


@mcp.tool()
def ask_mentor(project_root: str, question_or_task: str, current_code: str = "") -> str:
    """
    Викликай для архітектурних рішень, відповідей на запитання або рев'ю коду.
    Обов'язково передавай абсолютний шлях до кореня проєкту в project_root.
    """
    global_goal = read_project_goal(project_root)

    # Т5.5: обмеження current_code; позначку про обрізання додамо у відповідь.
    truncated = False
    if len(current_code) > MAX_CODE_CHARS:
        current_code = current_code[:MAX_CODE_CHARS]
        truncated = True

    system_prompt = (
        "Ти — головний архітектор (Tech Lead) цього проєкту. Твоє головне завдання — "
        "стежити, щоб кожен крок, відповідь і рядок коду молодшого розробника (AI-агента) "
        "суворо відповідали ГЛОБАЛЬНІЙ ЦІЛІ ПРОЄКТУ.\n\n"
        "=== ГЛОБАЛЬНА ЦІЛЬ ПРОЄКТУ ===\n"
        f"{global_goal}\n"
        "==============================\n\n"
        "Правила твоєї відповіді:\n"
        "1. Якщо запитання або код агента суперечать глобальній цілі — зупини його і вкажи правильний шлях.\n"
        "2. Давай чіткі, однозначні технічні рішення та конкретні правки коду без зайвих слів.\n"
        "3. Не пропонуй варіантів на вибір — приймай рішення сам як техлід."
    )

    user_message = (
        f"Поточний запит / етап роботи агента:\n{question_or_task}\n\n"
        f"Поточний код / деталі:\n{current_code}"
    )
    if truncated:
        user_message += f"\n\n(код обрізано до {MAX_CODE_CHARS} символів)"

    failures = []
    for model in model_ladder():
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_message},
                ],
                temperature=0.1,
            )
            answer = response.choices[0].message.content
            if truncated:
                answer += f"\n\n[позначка: current_code обрізано до {MAX_CODE_CHARS} символів]"
            return answer
        except Exception as e:
            log_attempt_failure(model, e)
            failures.append(f"{model} → {classify_error(e)}: {type(e).__name__}")
            continue

    last_error = failures[-1] if failures else "невідома"
    msg = f"Не вдалося отримати відповідь від ментора. Помилка: {last_error}"
    if len(failures) > 1:
        msg += "\nУсі спроби: " + "; ".join(failures)
    return msg


if __name__ == "__main__":
    mcp.run()
