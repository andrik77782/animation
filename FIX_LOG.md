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

---

## T3. Тести для чистих функцiй — OK (за правкою ментора М6)

Створено три тестовi модулi у `tests/` (unittest, без нових залежностей). Модулi, якi не сe пакети (`tools/media.py`, `02_generate_images.py`, `03_comfy_runner.py`), завантаженi через `importlib.util.spec_from_file_location`.

- `tests/test_media.py` — `ltx_frames`: 3 контрольнi значення з логiв прогону (2.95 -> 89, 1.925 -> 65, 2.8 -> 81) + 20 тривалостей 0.5...12.0 на iнварiанти `frames % 8 == 1` та `frames/24 >= duration + 0.5`.
- `tests/test_substitute.py` — `substitute` з `03_comfy_runner.py`: збереження типу числа (`int`), вбудований плейсхолдер, `RuntimeError` на незаповненому. Один тест `@unittest.expectedFailure` — ловить реальну вiдсутнiсть екранування лапок у вбудованому плейсхолдерi; **не виправляв у цiй задачi**, знiму позначку в T4.
- `tests/test_prompts.py` — `parse_prompts` з `02_generate_images.py` на РЕАЛЬНОМУ `promts.txt`: 4 героi (`hero1`...`hero4`), сцени `scene_0`...`scene_4`, непорожнiй стилiстичний суфiкс; бонусом — кожне посилання сцени на героя резолвиться в таблицю героiв.
- **М6 (правка ментора):** докстрінг `test_media.py` — «зподняння» -> «завантаження.»
- **M6-зауваження ментора:** латинське `i` у кириличних словах у тестових докстрінгах (~38 токенiв) НЕ чiпав — це робота T9 (tokenize-замiтка), dry-run `git diff --stat` мае лишитися механiчним.
- `_load()` продубльований у 3 файлах — лишається як є на T3; обєднаємо в `tests/_helpers.py`, коли T4 дозволить.
- `tests/__init__.py` НЕ додавав — `discover` працює без нього (ментор перевiрив у т.ч. з iншого cwd).

**Приймання (обидва iнтерпретатори — обидва зеленi):**

| Команда | Iнтерпретатор | Результат |
|---|---|---|
| `python -m unittest discover -s tests -v` | system python 3.13.14 | `Ran 10 tests ... OK (expected failures=1)`, реальний exit 0 |
| `.venv\Scripts\python.exe -m unittest discover -s tests` | venv 3.11.18 | `Ran 10 tests ... OK (expected failures=1)`, реальний exit 0 |
| `python -m compileall -q -x "\.venv" .` | system python | exit 0, без помилок |
| `python run_pipeline.py --plan` | system python | працює, 6 крокiв |
| `git add -n tests/` | — | рiвно 3 файли (`__pycache__` у iгнорi) |

Тестовi модулi не звертаються до GPU/ComfyUI/мережi — iмпорт офлайн усiх 6 модулiв (01, 02, 03, 03b, `tools/media`, `tools/runlog`) проходить, мережевi виклики лише всерединi функцiй, якi тестами не запускаються (librosa у venv немає — тестам не потрібен).

Якір `expectedFailure` живий i легiтимний: ментор змоделював фiкс T4 (`json.dumps(str(v), ensure_ascii=False)[1:-1]`) — саме цей тест починає проходити, решта чотирьох лишаються зеленi.

**Зауваження ментора на майбутнє:** `2>&1` у PowerShell дає хибний `NativeCommandError`/exit != 0, бо unittest пише прогрес у stderr — дивитись на реальний `$LASTEXITCODE` без редиректу.

---

## T4. Спiльний клiєнт `tools/comfy.py` — OK (за правками ментора М1–М4, Б1–Б2)

**Створено `tools/comfy.py`** — єдинi копiї: `die`, `comfy_up`, `load_graph`, `substitute`, `upload_file`, `gate_validate`, `run_workflow`, `download_output`, `order_candidates`. Адреса через `media.COMFYUI_URL`. Імпорт — плаский (`sys.path.insert(tools)` + `import comfy`), як i решта модулiв `tools/` (рiшення ментора: плаский надiйнiший, бо `tools.comfy` вимагав би ROOT на `sys.path` i впав би при `pytest tests/...` з `cwd=tests`).

