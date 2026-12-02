# FIX_LOG — журнал виконання FIX_INSTRUCTIONS.md

Гілка: `fix/hardening`

## Фаза 0. Базовий зріз (2026-12-02)

Стан проєкту перед початком: `git status` — дерево чисте (лише `FIX_INSTRUCTIONS.md` untracked).

| Команда | Результат |
|---|---|
| `python -m compileall -q -x "\\.venv" .` | OK (exit 0, без помилок) |
| `python run_pipeline.py --plan` | OK (6 кроків: 01_voice, 01b_verify_audio, 02_images, 03_video, 03b_lipsync, 04_assemble) |

Примітка: вивід `--plan` у консолі відображається «кракозябрами» через кодову сторінку Windows — це не помилка.

Вже на базовому етапі помилок немає.

---

## T1. Приватність: голосові референси — OK

- `git grep -n "voice_refs"` — використано (01_generate_voice.py, tools/voice_attest.py, voices.json, README*.md, PROJECT_GOAL.md, audio/voice_identity.json — останнє це записаний шлях у звіті, не код).
- `.gitignore`: додано `voice_refs/*.wav`, `voice_refs/*.m4a`, `voice_refs/*.mp3`.
- `git rm --cached voice_refs/my_voice.wav voice_refs/my_voice.m4a` — OK, файли на диску лишилися.
- Створено `voice_refs/README.md` (реальні аргументи `tools/voice_attest.py`: --wav, --recorded-by, --source, --consent; вимога 6–30 с з 01_generate_voice.py).
- Крок 5 (трейсбеки): `01_generate_voice.py` і `verify_audio.py` **не падають трейсбеком** при відсутньому референсі — вже є зрозумілі повідомлення (`die()` / `report.fail()`). Змін не потребували.

**Приймання:** `git ls-files voice_refs` → лише `my_voice.json` ✓; файли на диску ✓; `compileall` без помилок ✓.

### Лише для людини (не виконувати автоматом)
1. Файли `voice_refs/my_voice.wav` / `.m4a` **лишаються в історії git**. Щоб прибрати: `git filter-repo --path voice_refs/my_voice.wav --path voice_refs/my_voice.m4a --invert-paths`, потім force-push.
2. Вирішити, що робити з `audio/scene_*.wav` (вони згенеровані клонованим голосом — теж біометрія) та з `voice_refs/my_voice.json` (містить ім'я `recorded_by`).

---

## T2. Жорсткі шляхи та ім'я користувача — OK (за правками ментора М1–М5)

План і два спірні пункти винесені до `@mentor`; виконано за його вердиктом.

**Зміни:**
- `tools/media.py`: зашиті `FFMPEG`/`FFPROBE` прибрані → `os.environ.get("FFMPEG_PATH") or shutil.which("ffmpeg")` (аналогічно `FFPROBE_PATH`/`ffprobe`). Додано `import os` на верхній рівень (**М1**). Додано `COMFYUI_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188")` — у T2 лише константа, споживачів перемикає T4.
- **Лінива помилка** (Рішення 1, ментор підтвердив): на імпорті нічого не кидаємо (інакше падіння вбило б і `--plan`, і `verify_audio.py:27`); `RuntimeError` з порадою — у `probe_duration()` у момент фактичного виклику.
- `tools/runlog.py`: власну копію `FFPROBE` видалено, `probe()` тепер використовує `media.FFPROBE`; додано захисний `sys.path.insert(0, ...)` перед `import media` (**М2**).
- `.ps1`: `tools/probe_scene0.ps1` — `$Root = Split-Path -Parent $PSScriptRoot`; `$LlamaBat` через `$env:LLAMA_BAT` з фолбеком `C:\llama-cpp\llama.bat` у `gpu_handoff.ps1`, `run_tail.ps1`, `probe_scene0.ps1`. `notify_run.ps1` не чіпав (там немає ні кореня, ні llama).
- `.env.example`: закоментовані `FFMPEG_PATH=`, `FFPROBE_PATH=`, `COMFYUI_URL=`, `LLAMA_BAT=`.
- `AGENTS.md` (заголовок + §4), `.clinerules/01-animation-pipeline.md` (заголовок, мала `d:` — **М4**), `.clinerules/02-cloud-mentor.md) (`project_root`) → «абсолютний шлях до кореня проєкту (поточна робоча тека)». Зміст правил не змінювався.
- `tools/voice_attest.py`: приклад у докстрінгу `"andri"` → `"<ім'я>"`.
- **М3 (зафіксовано, НЕ виправляю в T2):** прямі споживачі `media.FFMPEG/FFPROBE` — `03_comfy_runner.py:303`, `03b_lipsync.py:28-29`, `04_assemble.py:31-32` — на машині без ffmpeg дістануть `None` → TypeError замість гарного повідомлення. Догляд accessors — зона T4.
- **М4 (зафіксовано):** `AGENTS.md` і `.clinerules/01-animation-pipeline.md` вже НЕ ідентичні (§4 є лише в `AGENTS.md`, різниця ~12 рядків). Механічно не злиняв — це була б зміст; невідповідність піде в `escalations/` разом з T7.
- **М5:** у пайплайні НЕМАЄ завантажувача `.env` (єдиний парсер — `mentor_mcp.py`, і той лише для `GEMINI_API_KEY`). Тобто `FFMPEG_PATH` з `.env` у `os.environ` реально не потраплять: змінні працюють лише задані в середовищі процесу (`$env:VAR` у PowerShell). `.env.example` поки що лише контракт на майбутнє. dotenv сюди не тягну.

**Приймання (у порядку ментора):**
1. `python -m compileall -q -x "\\.venv" .` → exit 0, без помилок.
2. `python run_pipeline.py --plan` → працює, 6 кроків.
3. `git grep -in "andri" -- "*.py" "*.ps1"` → **порожньо** (`voice_attest.py` вже з `<ім'я>`).
4. `git grep -in "llm.animation"` → у **джерелах** порожньо; лишилися лише згенеровані доказові файли (не редагуються вручну — це докази прогону):
   1. `audio/voice_identity.json`
   2. `logs/latest.log`
   3. `logs/latest.json`
   4. `logs/handoff_20261201T090522Z.log`
   5. `logs/run_tail_20261202T143923Z.log`
   6. `logs/tail_03blipsync_20261202T143923Z.out`
   7. `logs/tail_03videoscene3_20261202T143923Z.out`
   8. `logs/tail_04assemble_20261202T143923Z.out`
   (Хибні спрацювання на слово `LLM` в англомовних коментарях `gpu_handoff.ps1`/`notify_run.ps1`/`run_tail.ps1` — це НЕ шлях, до списку не належать.)
5. Окремий коміт `fix(T2): ...`.

**Додаткова перевірка (-smoke, без GPU):** `import media, runlog` — `shutil.which` резолвить ffmpeg/ffprobe у той самий winget-шлях, `probe_duration(audio/scene_0.wav) = 2.950023`, `runlog.probe = 2.95`, `ltx_frames(2.95) = 89`, `COMFYUI_URL = http://127.0.0.1:8188`. Поточна поведінка не змінилася.
