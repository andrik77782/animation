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
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
import media  # noqa: E402  — єдине джерело формули кадрів, ffprobe і preflight VRAM
VIDEOS_DIR = ROOT / "videos"
IMAGES_DIR = ROOT / "images"
AUDIO_DIR = ROOT / "audio"
WORKFLOWS_DIR = ROOT / "workflows"
SCENES_JSON = ROOT / "scenes.json"
PROMTS_TXT = ROOT / "promts.txt"

VIDEO_GRAPH = WORKFLOWS_DIR / "video_i2v_api.json"
AUDIO_GRAPH = WORKFLOWS_DIR / "audio_workflow_api.json"
VALIDATOR = ROOT / "tools" / "validate_workflow.py"

COMFYUI = "http://127.0.0.1:8188"
FPS = 24
MUSIC_PROMPT = (
    "cheerful playful children's background music, ukulele, acoustic guitar, "
    "soft claps, bright and light, storybook tone"
)
MEDIA_EXTS = (".mp4", ".webm", ".mov", ".wav", ".mp3", ".flac")


def die(msg: str):
    print(f"ERROR: {msg}")
    sys.exit(1)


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
                key = int(line[len("[motion_") : line.index("]")])
                out[key] = line[line.index("]") + 1 :].strip()
    return out


def comfy_up() -> bool:
    try:
        return requests.get(f"{COMFYUI}/system_stats", timeout=5).status_code == 200
    except Exception:
        return False


def load_graph(path: Path) -> dict:
    wf = json.load(open(path, encoding="utf-8"))
    if isinstance(wf, dict) and "workflow" in wf and isinstance(wf["workflow"], dict):
        wf = wf["workflow"]
    return wf


def substitute(graph: dict, mapping: dict) -> dict:
    """Плейсхолдери підставляються ЗБЕРЕЖЕННЯМ ТИПУ: `"{{X}}"` -> число, якщо int/float."""
    s = json.dumps(graph, ensure_ascii=False)
    before = set(re.findall(r"\{\{(\w+)\}\}", s))
    for k, v in mapping.items():
        s = s.replace('"' + "{{" + k + "}}" + '"', json.dumps(v, ensure_ascii=False))
        s = s.replace("{{" + k + "}}", str(v))
    # Пропущений ключ ранiше вилiтав 400 вiд /prompt — уже ПІСЛЯ аплоадiв. Ловимо тут.
    if "{{" in s:
        raise RuntimeError(f"substitute: незаповненi плейсхолдери {sorted(before - set(mapping))}")
    return json.loads(s)


def gate_validate(graph_path: Path):
    r = subprocess.run(
        [sys.executable, str(VALIDATOR), "--wf", str(graph_path), "--server", COMFYUI, "--quiet"],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        print((r.stdout or "") + (r.stderr or ""))
        die(f"validate_workflow gate FAILED for {graph_path.name}")
    print(f"  [gate] {graph_path.name}: OK")


def upload_file(path: Path) -> str:
    """ComfyUI приймає зображення й аудіо через /upload/image; файл падає в input/."""
    with open(path, "rb") as f:
        r = requests.post(f"{COMFYUI}/upload/image", files={"image": (path.name, f)},
                           data={"overwrite": "true"}, timeout=120)
    r.raise_for_status()
    return r.json()["name"]


def download_output(fname: str, subfolder: str, ftype: str, output_dir: Path, prefix: str) -> Path:
    url = f"{COMFYUI}/view?filename={fname}&subfolder={subfolder}&type={ftype}"
    target = output_dir / f"{prefix}_{fname}"
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=300) as resp, open(target, "wb") as fo:
        shutil.copyfileobj(resp, fo)
    print(f"  [OK] saved {target}")
    return target