**Блокуючi правки ментора — застосованi:**
- **М1** — ключ сортування кортежний: `(0, int(nid), '')` для цифрових id, `(1, 0, str(nid))` для решти (наївний `int` на мiкшi int/str дає `TypeError`; lexicographic переверне «6» i «10»). `sorted()` стабiльний — порядок item-в у межах вузла збережено.
- **М2** — мертвi iмпорти прибрано: у `03` — `re`, `urllib.request`, `requests` (лисились `subprocess`/`shutil`/`time`); у `02` — `subprocess` (лишився `requests`: iнлайн offline-чек; `re`/`urllib.request`/`shutil`/`time`/`math` лишились); у `comfy.py` — `import urllib.parse` явно.
- **М3** — у `02` НЕ тягнув `comfy_up` i `load_graph` (у 02 власний текст offline-чека з «— без заглушок.», правило «тексти помилок лиши як були»; production-графи plain, `load_graph` нiчого б не змiнив, а дiф вирiс би).
- **М4** — `run_pipeline.py` теж перемкнуто на `media.COMFYUI_URL` (2 мiсця: VRAM-preflight i validate-гейт), iнакше гейти лобили б localhost, а comfy пiшов би на env-сервер.

**Рiшення, підписанi ментором:**
1. `substitute` — вбудований плейсхолдер екранується `json.dumps(str(v), ensure_ascii=False)[1:-1]`; цiлiсний quoted-плейсхолдер не чiпаний; якiр `substitute` в `03` збережено (точка входу тесту). `@unittest.expectedFailure` у `tests/test_substitute.py` знiто — тест починає проходити.
2. Кандидатiв качаємо ВСIХ (disk-ефект — частина контракту); `.items()` замість `.values()`; список кандидатiв друкyється лише коли їх >1; одиночний вивiд — без змiн.
3. Мережевий збiй `/history`: `MAX_CONSECUTIVE_NETWORK_FAILURES = 5` — фатально на 5-й поспiль невдалiй спробi (тобто 4 толерантнi ретраї), sleep пiсля невдалої = штатний poll 3 c, на успiху лiчильник скидається. `JSONDecodeError`/вiдсутнiй pid — як були.
4. `/interrupt` — best-effort при таймаутi та при Ctrl-C (лише якщо pid вже вiдомий — Ctrl-C може статися пiд час `POST /prompt`), `timeout=10`, потім кидається ВИХIДНА помилка (TimeoutError→TimeoutError, KeyboardInterrupt→KeyboardInterrupt). `execution_error` не iнтерачу — завдання вже завершилось.
5. `die(msg: str) -> None` — єдина сигнатура (варiант 01); тiла всіх чотирьох копiй були iдентичнi, тексти не змiнились.
6. `COMFYUI = media.COMFYUI_URL` в `02` i `03` — закрита обiцянка T2 (iнакше env перемикав би тiльки половину шляху).
7. `upload` у `02` зник на користь `upload_file` (2 мiсця виклику перейменованi; сигнатури й тексти помилок без змiн).
- **Б1** — порядок кандидатiв винесено в чисту `order_candidates(pairs)` + окремий юнiт-тест `tests/test_order_candidates.py` (7 тестiв: кейс 6/10, мiкша з нечисловим id, lexicographic мiж нечисловими, стабiльнiсть у межах вузла, одиночний, порожнiй).
- **Б2** — у `02` локальний `MEDIA_EXTS` перейменовано на `IMAGE_EXTS` (2 мiсця): однойменна константа з iншим змiстом — пастка на майбутнє.
- `load_graph` лишив тiло як у 03 (FD-leak з `json.load(open(...))` — не блокую).

**Приймання T4 (усе зелене):**

