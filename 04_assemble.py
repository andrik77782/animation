"""
04_assemble.py
Об'єднує відео, голос і фонову музику у фінальний output/cartoon.mp4 через FFmpeg.
"""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
import artifacts  # noqa: E402  — sidecar-метадані свіжості (tools/artifacts.py)
import media  # noqa: E402
import workspace as wsmod  # noqa: E402

FPS = media.FPS

WS = wsmod.resolve()
SCENES_JSON = WS.scenes_json
AUDIO_GRAPH = WS.workflows_dir / "audio_workflow_api.json"
VIDEO_DIR = WS.videos_dir
AUDIO_DIR = WS.audio_dir
OUTPUT_DIR = WS.output_dir

# Вихід кроку 03b (не перезаписуємо вхідні відео 03)
LIPSYNC_SUFFIX = "_lipsync.mp4"

# Легкий фільм-грейд (єдиний кольоровий профіль + шум) — вимога проєкту
# intensity у vibrance — діапазон [-2, 2] (ffmpeg 9.1); 12 падає з "Result too large".
GRADE = "eq=contrast=1.03:saturation=1.06,vibrance=intensity=0.15,noise=alls=4:allf=t+u,vignette=PI/5"


def background_problem(meta_inputs: dict, cur_sha: str, want_total: float):
    """None = фон свіжий; інакше — людське повідомлення про проблему.

    Чиста функцiя: лише зліпок входiв, хеш графа i бажана тривалiсть — без
    файлової системи та мережi, тож її можна покрити тестами (tests/test_background_gate.py).
    """
    if meta_inputs.get("graph_sha256") != cur_sha:
        return ("background.wav застарiлий — згенерований iншою версiєю "
                f"{AUDIO_GRAPH.name}. Запусти 03_comfy_runner.py --force.")
    try:
        duration = float(meta_inputs.get("duration", 0))
    except (TypeError, ValueError):
        return "background.meta.json: duration не число — перегенеруй фон."
    if abs(duration - want_total) > 0.01:
        return (f"background.wav згенеровано на {duration} с, а формула дає {want_total} с. "
                f"Запусти 03_comfy_runner.py --force.")
    if "prompt" in meta_inputs and meta_inputs["prompt"] != media.MUSIC_PROMPT:
        return "background.wav згенеровано з iншим музичним промптом — Run 03_comfy_runner.py --force."
    if "seed" in meta_inputs and meta_inputs["seed"] != media.MUSIC_SEED:
        return "background.wav згенеровано з iншим seed — Run 03_comfy_runner.py --force."
    return None


