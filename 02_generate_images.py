"""
02_generate_images.py — Character Consistency & Keyframes (крок 2 пайплайну).

Читає promts.txt (герої + стилістичний суфікс + описи сцен) та scenes.json.
Все йде ТІЛЬКИ через ComfyUI API (єдине керування VRAM, строго послідовно):

  1) characters/{hero}.png  — референсні аркуші героїв (graph: character_sheet_api.json)
  2) images/scene_{id}.png  — стартові keyframe для I2V (graph: keyframe_api.json)

Як працює character consistency на кроці 2 (рішення техліда, v2 після run 4):
  Krea2 споживає НЕ Redux-токени (StyleModelApply на ній падає: 30720 vs 4096),
  а нативні reference-латентні (comfy/model_base.py: class Krea2.extra_conds).
  Plus-нода (TextEncodeQwenImageEditPlus) ПРИБРАНА: вона хардкодить шаблон
  Qwen-Image-Edit і тягне семантику «змінює вхід», що дало patchwork на run 4.
  Текст іде через звичайний CLIPTextEncode з рідним KREA2_TEMPLATE, кожен реф —
  власний ланцюг ImageScale -> VAEEncode -> ReferenceLatent (слот 4 на REF_SIZE_SLOT4).
  FluxKontextMultiReferenceLatentMethod("index_timestep_zero") ОБОВ'ЯЗКОВИЙ:
  у Krea2 default_ref_method = None, без нього рефи мовчки ігноруються.
  Слоти не мають strength, тому prune_refs ФІЗИЧНО видаляє незадіяні вузли
  (і n_refs == 0 теж — діагностичний контроль diag_no_ref без рефів).
  АВАРІЙНИЙ ШЛЯХ (--refs montage): квадратний PIL-монтаж в один слот.

Свіжість: кожен аркуш і keyframe має sidecar <stem>.meta.json (tools/artifacts.py);
без --force файл перегенеровується, якщо зліпок входів не збігся, а не тоді, коли
його просто немає.

--diag — окремий діагностичний прогін (diag_no_ref); у звичайному прогоні він не
викликається.

Без заглушок: ComfyUI має бути онлайн, інакше — помилка.
"""
import json
import math
import os
import re
import sys
from pathlib import Path

import requests
from PIL import Image

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
import artifacts  # noqa: E402  — sidecar-метаданi свiжостi
import media  # noqa: E402  — спільний preflight VRAM
import workspace as wsmod  # noqa: E402
from comfy import die, substitute, upload_file, gate_validate, run_workflow  # noqa: E402  — спільний клієнт ComfyUI

WS = wsmod.resolve()
IMAGES_DIR = WS.images_dir
CHARACTERS_DIR = WS.characters_dir
WORKFLOWS_DIR = WS.workflows_dir
SCENES_JSON = WS.scenes_json
PROMTS_TXT = WS.promts

COMFYUI = media.COMFYUI_URL
SHEET_GRAPH = WORKFLOWS_DIR / "character_sheet_api.json"
KEYFRAME_GRAPH = WORKFLOWS_DIR / "keyframe_api.json"
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")

MAX_REFS = 4
REF_METHOD_NODE = "28"
POSITIVE_NODE = "14"
# Ланцюг слота: LoadImage -> ImageScaleToMaxDimension -> (VAEEncode -> ReferenceLatent).
# ReferenceLatent НЕ має strength, тому незадіяний слот треба вирізати РАЗОМ з ланцюгом:
# інакше substitute() падає на {{IMAGE_n}}, а живий зайвий слот дублює героя в увазі.
SLOT_CHAINS = {
    1: ("6", "10", "30", "40"),
    2: ("7", "11", "31", "41"),
    3: ("8", "12", "32", "42"),
    4: ("9", "13", "33", "43"),
}
REF_SIZE_SLOT4 = 512     # 3x4096 (слоти 1-3) + 1024 = 13312 ref-токенів на scene_4
FRAMING = "cinematic wide shot, full body visible, "
COMPOSITE_DIR = CHARACTERS_DIR / "_composite"