| Перевiрка | Результат |
|---|---|
| `git grep -nE '^def (substitute|upload|upload_file|gate_validate|die)\b'` | тiльки `tools/comfy.py`, 4 збiги (було 10 по 4 файлах) |
| `python -m unittest discover -s tests -v` (system python 3.13.14) | `Ran 17 tests ... OK`, без expected failures, реальний exit 0 |
| `.venv\Scripts\python.exe -m unittest discover -s tests` (venv 3.11.18) | `Ran 17 tests ... OK`, exit 0 |
| `python -m compileall -q -x "\.venv" .` | exit 0 |
| `python run_pipeline.py --plan` | працює, exit 0 |
| `python 02_generate_images.py --plan` | працює, exit 0 (plan-гiлка повертається до будь-якого запиту) |
| smoke-iмпорт 01/02/03/03b | `die`/`substitute`/`gate_validate`/`upload_file` — той самий об'єкт з `comfy` в усiх споживачiв |

**Реальний прогiн з живим ComfyUI — тiльки людина** (повний пайплайн не запускав). Записую для людини:
- затiнення `comfy`: якщо в середовищi з'явиться пакет на iм'я `comfy` (ComfyUI сам по собi), вiн затинить цей модуль; на обох iнтерпретаторах проєкту зараз `find_spec('comfy') -> None` (перевiрено ментором);
- побiчний ефект escape: значення, що САМЕ мiстить `{{`, дає хибний unfilled-throw (було так i лишається);
- досi хардкодять адресу ComfyUI (М4-follow-up, не чiпали): `tools/inspect_nodes.py`, `tools/ui_to_api.py`, default у `runlog.env_snapshot`, три `.ps1`.

### fix(T4-followup) — правки за вердиктом ментора на діф T4

- **Блокуюче:** `interrupt()` тепер шле `json={"prompt_id": pid}` замість `node_id`. Сервер (server.py v0.46.4) читає з POST-тіла `/interrupt` ТІЛЬКИ `prompt_id`; `node_id` він не читає взагалі, і з ним ми падали у глобальну гілку `interrupt_processing()` — працювало «випадково правильно». `prompt_id` безпечний в обидва боки (старі версії тіло ігнорують). Коментар у коду переписано на фактичний.
- **Мертвечина, створена цим перенесенням — прибрана (вердикт ментора: зараз, не в T8):** `VALIDATOR` у `02`, `VALIDATOR` у `03`, `MEDIA_EXTS` у `03` (вони стали мертвими, бо T4 виніс єдиних споживачів), і `download_output` з імпорт-лінії `03` (pyflakes F401; `substitute` в імпорт-лінії лишився — точка входу `test_substitute`).
- **Рядок правди про `JSONDecodeError` (уточнення до пункту 3 секції T4):** `requests.exceptions.JSONDecodeError` є підкласом `RequestException` (MRO: JSONDecodeError → InvalidJSONError → RequestException), а `.json()` сидить всередині try — тобто сервер, що відповів сміттям, СПОЖИВАЄ страйк мережевого лічильника. Ментор цю поведінку СХВАЛИВ (зіпсована відповідь = нездоровий сервер); формулювання «JSONDecodeError — як був» у T4 було наміром, факт — вот цей рядок.
- **Ризик (не правка):** `01` і `03b` тепер неявно потребують `requests` на рівні імпорту модулів (`import comfy` → `import requests`). На обох інтерпретаторах він є (2.34.2), тож `--plan` і тести зелені — але `run_pipeline --plan` тепер залежить від requests там, де раніше не залежав.
- **Затінення `comfy`:** `find_spec('comfy') -> None` на обох інтерпретаторах, у `.venv` є лише `comfy_mcp` — ризик зафіксовано у докстрінгу comfy.py (було).
- **Перезапуск приймання після follow-up:** тести 17 OK без expected failures (system 3.13.14 і venv 3.11.18), `compileall` exit 0, `run_pipeline --plan` exit 0, grep `^def (substitute|upload|upload_file|gate_validate|die)` — лише tools/comfy.py. `validate_workflow.py` на живому сервері по всіх 4 графах — exit 0 (прогнав ментор).

---

## T5. Укрiплення `mentor_mcp.py` — OK (за планом, статичний прийм; дизайн не ескаливався — right per instructions, ментор дав добро починати)

