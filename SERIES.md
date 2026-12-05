# SERIES.md — архітектура серій (франшиза → епізод → сезон)

Статус: **проєктне рішення Архітектора**, ще не реалізовано в коді.
Головний закон — `PROJECT_GOAL.md`, правила пайплайну — `AGENTS.md`.

## 0. Терміни (щоб не плутатись)

| Термін | Що це | Де живе |
|---|---|---|
| **Series / франшиза** | Незмінна «біблія»: герої, стиль, каст, світ | `series/<slug>/` |
| **Episode / випуск** | Один готовий ролик (3–80 шотів, кожен ≤ 4.5 с; ціль ~5 хв) | `series/<slug>/episodes/eNN_<slug>/` |
| **Season / сезон** | Упорядкований набір епізодів + intro/outro → один файл | `series/<slug>/output/season.mp4` |

Українське «серія» двозначне, тому в коді й документації: **series = франшиза**, **episode = випуск**.

## 1. Ключове рішення: workspace overlay

Код лишається один, а **робоча тека (workspace)** стає параметром. Заразом зберігаємо
контракт `PROJECT_GOAL.md`: базові імена файлів не змінюються (`scenes.json`,
`promts.txt`, `poem.txt`, `audio/scene_N.wav`, `images/scene_N.png`,
`videos/scene_N.mp4`, `output/cartoon.mp4`) — вони просто лежать у теці епізоду.

```
animation/                        # код + спільні ресурси
  tools/workspace.py              # NEW: resolve(episode) -> Workspace
  workflows/  models/  tests/     # спільні, не дублюються
  series/
    chunky-friends/
      series.json                 # біблія: стиль, герої, каст, fps, ліміти
      characters/
        georgie.png  georgie.meta.json
        elly.png     elly.meta.json
        tygo.png     tygo.meta.json
        bobby.png    bobby.meta.json
        cast.json                 # slug -> {voice, speed, stress}
        variants/                 # чернетки 05 (у git НЕ входять)
      episodes/
        e01_sadovyi-den/
          episode.json            # number, slug, title, scenes, status
          poem.txt                # вхід 01
          promts.txt              # вхід 02/03
          scenes.json             # ПОХІДНИЙ, пише 01
          audio/ images/ videos/ output/ logs/
        e02_...
      output/
        e01_sadovyi-den.mp4       # колекція готових епізодів
        season.mp4  season.json
      assets/
        intro.mp4  outro.mp4      # опційно
```

Старий корінь (`audio/`, `images/`, `videos/`, `output/`, `scenes.json`, …)
лишається робочим **дефолтним workspace** — жоден наявний сценарій не ламається.

### Правила резолву (tools/workspace.py)

1. Явний `--episode <path>` у `run_pipeline.py` → передається дітям через env `ANIM_EPISODE`.
2. `ANIM_EPISODE` в env (можна запускати крок окремо).
3. Інакше — корінь репозиторію (legacy).

`Workspace` віддає:
- `root` — тека епізоду (media-теки, `scenes.json`, `poem.txt`, `promts.txt`, `logs/`);
- `series` — тека франшизи (біблія, `characters/`, `voices.json`), може бути `None`;
- пошук спільних входів ланцюжком **епізод → франшиза → корінь** (перший знайдений).

Це ~10 рядків на скрипт: замінити блок констант у шапці, алгоритми не чіпаємо.

## 2. Дані замість констант

Зараз `01_generate_voice.py:48` має `EXPECTED_SCENES = 5`, а `voices.json.scenes`
вимагає ключі 0..4.Для серій це глухий кут: епізоди матимуть різну кількість сцен.

Рішення:
- `episode.json` → `"scenes": N` (3..80; ціль ~5 хв = ~70 шотів). Немає поля → N = кількість непорожніх рядків `poem.txt`.
- Legacy workspace без `episode.json` → стара поведінка (5), щоб тести й старий прогін не змінились.
- `voices.json.scenes` стає **опційним**: відсутній → усі сцени озвучує narrator; наявний → валідуються лише ключі `0..N-1`.
- `02`, `03`, `04` уже ітерують `scenes.json` — вони масштабуються самі, правок логіки не треба.

## 3. Герої: закриваємо розрив 05 → 02

Зараз `05_generate_characters.py` пише `characters/variants/<slug>/…`, а
`02_generate_images.py:225` читає `characters/heroN.png`. Тобто правильні герої
(Georgie/Elly/Tygo/Bobby) у пайплайн не потрапляють.

