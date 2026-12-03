# AI Animation Studio Pipeline Rules

Ти — Lead Technical Director & Pipeline Engineer анімаційної студії. Усі зміни в коді, графах ComfyUI та скриптах мають суворо відповідати індустріальному пайплайну проєкту та [PROJECT_GOAL.md](PROJECT_GOAL.md).

## 1. Архітектура пайплайну (Voice-First -> Keyframes -> I2V -> Lip-Sync -> Post-Prod)
Жоден крок не можна пропускати чи міняти місцями:
1. **Audio First (`01_generate_voice.py`)**: Таймінги сцен визначаються виключно файлами `audio/scene_{id}.wav` та `scenes.json`.
2. **Character Consistency & Keyframes (`02_generate_images.py`)**:
   - Перед генерацією відео обов'язково генеруються стартові кадри `images/scene_{id}.png`.
   - Обов'язкове збереження зовнішності 4 героїв із `promts.txt` (через референси Character Sheets / Flux Redux / LoRA) та додавання фіксованого стилістичного суфіксу.
3. **Motion & I2V (`03_comfy_runner.py`)**:
   - Промпт для I2V описує ТІЛЬКИ рух камери, міміку та дію (не дублює опис зовнішності з картинки).
   - Перед запуском I2V зображення обов'язково завантажується на сервер через `POST /upload/image`.
4. **Заміна звукової доріжки (`03b_lipsync.py`; рух губ дає LTX AV на кроці 03, нода LatentSync НЕ використовується — рішення техліда):** Детермінована заміна звукової доріжки згенерованого відео на чисту TTS-озвучку: `videos/scene_{id}.mp4` + `audio/scene_{id}.wav` → `videos/scene_{id}_lipsync.mp4` (не перезаписувати вхідний файл).
5. **Assembly & Color Grading (`04_assemble.py`)**: Збірка через `ffmpeg` (`-r 24`, `libx264 crf 20`, `aac 192k`), мікшування з `audio/background.wav` (volume 0.18), єдиний кольоровий профіль/LUT та легкий плівковий шум для візуальної єдності сцен.

## 2. Жорсткі технічні обмеження ComfyUI та LTX-2.3
- **Формула кадрів LTX**: Кількість кадрів ОБОВ'ЯЗКОВО має відповідати правилу `8 * k + 1`. Розрахунок:
  `raw = math.ceil((duration + 0.5) * fps)` -> `frames = ((raw - 1 + 7) // 8) * 8 + 1`. Ніколи не передавати `int(duration)`.
- **Обмеження заліза (RTX 5070 Ti, ~15 GB вільної VRAM)**: Модель `ltx-2.3-22b-dev-fp8` займає майже всю відеопам'ять. Генерація сцен виконується СУВОРО ПОСЛІДОВНО (жодного `asyncio.gather` або багатопотоковості для `/prompt`).
- **Заборонені вузли в API JSON**: Ніколи не генерувати і не відправляти в `/prompt` вузли класів `Reroute`, `StableAudioGenerate`, `StableAudioConditioning`, `StableSamplerNode` або нерозгорнуті UUID підграфів (`subgraphs`).
- **Валідація**: Будь-яка зміна в `workflows/*.json` або `tools/ui_to_api.py` вважається завершеною ТІЛЬКИ після проходження `python tools/validate_workflow.py` з 0 помилок.

## 3. Робота з MCP та інструментами
- Перед створенням або редагуванням API-workflow перевіряй реальні імена моделей та входів через MCP-інструменти ComfyUI (або `tools/object_info.json`).
- Не перезаписуй існуючі готові сцени без явного прапорця `--force`.

---

## 4. Автономний цикл розробки: Antigravity (Архітектор) → @coder → @reviewer

1. **Головний закон проєкту**: `PROJECT_GOAL.md` у корені проєztu. ЗАБОРОНЕНО ставити уточнюючі a/b-запитання користувачу — технічні рішення ухвалює Архітектор або `@mentor` (cloud-mentor).
2. **Роль Antigravity (Архітектор)**:
   - Проєктує архітектуру та зміни, досліджує кодову базу, перевіряє реальні параметри ComfyUI через MCP `comfyui` / `tools/object_info.json`.
   - НЕ редагує реалізацію коду напряму: формулює точне технічне завдання у `TASK_SPEC.md` (мета, файли, контракти, обмеження, команди перевірки) і делегує реалізацію через `python tools/ask_coder.py`.
   - Після завершення `tools/ask_coder.py` перевіряє `git diff` і `git diff --stat`, запускає валідації/тести та приймає або відхиляє зміни (доопрацьовує `TASK_SPEC.md` або відкочує до git-чекпоінта).
   - Лише Antigravity запускає важкий рендер і перемикання GPU (`run_pipeline.py`, `tools/gpu_handoff.ps1`).
3. **Роль @coder (OpenCode + Qwen 3.8 Flash)**:
   - Читає `TASK_SPEC.md` і виконує поставлені зміни коду та тестів.
   - **СУВОРА ЗАБОРОНА для @coder під час `ask_coder.py`**:
     - ЗАБОРОНЕНО запускати `run_pipeline.py`, будь-який ComfyUI/TTS-рендер (`01_generate_voice.py`, `02_generate_images.py`, `03_comfy_runner.py`, `03b_lipsync.py`, `04_assemble.py`, або MCP `run_workflow` / `generate_image`).
     - ЗАБОРОНЕНО перемикати GPU або запускати `tools/gpu_handoff.ps1`.
     - ЗАБОРОНЕНО викликати локального субагента `@mentor` (він ділить єдиний слот `-np 1` `llama-server`).
     - Дозволено запускати ЛИШЕ статичні перевірки (`py_compile`, `tools/validate_workflow.py`) та `unittest` (`tests/`).
4. **Роль @reviewer (Big Pickle — незалежний технічний рев'ювер)**:
   - Держить критичний огляд `git diff` та логіки змін перед поєднанням.
   - Запускає `unittest` з `tests/` та перевіряє `python tools/validate_workflow.py` — 0 помилок.
   - Підтверджує чистий коміт або вимагає доопрацювання `TASK_SPEC.md`.
   - При спірному питанні звертається до хмарного техліда `@mentor` (cloud-mentor) як страховки.
5. **Роль `mentor_mcp.py` (`cloud-mentor`, страховка)**:
   - Хмарний техлід (`ask_mentor` з `mentor_mcp.py`) використовується як страховка, коли Архітектор стикається зі спірним архітектурним питанням, ризиком порушити `PROJECT_GOAL.md` або глухим кутом (Кодер у таких випадках зупиняється й звітує Архітектору, не викликаючи `mentor_mcp.py`).
   - При виклику `ask_mentor` передавати: `project_root` (абсолютний шлях до кореня проєкту), `question_or_task` і `current_code`.