П'ять крокiв iнструкцiї застосованi в `mentor_mcp.py`:
1. **Кожна невдала спроба логується в stderr**: `[mentor] model=<назва> error=<Тип>: <коротко>` (+тайт `[клас]`, якщо клас визначено). Класифiка `classify_error`: авторизацiя (401/403, authentication/api key/permission), квота (429, quota/rate limit/exhausted), «модель не знайдена» (404, not found), iнше. Фiнальна помилка теж перелiчує всi спроби (`Успiхи: model → клас: Тип; ...`), остання — як i ранiше в `Помилка:`.
2. **`MENTOR_MODELS`** (через кому, читається пiд час виклику через `model_ladder()`) — перевизначення; дефолт = поточний список iз 5 моделей, **назви не змiненi i не валiдуються** (порада ментора: дефолт-список не чiпати, навіть якщо здається застарiлим).
3. **Парсер `.env`** (`parse_env_key`): точний збiг ключа `GEMINI_API_KEY=` (GEMINI_API_KEY_OLD бiльше не ловиться), пропуск коментарiв i порожнiх рядкiв, пiдтримка префiкса `export `, зняття парних лапок навколо значення. `os.environ` має приоритет над .env (як булу).
4. **`project_root` недовiрений**: якщо `normcase(abspath(project_root)) != normcase(ROOT)` — читаємо `PROJECT_GOAL.md` з ROOT.
5. **`current_code` обмежено `MAX_CODE_CHARS = 40_000`**; якщо обрiзано — позначка `...(код обрiзано до 40 000 символiв)` у повiдомленнi моделi та `[позначка: ...]` у вiдповiдi.

**Приймання T5 (усе зелене, без ключа й мережi):**

| Перевiрка | Результат |
|---|---|
| `python -m compileall -q -x "\.venv" .` | exit 0 |
| `python -m unittest discover -s tests -v` (system python 3.13.14) | `Ran 32 tests ... OK`, exit 0 (17 старi + 15 нових) |
| `.venv\Scripts\python.exe -m unittest discover -s tests` (venv 3.11.18) | `Ran 32 tests ... OK`, exit 0 |
| `python run_pipeline.py --plan` | exit 0 |

- Новий тест `tests/test_mentor_env.py` — парсер .env на тимчасовому фaйлi (точний ключ, OLD-пастка, коментарi/порожнi, export, лапки, відсутнiй файл) + `model_ladder` (дефолт- якiр i перевизначення через `MENTOR_MODELS`) + `classify_error` (усi 4 класи) + `read_project_goal` (чужий шлях -> ROOT) + `MAX_CODE_CHARS`. `mcp` i `openai` є на обох iнтерпретаторах — iмпорт модуля офлайн безпечний (перевiрено).
- Реальний виклик ментора (мережа/квота) — тiльки людина; на цiй машинi `@mentor`-агент падає на парсингу tool-call delta (зауваження ментора), тож T5 прийнято статично, як заплановано.

---

## T6. `.gitignore` i великi файли — OK

- **Шаблони замість перелiку:** блок `logs/*` тепер має винятки ТІЛЬКИ шаблонами: `!logs/latest.*`, `!logs/handoff_*.log`, `!logs/backup_*/`, `!logs/run_tail_*`, `!logs/tail_*` (9 конкретних рядків з timestamp-ами прибрано).
- **`git check-ignore -v --no-index` на прикладах:**
  - дозволенi: `logs/latest.log` i `logs/latest.json` → `!logs/latest.*`; `logs/handoff_20990101T000000Z.log` → `!logs/handoff_*.log`; `logs/run_tail_TEST.log` → `!logs/run_tail_*`; `logs/tail_TEST.out` → `!logs/tail_*`. `logs/backup_*/scene_3.png` — не iгнорується (директорiй розiгнорувався `!logs/backup_*/`, файл у ньому пiд шаблон `logs/*` не потрапляє).
  - заборонений: `logs/random_note.txt` → iгнорується шаблоном `logs/*` ✔