def main():
    if not SCENES_JSON.exists():
        print(f"ERROR: {SCENES_JSON} not found.")
        sys.exit(1)

    with open(SCENES_JSON, "r", encoding="utf-8") as f:
        scenes = json.load(f)
    if not isinstance(scenes, list):          # контракт — plain list (див. verify_audio)
        print(f"ERROR: {SCENES_JSON.name}: корiнь муси бути list, а тут {type(scenes).__name__} "
              f"— перегенеруй через 01_generate_voice.py")
        sys.exit(1)

    # Детермiнованi тривалостi з ФОРМУЛИ кадрiв — саме вони є контрактом. ffprobe
    # лишається для filter_complex (там реальнi числа доречнi), а для перевiрок — формула.
    want = {s["id"]: round(media.ltx_frames(s["duration"]) / FPS, 3) for s in scenes}

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    final_output = OUTPUT_DIR / "cartoon.mp4"

    background = AUDIO_DIR / "background.wav"
    # МІКС із фоном на volume=0.18 — вимога проєкту. Тихо деградувати до "voice only" не можна.
    if not background.exists():
        print(f"ERROR: {background.name} not found — без фону збірка не валідна. Запусти 03_comfy_runner.py.")
        sys.exit(1)


    n = len(scenes)

    # ---- СПОЧАТКУ перевіряємо ВСІ вхідники, і лише потім знімаємо тривалості ----
    # (інакше відсутній lipsync дає трейсбек замість людського "Run 03b_lipsync.py first")
    # inputs: 0..n-1 = scene videos, далі voice, далі background
    inputs = []
    for s in scenes:
        vp = VIDEO_DIR / f"scene_{s['id']}{LIPSYNC_SUFFIX}"
        if not vp.exists():
            print(f"ERROR: {vp} not found. Run 03b_lipsync.py first.")
            sys.exit(1)
        inputs.extend(["-i", str(vp)])

    voice_inputs = []
    for s in scenes:
        vf = WS.root / s["voice_file"]
        if not vf.exists():
            print(f"ERROR: {vf} not found. Run 01_generate_voice.py first.")
            sys.exit(1)
        voice_inputs.extend(["-i", str(vf)])

    # Свіжість кожного lipsync-файла: зліпок входів пише 03b; тут звіряємо його з
    # реальними вхідниками — «файл існує» більше не є підставою для збірки.
    for s in scenes:
        if not s.get("sha256"):
            print(f"ERROR: scenes.json: scene_{s['id']} без sha256 — Run 01 first.")
            sys.exit(1)
        try:
            audio_sha = media.pcm_sha256(WS.root / s["voice_file"])
        except Exception as exc:
            print(f"ERROR: scene_{s['id']}: не вдалося прочитати {s['voice_file']} як WAV ({exc}) — Run 01 first.")
            sys.exit(1)
        if audio_sha != s["sha256"]:
            print(f"ERROR: {s['voice_file']} застаріле (sha256 не збігається зі scenes.json) — Run 01 first.")
            sys.exit(1)
        vin = VIDEO_DIR / f"scene_{s['id']}.mp4"
        if not vin.exists():
            print(f"ERROR: {vin} not found. Run 03 first.")
            sys.exit(1)
        expected = {"kind": "lipsync", "video_sha256": artifacts.sha256_file(vin),
                    "audio_sha256": s["sha256"], "audio_duration": round(float(s["duration"]), 3),
                    "fps": FPS}
        if not artifacts.is_fresh(VIDEO_DIR / f"scene_{s['id']}{LIPSYNC_SUFFIX}", expected):
            print(f"ERROR: scene_{s['id']}{LIPSYNC_SUFFIX} застарілий — Run 03b_lipsync.py --force.")
            sys.exit(1)

    # Тривалості беремо з РЕАЛЬНИХ файлів через ffprobe, а не з копії формули:
    # якщо хтось змінить правило кадрів, 04 не обріже голос і таймлайн не поїде.
    scene_secs = [media.probe_duration(VIDEO_DIR / f"scene_{s['id']}{LIPSYNC_SUFFIX}") for s in scenes]
    total_dur = round(sum(scene_secs), 3)  # реальна довжина відео (8k+1 @ 24 fps)
    print(f"Scene video lengths @ {FPS}fps: {[round(x, 3) for x in scene_secs]} total {total_dur}s")

    # Пер-сценний гейт: реальна тривалiсть має совпадати з формулою. Ловить зламаний
    # таймлайн ДО збiрки, інакше голос обрiжеться на серединi слова і це видно лише в кiнці.
    for s, sec in zip(scenes, scene_secs):
        if abs(sec - want[s["id"]]) > 0.2:
            print(f"ERROR: scene_{s['id']}{LIPSYNC_SUFFIX} {sec:.3f}s != {want[s['id']]:.3f}s "
                  f"(frames/{FPS}) — 03/03b зламали таймлайн")
            sys.exit(1)

    # Music input (-stream_loop замість aloop=size=2e9 — без аллокації на 2 мільярди семплів)
    voice_inputs.extend(["-stream_loop", "-1", "-i", str(background)])

    all_inputs = inputs + voice_inputs

    # Build filter_complex
    # Video: concat all n scene videos
    v_parts = []
    for i in range(n):
        v_parts.append(f"[{i}:v]setpts=PTS-STARTPTS,{GRADE}[v{i}]")
    v_labels = "".join(f"[v{i}]" for i in range(n))
    fc = ";".join(v_parts) + ";" + f"{v_labels}concat=n={n}:v=1:a=0[vout]"

    # Audio: take voice from separate inputs (n..2n-1), then optional music (2n)
    voice_start = n
    a_parts = []
    for i in range(n):
        a_parts.append(f"[{voice_start + i}:a]apad,atrim=duration={scene_secs[i]:.3f},asetpts=PTS-STARTPTS[a{i}]")
    a_labels = "".join(f"[a{i}]" for i in range(n))
    fc += ";" + ";".join(a_parts) + ";" + f"{a_labels}concat=n={n}:v=0:a=1[voice]"

    music_idx = voice_start + n  # index of background music input
    fc += (f";[{music_idx}:a]atrim=duration={total_dur:.3f}," 
           f"asetpts=PTS-STARTPTS,volume=0.18[music];"
           f"[voice][music]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[aout]")

    # ---- захист від застарілого фону (метафайл пише 03_comfy_runner.py) ----
    meta = artifacts.read_meta(background)
    if meta is None:
        print(f"ERROR: {background.name} без метафайлу background.meta.json — не можна підтвердити "
              f"свiжостi фону. Запусти 03_comfy_runner.py --force.")
        sys.exit(1)
    meta_inputs = meta.get("inputs") if isinstance(meta.get("inputs"), dict) else meta
    if not AUDIO_GRAPH.exists():
        print(f"ERROR: {AUDIO_GRAPH.name} not found — неможливо пiдтвердити версiю фону.")
        sys.exit(1)
    cur_sha = hashlib.sha256(AUDIO_GRAPH.read_bytes()).hexdigest()
    want_total = round(sum(media.ltx_frames(s["duration"]) / FPS for s in scenes), 3)  # детермiнована довжина серiї (не ffprobe)
    problem = background_problem(meta_inputs, cur_sha, want_total)
    if problem:
        print(f"ERROR: {problem}")
        sys.exit(1)
    if meta.get("artifact_sha256") and meta["artifact_sha256"] != artifacts.sha256_file(background):
        print(f"ERROR: {background.name} змінено після генерацiї — Run 03_comfy_runner.py --force.")
        sys.exit(1)

    print("Assembling final cartoon ...")
    try:
        ffmpeg = media.require_ffmpeg()
    except RuntimeError as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)
    tmp_final = OUTPUT_DIR / ".cartoon.tmp.mp4"
    if tmp_final.exists():
        tmp_final.unlink()
    cmd = [
        ffmpeg, "-y", *all_inputs,
        "-filter_complex", fc,
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "20",
        "-c:a", "aac", "-b:a", "192k",
        "-r", str(FPS),
        str(tmp_final)
    ]

    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"FFmpeg error:\n{result.stderr[-2000:]}")
        tmp_final.unlink(missing_ok=True)
        sys.exit(1)

    os.replace(str(tmp_final), final_output)
    final_inputs = {
        "kind": "final_cartoon",
        "lipsync": [artifacts.sha256_file(VIDEO_DIR / f"scene_{s['id']}{LIPSYNC_SUFFIX}") for s in scenes],
        "voice": [s["sha256"] for s in scenes],
        "background_sha256": artifacts.sha256_file(background),
        "audio_graph_sha256": hashlib.sha256(AUDIO_GRAPH.read_bytes()).hexdigest(),
        "fps": FPS,
        "grade": GRADE,
        "total_duration": total_dur,
    }
    artifacts.write_meta(final_output, final_inputs)

    print(f"\nDone! Final cartoon saved to: {final_output}")


if __name__ == "__main__":
    main()
