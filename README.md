# AI анімаційний пайплайн

Головний закон проєкту: `PROJECT_GOAL.md`. Правила пайплайну: `AGENTS.md`.
Повний прогін однією командою: `python run_pipeline.py` (`--force` перезаписує готові сцени).

Ланцюжок: `01_generate_voice.py` → `02_generate_images.py` → `03_comfy_runner.py` → `03b_lipsync.py` → `04_assemble.py` → `output/cartoon.mp4`.

Серійний режим (франшиза → епізоди → сезон): див. [SERIES.md](SERIES.md). Інструмент: `python tools/series.py new|episode|lint|status|promote|collect|season`.

## Підготовка свіжого клону
1. Створити venv `.venv/` і поставити залежності за `requirements-lock-after-holos.txt` (сам venv у git не входить).
2. Голос: `voices.json` зараз має `"engine": "holos"` — zero-shot клонування реального голосу власника. Потрібні `voice_refs/my_voice.wav` (6–30 с) і атестація `voice_refs/my_voice.json` (створити через `python tools/voice_attest.py --wav ... --recorded-by ... --consent`). Сирі записи `voice_refs/*.wav|m4a|mp3` у git **не входять** — це біометрія.
3. ComfyUI на `http://127.0.0.1:8188` (запущений; `--disable-dynamic-vram --reserve-vram 1.5`).
4. ffmpeg/ffprobe — з `PATH` або через `FFMPEG_PATH`/`FFPROBE_PATH`; зашитих шляхів у `tools/media.py` немає.

## Ваги моделей (у git не входять — завеликі; provenance)
Завантажено з Hugging Face через `huggingface_hub`, коміт `5d40fbaa99e55ebd3359a161bc86728ffdbd5c5f`. Покласти у `models/holos/` і перевірити SHA256:

| Файл | Розмір | SHA256 |
|---|---|---|
| `holos.pt` | 542 470 875 B | `ecb427ea9dce0ec5d3587e36016cfd25f447581eb1eb9579d35d28cef5d7dda6` |
| `voices.pt` | 34 161 B | `58033c9bedfed0a34d581310f89e1053a091c80356e23ab18baec2881c861ef8` |
| `voice_encoder.pt` | 192 376 731 B | `81d6134dbfe105131d908333f5132a01c471e80d9070f5f381745eabdd48fe74` |

## Що в git
Код пайплайну, вхідники (`poem.txt`, `promts.txt`, `чернетка.txt`, `voices.json`, `scenes.json` — останній похідний, крок 01 його переписує), графи `workflows/`, тести, документи, а також наявна доказова база `images/` (keyframes). Растрові character sheets (`characters/`) не версіонуються — їх генерує крок 02.

**НЕ в git** (свідомо, приватність): `voice_refs/*.wav|*.m4a|*.mp3`, `audio/`, `videos/`, `output/` — усе, що містить клонований голос; `models/`, `.venv/`, `__pycache__/`, більшість `logs/`.

Кожен згенерований артефакт має поруч `<stem>.meta.json` з хешем самого файлу та хешами входів. Кроки без `--force` перегенеровують артефакт, якщо входи змінилися (текст, промпт, референс, граф, кадри), а не просто «файл існує».

**Перший прогін після оновлення** — повний: старі артефакти не мають sidecar'ів, тож усе перегенерується один раз (і `04` попросить `03b_lipsync.py --force`, якщо lipsync без meta). Далі skip за зліпком входів працює з другого прогону.

## Приватність голосу
Репозиторій має бути **приватним**. Старі коміти все ще містять `voice_refs/my_voice.wav`/`.m4a` та згенеровані аудіо/відео. Очищення історії — окрема незворотна дія для людини:

```
# 1. Зробити репозиторій приватним у GitHub Settings.
# 2. python -m pip install git-filter-repo
# 3. powershell -NoProfile -ExecutionPolicy Bypass -File tools\purge_git_history.ps1 -Yes
```

Скрипт переписує історію та робить force-push. Уже зроблені копії це не відкличе; після нього попроси GitHub Support очистити кеш і форки.

## Варіанти героїв (character concepts)
Джерело описів — `чернетка.txt` (Georgie, Elly, Tygo, Bobby).

```
python 05_generate_characters.py --plan
python 05_generate_characters.py
Результат: characters/variants/<slug>/variant_XX_<style>.png + contact_sheet.png + index.json
```