- **Приймання iндексу:** `git ls-files logs` = **11 файлiв** (не зменшилось; всi ранiше вiдстежуванi лишились — gitignore на вiдстежуванi не дiє).
- **Git LFS НЕ вмикав (лише пропозицiя для людини):** за типами `*.mp4` (videos/), `*.wav` (audio/, voice_refs/ — останнi приватнi, у iндексi лише .json-атестацiї), `*.png` (images/, characters/, logs/backup_*/). Орiєнтовний поточний обсяг репозиторiю: `git count-objects -vH` → `count: 149`, `size: 32.83 MiB` (усе loose, `size-pack: 0 bytes` — репозиторiй ще не пакувався). LFS має вмиikати людина; міграція історії (`git lfs migrate`) — теж її рішення (воно переписує історію — заборонено мені).
- **Повторне приймання пiсля правки:** `compileall` exit 0; `python -m unittest discover -s tests` → `Ran 32 tests ... OK` exit 0.

---

## T7. Узгодження документації — OK (файли-закони НЕ редагував)

- Створено `escalations/doc-sync.md` з трьох пунктів для техліда/людини:
  1. Діф опису кроку 3b для `PROJECT_GOAL.md` (рядки 19–20) — факт із коду: LatentSync-нода не використовується, рух губ дає LTX AV на кроці 03, 03b лише детерміновано підміняє звукову доріжку; той самий застарілий рядок дублюється в `AGENTS.md:14` та `.clinerules/01-animation-pipeline.md:14` (у README опису кроку немає — лише ланцюжок).
  2. Питання без вгадування: останній рядок `PROJECT_GOAL.md` обривається на «…Якщо треба щось завантажити - вантаж» — яким був задуманий кінець?
  3. Носій із T2/М4: `AGENTS.md` ≠ `.clinerules/01-animation-pipeline.md` (§4 лише в AGENTS.md) — яке канонічне.
- Приймання: `compileall` exit 0; тести 32 OK; `--plan` exit 0; закони проєкту не чіпані (`git status` чистий крім нових файлів).
- **Інцидент:** під час перезапуску середовища з диску зникли `.env.example` і обидва `.clinerules/*.md` (вони в HEAD з T2-коміту `8fd7bf8`); відновлено `git checkout --` — вміст збігається з HEAD, окремого коміту не треба.

### fix(T5-followup) — мікроправки за вердиктом ментора (T5-ф1, T5-ф2)

- **T5-ф1:** `classify_error` перебудовано — точний HTTP-статус вирішує ПЕРШИМ для всіх трьох класів (401/403→авторизація, 429→квота, 404→модель не знайдена), текстові підрядники — лише фолбек без статусу. Ловило реальні кейси Gemini: `429 + «…on your API key…»` класифікувалось як авторизація; `404 + «permission…»` — як авторизація. Додано тест `test_status_wins_over_text` (обидва кейси ментора).
- **T5-ф2:** парсер .env читає `utf-8-sig` — файл із BOM (Notepad на Windows), де ключ на першому рядку, більше не губиться (з сирим utf-8 парсер повертаб ''). Додано тест `test_bom_file_first_line_key`.
- Додано документуючий тест `test_inline_comment_absorbed`: inline-коментар поглинається у значення (`KEY=x # c` → `'x # c'`) — інструкція обрізання не вимагала, зафіксовано фактичну поведінку.
- **Задокументовано (код не чіпав, з вердикту ментора):** перший збіг ключа виграє (dotenv за звичаєм — останній); тестовий набід відтепер ТРАНЗИТИВНО потребує `mcp`+`openai` (обидва інтерпретатори мають — зараз чисто, але це нова залежність сути тестів); `api_key` заморожений у момент імпорту модуля — `.env`, доданий після старту сервера, підхопить лише перезапуск (пре-екзистинг).
- **Приймання після follow-up (обидва інтерпретатори):** `python -m unittest discover -s tests` → `Ran 35 tests ... OK` exit 0 (system 3.13.14 і `.venv` 3.11.18); `compileall` exit 0; `run_pipeline --plan` exit 0.

---

