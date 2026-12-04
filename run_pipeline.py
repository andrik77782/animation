"""
run_pipeline.py — запуск усіх кроків пайплайну по черзі + детальний лог.

    python run_pipeline.py --force          # повний прогін (DoD)
    python run_pipeline.py --plan           # що робитиме, без запуску
    python run_pipeline.py --only 03_video  # один крок
    python run_pipeline.py --force --no-stop-on-error   # дійти до кінця

Кожен крок пише у спільний лог (stdout + stderr, рядок за рядком):
    logs/pipeline_<UTC>.log    — людиночитабний, з таймстампами й тегами кроків
    logs/pipeline_<UTC>.json   — структуровані події (для аналізу)
    logs/latest.log|latest.json — копія останнього прогону

Після завершення — чек-лист артефактів (sha256 + реальна тривалість з ffprobe),
тому прогін можна спокійно запускати без агента і аналізувати лог постфактум.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
import media  # noqa: E402
import runlog  # noqa: E402
import workspace  # noqa: E402

# (код кроку, скрипт, аргументи без --force) — порядок жорсткий, Voice-First.
STEPS = [
    ("01_voice",    "01_generate_voice.py",  []),
    ("01b_verify_audio", "verify_audio.py",  ["--quiet"]),
    ("02_images",   "02_generate_images.py", []),
    ("03_video",    "03_comfy_runner.py",    []),
    ("03b_lipsync", "03b_lipsync.py",        []),
    ("04_assemble", "04_assemble.py",        []),
]

SUPPORTS_FORCE = {"02_images", "03_video", "03b_lipsync"}

# Детермiнованi тривалостi з формули кадрiв — «файл iснує» ще не є DoD:
# застарiлий cartoon.mp4 на 24 s формально зеленiв, маючи бути 14.875 s.
def _scene_ids(ws):
    if not ws.scenes_json.exists():
        return []
    scenes = json.loads(ws.scenes_json.read_text(encoding="utf-8-sig"))
    if not isinstance(scenes, list):
        return []
    return [s["id"] for s in scenes]


def _hero_keys(ws):
    p = ws.promts
    if not p.exists():
        return ["hero1", "hero2", "hero3", "hero4"]
    keys = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("[") and "]" in line:
            key = line[1:line.index("]")].strip()
            if key.startswith("scene") or key.startswith("motion"):
                continue
            if key:
                keys.append(key)
    return keys or ["hero1", "hero2", "hero3", "hero4"]


def expected_artifacts(ws):
    """Очікувані артефакти кожного кроку — для чек-листа в кінці (залежать від workspace)."""
    ids = _scene_ids(ws)
    heroes = _hero_keys(ws)
    return {
        "01_voice": ["scenes.json", "voices.json", "audio/full_dialogue.wav",
                     *[f"audio/scene_{i}.wav" for i in ids]],
        "02_images": [*[f"characters/{h}.png" for h in heroes],
                      *[f"images/scene_{i}.png" for i in ids]],
        "03_video": [*[f"videos/scene_{i}.mp4" for i in ids],
                     "audio/background.wav", "audio/background.meta.json"],
        "03b_lipsync": [f"videos/scene_{i}_lipsync.mp4" for i in ids],
        "04_assemble": ["output/cartoon.mp4"],
    }


def _expect_dur(ws):
    """Детермiнованi тривалостi з ФОРМУЛИ кадрiв по ПОТОЧНОМУ scenes.json.

    Обов'язково ПIСЛЯ крокiв: 01_generate_voice переписує scenes.json, тож порахунок
    до прогону дав би числа минулого прогону. Повертає {} лише якщо файлу нема —
    тодi чек-лист i так впише BAD. Формат контракту — plain list (див. verify_audio).
    """
    sj = ws.scenes_json
    if not sj.exists():
        return {}
    scenes = json.loads(sj.read_text(encoding="utf-8-sig"))
    if not isinstance(scenes, list):
        print(f"ERROR: {sj.name}: корiнь муси бути list (контракт), а тут {type(scenes).__name__} "
              f"— перегенеруй через 01_generate_voice.py")
        sys.exit(1)
    d = {f"videos/scene_{s['id']}_lipsync.mp4": round(media.ltx_frames(s["duration"]) / media.FPS, 3)
         for s in scenes}
    d["output/cartoon.mp4"] = round(sum(d.values()), 3)   # tol 0.15 (1 кадр + контейнер)
    return d


TOL_FINAL = 0.15


def main():
    argv = sys.argv[1:]
    force = "--force" in argv
    plan = "--plan" in argv
    stop_on_error = "--no-stop-on-error" not in argv
    only = None
    if "--only" in argv:
        i = argv.index("--only")
        if i + 1 >= len(argv):
            print("ERROR: --only потребує значення (напр. 03b_lipsync)")
            sys.exit(2)
        only = argv[i + 1]
    episode = None
    if "--episode" in argv:
        i = argv.index("--episode")
        if i + 1 >= len(argv):
            print("ERROR: --episode потребує значення (напр. episodes/e01)")
            sys.exit(2)
        episode = argv[i + 1]

    WS = workspace.resolve(episode)
    if episode is not None:
        os.environ[workspace.ENV_VAR] = str(WS.root)

    steps = [(c, s, a) for (c, s, a) in STEPS if only is None or c == only]
    if not steps:
        print(f"ERROR: --only '{only}' невідомий. Є: " + ", ".join(c for c, _, _ in STEPS))
        sys.exit(2)

    print("=" * 70)
    print("  ПЛАН ПРОГОНУ" if plan else f"  ПРОГІН{' (з перезаписом --force)' if force else ''}")
    print(f"  workspace: {WS.root}")
    print("=" * 70)
    for code, script, args in steps:
        a = list(args) + (["--force"] if force and code in SUPPORTS_FORCE else [])
        print(f"  {code:18} -> {script} {' '.join(a)}")
    if plan:
        return

    # VRAM-гейт ДО будь-якої генерацiї: 01_voice теж лiзе на cuda (TTS), i без цього
    # вiн падає без пояснень. Кроки якi GPU не чiпають (03b/04 — чистий ffmpeg) не блокуєм.
    GPU_STEPS = {"01_voice", "02_images", "03_video"}
    if any(c in GPU_STEPS for c, _, _ in steps):
        try:
            ok, free, total = media.preflight_ok(media.COMFYUI_URL)
        except Exception:
            # ComfyUI не вiдповiдає -> nvidia-smi як резерв, iнакше трейсбек замiсть повiдомлення
            free, tot = media.nvidia_smi_free_gib()
            ok, free, total = (free is not None and free >= media.MIN_FREE_GIB), \
                              (free if free is not None else 0), (tot or 0)
        if not ok:
            print(f"ERROR: VRAM вiльно {free:.1f}/{total:.1f} GiB — замало (потрiбно >= {media.MIN_FREE_GIB}).")
            print("       Зупини llama-server (або зроби це через tools/gpu_handoff.ps1) i повтори запуск;")
            print("       PIPELINE_ALLOW_LOW_VRAM=1 якщо свiдомо йдеш на OOM-ризик.")
            sys.exit(1)
        print(f"  [preflight] VRAM вiльно {free:.1f}/{total:.1f} GiB — OK")

    log = runlog.RunLogger("pipeline", ws=WS)
    log.line("pipeline", f"кроків={len(steps)} force={force} stop_on_error={stop_on_error}")
    for k, v in runlog.env_snapshot().items():
        log.line("env", f"{k}={v}")

    # DoD-гейт: валідатор усіх графів має давати 0 помилок ДО будь-якої генерації.
    if only is None:
        rc = log.run("00_validate", "tools/validate_workflow.py", ["--server", media.COMFYUI_URL])
        if rc != 0:
            log.line("00_validate", "гейт не пройшов — далі не йдемо", level="error")
            log.finish("failed")
            sys.exit(1)
        print()

    results = {}
    for code, script, args in steps:
        a = list(args) + (["--force"] if force and code in SUPPORTS_FORCE else [])
        print()
        rc = log.run(code, script, a)
        results[code] = rc
        if rc != 0 and stop_on_error:
            log.line(code, "зупиняюсь — наступний крок не матиме сенсу", level="error")
            break

    print()
    print("=" * 70)
    print("  ЧЕК-ЛИСТ АРТЕФАКТІВ")
    print("=" * 70)
    EXPECT_DUR = _expect_dur(WS)      # пiсля генерацiї, по свіжому scenes.json
    expected = expected_artifacts(WS)
    bad = []
    for code, _, _ in steps:
        for rel in expected.get(code, []):
            tol = TOL_FINAL if rel == "output/cartoon.mp4" else 0.05
            if not log.check(code, rel, expect_dur=EXPECT_DUR.get(rel), tol=tol):
                bad.append(rel)

    print()
    for code, _, _ in steps:
        mark = "OK " if results.get(code) == 0 else ("--" if code not in results else "FAIL")
        print(f"  [{mark}] {code}")
    if bad:
        print("\n  НЕМАЄ ФАЙЛІВ:")
        for b in bad:
            print("   -", b)

    status = "ok" if all(results.get(c) == 0 for c, _, _ in steps) and not bad else "failed"
    log.finish(status)
    print(f"STATUS: {status.upper()}")
    sys.exit(0 if status == "ok" else 1)


if __name__ == "__main__":
    main()
