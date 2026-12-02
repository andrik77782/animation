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
