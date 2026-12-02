# PROJECT GOAL

**Головна ціль:** повністю автоматично згенерувати анімаційний мультфільм `output/cartoon.mp4` з тексту-сценарію (5 сцен — вірш «Їжачок-хитрячок») повністю автоматизованим пайплайном — від озвучки до фінальної збірки — з можливістю повторного повного прогону однією командою (`python run_pipeline.py --force`) без втручання людини.

## Пайплайн (Voice-First → Keyframes → I2V → Lip-Sync → Post-Prod)

1. **Audio First (`01_generate_voice.py`):** 
   - Озвучка українською через `ukrainian-tts` (наратор — Lada; кастинг голосів у `voices.json`) → `audio/scene_{id}.wav`.
   - Таймінги сцен визначаються виключно цими файлами та фіксуються у `scenes.json`.
   - `audio/full_dialogue.wav` — похідний артефакт для верифікації; downstream його не читає.
2. **Character Consistency & Keyframes (`02_generate_images.py`):** 
   - Стартові ключові кадри `images/scene_{id}.png`.
   - Обов'язкове збереження зовнішності 4 героїв із `promts.txt` (Character Sheets / Flux Redux / LoRA) + фіксований стилістичний суфікс.
3. **Motion & I2V (`03_comfy_runner.py`):** 
   - Генерація відео LTX-2.3 через ComfyUI API → `videos/scene_{id}.mp4`.
   - Промпт I2V описує ТІЛЬКИ рух камери/міміку/дію (жодного опису зовнішності).
   - Зображення завантажується на сервер через `POST /upload/image`.
   - Кількість кадрів розраховується для `24 fps` за тривалістю аудіо з округленням вгору до формули `8*k + 1`.
4. **Lip-Sync (`03b_lipsync.py` / нода LatentSync):** 
   - Синхронізація губ персонажа у `videos/scene_{id}.mp4` під `audio/scene_{id}.wav` → `videos/scene_{id}_lipsync.mp4` (не перезаписувати вхідний файл).
5. **Assembly & Color Grading (`04_assemble.py`):** 
   - Збірка `videos/scene_{id}_lipsync.mp4` через `ffmpeg` (`-r 24`, `libx264 crf 20`, `aac 192k`).
   - Мікшування з `audio/background.wav` (`volume=0.18`), єдиний кольоровий профіль/LUT та легкий плівковий шум → `output/cartoon.mp4`.

## Жорсткі обмеження (Заборонено)
- **Залізо (RTX 5070 Ti, ~15 GB VRAM):** жодної паралельної генерації; усі важкі пайплайни виконуються строго послідовно.
- **Жодних заглушок:** суворо заборонено генерувати порожні/тестові кадри, тишу або хардкодити фіктивні результати замість реального виклику ComfyUI / TTS.
- **Незмінність контрактів:** не змінювати імена вхідних файлів (`scenes.json`, `promts.txt`) та формат імен вихідних ассетів.
- **Заборонено клонування голосу з синтетичного/згенерованого референсу** (`voice_refs/*`). Клонування допускається лише з реального запису людини і лише окремою затвердженою зміною.

## Критерії виконання (Definition of Done)
- `python tools/validate_workflow.py` — 0 помилок для всіх `workflows/*_api.json` (без заборонених вузлів `Reroute`, `StableAudioGenerate`, `StableAudioConditioning`, `StableSamplerNode` та нерозгорнутих UUID-підграфів).
- `python run_pipeline.py --force` без помилок і ручного втручання регенерує всі медіа (`audio/scene_*.wav`, `images/scene_*.png`, `videos/scene_*.mp4`, `videos/scene_*_lipsync.mp4`) та збирає актуальний `output/cartoon.mp4`.
- `python verify_audio.py` — 0 помилок (анти-заглушка: тиша, тон, дублікати, застарілі файли).
- тільки безкоштовні рішення і ноди. Якщо треба щось завантажити - вантаж
