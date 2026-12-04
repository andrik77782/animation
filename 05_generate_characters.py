# -*- coding: utf-8 -*-
"""
05_generate_characters.py — варіанти зовнішності героїв з чернетка.txt (C1).

Окремий модуль: НЕ є частиною run_pipeline.py (01 -> 02 -> 03 -> 03b -> 04) і не
чепает кроки 01-04. Читає `чернетка.txt`, знаходить 4 героїв, генерує для кожного
>=10 варіантів зовнішності через наявний workflows/character_sheet_api.json
(Krea2 Turbo, 1024x1024, 8 steps). Кожен варіант — окремий PNG + sidecar meta;
на героя — contact sheet 5x2; загальний index.json.

Приклад запуску:
    python 05_generate_characters.py --plan
    python 05_generate_characters.py                 # 10 варіантів на героя, skip fresh
    python 05_generate_characters.py --variants 12 --force
    python 05_generate_characters.py --only georgie,elly
    python 05_generate_characters.py --draft чернетка.txt --out characters/variants
    python 05_generate_characters.py --series chunky-friends   # out = series/<slug>/characters/variants

--plan — ПОВНІСТЮ офлайновий: парсить чернетка.txt і друкувати героїв/варіанти/
шляхи, жодного запиту до ComfyUI (ані /system_stats, ані validate_workflow).

Генерація — строго послідовна, без потоків (RTX 5070 Ti: ltx/Krea2 їсть майже всю
VRAM, тому між варіантами нічого не вивантажуємо). Свіжість — через sidecar
tools/artifacts.py, як у решти пайплайну.

Формат чернетка.txt (реальний, не вигадуємо): англійський промт стоїть на ТОМУ САМОМУ
рядку, що й «Фішка:», і приклеєний до українського тексту без пробілу (після крапки).
Секція ролей («• Монстр-трак ...» без слова «Герой») — ігнорується.
"""
import argparse
import json
import math
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
import artifacts  # noqa: E402  — sidecar-метаданi свiжостi
import media  # noqa: E402  — COMFYUI_URL + спiльнi вимiрювання
from comfy import comfy_up, die, gate_validate, load_graph, run_workflow, substitute  # noqa: E402

GRAPH = ROOT / "workflows" / "character_sheet_api.json"
DEFAULT_DRAFT = ROOT / "чернетка.txt"
DEFAULT_OUT = ROOT / "characters" / "variants"
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")

AR_RE = re.compile(r"\s*--ar\s+\S+")
CYRILLIC_RE = re.compile(r"[А-Яа-яІіЇїЄєҐґ]")
# Рядок героя: нумерацiя, українська назва, англiйська назва в дужках, iм'я пiсля «Ім'я:».
HERO_RE = re.compile(r"^•\s*Герой\s*(\d+):\s*(.+?)\s*\((.+?)\)\.\s*Ім'я:\s*(.+)$")
FEATURE_PREFIX = "Фішка:"
# Роздiлювач iменi: «Жоржик — Georgie» / «Foo-Bar».
NAME_DASH_RE = re.compile(r"[—–-]")
# Маркери, якi означають «стиль у промтi вже є» — тодi глобальний стиль НЕ дублюємо.
STYLE_MARKERS = ("cute hybrid animal-vehicle character", "3D cartoon style")
LEAD_PUNCT = " .,;:—-"

# Рiвно 10 базових варiантiв: slug -> directive. Усi зберiгають iдентичнiсть героя
# (вид/технiка/кольори), мiняють лиш форму/фактуру/акценти.
VARIANTS = [
    ("classic", "front three-quarter view, classic proportions, clean studio presentation"),
    ("chunky", "front three-quarter view, extra chunky toy-like proportions, shorter and wider stance"),
    ("sleek", "front three-quarter view, slightly taller and sleeker proportions, sporty stance"),
    ("matte", "front three-quarter view, soft matte paint finish, subtle surface texture"),
    ("glossy", "front three-quarter view, high-gloss candy paint, bright clean reflections"),
    ("two_tone", "front three-quarter view, two-tone paint with a contrasting accent stripe"),
    ("chrome", "front three-quarter view, extra chrome and brass details, premium toy look"),
    ("pastel", "front three-quarter view, softer pastel version of the same colors, gentle lighting"),
    ("bold", "front three-quarter view, bolder saturated version of the same colors, strong contrast"),
    ("portrait", "close-up portrait of the face and windshield, big expressive eyes, detailed front grille"),
]