Рішення — явний крок **promotion**:
1. `05_generate_characters.py --series <slug>` читає біблію серії, пише варіанти у `series/<slug>/characters/variants/`.
2. `tools/series.py promote <series> <character> --variant NN` копіює обраний варіант у
   `characters/<character>.png`, пише `.meta.json` (source variant + sha256) і фіксує
   `sheet_sha256` + `locked: true` у `series.json`. Повторний promote без `--force` — відмова.
3. `02` шукає `characters/<h>.png` через workspace → для епізоду це тека франшизи.
   Ключі героїв у `promts.txt` стають slug-ами: `[georgie]`, `[elly]`, `[tygo]`, `[bobby]`.
   `parse_prompts()` уже generic (ряд. 89–96), змінюється лише текст помилки.

Зміна аркуша героя автоматично інвалідує всі keyframes: sha аркуша вже входить у
`inputs` для `artifacts.is_fresh`.

## 4. Життєвий цикл (як створюється)

```powershell
# 1. Нова франшиза (біблія з чернетки або явного --draft)
python tools/series.py new "Чанкі-Друзі" --slug chunky-friends --draft чернетка.txt

# 2. Аркуші героїв: план -> генерація -> вибір
python tools/series.py characters chunky-friends --plan
python tools/series.py characters chunky-friends
python tools/series.py promote chunky-friends georgie --variant 03
python tools/series.py promote chunky-friends elly   --variant 02   # і т.д.

# 3. Новий епізод (скелет + шаблони poem/promts)
python tools/series.py episode chunky-friends --number 1 --slug sadovyi-den \
       --title "Садовий день" --scenes 5

# 4. @writer пише poem.txt + promts.txt; Архітектор перевіряє
python tools/series.py lint chunky-friends e01_sadovyi-den
python tools/series.py lint chunky-friends e01_sadovyi-den --after-voice   # реальні тривалості

# 5. Повний рендер епізоду (GPU, послідовно)
python run_pipeline.py --episode series/chunky-friends/episodes/e01_sadovyi-den --force

# 6. Колекція + сезон
python tools/series.py collect chunky-friends
python tools/series.py season  chunky-friends
python tools/series.py status  chunky-friends
```

### `lint` — контракт для @writer (до TTS)
- `scenes` у межах 3..10; кожна сцена має `[scene_N]` з `heroes:` і `prompt:`;
- для кожної сцени є `[motion_N]` (03 тепер падає без нього — це навмисно);
- евристика тривалості: ≤ 22 склади — OK, 23–26 — warn, > 26 — fail (українська TTS ≈ 4.5 складу/с);
- `--after-voice`: читає `scenes.json` і валить, якщо будь-яка сцена > `max_scene_sec` (4.5).

### `collect`
`04` не змінюється: він, як і раніше, пише `output/cartoon.mp4` **у теці епізоду**.
`collect` копіює його у `series/<slug>/output/eNN_<slug>.mp4` + `.meta.json`
(sha, тривалість, джерело). Так контракт імен збережено, а доставка має стабільні імена.

### `season`
ffmpeg concat; порядок — `number` з `episode.json`, не алфавіт.
Якщо є `assets/intro.mp4`/`outro.mp4` — додаються. Якщо профілі епізодів різняться
(ffprobe: codec/width/height/fps) — fallback на concat-фільтр з перекодуванням.
`season.json` фіксує порядок, тривалості, sha кожного епізоду.

## 5. Git і диск

Tracked:
- `series/*/series.json`, `series/*/characters/cast.json`, `*.meta.json` для locked sheet;
- `series/*/episodes/*/episode.json`, `poem.txt`, `promts.txt`.
- `series/*/output/season.json` (плейлист), але не `season.mp4`.

Ignored (доповнити `.gitignore`):
```
series/*/characters/variants/
series/*/characters/*.png
!series/*/characters/cast.json
series/*/episodes/*/audio/
series/*/episodes/*/images/
series/*/episodes/*/videos/
series/*/episodes/*/output/
series/*/episodes/*/scenes.json
series/*/episodes/*/logs/
series/*/episodes/*/*.state.json
series/*/output/*.mp4
```

Оцінка диска: один епізод (5 сцен × ~5 с) ≈ 100–300 MB разом із source-відео;
сезон на 10 епізодів ≈ 1–3 GB. У git не потрапляє.