def parse_prompts():
    """promts.txt -> (style_suffix, {hero: desc}, {scene_key: ([heroes], prompt)})."""
    if not PROMTS_TXT.exists():
        die(f"{PROMTS_TXT} not found.")
    style, heroes, scenes = "", {}, {}
    for line in PROMTS_TXT.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("==="):
            continue
        if line.startswith(","):
            if not style:
                style = line.split("--ar")[0].rstrip()
            continue
        if line.startswith("[") and "]" in line:
            key = line[1 : line.index("]")].strip()
            body = line[line.index("]") + 1 :].strip()
            if not key.startswith("scene"):
                if key.startswith("motion"):
                    continue
                heroes[key] = body.lstrip(": |-")
                continue
            hero_keys, prompt = [], body
            for part in body.split("|"):
                p = part.strip()
                if p.lower().startswith("heroes:"):
                    hero_keys = p.split(":", 1)[1].replace(",", " ").split()
                elif p.lower().startswith("prompt:"):
                    prompt = p.split(":", 1)[1].strip()
            scenes[key] = (hero_keys, prompt)
    if not style or not heroes or not scenes:
        die("promts.txt must define a comma-style line, [heroN] and [scene_N] entries.")
    return style, heroes, scenes


# ── розгортання heroN у тексті: ОДИН прохід, alternation, без «Picture N» ───────────
def hero_token_re(heroes: dict) -> re.Pattern:
    longest_first = sorted(heroes, key=len, reverse=True)
    return re.compile(r"\b(" + "|".join(re.escape(h) for h in longest_first) + r")\b")


def expand_hero_tokens(prompt: str, heroes: dict) -> str:
    """heroN -> повний опис з таблиці героїв, одним проходом regex.

    Текстовий енкодер у нашому графі звичайний CLIPTextEncode — він НЕ приймає
    зображення як токени, тому «Picture 1» було б сліпим текстом (або модель
    намалювала б буквальну рамку з картинкою). Прив'язка героя тримається
    порядком слотів у графі, а в тексті лишається чистий опис.
    """
    return hero_token_re(heroes).sub(lambda m: heroes[m.group(1)].strip().rstrip("."), prompt)


def compose_reference_sheet(paths: list, out_path: Path) -> Path:
    """Аварійний шлях (--refs montage): кілька аркушів -> ОДИН квадратний монтаж.

    Квадратний, бо CLIPVisionEncode кроїть center; горизонтальна смуга 4x512
    заливила б лише середину і вбила б героїв з країв. 1 герой -> файл як є.
    """
    paths = [Path(p) for p in paths if Path(p).exists()]
    if not paths:
        raise RuntimeError("compose_reference_sheet: порожній список референсів")
    if len(paths) == 1:
        return paths[0]
    side = math.ceil(math.sqrt(len(paths)))
    cell = 512
    canvas = Image.new("RGB", (side * cell, side * cell), (255, 255, 255))
    for i, p in enumerate(paths):
        im = Image.open(p).convert("RGB")
        im.thumbnail((cell, cell), Image.LANCZOS)
        x = (i % side) * cell + (cell - im.width) // 2
        y = (i // side) * cell + (cell - im.height) // 2
        canvas.paste(im, (x, y))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def media_preflight():
    ok, free, total = media.preflight_ok(COMFYUI)
    if not ok:
        die(f"VRAM {free:.1f}/{total:.1f} GiB — замало (потрібно >= {media.MIN_FREE_GIB}). "
            f"/free вже викликано; пам'ять тримає чужий процес (llama-server). Зупини його і повтори "
            f"(або PIPELINE_ALLOW_LOW_VRAM=1).")
    print(f"  [preflight] VRAM вільно {free:.1f}/{total:.1f} GiB — OK")


def diag_no_ref():
    """ЄДИНА мета: відділити 'рефи' від 'роздільність 1280x720'.

    Той самий чистий граф, що дав зелені аркуші (plain CLIPTextEncode, без рефів),
    але ціль 16:9. character_sheet_api.json на диску НЕ змінюється — розмір
    латента підставляється в пам'яті. Друга копія не потрібна.
    """
    out = IMAGES_DIR / "_diag" / "no_ref_720.png"
    if out.exists():
        print(f"  [skip] {out.name} — існує (видали, щоб перерахувати)")
        return
    style, heroes, scene_prompts = parse_prompts()
    _, prompt = scene_prompts["scene_0"]
    g = json.loads(json.dumps(json.load(open(SHEET_GRAPH, encoding="utf-8"))))
    g["6"]["inputs"].update({"width": 1280, "height": 720})
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"  [diag] {out.name}  без рефів, 1280x720, seed=42")
    run_graph(substitute(g, {"PROMPT": FRAMING + expand_hero_tokens(prompt, heroes) + style,
                             "SEED": 42, "PREFIX": "diag_no_ref"}), str(out))


