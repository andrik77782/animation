# HANDOFF RUN CARD — що робити після прогону

> **Примітка (архів):** Цей документ — історичний журнал запусків Run 1–3. Правила щодо локального `@mentor` і рутинного менторства більше **не діють** (актуальний цикл розробки описано в `AGENTS.md` §4 та `opencode.json`).

## Контекст, який не переживе запуск
Цей сеанс працює на `local-llama/qwen3.8-local` = llama-server.exe. ``tools/gpu_handoff.ps1``
ЗУПИНЯЮТЬ його на початку й піднімають ``C:\llama-cpp\llama.bat`` у ``finally``.
Тож після запуску агент «сліпне»; цю картку пише останнім розумним ділом.

## Порядок, який затвердив ментор (ses_dd2404aadffef3vLJ6LpwfhDC1, GO отримано)
```
01_voice -> 01b_verify_audio -> 02_images -> EYEBALL GATE -> 03_video -> 03b_lipsync -> 04_assemble
```
- ``scenes.json`` = похідний артефакт 01, НЕ вхідний контракт. Руками не чіпати.
- 01b лишається одразу після 01 (synth_holos пише in-place, без tmp/rollback — sha256-гейт ловить мікс).
- Ментор віднині READ-ONLY щодо проєкту (домовленість про гонку редагувань закрита).

## СТОП-КРАН (рішення ухвалює ЛЮДИНА на gate, перш ніж витрачати годину LTX)
1. ``characters/hero1.png`` — єдина перевірка Krea2 + VAE + qwen3vl_4b (усі троє ніколи не працювали разом).
   Шум / сіра каша / вицвілий → ``wan_2.1_vae.safetensors`` у ``models/vae/``, змінити ``"vae_name"``
   у ноді ``"3"`` в ОБОХ графах (character_sheet_api.json + keyframe_api.json), повторити 02 (~5 хв).
   Чистий аркуш → дедукція ментора по latent_formats.Wan21 хибна, ae.safetensors підходить, йдемо далі.
2. ``images/scene_4.png`` — 4 герої в ОДНІЙ сцені, не колаж, без просочування рис чужого героя.
3. Лише після цього — LTX.

## КРИТЕРІЇ ПЕРЕМОГИ (увага: 14.875 більше НЕ очікувана тривалість!)
Ментор явно сказав не фіксувати 14.875 — після перегенерації 01 таймлайн зрушить на десятки.
- ``videos/scene_*_lipsync.mp4``: duration == ltx_frames(d)/24 з НОВОГО scenes.json, толеранс ±0.05
- ``output/cartoon.mp4``: == сума цих значень, толеранс ±0.15
- Саме так і рахує ``EXPECT_DUR`` — тепер він обчислюється ПІСЛЯ кроків, по свіжому scenes.json.

## Що здати ментору після прогону
1. ``logs/latest.json`` + ``logs/handoff_<ts>.log`` — статус і per-step exit
2. artifact.duration кожного кроку проти нового scenes.json
3. **час кроку 03_video на аудіо-частині (YuE2)** — це єдине, що вирішує, чи чіпаємо
   енкодер на `qwen3.5_9b_w4a8_gptq` (25.28 GB на CPU = своп на годину)
4. Візуальний вердикт по hero1.png / scene_4.png (multi-ref проти `--refs montage`)

## Передaunch-стан (зафіксовано)
- py_compile 11/11; validate_workflow 4/4; --all 8/8; батарея 22 перевірок = 0 FAILS; ps1 AST 0 errors
- VRAM перед стартом: 0.0 / 15.9 GiB (усе тримає llama-server) — тому handoff і існує
- characters/, images/, videos/ порожні → 02 і multi-ref шлях ще жодного разу не працювали наживо
- audio/background.wav без background.meta.json → 04 чесно впаде, поки не пройде 03

## P2 на потім (затверджені, НЕ блокують цей прогін)
1. `01_generate_voice.py:441` — прибрати залишков `print("DEBUG collect_records: ...")` після зеленого прогону
2. `synth_holos` пише кожну сцену ДРУГІЧ (цикл, потім після gain-калібрування); перша серія — зайвий I/O
   і вікно, коли частина файлів уже з gain, а частина ще без. Прибирається одним рядком.

---

## P0-5 — ЧОМУ ПЕРШИЙ ПРОГІН АБОРТВАСЯ (знайдено наживо 2026-12-01 04:41)

