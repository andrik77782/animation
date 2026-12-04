#!/usr/bin/env python3
"""verify_audio.py — локальна самоперевірка кроку 01 (без ComfyUI).

Перевіряє контракт audio/scene_{id}.wav + scenes.json та ловить заглушки:
тишу, чистий тон, кліпінг, дублікати й застарілі файли (sha256).

    python verify_audio.py            # повний звіт
    python verify_audio.py --quiet    # тільки підсумок (для run_pipeline.py)

Будь-який FAIL -> exit 1.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import wave
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))
import media  # noqa: E402  — єдине джерело правди для медіа-вимірювань
import workspace as wsmod  # noqa: E402

WS = wsmod.resolve()
AUDIO_DIR = WS.audio_dir
SCENES_JSON = WS.scenes_json
VOICES_FILE = WS.input_path("voices.json")
FULL_DIALOGUE = AUDIO_DIR / "full_dialogue.wav"

EXPECTED_SCENES = WS.expected_scenes()
EXPECTED_IDS = list(range(EXPECTED_SCENES))
ENGINES = ("holos", "ukrainian-tts")
BASE_REQUIRED_KEYS = (
    "id", "text", "character", "voice", "stress", "engine", "voice_file",
    "duration", "start_sec", "end_sec", "sample_rate", "sha256",
)
HOLOS_REQUIRED_KEYS = ("ref_sha256", "phonemes_sha256")
MIN_REF_DURATION = 6.0       # VoiceEncoder обрізає на 30 с
MAX_REF_DURATION = 30.0

MIN_PEAK = 0.05              # -26 dBFS: нижче — тиша/заглушка
MIN_VOICED_FRACTION = 0.35   # частка озвучених семплів за librosa.effects.split
FLATNESS_RANGE = (1e-4, 0.6) # чистий тон має майже нульову flatness
MAX_CLIPPING_FRACTION = 0.005
MAX_PAIRWISE_CORR = 0.999
DURATION_TOL = 0.02
CONTINUITY_TOL = 0.002
FULL_DIALOGUE_TOL = 0.05


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []

    def fail(self, msg: str) -> None:
        self.errors.append(msg)
        print(f"[FAIL] {msg}")

    def check(self, condition: bool, msg: str) -> bool:
        if not condition:
            self.fail(msg)
        return condition


def as_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def pcm_sha256(path: Path) -> str:
    with wave.open(str(path), "rb") as wf:
        pcm = wf.readframes(wf.getnframes())
    return hashlib.sha256(pcm).hexdigest()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def wav_header(path: Path) -> tuple[int, int, int, int]:
    with wave.open(str(path), "rb") as wf:
        return wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes()


def main() -> None:
    parser = argparse.ArgumentParser(description="Самоперевірка аудіо-кроку 01")
    parser.add_argument("--quiet", action="store_true", help="тільки підсумок")
    args = parser.parse_args()

    report = Report()

    if not SCENES_JSON.exists():
        report.fail(f"{SCENES_JSON.name} not found")
    if not VOICES_FILE.exists():
        report.fail(f"{VOICES_FILE.name} not found")
    if not FULL_DIALOGUE.exists():
        report.fail(f"{FULL_DIALOGUE} not found")
    if report.errors:
        print(f"\n[verify_audio] FAIL: {len(report.errors)} errors")
        sys.exit(1)

    try:
        scenes = json.loads(SCENES_JSON.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        report.fail(f"{SCENES_JSON.name}: невалідний JSON: {exc}")
        scenes = None
    try:
        voices_cfg = json.loads(VOICES_FILE.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        report.fail(f"{VOICES_FILE.name}: невалідний JSON: {exc}")
        voices_cfg = {}

    if not isinstance(scenes, list):
        report.fail(f"{SCENES_JSON.name}: корінь мусить бути list")
        scenes = []
    if not isinstance(voices_cfg, dict):
        report.fail(f"{VOICES_FILE.name}: корінь мусить бути object")
        voices_cfg = {}

    poem_path = WS.poem
    poem = ([ln.strip() for ln in poem_path.read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
            if poem_path.exists() else [])
    report.check(len(poem) == EXPECTED_SCENES,
                 f"poem.txt: очікується {EXPECTED_SCENES} непорожніх рядків, знайдено {len(poem)}")
    if not poem_path.exists():
        report.fail(f"{poem_path}: не знайдено у {WS.root} — епізод без poem.txt")

    expected_sr = voices_cfg.get("sample_rate")
    report.check(expected_sr == 22050, f"{VOICES_FILE.name}: sample_rate={expected_sr!r}, очікується 22050")

    engine = voices_cfg.get("engine")
    report.check(engine in ENGINES,
                 f"{VOICES_FILE.name}: engine={engine!r} не підтримується (допустимі: {', '.join(ENGINES)})")

    # Референс голосу власника — єдиний дозволений вхід для клонування.
    holos_ref: dict | None = None
    if engine == "holos":
        ref_cfg = voices_cfg.get("reference")
        if not isinstance(ref_cfg, dict) or not ref_cfg.get("wav"):
            report.fail(f"{VOICES_FILE.name}: engine='holos' без reference.wav")
        else:
            ref_path = WS.input_path(str(ref_cfg["wav"]))
            if not report.check(ref_path.exists(), f"reference: {ref_cfg['wav']} не знайдено"):
                ref_path = None
            if ref_path is not None:
                ref_channels, ref_width, ref_rate, ref_frames = wav_header(ref_path)
                ref_dur = ref_frames / float(ref_rate) if ref_rate else 0.0
                report.check(MIN_REF_DURATION <= ref_dur <= MAX_REF_DURATION,
                             f"reference: {ref_dur:.2f}s поза {MIN_REF_DURATION:.0f}..{MAX_REF_DURATION:.0f}s")
                holos_ref = {
                    "path": ref_path,
                    "sha256": file_sha256(ref_path),
                    "duration": ref_dur,
                    "name": ref_path.stem,
                }

    report.check(len(scenes) == EXPECTED_SCENES,
                 f"{SCENES_JSON.name}: очікується {EXPECTED_SCENES} сцен, знайдено {len(scenes)}")
    ids = [s.get("id") for s in scenes if isinstance(s, dict)]
    report.check(ids == EXPECTED_IDS, f"{SCENES_JSON.name}: id мусить бути {EXPECTED_IDS}, отримано {ids}")

    phonemize = None
    if engine == "holos":
        try:
            import phonemize_uk as phonemize  # tools/ уже в sys.path
        except Exception as exc:
            report.fail(f"phonemize_uk не імпортується: {exc}")

    signals: dict[int, np.ndarray] = {}
    sha_by_id: dict[int, str] = {}
    scene_paths: dict[int, Path] = {}
    rows: list[str] = []

    for scene in scenes:
        if not isinstance(scene, dict):
            report.fail(f"{SCENES_JSON.name}: запис сцени мусить бути object")
            continue
        sid = scene.get("id")
        required = BASE_REQUIRED_KEYS + (HOLOS_REQUIRED_KEYS if engine == "holos" else ())
        missing = [k for k in required if k not in scene]
        if missing:
            report.fail(f"scene id={sid}: відсутні поля {missing}")
            continue
        if not report.check(scene.get("engine") == engine,
                            f"scene {sid}: engine={scene.get('engine')!r} != "
                            f"voices.json engine={engine!r} (перегенеруй 01)"):
            continue
        if engine == "holos" and holos_ref is not None:
            report.check(scene["voice"] == f"clone:{holos_ref['name']}",
                         f"scene {sid}: voice={scene['voice']!r}, "
                         f"очікується 'clone:{holos_ref['name']}'")
            report.check(scene["ref_sha256"] == holos_ref["sha256"],
                         f"scene {sid}: ref_sha256 не відповідає {holos_ref['path'].name} "
                         f"(референс замінено без перегенерації)")
            if phonemize is not None:
                try:
                    phonemes = phonemize.to_phonemes(scene["text"])
                except Exception as exc:
                    report.fail(f"scene {sid}: фонемізація не вдалася: {exc}")
                else:
                    expected_ph = hashlib.sha256(phonemes.encode("utf-8")).hexdigest()
                    report.check(scene["phonemes_sha256"] == expected_ph,
                                 f"scene {sid}: phonemes_sha256 не збігається — text застарів")

        rel = scene["voice_file"]
        expected_rel = f"audio/scene_{sid}.wav"
        if not report.check(rel == expected_rel, f"scene {sid}: voice_file='{rel}', очікується '{expected_rel}'"):
            continue
        path = WS.root / rel
        if not report.check(path.exists(), f"scene {sid}: файл не існує: {rel}"):
            continue
        scene_paths[sid] = path
        if len(poem) == EXPECTED_SCENES and isinstance(sid, int) and 0 <= sid < len(poem):
            report.check(scene["text"] == poem[sid],
                         f"scene {sid}: text у scenes.json != poem.txt (перегенеруй 01)")

        channels, width, rate, nframes = wav_header(path)
        report.check(channels == 1, f"scene {sid}: каналів {channels}, очікується 1")
        report.check(width == 2, f"scene {sid}: ширина семплу {width} байт, очікується 2 (PCM16)")
        report.check(rate == expected_sr, f"scene {sid}: sample_rate={rate}, voices.json={expected_sr}")
        report.check(scene["sample_rate"] == rate, f"scene {sid}: scenes.json sample_rate={scene['sample_rate']} != {rate}")

        actual_dur = nframes / float(rate) if rate else 0.0
        declared = as_float(scene["duration"])
        if declared is None:
            report.fail(f"scene {sid}: duration={scene['duration']!r} не число")
        else:
            report.check(abs(actual_dur - declared) <= DURATION_TOL,
                         f"scene {sid}: duration={declared} != фактична {actual_dur:.3f}")

        digest = pcm_sha256(path)
        sha_by_id[sid] = digest
        report.check(digest == scene["sha256"], f"scene {sid}: sha256 не збігається — аудіо застаріле")

        y, sr = sf.read(str(path), dtype="float32", always_2d=False)
        if y.ndim > 1:
            y = y.mean(axis=1)
        y = np.asarray(y, dtype=np.float32).reshape(-1)
        if not report.check(y.size > 0, f"scene {sid}: порожній PCM"):
            continue
        if not report.check(sr == rate, f"scene {sid}: soundfile sr={sr} != wave {rate}"):
            continue

        peak = float(np.max(np.abs(y)))
        report.check(peak >= MIN_PEAK, f"scene {sid}: peak={peak:.4f} < {MIN_PEAK} (тиша/заглушка)")

        if peak < 1e-6:
            voiced = 0.0  # librosa.effects.split на чистій тиші не має опорного піку
        else:
            intervals = librosa.effects.split(y, top_db=35)
            voiced = float(sum(int(e) - int(b) for b, e in intervals)) / float(y.size)
        report.check(voiced >= MIN_VOICED_FRACTION,
                     f"scene {sid}: voiced={voiced:.2%} < {MIN_VOICED_FRACTION:.0%} (тиша/заглушка)")

        flatness = float(np.mean(librosa.feature.spectral_flatness(y=y)))
        report.check(FLATNESS_RANGE[0] <= flatness <= FLATNESS_RANGE[1],
                     f"scene {sid}: spectral_flatness={flatness:.6f} поза {FLATNESS_RANGE} (тон/шум)")

        clipping = float(np.mean(np.abs(y) > 0.999))
        report.check(clipping < MAX_CLIPPING_FRACTION,
                     f"scene {sid}: clipping={clipping:.3%} >= {MAX_CLIPPING_FRACTION:.1%}")

        signals[sid] = y
        rows.append(
            f"{sid:>2} | {scene['character']:<9} | {scene['voice']:<8} | "
            f"{actual_dur:7.3f}s | {peak:5.3f} | {voiced:6.2%} | OK"
        )

    # Континуїтет таймлайну: без розривів і перекриттів (04 клеїть сцени впритул).
    for i, scene in enumerate(scenes):
        if not isinstance(scene, dict) or not all(k in scene for k in ("start_sec", "end_sec", "duration")):
            continue
        start = as_float(scene["start_sec"])
        end = as_float(scene["end_sec"])
        dur = as_float(scene["duration"])
        if start is None or end is None or dur is None:
            report.fail(f"scene {scene.get('id')}: start_sec/end_sec/duration мусять бути числами")
            continue
        if i == 0:
            report.check(abs(start) <= CONTINUITY_TOL, f"scene {scene['id']}: start_sec={start} != 0")
        else:
            prev = scenes[i - 1]
            prev_end = as_float(prev.get("end_sec")) if isinstance(prev, dict) else None
            if prev_end is None:
                report.fail(f"scene {scene['id']}: попередній end_sec не число")
            else:
                report.check(abs(start - prev_end) <= CONTINUITY_TOL,
                             f"scene {scene['id']}: start_sec={start} != попередній end_sec={prev_end}")
        report.check(abs(end - (start + dur)) <= CONTINUITY_TOL,
                     f"scene {scene['id']}: end_sec != start_sec + duration")

    # Дублікати: один рядок, скопійований п'ять разів, — це заглушка.
    report.check(len(sha_by_id) == EXPECTED_SCENES, "не всі сцени дійшли до перевірки sha256")
    digests = list(sha_by_id.values())
    report.check(len(set(digests)) == len(digests), "є сцени з однаковим sha256 (копіпаста одного рядка)")

    # Попарна кореляція: різний текст не може бути тим самим сигналом.
    for i in sorted(signals):
        for j in sorted(signals):
            if j <= i:
                continue
            a, b = signals[i], signals[j]
            n = min(a.size, b.size)
            if n == 0:
                continue
            aa, bb = a[:n], b[:n]
            if float(np.std(aa)) < 1e-8 or float(np.std(bb)) < 1e-8:
                report.fail(f"scenes {i}/{j}: постійний сигнал (заглушка)")
                continue
            corr = float(np.corrcoef(aa, bb)[0, 1])
            report.check(abs(corr) < MAX_PAIRWISE_CORR,
                         f"scenes {i}/{j}: кореляція {corr:.4f} >= {MAX_PAIRWISE_CORR} (той самий сигнал)")

    # Спікер-ідентичність: вихід мусить бути ближчим до голосу власника, ніж до пресетів.
    identity_summary: tuple[float, float] | None = None
    if engine == "holos" and holos_ref is not None:
        try:
            import voice_identity
        except Exception as exc:
            report.fail(f"voice_identity не імпортується: {exc}")
        else:
            models_dir = ROOT / str(voices_cfg.get("models_dir") or "models/holos")
            encoder_path = models_dir / "voice_encoder.pt"
            presets_path = models_dir / "voices.pt"
            if not encoder_path.exists() or not presets_path.exists():
                report.fail(f"identity: немає {encoder_path.name}/{presets_path.name} у {models_dir}")
            elif not scene_paths:
                report.fail("identity: немає валідних сцен для перевірки голосу")
            else:
                try:
                    identity = voice_identity.analyze(
                        holos_ref["path"], scene_paths, encoder_path, presets_path)
                except Exception as exc:
                    report.fail(f"identity: не вдалося порахувати спікер-ембединги: {exc}")
                else:
                    voice_identity.write_report(identity, AUDIO_DIR / "voice_identity.json")
                    for row in identity["scenes"]:
                        report.check(
                            row["cos_to_reference"] >= voice_identity.IDENTITY_MIN_COS,
                            f"scene {row['id']}: cos(scene, ref)={row['cos_to_reference']:.4f} < "
                            f"{voice_identity.IDENTITY_MIN_COS} (це не голос власника)")
                        report.check(
                            row["preset_margin"] >= voice_identity.IDENTITY_PRESET_MARGIN,
                            f"scene {row['id']}: margin до пресета {row['preset_margin']:.4f} < "
                            f"{voice_identity.IDENTITY_PRESET_MARGIN} (тихий відкат на пресет)")
                    ref_row = identity["reference"]
                    report.check(
                        ref_row["cos_to_nearest_preset"] <= voice_identity.REFERENCE_MAX_PRESET_COS,
                        f"reference: cos(ref, пресет {ref_row['nearest_preset']})="
                        f"{ref_row['cos_to_nearest_preset']:.4f} > "
                        f"{voice_identity.REFERENCE_MAX_PRESET_COS} (схоже на пресетний голос)")
                    if identity["scenes"]:
                        identity_summary = (
                            min(r["cos_to_reference"] for r in identity["scenes"]),
                            min(r["preset_margin"] for r in identity["scenes"]),
                        )

    # full_dialogue.wav — похідний артефакт, downstream його не читає.
    full_dur = 0.0
    if FULL_DIALOGUE.exists():
        channels, width, rate, nframes = wav_header(FULL_DIALOGUE)
        report.check(channels == 1, f"full_dialogue: каналів {channels}, очікується 1")
        report.check(width == 2, f"full_dialogue: ширина {width} байт, очікується 2")
        report.check(rate == expected_sr, f"full_dialogue: sample_rate={rate}, voices.json={expected_sr}")
        full_dur = nframes / float(rate) if rate else 0.0
        durations = [as_float(s.get("duration")) for s in scenes if isinstance(s, dict)]
        sum_dur = sum(d for d in durations if d is not None)
        report.check(abs(full_dur - sum_dur) <= FULL_DIALOGUE_TOL,
                     f"full_dialogue: {full_dur:.3f}s != sum(duration) {sum_dur:.3f}s")
        try:
            probed = media.probe_duration(FULL_DIALOGUE)
            report.check(abs(probed - full_dur) <= FULL_DIALOGUE_TOL,
                         f"full_dialogue: ffprobe {probed:.3f}s != WAV header {full_dur:.3f}s")
        except Exception as exc:
            report.fail(f"full_dialogue: ffprobe не зміг прочитати файл: {exc}")

    if not args.quiet:
        print(f"{'id':>2} | {'character':<9} | {'voice':<8} | {'duration':>8} | {'peak':>5} | {'voiced':>6} | status")
        print("-" * 72)
        for row in rows:
            print(row)
        print("-" * 72)
        if identity_summary is not None:
            print(f"identity: min cos(scene, ref)={identity_summary[0]:.4f}, "
                  f"min margin={identity_summary[1]:.4f} -> audio/voice_identity.json")
        print("-" * 72)

    if report.errors:
        print(f"[verify_audio] FAIL: {len(report.errors)} errors")
        sys.exit(1)

    print(f"[verify_audio] OK: {len(scenes)}/{EXPECTED_SCENES} scenes, full_dialogue {full_dur:.3f}s")


if __name__ == "__main__":
    main()
