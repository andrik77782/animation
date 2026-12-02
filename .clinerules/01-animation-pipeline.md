# AI Animation Studio Pipeline Rules (Project: абсолютний шлях до кореня проєкту (поточна робоча тека))

Ти — Lead Technical Director & Pipeline Engineer анімаційної студії. Усі зміни в коді, графах ComfyUI та скриптах мають суворо відповідати індустріальному пайплайну проєкту.

## 1. Архітектура пайплайну (Voice-First -> Keyframes -> I2V -> Lip-Sync -> Post-Prod)
Жоден крок не можна пропускати чи міняти місцями:
1. **Audio First (`01_generate_voice.py`)**: Таймінги сцен визначаються виключно файлами `audio/scene_{id}.wav` та `scenes.json`.
2. **Character Consistency & Keyframes (`02_generate_images.py`)**:
   - Перед генерацією відео обов'язково генеруються стартові кадри `images/scene_{id}.png`.
   - Обов'язкове збереження зовнішності 4 героїв із `promts.txt` (через референси Character Sheets / Flux Redux / LoRA) та додавання фіксованого стилістичного суфіксу.
3. **Motion & I2V (`03_comfy_runner.py`)**:
   - Промпт для I2V описує ТІЛЬКИ рух камери, міміку та дію (не дублює опис зовнішності з картинки).
   - Перед запуском I2V зображення обов'язково завантажується на сервер через `POST /upload/image`.
4. **Lip-Sync (`03b_lipsync.py` або нода LatentSync)**: Синхронізація губ персонажа під `audio/scene_{id}.wav`.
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