def run_graph(graph: dict, expect: str):
    out = Path(expect)
    out.parent.mkdir(parents=True, exist_ok=True)
    files = run_workflow(graph, out.parent, out.stem, exts=IMAGE_EXTS)
    images = [f for f in files if f.suffix.lower() in IMAGE_EXTS]
    if not images:
        # нічого не знайшли -> зайві файли з ComfyUI не повинні залишатися сиротами
        for f in files:
            try:
                f.unlink()
            except OSError:
                pass
        raise RuntimeError("Workflow finished but no image output found.")
    for extra in files:
        if extra != images[0]:
            try:
                extra.unlink()
            except OSError:
                pass
    os.replace(str(images[0]), out)
    print(f"  -> {out.name}")


def generate_and_record(graph: dict, out: Path, inputs: dict) -> None:
    """Єдина точка: згенерувати файл і одразу записати sidecar свіжості."""
    run_graph(graph, str(out))
    artifacts.write_meta(out, inputs)


def resolve_slots(hero_keys: list, heroes: dict, on_disk: set, scene_label: str):
    """Жорстка валідація героїв сцени -> list[str]: hero keys у порядку сцени, fatal на будь-якій нестачі.

    Тихо кинути героя = порушити контракт promts.txt, тому тут немає warn-шляху.
    """
    if not hero_keys:
        die(f"{scene_label}: у promts.txt немає жодного героя — граф не знає кого малювати")
    if len(hero_keys) > MAX_REFS:
        die(f"{scene_label}: героїв {len(hero_keys)} ({hero_keys}), а MAX_REFS={MAX_REFS}. "
            f"Тихе обрізання порушило б композицію — виправ promts.txt, не чіпай кодом.")
    for h in hero_keys:
        if h not in heroes:
            die(f"{scene_label}: герой {h!r} не описаний у таблиці героїв promts.txt (одруківка?)")
        if h not in on_disk:
            die(f"{scene_label}: немає аркуша {CHARACTERS_DIR / (h + '.png')} — фаза 02a його не створила")
    return list(hero_keys)


def build_ref_plan(slots: list, uploaded: dict, mode: str, scene_label: str, dry: bool = False):
    """(mapping, log_line, n_refs) — ЄДИНЕ місце, де вирішується хто в який слот.

    Лог дзеркалить реальність: у montage всі герої фізично лежать в ОДНОму файлі,
    тому й пишемо про один слот. Порядок слотів = порядок героїв у promts.txt.
    """
    sid = scene_label.split("_")[-1]

    if mode == "montage" and len(slots) > 1:
        name = f"ref_scene_{sid}.png" if dry else upload_file(
            compose_reference_sheet([CHARACTERS_DIR / f"{h}.png" for h in slots],
                                    COMPOSITE_DIR / f"ref_scene_{sid}.png"))
        return {"IMAGE_1": name}, f"refs=1 [montage] slot1=montage({'+'.join(slots)})", 1

    mapping, parts = {}, []
    for i, hero in enumerate(slots, 1):
        mapping[f"IMAGE_{i}"] = f"{hero}.png" if dry else uploaded[hero]
        parts.append(f"{hero}->slot{i}")
    tag = "[montage-single]" if mode == "montage" else "[ref-latent]"
    return mapping, f"refs={len(slots)} {tag} ({', '.join(parts)})", len(slots)


