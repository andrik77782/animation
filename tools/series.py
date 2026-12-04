"""tools/series.py — CLI серійного режиму (SERIES.md §4–§5): new / episode / lint / status.

Стандартна бібліотека, без зовнішніх залежностей. Серії живуть у `REPO/series/<slug>/`.

Схеми (фіксуються тут буквально):

### series.json (`series/<slug>/series.json`)
```json
{
  "slug": "chunky-friends",
  "title": "Чанкі-Друзі",
  "style": ", 3D cartoon render, soft studio lighting, ... --ar 16:9",
  "fps": 24,
  "max_scene_sec": 4.5,
  "characters": ["georgie", "elly", "tygo", "bobby"]
}
```
- `style` — РІЛОК суфіксу промпта з коми (читає 02).
- `characters` — slug-и героїв; кожен має мати `series/<slug>/characters/<slug>.png`.

### cast.json (`series/<slug>/characters/cast.json`)
```json
{
  "georgie": {"voice": "Tetiana", "speed": 1.0, "stress": "Dictionary"},
  "elly":    {"voice": "Tetiana", "speed": 1.0, "stress": "Dictionary"},
  "tygo":    {"voice": "Mykyta",  "speed": 1.0, "stress": "Dictionary"},
  "bobby":   {"voice": "Dmytro",  "speed": 1.0, "stress": "Dictionary"}
}
```

### episode.json (`series/<slug>/episodes/eNN_<slug>/episode.json`)
```json
{
  "number": 1,
  "slug": "sadovyi-den",
  "title": "Садовий день",
  "scenes": 5,
  "status": "planned"
}
```
`status`: planned -> scripted -> rendered (оновлює людина/агент, не код).

Команди:
```
python tools/series.py new "<title>" --slug X [--draft чернетка.txt] [--characters georgie,elly,tygo,bobby] [--force]
python tools/series.py episode <series> --number N --slug E --title T [--scenes 5] [--force]
python tools/series.py lint <series> eNN_<slug> [--after-voice]
python tools/series.py status <series>
python tools/series.py promote <series> [--variant <file.png>] [--all] [--force]
```
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

DEFAULT_STYLE = (
    ", 3D cartoon render, soft studio lighting, pastel colors, cute rounded shapes,"
    " big expressive eyes, cinematic depth of field, high detail --ar 16:9"
)
DEFAULT_CHARACTERS = ["georgie", "elly", "tygo", "bobby"]
DEFAULT_CAST = {
    "georgie": {"voice": "Tetiana", "speed": 1.0, "stress": "Dictionary"},
    "elly": {"voice": "Tetiana", "speed": 1.0, "stress": "Dictionary"},
    "tygo": {"voice": "Mykyta", "speed": 1.0, "stress": "Dictionary"},
    "bobby": {"voice": "Dmytro", "speed": 1.0, "stress": "Dictionary"},
}

_FILL = "(заповнити)"
_KEY_RE = re.compile(r"^\[([A-Za-z0-9_]+)\]\s*(.*)$")
_VOWEL_GROUPS_RE = re.compile(r"[аеєиіїоуюя]+")


def die(msg: str) -> None:
    print(msg)
    sys.exit(1)


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _series_dir(slug: str) -> Path:
    return REPO / "series" / slug


def _validate_slug(slug: str) -> None:
    if not SLUG_RE.match(slug):
        die(f"Невалідний slug {slug!r}: очікується ^[a-z0-9][a-z0-9_-]*$")


# ---------------------------------------------------------------- new

def cmd_new(args: argparse.Namespace) -> int:
    _validate_slug(args.slug)
    s_dir = _series_dir(args.slug)
    if s_dir.exists() and not args.force:
        die(f"Серія вже існує: {s_dir} (або --force)")

    style = DEFAULT_STYLE
    if args.draft:
        draft = Path(args.draft)
        if not draft.is_file():
            die(f"Чернетку не знайдено: {draft}")
        for line in draft.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith(","):
                style = line.strip()
                break

    characters = [c.strip() for c in args.characters.split(",") if c.strip()]
    if not characters:
        die("Порожній список героїв (--characters)")

    (s_dir / "characters").mkdir(parents=True, exist_ok=True)
    (s_dir / "episodes").mkdir(parents=True, exist_ok=True)
    _write_json(s_dir / "series.json", {
        "slug": args.slug,
        "title": args.title,
        "style": style,
        "fps": 24,
        "max_scene_sec": 4.5,
        "characters": characters,
    })
    _write_json(s_dir / "characters" / "cast.json", DEFAULT_CAST)
    print(f"Створено серію: {s_dir}")
    return 0


# ------------------------------------------------------------- episode

def cmd_episode(args: argparse.Namespace) -> int:
    _validate_slug(args.slug)
    s_dir = _series_dir(args.series)
    if not (s_dir / "series.json").is_file():
        die(f"Серію не знайдено: {s_dir}")
    sdata = _read_json(s_dir / "series.json")
    characters = sdata.get("characters") or []
    style = sdata.get("style") or DEFAULT_STYLE

    number = args.number
    if number < 1:
        die(f"--number має бути >= 1 (отримано {number})")

    ep_dir = s_dir / "episodes" / f"e{number:02d}_{args.slug}"
    if ep_dir.exists() and not args.force:
        die(f"Епізод вже існує: {ep_dir} (або --force)")
    ep_dir.mkdir(parents=True, exist_ok=True)

    scenes = args.scenes
    _write_json(ep_dir / "episode.json", {
        "number": number,
        "slug": args.slug,
        "title": args.title,
        "scenes": scenes,
        "status": "planned",
    })
    (ep_dir / "poem.txt").write_text(
        "\n".join(f"Рядок {i + 1} (<= 4.5 с, наголоси через +)" for i in range(scenes)) + "\n",
        encoding="utf-8",
    )
    first_hero = characters[0] if characters else "hero"
    promts_lines = [style]
    promts_lines += [f"[{hero}] {_FILL}" for hero in characters]
    promts_lines += [f"[scene_{n}] heroes: {first_hero} | prompt: {_FILL}" for n in range(scenes)]
    promts_lines += [f"[motion_{n}] {_FILL}" for n in range(scenes)]
    (ep_dir / "promts.txt").write_text("\n".join(promts_lines) + "\n", encoding="utf-8")
    print(f"Створено епізод: {ep_dir}")
    return 0


# ---------------------------------------------------------------- lint

def _count_syllables(line: str) -> int:
    """Склади = групи голосних; апостроф і дефіс розділяють склади."""
    spaced = re.sub(r"['\u2019\u02BC-]", " ", line).lower()
    return len(_VOWEL_GROUPS_RE.findall(spaced))


def _lint_promts(ep_dir: Path, sdata: dict, scenes: int,
                 problems: list, warns: list) -> None:
    characters = sdata.get("characters") or []
    path = ep_dir / "promts.txt"
    if not path.is_file():
        problems.append("promts.txt відсутній")
        return

    style_ok = False
    heroes = {}
    scenes_seen = {}
    motions_seen = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        if not style_ok and line.startswith(","):
            style_ok = True
            continue
        m = _KEY_RE.match(line)
        if not m:
            continue
        key, rest = m.group(1), m.group(2)
        if key.startswith("scene_") and key[6:].isdigit():
            scenes_seen[int(key[6:])] = rest
        elif key.startswith("motion_") and key[7:].isdigit():
            motions_seen.add(int(key[7:]))
        else:
            heroes[key] = rest

    if not style_ok:
        problems.append("promts.txt: немає рядка стилю (що починається з коми)")
    for ch in characters:
        if ch not in heroes:
            problems.append(f"promts.txt: герой [{ch}] відсутній")
        elif heroes[ch].strip() in ("", _FILL):
            problems.append(f"promts.txt: [{ch}] без опису ({_FILL})")
    for n in range(scenes):
        if n not in scenes_seen:
            problems.append(f"promts.txt: немає [scene_{n}]")
            continue
        rest = scenes_seen[n]
        hm = re.search(r"heroes:\s*(.*?)\s*(?:\|\s*prompt:|$)", rest)
        if hm is None:
            problems.append(f"[scene_{n}]: немає 'heroes:'")
        else:
            value = hm.group(1).strip()
            if _FILL not in value:
                for part in (p.strip() for p in value.split(",")):
                    if part and part not in characters:
                        problems.append(f"[scene_{n}]: невідомий герой у 'heroes:' — {part!r}")
        if "prompt:" not in rest:
            problems.append(f"[scene_{n}]: немає 'prompt:'")
        if n not in motions_seen:
            problems.append(f"[motion_{n}] відсутній (03 упаде без нього — це навмисно)")


def cmd_lint(args: argparse.Namespace) -> int:
    s_dir = _series_dir(args.series)
    if not (s_dir / "series.json").is_file():
        die(f"Серію не знайдено: {s_dir}")
    sdata = _read_json(s_dir / "series.json")
    ep_dir = s_dir / "episodes" / args.episode
    if not (ep_dir / "episode.json").is_file():
        die(f"Епізод не знайдено: {ep_dir}")
    ep = _read_json(ep_dir / "episode.json")
    scenes = int(ep.get("scenes", 5))

    problems = []
    warns = []

    # 1) poem.txt
    poem_path = ep_dir / "poem.txt"
    poem_lines = []
    if not poem_path.is_file():
        problems.append("poem.txt відсутній")
    else:
        poem_lines = [l.strip() for l in poem_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        if len(poem_lines) != scenes:
            problems.append(
                f"poem.txt: {len(poem_lines)} непорожніх рядків, а в episode.json scenes={scenes}")

    # 2) promts.txt
    _lint_promts(ep_dir, sdata, scenes, problems, warns)

    # 3) евристика тривалості по рядках poem.txt
    for i, line in enumerate(poem_lines):
        n = _count_syllables(line)
        if n > 26:
            problems.append(f"poem.txt рядок {i + 1}: {n} складів (> 26) — завелика для 4.5 с")
        elif n >= 23:
            warns.append(f"poem.txt рядок {i + 1}: {n} складів (23–26) — на межі для 4.5 с")

    # 4) --after-voice: реальні тривалості зі scenes.json
    if args.after_voice:
        sj = ep_dir / "scenes.json"
        if not sj.is_file():
            problems.append("--after-voice: scenes.json відсутній")
        else:
            max_sec = float(sdata.get("max_scene_sec", 4.5))
            for scene in _read_json(sj):
                dur = scene.get("duration")
                if dur is None:
                    problems.append(f"scenes.json сцена {scene.get('id')}: немає duration")
                elif float(dur) > max_sec:
                    problems.append(
                        f"scenes.json сцена {scene.get('id')}: {dur} с > max_scene_sec {max_sec}")

    if warns:
        print("WARN:")
        for w in warns:
            print(f"  - {w}")
    if problems:
        print("PROBLEMS:")
        for i, p in enumerate(problems, 1):
            print(f"  {i}. {p}")
        return 1
    print("LINT OK")
    return 0


# -------------------------------------------------------------- status

_STATUS_ARTIFACTS = [
    "audio/scene_0.wav",
    "images/scene_0.png",
    "videos/scene_0_lipsync.mp4",
    "output/cartoon.mp4",
]


def cmd_status(args: argparse.Namespace) -> int:
    s_dir = _series_dir(args.series)
    if not (s_dir / "series.json").is_file():
        die(f"Серію не знайдено: {s_dir}")
    sdata = _read_json(s_dir / "series.json")
    print(f"Серія: {sdata.get('title', '?')} ({args.series})")
    print(f"Стиль: {str(sdata.get('style', ''))[:60]}")
    print(f"Герої: {', '.join(sdata.get('characters') or [])}")
    episodes_dir = s_dir / "episodes"
    if not episodes_dir.is_dir():
        print("(епізодів ще немає)")
        return 0
    for ep_dir in sorted(episodes_dir.iterdir()):
        if not ep_dir.is_dir() or not ep_dir.name.startswith("e"):
            continue
        epj = ep_dir / "episode.json"
        if not epj.is_file():
            print(f"{ep_dir.name}: episode.json ВІДСУТНІЙ")
            continue
        ep = _read_json(epj)
        marks = " ".join(
            f"{rel.split('/')[0]}:{'OK' if (ep_dir / rel).is_file() else 'MISSING'}"
            for rel in _STATUS_ARTIFACTS
        )
        print(f"{ep_dir.name}: #{ep.get('number')} «{ep.get('title', '')}» "
              f"[{ep.get('status', '?')}] {marks}")
    return 0


# ------------------------------------------------------------- promote

def _promote_one(src: Path, dst: Path, source_variant: str) -> None:
    """Атомарне копіювання варіанта в locked-шлях + sidecar <hero>.meta.json.

    Тимчасовий файл у тій самій теці + os.replace — той самий патерн, що в
    tools/artifacts.py: читач ніколи не бачить напівзаписаного файлу.
    """
    tmp = dst.with_name(dst.name + ".tmp")
    try:
        tmp.write_bytes(src.read_bytes())
        os.replace(tmp, dst)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    meta = dst.with_name(dst.stem + ".meta.json")
    payload = {
        "source_variant": source_variant,
        "promoted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    mtmp = meta.with_name(meta.name + ".tmp")
    try:
        mtmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(mtmp, meta)
    finally:
        try:
            mtmp.unlink(missing_ok=True)
        except OSError:
            pass


def cmd_promote(args: argparse.Namespace) -> int:
    """Варіанти зовнішності -> locked-шлях series/<slug>/characters/<hero>.png.

    Герой визначається по index.json теки варіантів (формат 05:
    {"characters": [{"slug": ..., "variants": [{"file": "<hero>/variant_NN_x.png", ...}]}]}).
    """
    _validate_slug(args.series)
    s_dir = _series_dir(args.series)
    if not (s_dir / "series.json").is_file():
        die(f"Серію не знайдено: {s_dir}")
    v_dir = s_dir / "characters" / "variants"
    index_path = v_dir / "index.json"
    if not index_path.is_file():
        die(f"{index_path} відсутній — спершу згенеруй варіанти: "
            f"python 05_generate_characters.py --series {args.series}")

    data = _read_json(index_path)
    chars = data.get("characters") or []
    hero_variants = {}
    for c in chars:
        slug = c.get("slug")
        if not slug:
            continue
        hero_variants[slug] = sorted(
            str(v["file"]) for v in (c.get("variants") or []) if isinstance(v, dict) and v.get("file"))

    targets = []   # [(hero, rel_file)]
    if args.all:
        # Детерміновано: перший за алфавітом варіант кожного героя.
        for slug in sorted(hero_variants):
            files = hero_variants[slug]
            if files:
                targets.append((slug, files[0]))
    elif args.variant:
        for slug in sorted(hero_variants):
            for rel_file in hero_variants[slug]:
                if rel_file == args.variant or Path(rel_file) == Path(args.variant) \
                        or Path(rel_file).name == Path(args.variant).name:
                    targets.append((slug, rel_file))
                    break
        if not targets:
            die(f"--variant {args.variant!r}: не знайдено в {index_path} — герой не визначено")
    else:
        listing = "\n".join(
            f"  {slug}: {', '.join(hero_variants[slug]) or '(немає варіантів)'}"
            for slug in sorted(hero_variants))
        die(f"Обери варіант: --variant <file.png> або --all. У {index_path}:\n{listing}")

    for slug, rel_file in targets:
        src = v_dir / rel_file
        dst = s_dir / "characters" / f"{slug}.png"
        if not src.is_file():
            die(f"{slug}: файл варіанта не знайдено: {src}")
        if dst.exists() and not args.force:
            print(f"{slug} -> пропущено ({dst} вже існує; --force щоб перезаписати)")
            continue
        _promote_one(src, dst, rel_file)
        print(f"{slug} -> скопійовано ({rel_file})")
    return 0


# ---------------------------------------------------------------- main

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="series.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_new = sub.add_parser("new", help="нова франшиза (біблія)")
    p_new.add_argument("title")
    p_new.add_argument("--slug", required=True)
    p_new.add_argument("--draft", help="чернетка.txt: style = перший рядок з коми")
    p_new.add_argument("--characters", default=",".join(DEFAULT_CHARACTERS))
    p_new.add_argument("--force", action="store_true")
    p_new.set_defaults(func=cmd_new)

    p_ep = sub.add_parser("episode", help="новий епізод (скелет + шаблони)")
    p_ep.add_argument("series")
    p_ep.add_argument("--number", type=int, required=True)
    p_ep.add_argument("--slug", required=True)
    p_ep.add_argument("--title", required=True)
    p_ep.add_argument("--scenes", type=int, default=5)
    p_ep.add_argument("--force", action="store_true")
    p_ep.set_defaults(func=cmd_episode)

    p_lint = sub.add_parser("lint", help="перевірити епізод (контракт для @writer)")
    p_lint.add_argument("series")
    p_lint.add_argument("episode")
    p_lint.add_argument("--after-voice", action="store_true", dest="after_voice")
    p_lint.set_defaults(func=cmd_lint)

    p_status = sub.add_parser("status", help="стан епізодів серії")
    p_status.add_argument("series")
    p_status.set_defaults(func=cmd_status)

    p_prom = sub.add_parser("promote", help="обрані варіанти -> locked-шлях characters/<hero>.png")
    p_prom.add_argument("series")
    p_prom.add_argument("--variant", help="файл варіанта (шлях відносно теки variants)")
    p_prom.add_argument("--all", action="store_true",
                        help="для кожного героя — перший за алфавітом варіант")
    p_prom.add_argument("--force", action="store_true", help="перезаписати наявний locked-файл")
    p_prom.set_defaults(func=cmd_promote)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