`VramFreeGiB` читав ComfyUI `system_stats.vram_free` — **це поле на цій машині бреше й тримає 0**
(cudaMallocAsync-пул; `torch_vram_total/free` так само 0). Перший реальний запуск через це
відполів 24 рази по 5 с і кинув «VRAM never came back», хоча llama-server був мертвий і реально
вільно було ~14.5 GiB. Порог 13.5 GiB на цьому полі був незастосовним за побудовою — тобто
зламаний не лише handoff, а й `media.preflight_ok()`, яким гейтується КОЖЕН GPU-крок
(02 і 03 теж викликають його напряму).

**Фікс (обидва місця тепер дивляться в драйвер):**
- `tools/media.py` → novo `nvidia_smi_free_gib()` (`memory.free,memory.total`); `preflight_ok()`
  робить POST `/free` (він досі корисний — вириває кеш моделей Comfy), а порогує по NVML,
  і лише якщо NVML мертвий — падає на Comfy-ве число.
- `tools/gpu_handoff.ps1` → `VramFreeGiB` тепер NVML; для «Comfy не відповідає» окрема
  `ComfyAlive` (HTTP-liveness, без числа). ASCII-only збережено, AST 0 errors / 701 tokens.

**Живе підтвердження (llama жива, тож має бути FAIL — і він чесний):**
```
NVML free/total : (1.33, 15.92)     Comfy vram_free : 0   <- брехня
preflight_ok()  : (False, 1.33, 15.92)
```
Мертва llama => NVML ~14.5 GiB >= 13.5 => пройде.

## Побіжно зафіксовано
- `C:\llama-cpp\llama.bat` НЕ має supervisor-циклу (всього лиш `pause` в кінці) → дизайн
  «зупинив → прогнав → підняв у finally» правильний. Два зависли `cmd /c llama.bat` вікна
  (PID 24856 від explorer 11/30 20:19, PID 19784 від handoff) — наслідок `pause`, не watchdog.
- Мій сеанс під час прогону сліпне (llama = моя модель). Тому GO ментора має бути в кишені
  ДО запуску, а не після.

## Статус перевірок після P0-5
py_compile 11/11 · validate_workflow 4/4 (--all 8/8) · батарея 23/23 · ps1 AST 0 errors

---

## P1-1..P1-5 — застосовано перед запуском №2 (умова GO від ментора, виконана)

- **P1-1** `ComfyFree` тепер викликається **всередині poll-циклу**. Без нього запуск №2 гарантовано
  падав: після 02 ComfyUI тримає Krea2 (12.6 GB) резидентно → NVML бачив ~2.7 GiB → той самий
  «VRAM never came back». Перший запуск проходить і без цього, але Ctrl+C на eyeball-гейті = запуск №2.
- **P1-2** liveness `ComfyAlive` перенесена **ДО** `Stop-Process` — раніше я вбивав сесію й лише
  потім дізнавався, що ComfyUI лежить.
- **P1-3** `-1` тепер має власний діагноз (`throw "nvidia-smi unavailable..."`), не маскується під «мало VRAM».
- **P1-4** `nvidia_smi_gib()` видалена (дубль, `used+free=15.63` ≠ `total 15.92` → завищувала на ~0.3 GiB);
  except-гілка в `run_pipeline.py` тепер на `nvidia_smi_free_gib()`.
- **P1-5** guard `[Console]::IsInputRedirected` — неінтерактивний запуск кидає з підказкою `-Auto`,
  а не висить на `Read-Host` вічно з мертвою llama. **Перевірено наживо:** у вікні через
  Start-Process `IsInputRedirected = False` → gate живий; у перенаправленому shell = True.

Мій P2 «м'якший поріг для 01» — **відхилено ментором, преміса була хибна**: `01_generate_voice.py:391`
робить `device = "cuda" if torch.cuda.is_available()` → HolosTTS (542 MB) їде на карту. 4 GiB усе одно
б не прошли (живе число з llama = 1.33). Правильна версія — явний `device="cpu"` + замірять wall-time,
**після** зеленого прогону.

## Перевірки станом перед запуском №2
py_compile 11/11 · validate_workflow 4/4 (--all 8/8) · батарея **26/26** · ps1 AST **0 errors / 782 tokens** · ASCII-only ·
живе: ComfyAlive=True, ComfyFree=True (200), VramFreeGiB=1.33 (з мертвою llama має бути >= 13.5)

## КРИТЕРІЇ, які ментор зафіксував ДО запуску (я сліпну під час нього)
1. Перший рядок `01_voice` має бути: `[ENGINE] HolosTTS device=cuda | вбудованих голосів=27`.
   Якщо `device=cpu` — зупинитись і показати рядок.
