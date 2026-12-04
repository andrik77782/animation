"""
03_comfy_runner.py — раннер ComfyUI (127.0.0.1:8188), крок 3 пайплайну.

ВІДЕО: workflows/video_i2v_api.json -> videos/scene_{id}.mp4
  - ТІЛЬКИ I2V: кожен кадр має keyframe images/scene_{id}.png (крок 02); без нього — помилка.
  - лип-синк робить рідний AV-шлях LTX-2.3: аудіо сценного озвучення
    (audio/scene_{id}.wav) заходить у граф через LoadAudio -> LTXVReferenceAudio.
  - промпт = ТІЛЬКИ рух ([motion_N] з promts.txt), без опису зовнішності.
  - кадри = 8k+1 від тривалості аудіо на 24 fps.

АУДІО (фон): workflows/audio_workflow_api.json (YuE2) -> audio/background.wav

Заглушок немає: ComfyUI офлайн або помилка воркфлоу = зупинка з кодом 1.
Перед /prompt — обов'язковий gate: tools/validate_workflow.py.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
import artifacts  # noqa: E402  — sidecar-метадані свіжості (tools/artifacts.py)
import media  # noqa: E402  — єдине джерело формули кадрів, ffprobe і preflight VRAM
import workspace as wsmod  # noqa: E402
from comfy import (die, substitute, upload_file, gate_validate, comfy_up, load_graph,  # noqa: E402
                   run_workflow)
WS = wsmod.resolve()
VIDEOS_DIR = WS.videos_dir
IMAGES_DIR = WS.images_dir
AUDIO_DIR = WS.audio_dir
WORKFLOWS_DIR = WS.workflows_dir
SCENES_JSON = WS.scenes_json
PROMTS_TXT = WS.promts

VIDEO_GRAPH = WORKFLOWS_DIR / "video_i2v_api.json"
AUDIO_GRAPH = WORKFLOWS_DIR / "audio_workflow_api.json"

COMFYUI = media.COMFYUI_URL
FPS = media.FPS
MUSIC_PROMPT = media.MUSIC_PROMPT  # єдине джерело правди — tools/media.py (контракт 03 -> 04)


def preflight_vram(min_free_gib: float = media.MIN_FREE_GIB) -> None:
    """Падаємо за 2 секунди з конкретною інструкцією, а не через 10 хвилин з OOM."""
    ok, free, total = media.preflight_ok(COMFYUI, min_free_gib)
    if not ok:
        die(f"VRAM {free:.1f}/{total:.1f} GiB — замало (потрібно >= {min_free_gib}). /free вже викликано, "
            f"пам'ять тримає чужий процес (llama-server). Зупини його і повтори запуск "
            f"(або PIPELINE_ALLOW_LOW_VRAM=1, якщо впевнений).")
    print(f"  [preflight] VRAM вільно {free:.1f}/{total:.1f} GiB — OK")


def motion_prompts() -> dict:
    """[motion_N] з promts.txt -> {N: 'лише рух'}."""
    out = {}
    if PROMTS_TXT.exists():
        for line in PROMTS_TXT.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("[motion_") and "]" in line:
                try:
                    key = int(line[len("[motion_") : line.index("]")])
                except ValueError:
                    die(f"promts.txt: некоректний рядок {line!r} — очікується [motion_N]")
                out[key] = line[line.index("]") + 1 :].strip()
    return out


def main():
    force = "--force" in sys.argv
    # Ретрай найризикованішого кроку без пере-рендеру всього: YuE2 на CPU падає найчастіше,
    # а повторний повний 03 --force з'їв би годину LTX на вже готових сценах.
    only = None
    if "--only-video" in sys.argv:
        only = "video"
    if "--only-audio" in sys.argv:
        if only:
            die("--only-video i --only-audio vzaemovyklyuchni - obery one")
        only = "audio"
    if only:
        print(f"  [info] режим --only {only}: іншу половина кроку не чіпаємо.")
    # Пробний прогін однієї сцени (--scene N): не чіпає ні інші сцени, ні фон.
    only_scene = None
    if "--scene" in sys.argv:
        try:
            only_scene = int(sys.argv[sys.argv.index("--scene") + 1])
        except (IndexError, ValueError):
            die("--scene потребує номер сцени, напр. --scene 0")
        if only == "audio":
            die("--scene несумісний з --only-audio")
        only = "video"
        print(f"  [info] режим --scene {only_scene}: лише ця сцена, фон не чіпаємо")
    if not SCENES_JSON.exists():
        die(f"{SCENES_JSON} not found. Run 01_generate_voice.py first.")
    scenes = json.load(open(SCENES_JSON, encoding="utf-8"))
    if not isinstance(scenes, list):    # контракт — plain list (див. verify_audio)
        print(f"ERROR: {SCENES_JSON.name}: корiнь муси бути list, а тут {type(scenes).__name__} "
              f"— перегенеруй через 01_generate_voice.py")
        sys.exit(1)
    motions = motion_prompts()
    if only_scene is not None and only_scene not in {s["id"] for s in scenes}:
        die(f"--scene {only_scene}: у scenes.json немає сцени {only_scene} "
            f"(є {sorted(s['id'] for s in scenes)})")

    if not comfy_up():
        die(f"ComfyUI offline at {COMFYUI} — без заглушок, пайплайн зупинено")
    for p in (VIDEO_GRAPH, AUDIO_GRAPH):
        if not p.exists():
            die(f"missing graph {p}")
    preflight_vram()
    if only != "audio":
        # LTX 22B fp8 (25.3 GiB) з legacy-завантаженням (--disable-dynamic-vram) тримає
        # ВАГИ В RAM, а LTXVAudioVAELoader (x2) і LTXAVTextEncoderLoader читають той самий
        # файл ще раз -> пік ~57 GiB. Без гейта це година свопу замість помилки.
        ok, rfree, rtot = media.ram_preflight_ok(50.0)
        if not ok:
            die(f"RAM вільно {rfree:.1f}/{rtot:.1f} GiB — замало для LTX 22B (потрібно >= 50). "
                f"Зупини llama-server (або PIPELINE_ALLOW_LOW_RAM=1, якщо своп не лякає).")
        print(f"  [preflight] RAM вільно {rfree:.1f}/{rtot:.1f} GiB — OK")
    gate_validate(VIDEO_GRAPH)
    gate_validate(AUDIO_GRAPH)

    VIDEOS_DIR.mkdir(parents=True, exist_ok=True)
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)

    # ---------------- ВІДЕО (I2V + lip-sync через LTX AV, тільки з keyframe) ---------
    print(f"\n[VIDEO] {VIDEO_GRAPH.name} -> {VIDEOS_DIR.name}/")
    for s in (scenes if only != "audio" else []):
        if only_scene is not None and s["id"] != only_scene:
            continue
        idx = s["id"]
        out = VIDEOS_DIR / f"scene_{idx}.mp4"
        keyframe = IMAGES_DIR / f"scene_{idx}.png"
        if not keyframe.exists():
            die(f"missing keyframe {keyframe} — спочатку 02_generate_images.py")
        voice = AUDIO_DIR / f"scene_{idx}.wav"
        if not voice.exists():
            die(f"missing voice {voice} — спочатку 01_generate_voice.py")
        if not s.get("sha256"):
            die(f"scene_{idx}: scenes.json без sha256 — перегенеруй 01")
        try:
            audio_sha = media.pcm_sha256(voice)
        except Exception as exc:
            die(f"scene_{idx}: не вдалося прочитати {voice} як WAV ({exc}) — перегенеруй 01")
        if audio_sha != s["sha256"]:
            die(f"scene_{idx}: audio/scene_{idx}.wav не відповідає scenes.json — перегенеруй 01")
        prompt = motions.get(idx)
        if not prompt:
            die(f"scene_{idx}: у promts.txt немає [motion_{idx}] — I2V-промпт мусить описувати ТІЛЬКИ рух (AGENTS.md §1.3).")
        frames = media.ltx_frames(s["duration"])
        inputs = {
            "kind": "video_i2v",
            "scene": idx,
            "keyframe_sha256": artifacts.sha256_file(keyframe),
            "audio_sha256": s["sha256"],
            "audio_duration": round(float(s["duration"]), 3),
            "text_sha256": hashlib.sha256(s["text"].encode("utf-8")).hexdigest(),
            "motion_prompt": prompt,
            "frames": frames,
            "fps": FPS,
            "graph_sha256": artifacts.sha256_file(VIDEO_GRAPH),
        }
        if out.exists() and not force:
            if artifacts.is_fresh(out, inputs):
                print(f"[{idx+1}] {out.name} вже існує. Пропуск (входи не змінилися).")
                continue
            print(f"[{idx+1}] {out.name} — [stale] входи змінилися, перегенеровую")
        uploaded_img = upload_file(keyframe)
        uploaded_aud = upload_file(voice)
        print(f"  [IMG] {keyframe.name} -> {uploaded_img}")
        print(f"  [AUD] {voice.name} -> {uploaded_aud}")
        mapping = {
            "IMAGE": uploaded_img,
            "AUDIO": uploaded_aud,
            "PROMPT": prompt,
            "FRAMES": str(frames),  # ComfyMathExpression приймає STRING, не int
        }
        print(f"  [SEND] scene_{idx}: frames={mapping['FRAMES']}  prompt={mapping['PROMPT']}")
        files = run_workflow(substitute(load_graph(VIDEO_GRAPH), mapping), VIDEOS_DIR, f"scene_{idx}",
                             exts=(".mp4", ".webm", ".mov"))
        vids = [f for f in files if f.suffix.lower() in (".mp4", ".webm", ".mov")]
        if not vids:
            die(f"scene_{idx}: ComfyUI не повернув відео")
        # Детермінований захист контракту lip-sync: відео не може бути коротшим за аудіо.
        # Перевіряємо ДО публікації: старий опублікований out лишається цілим,
        # якщо свіжозгенерований файл контракту не витримав.
        vd = media.probe_duration(vids[0])
        ad = media.probe_duration(voice)
        if vd + 1.0 / FPS < ad:
            vids[0].unlink(missing_ok=True)
            die(f"scene_{idx}: відео {vd:.3f}s коротше за аудіо {ad:.3f}s — кадри з'їдено, перевірте media.ltx_frames")
        os.replace(str(vids[0]), out)
        for extra in files:
            if extra != vids[0]:
                try:
                    extra.unlink()
                except OSError:
                    pass
        print(f"  -> {out.name} ({vd:.3f}s, audio {ad:.3f}s)")
        artifacts.write_meta(out, inputs)

    # ---------------- АУДІО (YuE2 фон) ----------------
    print(f"\n[AUDIO] {AUDIO_GRAPH.name} -> {AUDIO_DIR.name}/background.wav")
    background = AUDIO_DIR / "background.wav"
    if only == "video":
        print("  [skip] аудiо-крок пропущено (--only-video)")
    else:
        # 25.28 GB енкодер лізе в RAM повністю; при живiй llama вiльно ~12 GiB -> своп на годину.
        ok, rfree, rtot = media.ram_preflight_ok()
        if not ok:
            die(f"RAM вiльно {rfree:.1f}/{rtot:.1f} GiB — замало для YuE2-енкодера на CPU "
                f"(потрiбно >= {media.MIN_FREE_RAM_GIB}). Зупини llama-server i повтори "
                f"(або PIPELINE_ALLOW_LOW_RAM=1, якщо своп не лякає).")
        print(f"  [preflight] RAM вiльно {rfree:.1f}/{rtot:.1f} GiB — OK")
        total_dur = round(sum(media.ltx_frames(s["duration"]) / FPS for s in scenes), 3)
        print(f"Total series duration: {total_dur}s")
        bg_inputs = {"kind": "background_music", "graph_sha256": artifacts.sha256_file(AUDIO_GRAPH),
                     "prompt": MUSIC_PROMPT, "seed": media.MUSIC_SEED, "duration": total_dur}
        regen = True
        if background.exists() and not force:
            if artifacts.is_fresh(background, bg_inputs):
                print(f"  [skip] {background.name} — iснує, входи не змінилися")
                regen = False
            else:
                # Shortcut ЛИШЕ для старого формату (без "inputs"): порiвнюємо всi поля,
                # якi тодi писалися. Новий-але-застарiлий meta сюди НЕ потрапляє.
                meta = artifacts.read_meta(background) or {}
                try:
                    legacy_dur = float(meta.get("duration", 0))
                except (TypeError, ValueError):
                    legacy_dur = -1.0
                if ("inputs" not in meta
                        and meta.get("graph_sha256") == bg_inputs["graph_sha256"]
                        and meta.get("prompt") == MUSIC_PROMPT
                        and meta.get("seed") == media.MUSIC_SEED
                        and abs(legacy_dur - total_dur) <= 0.01):
                    artifacts.write_meta(background, bg_inputs)
                    print(f"  [skip] {background.name} — legacy-метаданi збiглися, YuE2 не перезапускаємо")
                    regen = False
                else:
                    print(f"  [stale] {background.name} — входи змінилися, перегенеровую")
        if regen:
            print(f"  [SEND] background: duration={total_dur}s  seed={media.MUSIC_SEED}  prompt={MUSIC_PROMPT}")
            graph = substitute(load_graph(AUDIO_GRAPH), {
                "PROMPT": MUSIC_PROMPT,
                "DURATION": total_dur,
                "SEED": media.MUSIC_SEED,
                "PREFIX": "background",
            })
            files = run_workflow(graph, AUDIO_DIR, "audio", exts=(".wav", ".flac"))
            wavs = [f for f in files if f.suffix.lower() in (".wav", ".flac")]
            if not wavs:
                die("YuE2 workflow не повернув audio (.wav/.flac)")
            src = wavs[0]
            for extra in files:
                if extra != src:
                    try:
                        extra.unlink()
                    except OSError:
                        pass
            tmp_bg = AUDIO_DIR / ".background.tmp.wav"
            if tmp_bg.exists():
                tmp_bg.unlink()
            # tmp готуємо всередині try: будь-який збій (немає ffmpeg, flac зламався,
            # copy2 впав) прибирає недобудований tmp і дає зрозумілу помилку.
            try:
                if src.suffix.lower() == ".wav":
                    shutil.copy2(src, tmp_bg)
                else:
                    # YuE2 вiддає flac; 04 очiкує саме background.wav. Транскодуємо в tmp, публiкуємо пiсля успiху.
                    r = subprocess.run([media.require_ffmpeg(), "-y", "-i", str(src), str(tmp_bg)],
                                       capture_output=True, text=True)
                    if r.returncode != 0:
                        print(r.stderr[-1500:])
                        raise RuntimeError("ffmpeg не змiг транскодувати background у WAV")
            except (OSError, RuntimeError) as exc:
                tmp_bg.unlink(missing_ok=True)
                die(f"не вдалося пiдготувати background.wav: {exc}")
            os.replace(str(tmp_bg), background)
            try:
                src.unlink()
            except OSError:
                pass
            print(f"  -> background.wav <- {src.name}")
            # Метадані свіжості: 04 відмовиться міксувати фон, згенерований іншим графом/іншої довжини.
            artifacts.write_meta(background, bg_inputs)
            print(f"  -> background.meta.json (graph_sha256={bg_inputs['graph_sha256'][:12]}..., dur={total_dur})")

    if only is None or only == "video":
        checked = [s for s in scenes if only_scene is None or s["id"] == only_scene]
        missing_v = [s["id"] for s in checked if not (VIDEOS_DIR / f"scene_{s['id']}.mp4").exists()]
        if missing_v:
            die(f"missing videos for scenes: {missing_v}")
    if (only is None or only == "audio") and not background.exists():
        die(f"missing {background}")
    made = 1 if only_scene is not None else len(scenes)
    print(f"\n[03] DONE: {made} video(s) + background.wav -> далі 03b_lipsync.py")


if __name__ == "__main__":
    main()