def prune_refs(graph: dict, n_refs: int) -> dict:
    """Вирізає незадіяні ref-слоти й переводить метод на останній живий реф.

    n_refs == 0 -> граф без рефів (діагностичний контроль і plan-D):
    positive стає просто POSITIVE_NODE, нода методу зникає.
    """
    if not 0 <= n_refs <= MAX_REFS:
        raise RuntimeError(f"prune_refs: n_refs={n_refs} поза 0..{MAX_REFS}")

    for slot in range(n_refs + 1, MAX_REFS + 1):
        for nid in SLOT_CHAINS[slot]:
            if graph.pop(nid, None) is None:
                raise RuntimeError(f"prune_refs: у графі немає вузла {nid} (слот {slot})")

    if n_refs == 0:
        if graph.pop(REF_METHOD_NODE, None) is None:
            raise RuntimeError(f"prune_refs: у графі немає вузла {REF_METHOD_NODE}")
        graph["21"]["inputs"]["positive"] = [POSITIVE_NODE, 0]
    else:
        graph[REF_METHOD_NODE]["inputs"]["conditioning"] = [SLOT_CHAINS[n_refs][3], 0]
    return graph


def sheet_inputs(hero: str, desc: str, style: str) -> dict:
    return {
        "kind": "character_sheet",
        "hero": hero,
        "prompt": desc + style,
        "graph_sha256": artifacts.sha256_file(SHEET_GRAPH),
        "seed": 42,
    }


def keyframe_inputs(sid: int, slots: list, prompt_full: str, n_refs: int, mode: str) -> dict:
    return {
        "kind": "keyframe",
        "scene": sid,
        "prompt": prompt_full,
        "graph_sha256": artifacts.sha256_file(KEYFRAME_GRAPH),
        "seed": 42 + sid,
        "mode": mode,
        "n_refs": n_refs,
        "refs": [{"hero": h, "sha256": artifacts.sha256_file(CHARACTERS_DIR / f"{h}.png")} for h in slots],
        "ref_size_4": REF_SIZE_SLOT4 if n_refs == MAX_REFS else None,
    }


def ref_count(slots: list, mode: str) -> int:
    return 1 if mode == "montage" and len(slots) > 1 else len(slots)


def arg_value(argv: list, flag: str):
    """Значення прапорця; прапорець без значення = помилка, а не IndexError."""
    if flag not in argv:
        return None
    i = argv.index(flag)
    if i + 1 >= len(argv):
        die(f"{flag} потребує значення")
    return argv[i + 1]


