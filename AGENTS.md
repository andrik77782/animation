# AI Animation Studio Pipeline Rules

Ти — Lead Technical Director & Pipeline Engineer анімаційної студії. Усі зміни в коді, графах ComfyUI та скриптах мають суворо відповідати індустріальному пайплайну проєкту та [PROJECT_GOAL.md](PROJECT_GOAL.md).

## 1. Архітектура пайплайну (Voice-First -> Keyframes -> I2V -> Lip-Sync -> Post-Prod)
Жоден крок не можна пропускати чи міняти місцями:
1. **Audio First (`01_generate_voice.py`)**: Таймінги сцен визначаються виключно файлами `audio/scene_{id}.wav` та `scenes.json`.
2. **Character Consistency & Keyframes (`02_generate_images.py`)**:
   - Перед генерацією відео обов'язково генеруються стартові кадри `images/scene_{id}.png`.
   - Обов'язкове збереження зовнішності героїв із `promts.txt` (ключі = slug: `[georgie]`, `[elly]`, `[tygo]`, `[bobby]`; через референси Character Sheets / Flux Redux / LoRA) та додавання фіксованого стилістичного суфіксу (Krea2 Turbo + qwen_image_vae + ReferenceLatent + 05_generate_characters.py).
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
- **Атомарність і свіжість**: усі артефакти пишуться в тимчасовий файл і публікуються через `os.replace`; поруч лежить `<stem>.meta.json` з хешем файлу та хешами входів (`tools/artifacts.py`). Пропуск без `--force` дозволений лише коли meta збігається.

## 3. Робота з MCP та інструментами
- Перед створенням або редагуванням API-workflow перевіряй реальні імена моделей та входів через MCP-інструменти ComfyUI (або `tools/object_info.json`).
- Не перезаписуй існуючі готові сцени без явного прапорця `--force`.

---

## 4. Автономний цикл розробки: architect → @coder (Qwen 4.0 Flash) → @reviewer (Big Pickle) → @writer (Showrunner)

Цикл живе повністю в OpenCode (`opencode.json`), без зовнішніх оркестраторів:

- **`architect`** (primary, хмарна модель) — Архітектор: планує, пише `TASK_SPEC.md`, керує GPU/ComfyUI, приймає результат і робить коміт.
- **`coder`** (subagent, `local-llama/qwen4-local` = Qwen 4.0 Flash) — робочі руки: код, тести, JSON.
- **`reviewer`** (subagent, `opencode/big-pickle`) — незалежний read-only аудит.
- **`writer`** (subagent, `google/gemini-4.0-flash` / `local-gemma/gemma-4-26b-a4b`) — Шоуранер/Сценарист UA: формулює диалоги, оформляє сцени, допомагає редагувати `promts.txt` та `scenes.json`, генерує TTS-скрипти для крока 01.

1. **Головний закон проєкту**: `PROJECT_GOAL.md` у корені проєкту. Уточнюючих a/b-питань користувачу не ставимо — технічні рішення ухвалює Архітектор.
2. **Архітектор**: досліджує кодову базу, звіряє реальні імена моделей/входів через MCP `comfyui` або `tools/object_info.json`, формулює вузьке ТЗ у `TASK_SPEC.md` (мета, файли, контракти, обмеження, команди перевірки) і делегує його субагенту `@coder` інструментом `subagent` (`agent: "coder"`). Реалізацію коду Архітектор руками не редагує.
3. **Перед кожним викликом `@coder`** Архітектор перевіряє LLM: `powershell -NoProfile -ExecutionPolicy Bypass -File tools/gpu_handoff.ps1 -EnsureLlm`. `-EnsureLlm` і `-EnsureComfy` — handoff-only режими: перемикають власника GPU, доводять перехід через NVML і завершуються; пайплайн вони не запускають.
4. **Суворо один `@coder` за раз** (`-np 1` у `llama.bat`): два одночасні виклики вбивають один одного.
5. **Роль `@coder`**: виконує лише поставлене ТЗ. Дозволені перевірки — `py_compile`, `tools/validate_workflow.py`, `python -m unittest discover -s tests`. ЗАБОРОНЕНО: `run_pipeline.py`, будь-який ComfyUI/TTS-рендер (`01_`…`04_`), MCP `comfyui`, `tools/gpu_handoff.ps1`, виклик інших субагентів. Глухий кут після 2 спроб — зупинка й звіт Архітектору.
6. **Після `@coder`**: Архітектор читає `git diff`/`git diff --stat`, проганяє `python tools/validate_workflow.py` та `unittest`, потім віддає diff `@reviewer` (read-only: без правок, без комітів, без `.env` і секретів). Знайдені баги → доопрацьований `TASK_SPEC.md` і повторний `@coder`, або відкат до git-чекпоінта.
7. **GPU і медіа — тільки Архітектор**: `tools/gpu_handoff.ps1` (`-EnsureComfy` перед роботою з ComfyUI, `-EnsureLlm` перед `@coder`), `run_pipeline.py`, MCP `comfyui`. `-EnsureComfy` піднімає ComfyUI **headless** — `python -s main.py --listen 127.0.0.1 --port 8188 --enable-manager --disable-dynamic-vram --reserve-vram 1.5 --extra-model-paths-config <inst-*.yaml> --input-directory/--output-directory <ComfyUI-Shared>`, без Electron-вікна Comfy Desktop; логи в `logs/comfyui_headless_<stamp>.log`. На RTX 5070 Ti `MIN_FREE_GIB = 13.5`: важкий `llama-server` і генерація ComfyUI ніколи не живуть у VRAM одночасно.
8. **Коміти робить тільки Архітектор** — після зеленого `@reviewer` і зелених перевірок.