def run_workflow(wf: dict, output_dir: Path, prefix: str, wait_timeout: int = 5400) -> list:
    """Посилає workflow на ComfyUI, чекає, завантажує медіа. Без тихих стабів."""
    r = requests.post(f"{COMFYUI}/prompt", json={"prompt": wf}, timeout=30)
    r.raise_for_status()
    pid = r.json()["prompt_id"]
    print(f"  ComfyUI prompt_id: {pid}")

    deadline = time.time() + wait_timeout
    while time.time() < deadline:
        h = requests.get(f"{COMFYUI}/history/{pid}", timeout=10).json()
        if pid in h:
            entry = h[pid]
            status = entry.get("status", {})
            if not status.get("completed") and "messages" in status:
                for m in status["messages"]:
                    if m and m[0] == "execution_error":
                        raise RuntimeError(f"ComfyUI error: {m[1].get('exception_message', m)}")
            files = []
            for node in entry.get("outputs", {}).values():
                for key in ("images", "gifs", "audio"):
                    for item in node.get(key, []):
                        name = item.get("filename") or ""
                        if name and name.lower().endswith(MEDIA_EXTS):
                            files.append(download_output(
                                item["filename"], item.get("subfolder", ""),
                                item.get("type", "output"), output_dir, prefix))
            if files:
                return files
            if status.get("completed"):
                raise RuntimeError("Workflow finished but no media outputs found.")
        time.sleep(3)
    raise TimeoutError(f"ComfyUI task {pid} timed out after {wait_timeout}s")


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
        if out.exists() and not force:
            print(f"[{idx+1}] {out.name} вже існує. Пропуск.")
            continue
        keyframe = IMAGES_DIR / f"scene_{idx}.png"
        if not keyframe.exists():
            die(f"missing keyframe {keyframe} — спочатку 02_generate_images.py")
        voice = AUDIO_DIR / f"scene_{idx}.wav"
        if not voice.exists():
            die(f"missing voice {voice} — спочатку 01_generate_voice.py")
        uploaded_img = upload_file(keyframe)
        uploaded_aud = upload_file(voice)
        print(f"  [IMG] {keyframe.name} -> {uploaded_img}")
        print(f"  [AUD] {voice.name} -> {uploaded_aud}")
        mapping = {
            "IMAGE": uploaded_img,
            "AUDIO": uploaded_aud,
            "PROMPT": motions.get(idx) or s["text"],
            "DURATION": round(s["duration"], 3),
            "FRAMES": str(media.ltx_frames(s["duration"])),  # ComfyMathExpression приймає STRING, не int
            "SCENE": idx,
        }
        print(f"  [SEND] scene_{idx}: frames={mapping['FRAMES']}  prompt={mapping['PROMPT']}")
        files = run_workflow(substitute(load_graph(VIDEO_GRAPH), mapping), VIDEOS_DIR, f"scene_{idx}")
        vids = [f for f in files if f.suffix.lower() in (".mp4", ".webm", ".mov")]
        if not vids:
            die(f"scene_{idx}: ComfyUI не повернув відео")
        shutil.move(str(vids[0]), out)
        # Детермінований захист контракту lip-sync: відео не може бути коротшим за аудіо.
        vd = media.probe_duration(out)
        ad = media.probe_duration(voice)
        if vd + 1.0 / FPS < ad:
            die(f"scene_{idx}: відео {vd:.3f}s коротше за аудіо {ad:.3f}s — кадри з'їдено, перевірте media.ltx_frames")
        print(f"  -> {out.name} ({vd:.3f}s, audio {ad:.3f}s)")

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
        if background.exists() and not force:
            print(f"  [skip] {background.name} — iснує")
        else:
            print(f"  [SEND] background: duration={total_dur}s  seed=42  prompt={MUSIC_PROMPT}")
            graph = substitute(load_graph(AUDIO_GRAPH), {
                "PROMPT": MUSIC_PROMPT,
                "DURATION": total_dur,
                "SEED": 42,
                "PREFIX": "background",
            })
            files = run_workflow(graph, AUDIO_DIR, "audio")
            wavs = [f for f in files if f.suffix.lower() in (".wav", ".flac")]
            if not wavs:
                die("YuE2 workflow не повернув audio (.wav/.flac)")
            src = wavs[0]
            if src.suffix.lower() == ".wav":
                shutil.copy2(src, background)
            else:
                # YuE2 відає flac; 04 очікує саме background.wav. Транскодуємо, а не перейменовуємо:
                # назва не повинна брехати, навіть якщо ffmpeg читає файл за вмістом.
                subprocess.run([media.FFMPEG, "-y", "-i", str(src), str(background)],
                               capture_output=True, text=True, check=True)
            print(f"  -> background.wav <- {src.name}")
            # Метадані свіжості: 04 відмовиться міксувати фон, згенерований іншим графом/іншої довжини.
            meta = {
                "graph": AUDIO_GRAPH.name,
                "graph_sha256": hashlib.sha256(AUDIO_GRAPH.read_bytes()).hexdigest(),
                "prompt": MUSIC_PROMPT,
                "seed": 42,
                "duration": total_dur,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            (AUDIO_DIR / "background.meta.json").write_text(
                json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"  -> background.meta.json (graph_sha256={meta['graph_sha256'][:12]}..., dur={total_dur})")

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