def main():
    argv = sys.argv[1:]
    force = "--force" in argv
    plan = "--plan" in argv
    diag = "--diag" in argv
    mode = arg_value(argv, "--refs") or "multiref"
    if mode not in ("multiref", "montage"):
        die(f"--refs буває multiref|montage, а не {mode!r}")

    only = arg_value(argv, "--only-stage")
    if only is not None and only not in ("sheets", "keyframes"):
        die(f"--only-stage буває sheets|keyframes, а не {only!r}")

    if not SCENES_JSON.exists():
        die(f"{SCENES_JSON} not found. Run 01_generate_voice.py first.")
    scenes = json.load(open(SCENES_JSON, encoding="utf-8"))
    if not isinstance(scenes, list):    # контракт — plain list (див. verify_audio)
        print(f"ERROR: {SCENES_JSON.name}: корiнь муси бути list, а тут {type(scenes).__name__} "
              f"— перегенеруй через 01_generate_voice.py")
        sys.exit(1)
    style, heroes, scene_prompts = parse_prompts()

    if plan:
        print(f"[plan] mode={mode}  героїв={len(heroes)}  сцен={len(scenes)}")
        for s in scenes:
            entry = scene_prompts.get(f"scene_{s['id']}")
            if not entry:
                die(f"promts.txt: немає запису [scene_{s['id']}]")
            hk, prompt = entry
            if not hk:
                die(f"[scene_{s['id']}] без героїв")
            for h in hk:
                if h not in heroes:
                    die(f"[scene_{s['id']}]: герой {h!r} не описаний у promts.txt")
            _, logline, n_refs = build_ref_plan(hk, {h: f"{h}.png" for h in heroes}, mode, f"scene_{s['id']}", dry=True)
            tail = f"  slot4={REF_SIZE_SLOT4}px" if n_refs == MAX_REFS else ""
            print(f"  scene_{s['id']}: {logline}{tail}")
        return

    try:
        requests.get(f"{COMFYUI}/system_stats", timeout=5).raise_for_status()
    except Exception as e:
        die(f"ComfyUI offline at {COMFYUI} ({e}) — без заглушок.")

    media_preflight()
    for g in (SHEET_GRAPH, KEYFRAME_GRAPH):
        gate_validate(g)

    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    CHARACTERS_DIR.mkdir(parents=True, exist_ok=True)

    if diag:
        diag_no_ref()

    sheets = {}
    for hero in sorted(heroes):
        sheets[hero] = CHARACTERS_DIR / f"{hero}.png"

    if only in (None, "sheets"):
        print(f"\n[02a] Character sheets ({len(heroes)})  refs-mode={mode}")
        for hero, desc in sorted(heroes.items()):
            out = sheets[hero]
            inputs = sheet_inputs(hero, desc, style)
            if out.exists() and not force:
                if artifacts.is_fresh(out, inputs):
                    print(f"  [skip] {out.name} — існує, входи не змінилися")
                    continue
                print(f"  [stale] {out.name} — входи змінилися, перегенеровую")
            print(f"  [sheet] {hero}  seed=42  prompt={desc + style}")
            graph = substitute(
                json.load(open(SHEET_GRAPH, encoding="utf-8")),
                {"PROMPT": desc + style, "SEED": 42, "PREFIX": "sheet"},
            )
            generate_and_record(graph, out, inputs)

    if only in (None, "keyframes"):
        print(f"\n[02b] Keyframes ({len(scenes)})")
        uploaded = {}
        on_disk = {h for h, p in sheets.items() if p.exists()}
        for s in scenes:
            sid = s["id"]
            out = IMAGES_DIR / f"scene_{sid}.png"
            entry = scene_prompts.get(f"scene_{sid}")
            if not entry:
                die(f"promts.txt: немає запису [scene_{sid}]")
            hero_keys, prompt = entry
            slots = resolve_slots(hero_keys, heroes, on_disk, f"scene_{sid}")
            n_refs = ref_count(slots, mode)
            prompt_full = FRAMING + expand_hero_tokens(prompt, heroes) + style
            inputs = keyframe_inputs(sid, slots, prompt_full, n_refs, mode)
            if out.exists() and not force:
                if artifacts.is_fresh(out, inputs):
                    print(f"  [skip] {out.name} — існує, входи не змінилися")
                    continue
                print(f"  [stale] {out.name} — входи змінилися, перегенеровую")
            # montage з >1 героя сам вантажить composite — окремо аплоадити героїв не треба
            if not (mode == "montage" and len(slots) > 1):
                for h in slots:
                    if h not in uploaded:
                        uploaded[h] = upload_file(sheets[h])
            mapping, logline, planned = build_ref_plan(slots, uploaded, mode, f"scene_{sid}")
            if planned != n_refs:
                die(f"scene_{sid}: build_ref_plan дав n_refs={planned}, ref_count дав {n_refs}")
            tail = f"  slot4={REF_SIZE_SLOT4}px" if n_refs == MAX_REFS else ""
            print(f"  [keyframe] scene_{sid}  {logline}{tail}")
            mapping.update({"PROMPT": prompt_full,
                            "REF_SIZE_4": REF_SIZE_SLOT4,
                            "SEED": 42 + sid, "PREFIX": "keyframe"})
            graph = prune_refs(json.load(open(KEYFRAME_GRAPH, encoding="utf-8")), n_refs)
            generate_and_record(substitute(graph, mapping), out, inputs)

    if only != "sheets":
        missing = [s["id"] for s in scenes if not (IMAGES_DIR / f"scene_{s['id']}.png").exists()]
        if missing:
            die(f"missing keyframes for scenes {missing}")
        print(f"\n[02] DONE: {len(heroes)} sheets + {len(scenes)} keyframes -> далі 03_comfy_runner.py")


if __name__ == "__main__":
    main()
