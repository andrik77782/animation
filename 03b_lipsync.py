"""
03b_lipsync.py — крок 4 пайплайну (за рішенням техліда: БЕЗ LatentSync-ноди).

Рух губ уже згенеровано на кроці 03 нативним AV-шляхом LTX-2.3
(audio/scene_{id}.wav заходить у граф через LoadAudio -> LTXVReferenceAudio).
Але аудіо, яке повертає LTX AudioVAE, спотворює українську озвучку Lada TTS,
тому цей крок робить детерміновану заміну звукової доріжки:

    videos/scene_{id}.mp4 (відео) + audio/scene_{id}.wav (чистий TTS)
        -> videos/scene_{id}_lipsync.mp4   (вхідні файли не перезаписуються)

24 fps, -c:v copy (кадри LTX не перекодуємо), аудіо-доріжка вирівнюється по відео
(apad/tpad). Без заглушок: відсутні входи = помилка.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
import artifacts  # noqa: E402  — sidecar-метадані свіжості (tools/artifacts.py)
import media  # noqa: E402  - FFMPEG/FFPROBE/FPS з спильного модуля
import workspace as wsmod  # noqa: E402
from comfy import die  # noqa: E402  — спільний клієнт ComfyUI

WS = wsmod.resolve()
VIDEOS_DIR = WS.videos_dir
AUDIO_DIR = WS.audio_dir
SCENES_JSON = WS.scenes_json

FPS = media.FPS


def dur(path: Path) -> float:
    return media.probe_duration(path)


def main():
    force = "--force" in sys.argv
    if not SCENES_JSON.exists():
        die(f"{SCENES_JSON} not found")
    scenes = json.load(open(SCENES_JSON, encoding="utf-8"))
    if not isinstance(scenes, list):    # контракт — plain list (див. verify_audio)
        print(f"ERROR: {SCENES_JSON.name}: корiнь муси бути list, а тут {type(scenes).__name__} "
              f"— перегенеруй через 01_generate_voice.py")
        sys.exit(1)

    done = 0
    for s in scenes:
        sid = s["id"]
        vin = VIDEOS_DIR / f"scene_{sid}.mp4"
        ain = AUDIO_DIR / f"scene_{sid}.wav"
        out = VIDEOS_DIR / f"scene_{sid}_lipsync.mp4"
        if not vin.exists():
            die(f"missing {vin} — спочатку 03_comfy_runner.py")
        if not ain.exists():
            die(f"missing {ain} — спочатку 01_generate_voice.py")
        if not s.get("sha256"):
            die(f"scene_{sid}: scenes.json без sha256 — перегенеруй 01")
        try:
            audio_sha = media.pcm_sha256(ain)
        except Exception as exc:
            die(f"scene_{sid}: не вдалося прочитати {ain} як WAV ({exc}) — перегенеруй 01")
        if audio_sha != s["sha256"]:
            die(f"scene_{sid}: audio не відповідає scenes.json — перегенеруй 01")
        inputs = {
            "kind": "lipsync",
            "video_sha256": artifacts.sha256_file(vin),
            "audio_sha256": s["sha256"],
            "audio_duration": round(float(s["duration"]), 3),
            "fps": FPS,
        }
        if out.exists() and not force:
            if artifacts.is_fresh(out, inputs):
                print(f"[skip] {out.name} — існує, входи не змінилися")
                done += 1
                continue
            print(f"[stale] {out.name} — входи змінилися, перегенеровую")

        vd, ad = dur(vin), dur(ain)
        # відео LTX довший за аудіо (8k+1) -> добиваємо аудіо тишею до довжини відео
        filt = "[1:a]apad,asetpts=PTS-STARTPTS[a]"
        if ad > vd:
            # якщо раптом аудіо довший — подовжуємо останній кадр відео
            filt = f"[0:v]tpad=stop_mode=clone:stop_duration={ad - vd + 1/FPS:.3f}[v];[1:a]apad,asetpts=PTS-STARTPTS[a]"
            vmap = "[v]"
        else:
            vmap = "0:v:0"

        # Атомарний вихід: ffmpeg пише у tmp і лише потім публікується через os.replace —
        # старий out лишається цілим, якщо ffmpeg впав.
        tmp_out = out.with_name(out.stem + ".tmp" + out.suffix)
        if tmp_out.exists():
            tmp_out.unlink()
        try:
            ffmpeg = media.require_ffmpeg()
        except RuntimeError as exc:
            die(f"scene_{sid}: {exc}")
        cmd = [
            ffmpeg, "-y", "-i", str(vin), "-i", str(ain),
            "-filter_complex", filt,
            "-map", vmap, "-map", "[a]",
            "-c:v", "copy" if vmap == "0:v:0" else "libx264",
            "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k",
            "-shortest",
            str(tmp_out),
        ]
        print(f"[lipsync] scene_{sid}: {vin.name} ({vd:.2f}s) + {ain.name} ({ad:.2f}s)")
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            print(r.stderr[-1500:])
            tmp_out.unlink(missing_ok=True)
            die(f"ffmpeg failed for scene_{sid}")
        if not tmp_out.exists():
            die(f"ffmpeg produced no output for scene_{sid}")
        os.replace(str(tmp_out), out)
        artifacts.write_meta(out, inputs)
        print(f"  -> {out.name}")
        done += 1

    if done < len(scenes):
        die(f"lipsync completed for only {done}/{len(scenes)} scenes")
    print(f"\n[03b] DONE: {done} файлів -> далі 04_assemble.py")


if __name__ == "__main__":
    main()