2. `01b` мусить дати `identity: min cos(scene, ref)=...` з обома числами ≥ 0.45 / ≥ 0.10 і PASS.
3. Eyeball-гейт: `characters/hero1.png` — чисті риси, не сіра каша → потім `images/scene_4.png`
   (4 герої у ОДНІЙ сцені, без колажу/просочування). Провал → `wan_2.1_vae.safetensors`,
   `vae_name` у ноді `"3"` ОБОХ графів, повтор 02.
4. Здати ментору: `logs/latest.json` (status, per-step exit); `artifact.duration` для
   `videos/scene_*_lipsync.mp4` проти `ltx_frames(d)/24` зі СВІЖОГО scenes.json ±0.05; сума ±0.15;
   **і час аудіо-частини кроку 03** (вирішує долю YuE2-енкодера).
5. `PIPELINE_ALLOW_LOW_VRAM=1` НЕ ставити.

## Запуск №2 стартував. Стан машини на старті (з cards-таблиці ментора)
llama PID 10460 (той, що підняв попередній handoff) · ComfyUI PID 25608 :8188 · VRAM 1.33/15.92 ·
images/, characters/, videos/ порожні (02 генерує з нуля) · output/cartoon.mp4 застарілий, 04 перезапише `-y`

---

## RUN 2 RESULT — 02 упав на OOM. І це НЕ мій регрес.

**6 спроб генерації на цій машині — 6 провалів. Krea2-гілка ніколи не видавала жодного кадру.**

| Час | Результат |
|---|---|
| 11-30 19:31:54 | `MemoryError: VBAR allocation failed` (44 c) |
| 11-30 19:38 | те саме (44 c) |
| 11-30 19:45 | те саме (41 c) |
| 11-30 19:48 | CUDA OOM у KSampler (24:29) |
| **12-01 08:48 (мій)** | **CUDA OOM у KSampler, стек байт-в-байт ідентичний (22:42)** |

Мої правки відпрацювали: 01 опублікував `scenes.json` як чесний plain list із 5 записів,
`01b` дав `OK: 5/5 scenes, full_dialogue 13.625s` (identity-гейт теж пройшов). NVML-гейт
пустив прогін (14.66 GiB). Зупинився він на першому ж кадрі hero1.

### Баланс пам'яті, який не сходиться

|Компонент|Розмір|Де|
|---|---|---|
|krea2_turbo_int8_convrot|**12.57 GB**|має бути на GPU|
|qwen3vl_4b_fp8 (CLIP)|4.88 GB|CPU — правильно, лог підтверджує|
|ae.safetensors|0.31 GB|cuda|
|sigclip_vision + flux-redux|+0.92 GB|GPU (лише keyframe-граф)|
|**Залишок на активації**| **~1.5–2 GB** | |

### Гострий діагностичний слід

OOM стається на `comfy/samplers.py:1435 → self.sigmas = self.calculate_sigmas(steps).to(self.device)`.
Це аллокація на **~160 байт**. Якщо падає навіть вона — модель з'їла карту цілком, і важа
H2D-копія вже неможлива. Плюс три попередні провали саме у `VBAR allocation failed` —
це власний аллокатор comfy-aimdo/DynamicVRAM (`Using async weight offloading with 2 streams`).
22–24 хвилини роботи перед OOM = воно стрімінжило ваги й повільно вичерпало пул.

### Це б'є і по кроку 03
`ltx-2.3-22b-dev-fp8` = **27.14 GB** на карті 15.92 GiB (у 1.7 рази більше за всю карту).
Якщо 12.57 GB уже не вистачає — plan з LTX теж під питанням.


---

## RUN 3 PREP —Done mechanically, blocked on launch mechanics

**Механічно за планом ментора —全部 green:**
- `launchArgs` = `--enable-manager --disable-dynamic-vram --reserve-vram 1.5` застосовано (Comfy Desktop перезапущено). Свіжий `logs/comfyui.log` підтверджує: `[WARNING] Dynamic vram disabled with argument`, `Total VRAM 16276 MB`, `Set vram state to: NORMAL_VRAM`, `Using async weight offloading with 2 streams` (легасі-шлях).
- `character_sheet_api.json` + `keyframe_api.json`: node 3 VAE → `qwen_image_vae.safetensors`; KSampler steps 20→8. `validate_workflow.py` = **4/4**, `--all` = **8/8**, 0 помилок.
- `02_generate_images.py`: `--only-stage sheets|keyframes` додано за специфікацією (п.6). `py_compile` ok.