## 6. Покроковий план впровадження

| Фаза | Що | Результат / DoD | Статус |
|---|---|---|---|
| **P0** | Цей документ, схеми `series.json`/`episode.json`, правила `.gitignore`, правка `PROJECT_GOAL.md` («епізод = 3..10 сцен, кожна ≤ 4.5 с») | docs green, код не змінений | ✅ виконано |
| **P1** | `tools/workspace.py`; усі 7 скриптів + `verify_audio.py` + `runlog` беруть шляхи з нього; `run_pipeline.py --episode` | legacy-прогін дає байт-у-байт ту саму поведінку; +нові тести; 81+ OK | ✅ `c4c47b8` (89 тестів) |
| **P2** | `tools/series.py`: `new / episode / lint / status` | `new`+`episode` створюють валідні теки; `lint` ловить битий promts/довгі сцени | ✅ `5463e23` (+11 тестів) |
| **P3** | `05 --series`, `series.py promote`; `02` читає аркуші серії; slug-герої | епізод рендериться з геоrgі-аркушами, без `heroN` | ✅ `537fa48` (+4 тести) |
| **P4** | `series.py collect/season` (окремо `06_season.py` НЕ створювався — логіка в підкоманді) | 2 епізоди → `season.mp4`, порядок за `number` | ✅ `59712c0` (+4 тести) |
| **P5** | Міграція контенту: `promts.txt`/`poem.txt` від `@writer` на Georgie/Elly/Tygo/Bobby | перший справжній епізод про Georgie та компанію | ✅ `cdebdb8` (корінь; перший `series/…` епізод — наступний крок) |
| **P6** | `PROJECT_GOAL.md`/`AGENTS.md`/`README.md` фінально описують серійний режим | docs = код | ✅ цей коміт |

Кожна фаза — окремий коміт після `py_compile` + `validate_workflow.py` (4/4) +
`unittest` + `@reviewer` GO.

## 7. Що саме зміниться в коді (карта для TASK_SPEC)

| Файл | Рядки | Зміна |
|---|---|---|
| `tools/workspace.py` | — | NEW: `resolve()`, `Workspace` (`root/series/media dirs/find_input()`) |
| `01_generate_voice.py` | 34–40, 48, 222–231, 467 | шляхи з WS; `expected_scenes()`; необов'язковий `voices.scenes` |
| `02_generate_images.py` | 42–52, 73, 225, 239, 293 | шляхи з WS; `characters_dir` з франшизи |
| `03_comfy_runner.py` | 24–35 | шляхи з WS |
| `03b_lipsync.py` | 21–29 | шляхи з WS |
| `04_assemble.py` | 12–23, 73 | шляхи з WS; ім'я `cartoon.mp4` лишається |
| `05_generate_characters.py` | 40–48, 312–318 | `--series` → біблія + `characters/variants` |
| `run_pipeline.py` | 35–46, arg-парсинг | `--episode` → `ANIM_EPISODE` для дітей |
| `verify_audio.py` | шапка | шляхи з WS |
| `tools/runlog.py` | 22–23 | `LOG_DIR` з WS |
| `tools/series.py` | — | NEW CLI: `new/episode/lint/characters/promote/collect/season/status` |
| `06_season.py` | — | NEW: concat + `season.json` |
| `.gitignore` | кінець | правила з §5 |
| `PROJECT_GOAL.md` | §1, DoD | серійний режим замість «5 сцен / cartoon.mp4» |

## 8. Відкриті ризики (рішення Архітектора, не питання)

1. **Зміна кількості сцен** — найризикованіша: `voices.json.scenes`, `EXPECTED_SCENES`,
   тести. Пом'якшення: legacy-поведінка 5 зберігається, нове поле лише додає.
2. **Шляхи в `meta.json`** — якщо писати абсолютні, перенесення теки ламає `is_fresh`.
   Правило: в `inputs` лише відносні до workspace імена.
3. **Сегментність сезону** — різні fps/роздільність між епізодами. Пом'якшення:
   `season` перевіряє через ffprobe і за потреби перекодовує.
4. **Голос** — `voice_refs/my_voice.wav` відсутній; епізоди не озвучити, доки запис не з'явиться.
   Це блокує P5, не блокує P0–P4.
5. **Дублювання коду vs копіювання репо** — свідомо обрано overlay (одна кодова база),
   а не «окремий репозиторій на епізод»: інакше фікси пайплайна доведеться повторювати N разів.
