import os
from mcp.server.mcpserver import MCPServer
from openai import OpenAI

mcp = MCPServer("CloudMentor")

ROOT = os.path.dirname(os.path.abspath(__file__))


def _read_env_key() -> str:
    env_path = os.path.join(ROOT, ".env")
    if not os.path.exists(env_path):
        return ""
    for line in open(env_path, encoding="utf-8"):
        if line.strip().startswith("GEMINI_API_KEY"):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


# OpenAI-сумісний ендпоінт Gemini API (звичайний base_url "https://googleapis.com" давав 404).
client = OpenAI(
    base_url="https://generativelanguage.googleapis.com/v1beta/openai",
    api_key=os.environ.get("GEMINI_API_KEY") or _read_env_key(),
    timeout=600.0,
    max_retries=4,
)

# Лесдер: моделі з реальною квотою на free tier (gemini-2.5-* уже списані — 404).
MODELS = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]

def read_project_goal(project_root: str) -> str:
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

    last_error = ""
    for model in MODELS:
        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_message},
                ],
                temperature=0.1,
            )
            return response.choices[0].message.content
        except Exception as e:
            last_error = str(e)
            continue

    return f"Не вдалося отримати відповідь від ментора. Помилка: {last_error}"

if __name__ == "__main__":
    mcp.run()
