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
python tools/series.py collect <series> [--episodes e01_x,e02_y] [--force]
python tools/series.py season <series> [--force]
```
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artifacts  # noqa: E402  (sidecar meta: write_meta/sha256_file)
import media  # noqa: E402  (require_ffmpeg/FFPROBE — спільне джерело з 03b/04)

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


# ------------------------------------------------------------- collect

_EP_DIR_RE = re.compile(r"^e(\d+)_.+$")


def cmd_collect(args: argparse.Namespace) -> int:
    """FINAL-рендер епізодів -> series/<slug>/output/eNN_x.mp4 (+ sidecar meta).

    Копіювання атомарне: tmp у тій самій теці + os.replace (той самий патерн,
    що в promote/artifacts). Без --force наявний ціль пропущується (exit 0).
    """
    _validate_slug(args.series)
    s_dir = _series_dir(args.series)
    if not (s_dir / "series.json").is_file():
        die(f"Серію не знайдено: {s_dir}")

    if args.episodes:
        targets = []
        for name in (e.strip() for e in args.episodes.split(",") if e.strip()):
            src = s_dir / "episodes" / name / "output" / "cartoon.mp4"
            if src.is_file():
                targets.append((name, src))
    else:
        targets = []
        ep_root = s_dir / "episodes"
        if ep_root.is_dir():
            for ep_dir in sorted(ep_root.iterdir()):
                if ep_dir.is_dir() and _EP_DIR_RE.match(ep_dir.name):
                    src = ep_dir / "output" / "cartoon.mp4"
                    if src.is_file():
                        targets.append((ep_dir.name, src))

    if not targets:
        die("Немає що колектувати: ні в одного епізоду немає output/cartoon.mp4 "
            "(спочатку прогони run_pipeline --episode)")

    out_dir = s_dir / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, src in targets:
        dst = out_dir / f"{name}.mp4"
        if dst.exists() and not args.force:
            print(f"{name} -> пропущено ({dst} вже існує; --force щоб перезаписати)")
            continue
        tmp = dst.with_name(dst.name + ".tmp")
        try:
            tmp.write_bytes(src.read_bytes())
            os.replace(tmp, dst)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        artifacts.write_meta(dst, {
            "source": str(src.relative_to(REPO)),
            "episode": name,
        })
        size_mb = dst.stat().st_size / (1024 * 1024)
        print(f"{name} -> скопійовано ({size_mb:.1f} МБ)")
    return 0


# --------------------------------------------------------------- season

def _ffprobe_streams(path: Path) -> tuple:
    """(codec_name, width, height, r_frame_rate) першого відеопотоку через ffprobe."""
    r = subprocess.run(
        [media.FFPROBE, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=codec_name,width,height,r_frame_rate",
         "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    data = json.loads((r.stdout or "").strip() or "{}")
    streams = data.get("streams") or []
    if not streams:
        return ("?", "?", "?", "?")
    s = streams[0]
    return (str(s.get("codec_name", "?")), str(s.get("width", "?")),
            str(s.get("height", "?")), str(s.get("r_frame_rate", "?")))


def _concat_list_line(path: Path) -> str:
    return "file '" + str(path).replace("'", "'\\''") + "'\n"


def cmd_season(args: argparse.Namespace) -> int:
    """Збірка сезону: ffmpeg concat (list-file -> -c copy) з колектованих епізодів.

    Порядок: intro (якщо є), епізоди за ЧИСЛОВИМ номером, outro (якщо є).
    season.json пишеться ЗАВЖДИ (навіть при skip) — це звіт.
    """
    _validate_slug(args.series)
    s_dir = _series_dir(args.series)
    if not (s_dir / "series.json").is_file():
        die(f"Серію не знайдено: {s_dir}")
    out_dir = s_dir / "output"

    episodes = []   # [(number, stem, path)]
    if out_dir.is_dir():
        for f in sorted(out_dir.iterdir()):
            if f.is_file() and f.name.endswith(".mp4") and not f.name.startswith("season"):
                m = re.match(r"^e(\d+)_(.+)\.mp4$", f.name)
                if m:
                    episodes.append((int(m.group(1)), f"e{m.group(1)}_{m.group(2)}", f))
    if not episodes:
        die(f"Нічого пакувати: у {out_dir} немає eNN_x.mp4 (спочатку collect)")
    episodes.sort(key=lambda t: (t[0], t[1]))

    assets = s_dir / "assets"
    intro = assets / "intro.mp4"
    outro = assets / "outro.mp4"
    chain = ([intro] if intro.is_file() else []) \
        + [f for _, _, f in episodes] \
        + ([outro] if outro.is_file() else [])

    # Сумісність для concat demuxer: усі файли мусять бути однакими за
    # кодеком/роздільністю/fps. ffprobe недоступний -> WARN і пропускаємо (legacy).
    if media.FFPROBE:
        try:
            infos = [(f.name, _ffprobe_streams(f)) for f in chain]
        except FileNotFoundError:
            infos = []
            print("WARN: ffprobe недоступний — перевірку сумісності пропущено")
        if infos:
            unique = {info for _, info in infos}
            if len(unique) > 1:
                table = "\n".join(
                    f"  {name}: {info[0]} {info[1]}x{info[2]} @{info[3]}"
                    for name, info in infos)
                die("Розбіжності в ланцюгу concat (codec/width/height/fps):\n" + table)

    season_path = out_dir / "season.mp4"
    if season_path.exists() and not args.force:
        print(f"пропущено ({season_path} вже існує; --force щоб перебрати)")
    else:
        ffmpeg = media.require_ffmpeg()
        fd, list_path = tempfile.mkstemp(suffix=".txt", prefix="season_list_")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as lf:
                for f in chain:
                    lf.write(_concat_list_line(f))
            tmp = out_dir / "season.mp4.tmp"
            r = subprocess.run(
                [ffmpeg, "-y", "-f", "concat", "-safe", "0",
                 "-i", list_path, "-c", "copy", str(tmp)],
                capture_output=True, text=True,
            )
            if r.returncode != 0:
                die(f"ffmpeg concat впав (rc={r.returncode}): "
                    f"{(r.stderr or '').strip()[:400]}")
            os.replace(tmp, season_path)
        finally:
            try:
                os.unlink(list_path)
            except OSError:
                pass
            try:
                (out_dir / "season.mp4.tmp").unlink(missing_ok=True)
            except OSError:
                pass

    total_sec = None
    if media.FFPROBE:
        durs = []
        for f in chain:
            try:
                durs.append(media.probe_duration(f))
            except Exception:
                pass
        if durs:
            total_sec = round(sum(durs), 2)

    _write_json(out_dir / "season.json", {
        "episodes": [stem for _, stem, _ in episodes],
        "has_intro": intro.is_file(),
        "has_outro": outro.is_file(),
        "sha256": artifacts.sha256_file(season_path) if season_path.is_file() else None,
        "total_sec": total_sec,
    })

    ep_names = ", ".join(stem for _, stem, _ in episodes)
    size_mb = season_path.stat().st_size / (1024 * 1024) if season_path.is_file() else 0.0
    print(f"Сезон: {len(episodes)} епізодів ({ep_names}); "
          f"intro: {'так' if intro.is_file() else 'ні'}, "
          f"outro: {'так' if outro.is_file() else 'ні'}")
    print(f"{season_path} ({size_mb:.1f} МБ) + season.json")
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

    p_coll = sub.add_parser("collect", help="FINAL-рендер епізодів -> series/<slug>/output/")
    p_coll.add_argument("series")
    p_coll.add_argument("--episodes",
                        help="coma-перелік eNN_x; за замовчуванням — всі з cartoon.mp4")
    p_coll.add_argument("--force", action="store_true", help="перезаписати наявні цілі")
    p_coll.set_defaults(func=cmd_collect)

    p_seas = sub.add_parser("season", help="ffmpeg concat колектованих епізодів -> output/season.mp4")
    p_seas.add_argument("series")
    p_seas.add_argument("--force", action="store_true", help="перебрати наявний season.mp4")
    p_seas.set_defaults(func=cmd_season)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