# Contact sheet: 5 колонок x 2 рядки (для 10 варiантiв), клiтинка 512px.
SHEET_COLS = 5
SHEET_MIN_ROWS = 2
CELL_PX = 512


def clean_ws(text: str) -> str:
    """Схлопнути послiдовностi прогалин та обрiзати краї тексту."""
    return re.sub(r"\s{2,}", " ", (text or "")).strip()


def strip_ar(text: str) -> str:
    return clean_ws(AR_RE.sub("", text or ""))


def slugify(name: str, index: int) -> str:
    """'Жоржик — Georgie' -> 'georgie'; нема латиницi -> 'hero{N}'."""
    tail = NAME_DASH_RE.split(name)[-1]
    slug = re.sub(r"[^a-z0-9_]+", "", tail.lower())
    return slug or f"hero{index}"


def split_feature_prompt(text: str, style: str) -> tuple:
    """Рядок «Фішка: <українською>.<English prompt>» -> (feature, prompt).

    Англiйський промт приклеєний до українського тексту без пробiлу, тому шукати
    треба ОСТАННЮ кириличну лiтеру (вона ж остання лiтера українського слова):
    все пiсля неї — промт, усе до неї РАЗОМ З НЕЮ — feature (без неї слово
    «кабiни» губить «i»). Якщо кирилицi немає або промт вийшов коротшим за
    40 символiв — цiлий текст вважаємо промтом.
    """
    m = CYRILLIC_RE.search(text[::-1])
    if not m:
        return "", apply_style(strip_ar(text), style)
    pos = len(text) - 1 - m.start()
    feature = clean_ws(re.sub(r"[.,;:—-]+$", "", text[:pos + 1]))
    prompt = strip_ar(text[pos + 1:].strip(LEAD_PUNCT))
    if len(prompt) < 40:
        return "", apply_style(strip_ar(text), style)
    return feature, apply_style(prompt, style)


def apply_style(prompt: str, style: str) -> str:
    """Глобальний стиль дописуємо (через кому) ЛИШЕ якщо в промтi немає маркера стилю."""
    if not style or any(marker in prompt for marker in STYLE_MARKERS):
        return prompt
    return clean_ws(prompt + ", " + style)


def parse_draft(path) -> tuple:
    """чернетка.txt -> (style, [characters]). ЧИСТА функцiя: без мережi i GPU."""
    path = Path(path)
    if not path.exists():
        die(f"{path} не знайдено")
    lines = path.read_text(encoding="utf-8-sig").splitlines()

    style = ""
    characters = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue
        if line.startswith(",") and not style:
            style = strip_ar(line[1:])
            i += 1
            continue
        m = HERO_RE.match(line)
        if not m:
            i += 1
            continue
        index, title_uk, title_en, name = (g.strip() for g in m.groups())
        feature, prompt = "", ""
        # «Фішка:» — наступний рядок блока (може бути єдиним рядком героя).
        j = i + 1
        while j < len(lines):
            nxt = lines[j].strip()
            if not nxt or nxt.startswith("•") or nxt.startswith(","):
                break
            if nxt.startswith(FEATURE_PREFIX):
                feature, prompt = split_feature_prompt(nxt[len(FEATURE_PREFIX):].strip(), style)
                break
            j += 1
        characters.append({
            "index": int(index),
            "title_uk": title_uk,
            "title_en": title_en,
            "name": name,
            "slug": slugify(name, int(index)),
            "feature": feature,
            "prompt": prompt,
        })
        i += 1

    empty = [c["slug"] for c in characters if len(c["prompt"]) < 20]
    if empty:
        die(f"чернетка.txt: у {empty} не знайдено англiйського промту — "
            f"перевiр формат рядка «Фішка:»")
    if not characters:
        die("чернетка.txt: не знайдено жодного • Герой")
    return style, characters


# ── варiанти зовнiшностi ────────────────────────────────────────────────────────
def variant_spec(variant_index: int) -> tuple:
    """(variant_slug, directive) для variant_index (з 0). Пiсля 10-го — concept N."""
    if 0 <= variant_index < len(VARIANTS):
        return VARIANTS[variant_index]
    return (f"concept_{variant_index + 1}", f"front three-quarter view, concept variation {variant_index + 1}")


def variant_filename(variant_index: int, variant_slug: str) -> str:
    return f"variant_{variant_index + 1:02d}_{variant_slug}.png"


def variant_seed(character: dict, variant_index: int) -> int:
    return 42 + int(character["index"]) * 100_000 + int(variant_index)