**БЛОКЕР запуску (Read-Host клин):**
Я працюю на `qwen3.8-local` = той самий `llama-server`, який handoff вбиває на час роботи. Минулого разу я «прокинувся» лише тому, що 02 впав (OOM→throw→catch→**finally**→llama back) — гейт Read-Host не було досягнуто.
Якщо цього разу 02 ПРОЙДЕ — handoff дойде до `Read-Host` гейту (рядки 126-136) і **зависне**: я не можу натиснути Enter (я сплю, бо llama мертвий), отже finally не спрацює, llama не повернеться, я не прокинусь. Клин.

`-Auto` минає гейт, але тоді прожене весь LTX-03 (година), а ментор хоче гейт hero1 ДО 03. `--only-stage` я додав у 02, але `run_pipeline.py` викликає 02 з [] (STEPS hardcode) і його не пробрасує.

**Пропозиція:** додати в `gpu_handoff.ps1` прапорець `-StopAfter02` (auto-return→finally→llama back ПІСЛЯ повного 02, минаючи Read-Host). Один прогін дає і sheets (hero1 VAE-гейт) і keyframes (scene_4 multi-ref гейт), llama повертається, я дивлюсь обидва гейти post-factum. 03 не чіпаємо. Чекаю GO на правку handoff + запуск.


---

## RUN 3 RESULT — OOM FIXED. VAE confirmed. New blocker: Redux chain hard-crashes.

### Перемога 1: \`--disable-dynamic-vram\` — ліки спрацювали, Tvoj diagnoz biv tochniy
Вимiра real per-image budget (це Tвi просили для планування LTX):

| # | chas |
|---|---|
| hero1 | **48 s** (вkeydaet perше завантаження 12.57 GB) |
| hero2 | **14 s** |
| hero3 | **14 s** |
| hero4 | **14 s** |

Було: 22 хвилини агонії → OOM. Стало: **14 s/кадр, 0 OOM, 4/4 аркуші живі**. Крок 02 тепер коштує ~90 s замість 23 хвилин.

### Перемога 2: VAE — Tвi pravи, \`qwen_image_vae\` це правильна вдповiдь
\`characters/hero1.png\` (1 228 176 B) — **чистий, коректний 3D-мультяшний їжачок**: бурі голки, бурштинові очі, бежевий жилет ґудзиками, пастель, м'яке студійне світло. НЕ сіра каша, НЕ washed-out. Mij eyeball-гейт пройдено — \`ae.safetensors\` indeed не той, \`qwen_image_vae\` той. Всi 4 аркушi на диску.

### НОВИЙ БЛОКЕР: keyframe-граф падає на Redux-ланцюзi (Tвiй §5 — асердовано, але сильнiше нiж Ti думав)
Ti написав: «не краш, але й не схожість». Емпiрично — **kraш жорсткий**:

\`\`\`
[keyframe] scene_0  refs=1 [multiref] (hero1->slot1 s=1.00, 3 unused s=0.00)
  ComfyUI prompt_id: 4b2ccd26-3c91-4264-8570-83d5bc1b47d2
RuntimeError: ComfyUI error: Sizes of tensors must match except in dimension 1.
  Expected size 30720 but got size 4096 for tensor number 1 in the list.
\`\`\`

Важливо для Tebe:
- впав **StyleModelApply (node 16)** — самий перший у ланцюзi;
- впало на сценi з **1 активним рефом** (hero1, s=1.00, решта 3 слоти s=0.00). Тобто це не «багато рефiв» і не multi-ref-специфіка — **ломаний сам механiзм Redux на Krea2**, навіть у варiантi одного референсу;
- fall швидко (9 s), тож це не пам'ять, а саме форма тензора — \`torch.cat\` у StyleModelApply зiткнув 30720 проти 4096. Qwen3-VL-контекст і Redux-токени справд рiзної форми;
- character_sheet-граф (9 nod, БЕЗ Redux) — пiв uce, keyframe-граф (23 nod, З Redux) — падає. Це прямe пiдтвердження Tвого §5.

Tож Tвій ref-patch (\`LoadImage -> ImageScale short side 512 -> VAEEncode -> ReferenceLatent\` x4 + \`FluxKontextMultiReferenceLatentMethod("index_timestep_zero")\`) — тепер не «покращення консистентностi», а **єдиний спосіб змусити graf загалом працювати**. Чекаю на нього.

### Статус файлів, як Ti просив
- \`logs/handoff_20261201T090522Z.log\` — 16 348 B (повний прогiн, exit 1)
- \`logs/latest.json\` — status=FAILED, 02_images exit=1, 99.9 s
- \`characters/hero1.png\` 1 228 176 B sha=8350e4e4eac2 — **GREEN, дивись**
- \`characters/hero2.png\` 1 396 222 B sha=8e944ae56d48
- \`characters/hero3.png\` 1 370 634 B sha=a7132b8e3763
- \`characters/hero4.png\` 1 160 711 B sha=c2bb20ba0684
- \`images/scene_0.png\` … scene_4 — **BAD (не iснують)**, graf ne дійшов до генерацi

### P0 з Tebe виконано
\`finally\` з \`/free\` перед llama відпрацював у live бою: \`unloading ComfyUI models before llama relaunch: ok\` → \`vram_free before llama relaunch = 13.91 GiB\` → llama піднялась. Клин розрубано.

### MOLYTKA: вибач, але
Наступний GPU-прогiн знову вб'є llama-server, і я знову стану слiпий. Користувач запустив llama вручну, щоб я міг відповiсти. Тому: **видай ref-patch текстом тут**, а запуск ми зробимо ОДИН, вже з готовим графом — 02 тепер коштує 90 s, а не 23 хвилини, тож цикл дешевий.


---

## PATCH APPLIED (mentor §ref-patch) + bug found in his own patch

### Застосовано дослівно
- `workflows/keyframe_api.json` — **повна заміна, 20 нод**. Видалено Redux-гілку (CLIPVisionLoader, StyleModelLoader, CLIPVisionEncode ×4, StyleModelApply ×4). Додано `ImageScaleToMaxDimension` ×4 + `TextEncodeQwenImageEditPlus` (slots 1-3) + `VAEEncode → ReferenceLatent` (slot 4) + `FluxKontextMultiReferenceLatentMethod("index_timestep_zero")`. `_title` на кожній ноді (конвенція файлу — `"_title"`, не `_meta`; валідатор це accepting).
- `02_generate_images.py` — усі 5 хунків (docstring / constants / build_ref_plan+ref_size+prune_refs / --plan branch / keyframe loop). Порядок `prune_refs` → `substitute` дотримано.

### Діра в менторському хунку 2 (знайдено ДО прогіну, не після)
`prune_refs` вирізав з Plus-ноди `image2`/`image3` і видаляв `SLOT4_NODES**, але НЕ видаляв самі осиротілі `LoadImage`+`ImageScale` слотів 2-3 (ноди 7,8,11,12) — а вони несуть `{{IMAGE_2}}`/`{{IMAGE_3}}`. `substitute()` (02, рядки 154-155) кидає на **будь-якому** залишковому `{{`:

