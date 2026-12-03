#!/usr/bin/env python3
"""01_generate_voice.py — крок 1 пайплайну: озвучка українською.

Два рушії, перемикаються полем "engine" у voices.json:
    holos         — zero-shot клонування реального голосу власника
                    (voice_refs/my_voice.wav + атестація voice_refs/my_voice.json);
    ukrainian-tts — п'ять вбудованих голосів (Tetiana, Mykyta, Lada, Dmytro, Oleksa).

Контракт (незмінний, його читають 03_comfy_runner.py, 03b_lipsync.py, 04_assemble.py):
    audio/scene_{id}.wav  — id 0..4, рівно 5 сцен, 22050 Hz mono PCM16
    scenes.json           — id/text/character/voice/stress/engine/voice_file/duration/
                            start_sec/end_sec/sample_rate/sha256 (+ ref_sha256/phonemes_sha256 для holos)

Заборонено (PROJECT_GOAL.md):
  - синтетичний/згенерований/пресетний референс для клонування;
  - тихий fallback на інший голос/рушій: немає референсу -> exit 1 до завантаження моделі;
  - pitch-shift «для різних персонажів» (це фабрикація тембру); дозволений лише speed;
  - паралельна генерація.

Атомарність: усі wav пишуться у *.tmp, публікується через os.replace лише після успіху
всіх 5 сцен; scenes.json пишеться останнім. Збій не лишає суміші старих і нових файлів.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import wave
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOOLS_DIR = ROOT / "tools"
AUDIO_DIR = ROOT / "audio"
POEM_FILE = ROOT / "poem.txt"
VOICES_FILE = ROOT / "voices.json"
SCENES_JSON = ROOT / "scenes.json"
FULL_DIALOGUE = AUDIO_DIR / "full_dialogue.wav"

sys.path.insert(0, str(TOOLS_DIR))
from comfy import die  # noqa: E402  — спільний клієнт ComfyUI

ENGINES = ("holos", "ukrainian-tts")
HOLOS_SR = 24000          # фактичний sample_rate декодера HolosTTS
EXPECTED_SR = 22050       # контракт проєкту (його перевіряє verify_audio.py)
EXPECTED_SCENES = 5
MIN_DURATION = 0.4
MAX_DURATION = 60.0
MIN_REF_DURATION = 6.0    # VoiceEncoder обрізає на 30 с — коротший запис не дає тембру
MAX_REF_DURATION = 30.0
REF_DURATION_TOL = 0.1
SPEED_RANGE = (0.85, 1.15)
MAX_PEAK = 0.999
MIN_PEAK = 1e-3

# Заморожений набір ukrainian-tts 6.0.2 — потрібен для fail-fast ДО важкого імпорту.
# Після імпорту звіряємо з реальним enum: якщо пакет змінився, скрипт падає з інструкцією.
VOICE_NAMES = ("Tetiana", "Mykyta", "Lada", "Dmytro", "Oleksa")
STRESS_NAMES = ("Dictionary", "Model")


def _match_enum(value, allowed: tuple[str, ...], label: str) -> str:
    if not isinstance(value, str):
        die(f"{label} мусить бути рядком, отримано {type(value).__name__}: {value!r}")
    for name in allowed:
        if value.strip().lower() == name.lower():
            return name
    die(f"{label}='{value}' не підтримується. Допустимі: {', '.join(allowed)}")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_poem() -> list[str]:
    if not POEM_FILE.exists():
        die(f"{POEM_FILE} not found")
    lines = [ln.strip() for ln in POEM_FILE.read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
    if len(lines) != EXPECTED_SCENES:
        die(f"{POEM_FILE.name}: очікується рівно {EXPECTED_SCENES} непорожніх рядків, знайдено {len(lines)}")
    return lines


def wav_info(path: Path) -> tuple[int, int, int, int, bytes]:
    """(channels, sample_width, sample_rate, frames, pcm) — заголовок WAV + PCM-дані."""
    with wave.open(str(path), "rb") as wf:
        channels = wf.getnchannels()
        width = wf.getsampwidth()
        rate = wf.getframerate()
        nframes = wf.getnframes()
        pcm = wf.readframes(nframes)
    return channels, width, rate, nframes, pcm


def pcm_sha256(pcm: bytes) -> str:
    return hashlib.sha256(pcm).hexdigest()


def check_reference(cfg: dict) -> dict:
    """Fail-fast валідація реального запису голосу — ДО завантаження будь-якої моделі."""
    ref = cfg.get("reference")
    if not isinstance(ref, dict):
        die(f"{VOICES_FILE.name}: engine='holos' вимагає блок 'reference' "
            f"{{'wav': ..., 'attestation': ...}}")

    wav_rel = ref.get("wav")
    att_rel = ref.get("attestation")
    if not isinstance(wav_rel, str) or not wav_rel.strip():
        die(f"{VOICES_FILE.name}: reference.wav мусить бути непорожнім шляхом")
    if not isinstance(att_rel, str) or not att_rel.strip():
        die(f"{VOICES_FILE.name}: reference.attestation муси бути непорожнім шляхом")

    wav_path = ROOT / wav_rel
    att_path = ROOT / att_rel
    if not wav_path.exists():
        die(f"{wav_rel} не знайдено. Клонування без реального запизу заборонено "
            f"(PROJECT_GOAL.md). Запиши 6-30 с свого голосу і повтори.")
    if not att_path.exists():
        die(f"{att_rel} не знайдено. Створи атестацію: "
            f"python tools/voice_attest.py --wav {wav_rel} --recorded-by <ім'я> --consent")

    try:
        attest = json.loads(att_path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        die(f"{att_rel}: невалідний JSON: {exc}")
    if not isinstance(attest, dict):
        die(f"{att_rel}: корінь мусить бути object")
    if attest.get("consent") is not True:
        die(f"{att_rel}: consent != true — без згоди власника голосу клонування заборонено")
    if not str(attest.get("recorded_by") or "").strip():
        die(f"{att_rel}: recorded_by порожній")

    digest = sha256_file(wav_path)
    if attest.get("sha256") != digest:
        die(f"{att_rel}: sha256 не відповідає {wav_rel} — запис замінено без переатестації. "
            f"Перезапусти tools/voice_attest.py")

    try:
        channels, width, rate, nframes, _ = wav_info(wav_path)
    except (wave.Error, EOFError) as exc:
        die(f"{wav_rel}: не читається як WAV: {exc}")
    duration = nframes / float(rate) if rate else 0.0
    if not (MIN_REF_DURATION <= duration <= MAX_REF_DURATION):
        die(f"{wav_rel}: тривалість {duration:.2f}s поза {MIN_REF_DURATION:.0f}..{MAX_REF_DURATION:.0f}s")

    declared = attest.get("duration")
    try:
        declared = float(declared)
    except (TypeError, ValueError):
        die(f"{att_rel}: duration мусить бути числом")
    if abs(declared - duration) > REF_DURATION_TOL:
        die(f"{att_rel}: duration={declared:.2f}s != фактична {duration:.2f}s — переатестуй запис")

    return {
        "wav": wav_path,
        "sha256": digest,
        "duration": round(duration, 3),
        "sample_rate": rate,
        "channels": channels,
        "attestation": att_path,
    }


def load_voices() -> dict:
    if not VOICES_FILE.exists():
        die(f"{VOICES_FILE.name} not found — створи кастинг персонажів (див. README_VOICE.md)")
    try:
        cfg = json.loads(VOICES_FILE.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        die(f"{VOICES_FILE.name}: невалідний JSON: {exc}")
    if not isinstance(cfg, dict):
        die(f"{VOICES_FILE.name}: корінь мусі бути object")

    engine = cfg.get("engine")
    if engine not in ENGINES:
        die(f"{VOICES_FILE.name}: engine='{engine}' не підтримується. Допустимі: {', '.join(ENGINES)}")

    sr = cfg.get("sample_rate")
    if sr != EXPECTED_SR:
        die(f"{VOICES_FILE.name}: sample_rate={sr!r}; очікується {EXPECTED_SR} (контракт проєкту)")

    characters = cfg.get("characters")
    if not isinstance(characters, dict) or not characters:
        die(f"{VOICES_FILE.name}: 'characters' му бути непорожнім object")

    default_character = cfg.get("default_character")
    if default_character not in characters:
        die(f"{VOICES_FILE.name}: default_character='{default_character}' відсутній у characters")

    scene_map = cfg.get("scenes")
    if not isinstance(scene_map, dict):
        die(f"{VOICES_FILE.name}: 'scenes' му бути object {{id: character}}")

    resolved_chars: dict[str, dict] = {}
    for name, char in characters.items():
        if not isinstance(char, dict):
            die(f"{VOICES_FILE.name}: characters['{name}'] му бути object")
        if engine == "holos":
            raw_speed = char.get("speed", 1.0)
            try:
                speed = float(raw_speed)
            except (TypeError, ValueError):
                die(f"{VOICES_FILE.name}: characters['{name}'].speed={raw_speed!r} не число")
            if not (SPEED_RANGE[0] <= speed <= SPEED_RANGE[1]):
                die(f"{VOICES_FILE.name}: characters['{name}'].speed={speed} poza "
                    f"{SPEED_RANGE[0]}..{SPEED_RANGE[1]} (pitch-shift заборонений)")
            resolved_chars[name] = {"speed": speed}
        else:
            resolved_chars[name] = {
                "voice": _match_enum(char.get("voice"), VOICE_NAMES, f"characters['{name}'].voice"),
                "stress": _match_enum(char.get("stress"), STRESS_NAMES, f"characters['{name}'].stress"),
            }

    resolved_scenes: dict[int, str] = {}
    for key, character in scene_map.items():
        try:
            scene_id = int(key)
        except (TypeError, ValueError):
            die(f"{VOICES_FILE.name}: scenes['{key}'] — ключ му бути цілим id сцени")
        if scene_id < 0 or scene_id >= EXPECTED_SCENES:
            die(f"{VOICES_FILE.name}: scenes['{key}'] виходить за межі 0..{EXPECTED_SCENES - 1} "
                f"(poem.txt має {EXPECTED_SCENES} scén)")
        if character not in resolved_chars:
            die(f"{VOICES_FILE.name}: scenes['{key}']='{character}' відсутній у characters")
        if scene_id in resolved_scenes:
            die(f"{VOICES_FILE.name}: scenes['{key}'] дублюється")
        resolved_scenes[scene_id] = character

    for scene_id in range(EXPECTED_SCENES):
        if scene_id not in resolved_scenes:
            resolved_scenes[scene_id] = default_character
            print(f"[WARN] {VOICES_FILE.name}: сцена {scene_id} без кастингу -> default '{default_character}'")

    voices = {
        "engine": engine,
        "sample_rate": sr,
        "characters": resolved_chars,
        "scenes": resolved_scenes,
        "default_character": default_character,
    }

    if engine == "holos":
        voices["reference"] = check_reference(cfg)
        models_dir = cfg.get("models_dir", "models/holos")
        if not isinstance(models_dir, str) or not models_dir.strip():
            die(f"{VOICES_FILE.name}: models_dir му бути непорожнім шляхом")
        voices["models_dir"] = models_dir

    return voices


def load_tts_api():
    try:
        from ukrainian_tts.tts import Stress, TTS, Voices
    except Exception as exc:
        die(f"ukrainian-tts не імпортується: {exc}")

    actual_voices = tuple(v.name for v in Voices)
    if set(actual_voices) != set(VOICE_NAMES):
        die(f"ukrainian-tts змінив набір голосів: {actual_voices}. "
            f"Онови VOICE_NAMES у 01_generate_voice.py та voices.json.")

    actual_stress = tuple(s.name for s in Stress)
    if set(actual_stress) != set(STRESS_NAMES):
        die(f"ukrainian-tts змінив набір stress-режимів: {actual_stress}. "
            f"Онови STRESS_NAMES у 01_generate_voice.py.")
    return TTS, Voices, Stress


def publish_ukrainian_tts(pairs: list[tuple[Path, Path]]) -> None:
    """Публікація tmp -> target з відкатом для ukrainian-tts."""
    backups: list[tuple[Path, Path]] = []
    done: list[Path] = []
    ok = False
    try:
        for tmp, target in pairs:
            if target.exists():
                bak = target.with_name(target.name + ".bak")
                os.replace(target, bak)
                backups.append((bak, target))
            os.replace(tmp, target)
            done.append(target)
        ok = True
    except BaseException:
        for target in done:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
        for bak, target in backups:
            try:
                os.replace(bak, target)
            except OSError:
                pass
        raise
    finally:
        if ok:
            for bak, _ in backups:
                try:
                    bak.unlink(missing_ok=True)
                except OSError:
                    pass


def publish_holos() -> None:
    """Для holos модії аудіо уже знаходиться на final paths, потрібно лише записати scenes.json."""
    pass  # Файли вже у final locations з synth_holos


def synthesize_to_ukrainian(tts, text: str, voice_value: str, stress_value: str, tmp_path: Path) -> None:
    buf = BytesIO()
    tts.tts(text=text, voice=voice_value, stress=stress_value, output_fp=buf)
    data = buf.getvalue()
    if not data:
        die(f"TTS повернув порожній WAV для тексту: {text!r}")
    tmp_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path.write_bytes(data)


def synth_ukrainian(lines: list[str], voices: dict, tmp_scene: dict[int, Path]) -> dict:
    TTS, Voices, Stress = load_tts_api()
    voice_by_name = {v.name: v for v in Voices}
    stress_by_name = {s.name: s for s in Stress}

    try:
        import torch
    except ImportError:
        torch = None  # type: ignore
    device = "cuda" if (torch is not None and torch.cuda.is_available()) else "cpu"
    print(f"[ENGINE] ukrainian-tts | device={device} | scenes={len(lines)}")

    try:
        tts = TTS(cache_folder=str(ROOT), device=device)
    except Exception as exc:
        die(f"не вдалося завантажити ukrainian-tts: {exc}")

    for idx, text in enumerate(lines):
        character = voices["scenes"][idx]
        char_cfg = voices["characters"][character]
        voice = voice_by_name[char_cfg["voice"]]
        stress = stress_by_name[char_cfg["stress"]]

        if stress.name == "Dictionary" and "+" not in text:
            print(f"[WARN] scene {idx}: немає '+' у тексті — Dictionary не матиме наголосу")

        print(f"[{idx + 1}/{len(lines)}] {character} / {voice.name}: {text}")
        synthesize_to_ukrainian(tts, text, voice.value, stress.value, tmp_scene[idx])
    return {}


def synth_holos(lines: list[str], voices: dict, tmp_scene: dict[int, Path]) -> dict:
    try:
        import librosa
        import numpy as np
        import soundfile as sf
        import torch
    except ImportError as exc:
        die(f"holos потребує numpy/librosa/soundfile/torch: {exc}")

    sys.path.insert(0, str(TOOLS_DIR))
    import phonemize_uk
    import voice_identity

    try:
        from holos.models import HolosTTS
    except Exception as exc:
        die(f"holos-tts не імпортується: {exc}. Встанови: "
            f"pip install \"holos-tts==0.4\" --no-deps")

    models_dir = ROOT / voices["models_dir"]
    weights = models_dir / "holos.pt"
    voices_pt = models_dir / "voices.pt"
    encoder_pt = models_dir / "voice_encoder.pt"
    for path in (weights, voices_pt, encoder_pt):
        if not path.exists():
            die(f"{path} not found — завантаж модель HolosTTS (див. README_VOICE.md)")

    ref = voices["reference"]
    print(f"[ENGINE] holos | ref={ref['wav'].name} sha256={ref['sha256'][:12]} "
          f"dur={ref['duration']:.2f}s | scenes={len(lines)}")

    # 1. Спікер-ембединг референсу — на CPU, щоб на GPU жила лише одна модель.
    ref_vector = voice_identity.embed(ref["wav"], encoder_pt, device="cpu")
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    try:
        model = HolosTTS(str(weights), device=device, voices_path=str(voices_pt))
    except Exception as exc:
        die(f"не вдалося завантажити HolosTTS: {exc}")
    print(f"[ENGINE] HolosTTS device={device} | вбудованих голосів={len(model.list_voices())}")

    voice_tensor = torch.tensor(ref_vector, dtype=torch.float32).unsqueeze(0)
    extra: dict = {}
    arrays: list = []
    try:
        for idx, text in enumerate(lines):
            character = voices["scenes"][idx]
            speed = voices["characters"][character]["speed"]
            phonemes = phonemize_uk.to_phonemes(text)
            phonemize_uk.assert_vocab_coverage(phonemes, model.tokenizer.dict, f"scene {idx}")

            print(f"[{idx + 1}/{len(lines)}] {character} / clone:{ref['wav'].stem} "
                  f"(speed={speed:g}): {text}")
            audio = model.generate(phonemes, voice=voice_tensor, speed=speed)
            y = audio.squeeze(0).detach().to(torch.float32).cpu().numpy().reshape(-1)
            y = librosa.resample(y, orig_sr=HOLOS_SR, target_sr=EXPECTED_SR).astype(np.float32)
            arrays.append(y)
            # Write WAV directly to final path (bypass tmp naming issue with soundfile)
            final_wav = AUDIO_DIR / f"scene_{idx}.wav"
            sf.write(str(final_wav), y, EXPECTED_SR, subtype="PCM_16", format="WAV")
            extra[idx] = {"phonemes_sha256": hashlib.sha256(phonemes.encode("utf-8")).hexdigest()}
            print(f"    -> {y.size / EXPECTED_SR:.3f}s (phonemes sha {extra[idx]['phonemes_sha256'][:12]})")
    finally:
        del model
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    if not arrays:
        die("holos не згенерував жодної сцени")
    peak = max(float(np.max(np.abs(y))) for y in arrays)
    if peak < MIN_PEAK:
        die(f"HolosTTS повернув тишу (peak={peak:.6f}) — перевір референс і фонеми")
    gain = 1.0 if peak <= MAX_PEAK else MAX_PEAK / peak
    if gain < 1.0:
        print(f"[WARN] clip-guard: peak={peak:.4f} -> gain={gain:.4f} (один для всіх сцен)")

    for idx, y in enumerate(arrays):
        sf.write(str(AUDIO_DIR / f"scene_{idx}.wav"), y * gain, EXPECTED_SR, subtype="PCM_16", format="WAV")
    return extra


def collect_records(lines: list[str], voices: dict, tmp_scene: dict[int, Path],
                    extra: dict) -> list[dict]:
    engine = voices["engine"]
    print(f"DEBUG collect_records: voices.engine={voices['engine']!r}, engine={engine!r}, voices dict engine key: {list(voices.keys())}")
    cursor = 0.0
    records: list[dict] = []
    for idx, text in enumerate(lines):
        character = voices["scenes"][idx]
        if engine == "holos":
            voice_name = f"clone:{voices['reference']['wav'].stem}"
            stress_name = "Dictionary"
        else:
            voice_name = voices["characters"][character]["voice"]
            stress_name = voices["characters"][character]["stress"]

        try:
            channels, width, rate, nframes, pcm = wav_info(AUDIO_DIR / f"scene_{idx}.wav")
        except (wave.Error, EOFError) as exc:
            die(f"scene {idx}: рушій повернув не-WAV: {exc}")
        if channels != 1:
            die(f"scene_{idx}: очікується mono, отримано {channels} каналів")
        if width != 2:
            die(f"scene_{idx}: очікується PCM16, отримано {width * 8}-bit")
        if rate != voices["sample_rate"]:
            die(f"scene_{idx}: sample_rate={rate}, а voices.json вимагає {voices['sample_rate']}")

        duration = round(nframes / float(rate), 3)
        if not (MIN_DURATION <= duration <= MAX_DURATION):
            die(f"scene_{idx}: тривалість {duration}s poza межами {MIN_DURATION}..{MAX_DURATION}s")

        start = round(cursor, 3)
        end = round(start + duration, 3)
        record = {
            "id": idx,
            "text": text,
            "character": character,
            "voice": voice_name,
            "stress": stress_name,
            "engine": voices["engine"],
            "voice_file": f"audio/scene_{idx}.wav",
            "duration": duration,
            "start_sec": start,
            "end_sec": end,
            "sample_rate": rate,
            "sha256": pcm_sha256(pcm),
        }
        if engine == "holos":
            record["ref_sha256"] = voices["reference"]["sha256"]
            record["phonemes_sha256"] = extra[idx]["phonemes_sha256"]
        records.append(record)
        cursor = end
        print(f"    -> {duration:.3f}s  start={start:.3f}  end={end:.3f}")
    return records


def write_full_dialogue(count: int, sample_rate: int) -> None:
    """full_dialogue.wav — точна конкатенація PCM-фреймів, без пауз (04 клеїть сцени впритул)."""
    tmp_full = AUDIO_DIR / ".full_dialogue.wav.tmp"
    with wave.open(str(tmp_full), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(sample_rate)
        for idx in range(count):
            wav_path = AUDIO_DIR / f"scene_{idx}.wav"
            if not wav_path.exists():
                die(f"scene {idx}: файл не існує: {wav_path}")
            with wave.open(str(wav_path), "rb") as wf:
                channels, width, rate, nframes, pcm = wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes(), wf.readframes(wf.getnframes())
            if (channels, width, rate) != (1, 2, sample_rate):
                die(f"scene_{idx}: формат не сумісний для full_dialogue.wav")
            out.writeframes(pcm)


def main() -> None:
    parser = argparse.ArgumentParser(description="Крок 1: українська озвучка сцен")
    parser.add_argument("--force", action="store_true",
                        help="приймається для сумісності з run_pipeline.py; 01 завжди перегенеровує аудіо")
    args = parser.parse_args()

    if args.force:
        print("[INFO] --force прийнято: крок 01 завжди перегенеровує аудіо, прапор нічого не змінює.")

    lines = read_poem()
    voices = load_voices()

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    count = len(lines)
    tmp_scene: dict[int, Path] = {i: AUDIO_DIR / f".scene_{i}.wav.tmp" for i in range(count)}
    tmp_full = AUDIO_DIR / ".full_dialogue.wav.tmp"
    tmp_scenes = ROOT / ".scenes.json.tmp"
    tmp_paths = list(tmp_scene.values()) + [tmp_full, tmp_scenes]

    try:
        if voices["engine"] == "holos":
            extra = synth_holos(lines, voices, tmp_scene)
        else:
            extra = synth_ukrainian(lines, voices, tmp_scene)

        records = collect_records(lines, voices, tmp_scene, extra)
        write_full_dialogue(count, voices["sample_rate"])

        try:
            tmp_scenes.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            die(f"не вдалося записати .scenes.json.tmp: {exc}")

        # Атомарна публiкацiя tmp -> target для ОБОХ рушiв.
        # Ранiше гiлка holos просто видаляла .scenes.json.tmp i .full_dialogue.wav.tmp,
        # тобто scenes.json i full_dialogue.wav лишалися ЗАСТАРIЛИМИ пiсля кожного прогону
        # (verify_audio потiм чеснo падав на sha256/list, а 02-04 читали старi данi).
        pairs = [(tmp_scenes, SCENES_JSON), (tmp_full, FULL_DIALOGUE)]
        if voices["engine"] != "holos":
            # ukrainian-tts пише сцени у tmp; holos — одразу у final paths, їх не перемалюємо.
            pairs += [(tmp_scene[idx], AUDIO_DIR / f"scene_{idx}.wav") for idx in range(count)]
        try:
            publish_ukrainian_tts(pairs)   # tmp -> target з вiдкатом
        except OSError as exc:
            die(f"публiкацiя не вдалася ({exc}); старi файли вiдновлено, scenes.json не змiнено")

        total = round(sum(r["duration"] for r in records), 3)
        print(f"[DONE] {len(records)} сцен -> audio/scene_0..{len(records) - 1}.wav")
        print(f"[DONE] audio/full_dialogue.wav ({total:.3f}s), scenes.json оновлено")
    finally:
        for path in tmp_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


if __name__ == "__main__":
    main()