def build_variant_prompt(character: dict, variant_index: int) -> str:
    """Промт варiанта: directive конкретного варiанта стоїть ПОПЕРЕДУ базового промту.

    Фразу ракурса з базового промту прибираємо разом з комою/пробiлами, але список
    має лишатися списком: повертаємо ОДНУ кому-роздiлювач, щоб не злипати сусiднi
    описи в одне слово. Directive йде першим, бо базовий промт закiнчується
    стилiстичним суфiксом i змагався б з ним за вагу.
    """
    _, directive = variant_spec(variant_index)
    base = re.sub(r"[,\s]*front three-quarter view[,\s]*", ", ", character["prompt"], flags=re.I)
    base = re.sub(r"(?:\s*,){2,}", ",", base)              # подвiйну кому воєдино
    base = base.strip().strip(",").strip()
    return f"{directive}, {base}"


# ── contact sheet ───────────────────────────────────────────────────────────────
def load_font():
    try:
        return ImageFont.load_default(size=32)
    except TypeError:            # старi Pillow: load_default() без розмiру
        return ImageFont.load_default()


def caption_cell(draw: ImageDraw.ImageDraw, x0: int, y0: int, text: str, font) -> None:
    """Пiдпис у лiвому верхньому кутi клiтинки, на свiтлiй плашцi (читается на будь-якому фонi)."""
    pad = 8
    box = draw.textbbox((x0 + pad, y0 + pad), text, font=font)
    draw.rectangle([box[0] - 4, box[1] - 4, box[2] + 4, box[3] + 4], fill=(250, 250, 250))
    draw.text((x0 + pad, y0 + pad), text, fill=(20, 20, 20), font=font)