## T8 (необов'язкова). Розбити `main()` у `03_comfy_runner.py` — SKIPPED (рішення техліда)

- Не робимо. Причина техліда: нульове тестове покриття на місці правки (main() з `--force`/`--only-video`/`--only-audio`/`--scene` і спільним станом `background` статично не доведеш); єдиний реальний тест пайплайну — повний прогін з живим ComfyUI (він нижче, у списку для людини); власне правило інструкції: опційний рефакторинг, що нічого не чинить, за замовчуванням не робиться.
- `03_comfy_runner.py` після T4/T4-followup лишається як є — без переписування `main()`.

---

## T9 (необов'язкова). Латинська `i` в українських словах — SKIPPED (рішення техліда)

- Не робимо: косметика без тестового покриття, десятки файлів заради `i→і` у коментарях. Повернення — лише якщо людина після відповіді на обірваний рядок `PROJECT_GOAL.md` сама захоче єдиний косметичний пас разом із вклеюванням діфу T7.
- Токени з `tests/` (зауваження М6 з T3) лишаються як є до того рішення.

---

# Зведена таблиця підсумку (фінальний підпис техліда — усі green-статуси перевірені ним особисто)

| Задача | Статус | Коміт |
|---|---|---|
| Phase 0 — baseline (compileall, --plan) | OK | `b5cde8a` |
| T1 — voice_refs: приватні аудіо з індексу, README, ignore | OK | `dac405a` |
| T2 — hardcode-шляхи → env/PATH/PSScriptRoot (правки М1–М5) | OK | `8fd7bf8` |
| T3 — тести чистих функцій ltx_frames/substitute/parse_prompts (М6) | OK | `e05da4d` |
| T4 — спільний `tools/comfy.py` (+order_candidates, escape, network-retry, /interrupt) | OK | `7bf97e5` |
| T4-followup — /interrupt `prompt_id`; прибрано мертві VALIDATOR/MEDIA_EXTS/download_output | OK | `70cd79d` |
| T5 — mentor_mcp hardening (stderr-log, MENTOR_MODELS, парсер .env, project_root, 40k) | OK | `99b77ac` |
| T5-followup — classify_error: статус першим; utf-8-sig; +3 тести | OK | `a4f0981` |
| T6 — .gitignore: шаблони замість переліку; LFS — пропозиція людині | OK | `7bd8b23` |
| T7 — escalations/doc-sync.md (діф 3b затверджено; канон = AGENTS.md) | OK (ескалація) | `7e1b4e9` |
| T8 — розбити main() у 03 | SKIPPED (рішення техліда) | — |
| T9 — латинська i→і в коментарях | SKIPPED (рішення техліда) | — |

**Фінальне приймання стану гілки (прогнано виконавцем після `a4f0981`, підтверджено ментором):**
- `python -m unittest discover -s tests` → `Ran 35 tests ... OK`, exit 0 — на system python 3.13.14 і на `.venv` 3.11.18, без expected failures
- `python -m compileall -q -x "\.venv" .` → exit 0; `python run_pipeline.py --plan` → exit 0
- `git grep -nE "^def (substitute|upload|upload_file|gate_validate|die)\b"` → лише `tools/comfy.py` (4 визначення)
- `git ls-files logs` → 11 файлів (не зменшилось); `check-ignore`-приклади з T6 збігаються
- Робоче дерево чисте; `FIX_INSTRUCTIONS.md` навмисно не комітиться (інструкція виконавцю); чужий untracked `.agents/` не чіпаний
- Мережеві/графові перевірки ментора: `validate_workflow.py` на всіх 4 графах проти живого ComfyUI — exit 0 (це його зона, не моя)
- Інцидент: під час перезавантаження середовища з диску зникали `.env.example` і обидва `.clinerules/*.md` — відновлено з HEAD (`git checkout --`), збіг з індексом підтверджено

## Лише для людини (4 пункти за вердиктом техліда)