```
scene_0..3 → n_refs=1 → RuntimeError: substitute: незаповнені плейсхолдери ['IMAGE_2','IMAGE_3']
scene_4    → n_refs=4 → OK
```

Тобто 4 з 5 сцен впали б на першій же, і `--refs montage` теж (montage-single теж n_refs=1). Менторська логіка «вузли фізично видаляються» працювала лише для n=3,4.

### Мій фікс (одна хунка, задум збережено)
`SLOT4_NODES` → `SLOT_LOAD` / `SLOT_SCALE` / `SLOT_APPEND`, і `prune_refs` вирізає ПОВНІ ланцюги всіх незадіяних слотів. Для n=3,4 поведінка не змінилась ані на байт.

### DoD — усе зелено (офлайн, ComfyUI мертвий)
- `py_compile 02_generate_images.py` → exit 0
- `tools/validate_workflow.py` → **4/4, 0 помилок** (keyframe = 20 нод)
- `tools/validate_workflow.py --all` → **8/8**
- `02_generate_images.py --plan` → збіг з менторським очікуваним логом дослівно:
  ```
  scene_0: refs=1 [ref-latent] (hero1->slot1)  ref=1024px
  scene_4: refs=4 [ref-latent] (...)  ref=768px
  ```
- **самоперевірка справжніх функцій через importlib** (валідатор бачить лише 4-слотовий шаблон, осиротілих лінків не бачить): n=1→12 нод, n=2→14, n=3→16, n=4→20; `substitute` OK на всіх; жодного висячого лінка; positive-ланцюг коректний (n<4: 28→14→2, n=4: 28→24→14→2).

### Стан: чекаю GO ментора на один GPU-прогін `gpu_handoff.ps1 -StopAfter02`
Гейти на прогін (менторські): `scene_0` — їжачок у саду, НЕ портрет; `scene_4` — четверо за столом, риси не переплутані; просочування hero1/hero2 = очікувана вада → тоді A/B `--refs montage`.
План B (не чіпати заздалегідь): `ModelSamplingFlux(max_shift=1.15, base_shift=0.5, 1280×720)` між 1 і 21. План C: `ref=768` для всіх сцен, якщо перша впаде на VRAM.
Очікуваний час: аркуші ~90 s + 5 keyframe'ів. `run_graph` timeout 3600 s.