def build_contact_sheet(cells: list, out_path: Path) -> Path:
    """[(label, path|None)] -> PNG 5 колонок x рядки; відсутні варіанти — сіра клітинка.

    Кiлькiсть рядкiв рахуємо вiд реальних клiтинок: max(SHEET_MIN_ROWS, ceil(len/SHEET_COLS)).
    Для 10 варiантiв це рiвно 5x2, бiльше 10 — додаються рядки, менше — лишається
    мiнiмум 2 рядки; всi порожнi позицiї сiтки домальовуємо сiрими «missing».
    """
    rows = max(SHEET_MIN_ROWS, math.ceil(len(cells) / SHEET_COLS))
    canvas = Image.new("RGB", (SHEET_COLS * CELL_PX, rows * CELL_PX), (245, 245, 245))
    draw = ImageDraw.Draw(canvas)
    font = load_font()
    for i, (label, path) in enumerate(cells):
        x0 = (i % SHEET_COLS) * CELL_PX
        y0 = (i // SHEET_COLS) * CELL_PX
        p = Path(path) if path else None
        if p and p.exists():
            try:
                im = Image.open(p).convert("RGB")
                im.thumbnail((CELL_PX, CELL_PX), Image.LANCZOS)
                canvas.paste(im, (x0 + (CELL_PX - im.width) // 2, y0 + (CELL_PX - im.height) // 2))
            except Exception as e:            # пошкоджений PNG не повинен валить sheet
                draw.rectangle([x0, y0, x0 + CELL_PX - 1, y0 + CELL_PX - 1], fill=(160, 160, 160))
                caption_cell(draw, x0, y0, f"{i + 1:02d} {label} unreadable", font)
                continue
            caption_cell(draw, x0, y0, f"{i + 1:02d} {label}", font)
        else:
            draw.rectangle([x0, y0, x0 + CELL_PX - 1, y0 + CELL_PX - 1], fill=(160, 160, 160))
            caption_cell(draw, x0, y0, "missing", font)
    # Порожнi позицiї сiтки (клiтинок меньше за rows*SHEET_COLS) — такi самi «missing».
    for i in range(len(cells), rows * SHEET_COLS):
        x0 = (i % SHEET_COLS) * CELL_PX
        y0 = (i // SHEET_COLS) * CELL_PX
        draw.rectangle([x0, y0, x0 + CELL_PX - 1, y0 + CELL_PX - 1], fill=(160, 160, 160))
        caption_cell(draw, x0, y0, "missing", font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.name + ".tmp.png")
    try:
        canvas.save(tmp)
        os.replace(tmp, out_path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return out_path


# ── генерацiя ───────────────────────────────────────────────────────────────────
def render_variant(graph: dict, out: Path, inputs: dict) -> None:
    """Один прогiн графа -> файл + sidecar. Пишемо у тимчасове i public через os.replace."""
    out.parent.mkdir(parents=True, exist_ok=True)
    files = run_workflow(graph, out.parent, out.stem, exts=IMAGE_EXTS)
    images = [f for f in files if Path(f).suffix.lower() in IMAGE_EXTS]
    if not images:
        for f in files:
            try:
                Path(f).unlink()
            except OSError:
                pass
        raise RuntimeError("Workflow finished but no image output found.")
    for extra in images[1:]:
        try:
            Path(extra).unlink()
        except OSError:
            pass
    os.replace(str(images[0]), str(out))
    artifacts.write_meta(out, inputs)


def rel(path) -> str:
    path = Path(path)
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def print_plan(args, style: str, characters: list) -> None:
    total = len(characters) * args.variants
    print(f"[plan] draft={rel(args.draft)}  out={rel(args.out)}  героїв={len(characters)}  "
          f"варіантів на героя={args.variants}  усього={total}  (офлайн, ComfyUI не чіпаємо)")
    print(f"[plan] style: {style}")
    for c in characters:
        print(f"\n  {c['slug']} — {c['name']} — {c['title_uk']} ({c['title_en']})")
        print(f"    фішка: {c['feature']}")
        for i in range(args.variants):
            vslug, _ = variant_spec(i)
            out = Path(args.out) / c["slug"] / variant_filename(i, vslug)
            print(f"    {i + 1:02d} {vslug:<12} seed={variant_seed(c, i):<6} -> {rel(out)}")
        print(f"    sheet{' ':>11} -> {rel(Path(args.out) / c['slug'] / 'contact_sheet.png')}")
    print(f"\n[plan] index -> {rel(Path(args.out) / 'index.json')}")


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Варiанти зовнiшностi героїв з чернетка.txt (окремий модуль, не частина run_pipeline)")
    p.add_argument("--plan", action="store_true",
                   help="тільки показати героїв/варiанти/шляхи, нiчого не генерувати (повнiстю офлайн)")
    p.add_argument("--variants", type=int, default=10, help="варiантiв на героя (default 10, мiнiмум 1)")
    p.add_argument("--only", default=None, help="лише цi slug-и через кому, напр. georgie,elly")
    p.add_argument("--force", action="store_true", help="перегенерувати навiть якщо файл свіжий")
    p.add_argument("--keep-going", dest="keep_going", action="store_true",
                   help="помилка одного варiанта не валить решту, наприкiнцi exit 1")
    p.add_argument("--series", default=None,
                   help="slug серії: вихід у series/<slug>/characters/variants "
                        "(те саме, що дає workspace.characters_dir для епізодів серії)")
    p.add_argument("--out", type=Path, default=None,
                   help="тека результату (default characters/variants, "
                        "а з --series — series/<slug>/characters/variants)")
    p.add_argument("--draft", type=Path, default=DEFAULT_DRAFT, help="шлях до чернетка.txt")
    args = p.parse_args(argv)
    if args.variants < 1:
        p.error("--variants має бути >= 1")
    args.out = resolve_out(args)   # default --out обчислюємо ПІСЛЯ парсингу (інакше --series не спрацює)
    return args


def resolve_out(args) -> Path:
    """Дефолтний --out залежить від --series; тому це функція, а не module-level константа."""
    if args.out is not None:
        return args.out
    if args.series:
        return ROOT / "series" / args.series / "characters" / "variants"
    return DEFAULT_OUT


def filter_characters(characters: list, only):
    if not only:
        return characters
    wanted = list(dict.fromkeys(s.strip().lower() for s in only.split(",") if s.strip()))
    if not wanted:
        die("--only: порожнiй список slug-iv")
    known = {c["slug"]: c for c in characters}
    unknown = [s for s in wanted if s not in known]
    if unknown:
        die(f"--only: не знаю slug-iv {unknown}; у чернетка.txt є {sorted(known)}")
    return [known[s] for s in wanted]


def read_index(path: Path) -> dict:
    """Наявний index.json -> {slug: запис}; пошкоджений/відсутній -> {}."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    chars = data.get("characters") if isinstance(data, dict) else None
    if not isinstance(chars, list):
        return {}
    return {c["slug"]: c for c in chars if isinstance(c, dict) and c.get("slug")}


def merge_index(old: dict, new: dict) -> list:
    """Зберегти героїв, яких цей прогiн не чiпав (--only), i замiнити тих, кого чiпав.

    Порядок: спершу тi, що вже були (у старому порядку), потiм новi.
    """
    ordered = []
    for slug in list(old.keys()):
        ordered.append(new.get(slug, old[slug]))
    for slug, rec in new.items():
        if slug not in old:
            ordered.append(rec)
    return ordered


def write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass

    args = parse_args(argv)
    style, characters = parse_draft(args.draft)
    characters = filter_characters(characters, args.only)

    if args.plan:
        print_plan(args, style, characters)
        return

    if args.series and not (ROOT / "series" / args.series / "series.json").is_file():
        die(f"Серію не знайдено: {ROOT / 'series' / args.series} — "
            f"спочатку: python tools/series.py new ...")

    # Жива частина: ComfyUI має бути онлайн (як у 02), інакше — помилка, без заглушок.
    if not comfy_up():
        die(f"ComfyUI offline at {media.COMFYUI_URL} — увімкни сервер (або скористайся --plan)")
    ok, free, total = media.preflight_ok(media.COMFYUI_URL)
    if not ok:
        die(f"VRAM {free:.1f}/{total:.1f} GiB — замало (потрібно >= {media.MIN_FREE_GIB}). "
            f"/free вже викликано; пам'ять тримає чужий процес (llama-server). Зупини його і повтори "
            f"(або PIPELINE_ALLOW_LOW_VRAM=1).")
    print(f"  [preflight] VRAM вільно {free:.1f}/{total:.1f} GiB — OK")
    gate_validate(GRAPH)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    old_index = read_index(out_dir / "index.json")   # те, що цей прогiн не чiпав, мусить лишитись
    graph_sha = artifacts.sha256_file(GRAPH)
    failures = []
    index_chars = []

    # Строго послiдовно: жодних потокiв/i asyncio.gather — VRAM одна, модель важка.
    for c in characters:
        slug = c["slug"]
        hero_dir = out_dir / slug
        hero_dir.mkdir(parents=True, exist_ok=True)
        cells = []
        planned = []   # (variant_slug, seed, prompt, out) — план цiлого героя для index.json
        print(f"\n[character] {slug} — {c['name']} ({c['title_en']})")
        for i in range(args.variants):
            variant_slug, _ = variant_spec(i)
            prompt = build_variant_prompt(c, i)
            seed = variant_seed(c, i)
            out = hero_dir / variant_filename(i, variant_slug)
            planned.append((variant_slug, seed, prompt, out))
            inputs = {
                "kind": "character_variant",
                "character": slug,
                "variant": variant_slug,
                "prompt": prompt,
                "seed": seed,
                "graph_sha256": graph_sha,
            }
            cells.append((variant_slug, out))
            tag = f"variant {i + 1}/{args.variants}"
            if not args.force and artifacts.is_fresh(out, inputs):
                print(f"[character] {tag} -> {rel(out)}  [skip] свіжий")
                continue
            try:
                graph = substitute(load_graph(GRAPH),
                                   {"PROMPT": prompt, "SEED": seed, "PREFIX": f"{slug}_{variant_slug}"})
                render_variant(graph, out, inputs)
            except SystemExit:
                raise
            except Exception as e:
                print(f"[character] {tag} -> {rel(out)}  [fail] {e}")
                if not args.keep_going:
                    die(f"[character] {tag}: {e}")
                failures.append((slug, variant_slug, str(e)))
                continue
            print(f"[character] {tag} -> {rel(out)}")
        try:
            build_contact_sheet(cells, hero_dir / "contact_sheet.png")
        except Exception as e:
            print(f"[character] {slug}: contact_sheet не зiбрано: {e}")
            if not args.keep_going:
                die(f"{slug}: contact_sheet: {e}")
            failures.append((slug, "contact_sheet", str(e)))
        # Запис героя в index лишається навіть якщо sheet упав — тому append ПIСЛЯ try/except.
        index_chars.append({
            "slug": slug,
            "name": c["name"],
            "title_uk": c["title_uk"],
            "variants": [
                {
                    "file": f"{slug}/{variant_filename(i, vslug)}",
                    "variant": vslug,
                    "seed": seed,
                    "prompt": prompt,
                    "ok": out.exists(),          # чесний прапорець: файл реально на диску
                }
                for i, (vslug, seed, prompt, out) in enumerate(planned)
            ],
        })

    write_json_atomic(out_dir / "index.json", {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "graph_sha256": graph_sha,
        "characters": merge_index(old_index, {c["slug"]: c for c in index_chars}),
    })
    print(f"\n[05] DONE: {len(index_chars)} героїв × {args.variants} варіантів -> {rel(out_dir)}")

    if failures:
        for slug, variant_slug, err in failures:
            print(f"  [fail] {slug}/{variant_slug}: {err}")
        sys.exit(1)


if __name__ == "__main__":
    main()