1. **Перепис історії git (T1):** `voice_refs/my_voice.wav`/`.m4a` лишаються в історії комітів (у робочому дереві й індексі їх немає). `git filter-repo` по `voice_refs/*.wav|*.m4a` + force-push — тільки за рішенням людини (мені заборонено переписувати історію). Туди ж: рішення по `voice_refs/my_voice.json` (біометрія/ім'я) і згенерованим `audio/scene_*.wav`.
2. **Повний реальний прогін** `python run_pipeline.py --force` з живим ComfyUI — головний гейт DoD; усі green-статуси в таблиці — статичні (plan/compileall/тести), живого прогону я не робив.
3. **Git LFS:** репо ~33 MiB loose (`git count-objects -vH`: count 149, size 32.83 MiB). `git lfs migrate` переписує історію → тільки людина. Кандидати за типами: `*.mp4` (videos/), `*.wav` (audio/, voice_refs/ — приватні), `*.png` (images/, characters/, logs/backup_*/).
4. **Відкрите питання: обірваний рядок `PROJECT_GOAL.md`** («…Якщо треба щось завантажити - вантаж») — який був задуманий кінець? Діф кроку 3b у `escalations/doc-sync.md` затверджено — внести в `PROJECT_GOAL.md` після відповіді; канон для агентів — `AGENTS.md` (§4 лишається тільки в ньому), `.clinerules/*` — дзеркало спільних правил пайплайну, правку 3b внести в обидва.


---

# R. Рев'ю третьої особи (2026-12-03)

## R1. Приватність голосу — індекс очищено; історія — лише людина

- Підтверджено: `voice_refs/my_voice.wav`/`.m4a` є в історії (початковий коміт `47de9f2`); у поточному індексі їх немає ще з `dac405a`.
- `git rm --cached -r audio videos output` — 20 файлів з клонованим голосом прибрано з індексу (на диску лишилися). `.gitignore` уже покриває `audio/`, `videos/`, `output/`.
- Додано `tools/purge_git_history.ps1`: dry-run за замовчуванням, `-Yes` для реального запуску; вимагає чисте дерево, `git-filter-repo`, робить force-push усіх гілок і тегів.
- **НЕ виконано (потрібна людина):** (1) перевести `github.com/andrik77782/animation` у private; (2) `python -m pip install git-filter-repo` і запустити purge + force-push. `gh` CLI на машині відсутній, тому з агента це неможливо. Уже зроблені копії історії це не відкличе.
- `voice_refs/my_voice.json` (ім'я `recorded_by`) лишається в індексі — це атестація згоди, не аудіо; рішення людини.


## R2. Атомарність 01 + спільний клієнт і свіжість 02

- `01_generate_voice.py`: holos тепер пише всі 5 сцен у `audio/.scene_N.wav.tmp`, а `publish_atomic` (колишній `publish_ukrainian_tts`) публікує їх разом із `scenes.json`/`full_dialogue.wav` лише після успіху ВСІХ сцен; `publish_holos` видалено. Прибрано DEBUG-друк.
- `02_generate_images.py`: власний ComfyUI-клієнт замінено на спільний `tools/comfy.py::run_workflow` (retry на `/history`, `/interrupt` на таймауті/Ctrl-C, атомарне завантаження через `.part` + `os.replace`). `diag_no_ref()` — лише за `--diag`.
- Свіжість: `sheet_inputs`/`keyframe_inputs` + `artifacts.is_fresh`; без `--force` файл перегенеровується, якщо змінилися промпт/граф/seed/референси, а не просто «файл існує».
- `tools/comfy.py`: `MEDIA_EXTS` тепер включає зображення; `run_workflow(..., exts=...)` — фільтр, щоб кроки не качали зайві прев'ю.
- Тести: `tests/test_publish_atomic.py` (tmp→target з відкатом), AST-тест на кількість аргументів `write_full_dialogue`.

## R3. Свіжість і атомарність 03/03b/04 + run_tail без хардкоду

- `03_comfy_runner.py`: перед skip звіряє `media.pcm_sha256(audio)` зі `scenes.json.sha256` (застаріле аудіо = людська помилка, не тихий рендер); `inputs` для відео (keyframe/audio/text/motion/frames/graph) + sidecar; публікація через `os.replace`; фон — `bg_inputs` + одноразова legacy-міграція старого `background.meta.json`.
- `03b_lipsync.py`: ті самі sha-гейти, ffmpeg пише в `scene_N_lipsync.tmp.mp4`, публікація `os.replace` лише після успіху, sidecar.
- `04_assemble.py`: перед збіркою перевіряє sha голосу, наявність джерельного відео і свіжість кожного lipsync-sidecar; фінальна збірка в `output/.cartoon.tmp.mp4` → `os.replace`; `background` звіряється через `artifacts.read_meta`.
- `tools/run_tail.ps1`: прибрано `$Expect` і суму `17.208`; очікування рахуються з `scenes.json` функцією `LtxFrames` (та сама формула `8k+1`); `$Ffprobe` з `FFPROBE_PATH`.
- `tools/media.py`: `pcm_sha256` (той самий хеш PCM, що пише 01).

## R4. Виправлення за аудитом @reviewer

- BLOCKER: character sheets не писали sidecar → `generate_and_record` (єдина точка «згенерувати + записати meta») для аркушів і keyframes.
- Legacy-shortcut фону звужено: лише коли в meta НЕМАЄ `inputs`, і звіряються graph/prompt/seed/duration.
- `background.wav` публікується атомарно через `audio/.background.tmp.wav`; `src` прибирається; помилка ffmpeg = `die`, не трейсбек.
- Контракт «відео не коротше за аудіо» перевіряється ДО `os.replace` — старий валідний `scene_N.mp4` не втрачається.
- `refs` у зліпку keyframe — впорядкований список (перестановка героїв у `promts.txt` = stale).
- Аплоад аркушів лінивий: свіжий keyframe не робить upload, `--only-stage sheets` не аплоадить нічого.
- `arg_value` для `--refs`/`--only-stage` (прапорець без значення = `die`, не `IndexError`).
- `tools/purge_git_history.ps1`: guard ігнорує untracked, dry-run `exit 2`, попередження про remote-only гілки.

## R5. Останні мінорні правки

- `tools/media.py`: `MUSIC_PROMPT`/`MUSIC_SEED` — спільний контракт фону для 03 і 04.
- `04_assemble.py`: `background_problem()` перевіряє graph/duration/prompt/seed і не падає на `duration: null`; `tests/test_background_gate.py`.
- `tools/artifacts.py`: `write_meta` не лишає `.tmp` при збої `os.replace`.
- `02_generate_images.py`: прибирає сирітські завантаження, якщо воркфлоу не дав картинки; montage більше не аплоадить окремі аркуші даремно.

## Важливо для першого прогону після оновлення

На диску ще немає sidecar'ів для `characters/`, `images/`, `videos/`, `output/`, тому **перший звичайний прогін без `--force` буде повним** (усі аркуші/keyframes/відео перегенеруються, `04` вимагатиме `03b_lipsync.py --force`). Починаючи з другого прогону skip за зліпком входів працює як задумано.


## C. Модуль варіантів героїв (05_generate_characters.py)

- Новий окремий модуль (НЕ в `run_pipeline.py`): `чернетка.txt` -> 4 герої × 10 варіантів зовнішності через `workflows/character_sheet_api.json` (Krea2 Turbo, 1024x1024, 8 steps).
- `parse_draft`: рядок `Фішка:` розрізається по останній кириличній літері — англійський промт відділяється від українського опису; `--ar` знімається; стиль дописується лише коли в промті немає жодного `STYLE_MARKERS`.
- Директива варіанта стоїть **перед** базовим промтом (інакше конфліктує зі стилістичним суфіксом `vibrant saturated colors … Unreal Engine 5 render`).
- Свіжість/атомарність як у решти кроків: `artifacts.write_meta` після `os.replace`, skip без `--force` лише за збігом входів.
- `index.json` зливається з наявним (`--only georgie` не стирає інших героїв), кожен варіант несе `"ok": файл існує`; `--only` з порожнім списком = `die`.
- `--keep-going` покриває і contact sheet; index пишеться перед виходом.
- `--plan` повністю офлайновий (без `/system_stats` і без `validate_workflow`).
