"""tools/holos_smoke.py — технічний smoke HolosTTS без артефактів проєкту.

Дозволений виняток із заборони заглушок: пресетний голос пишеться ТІЛЬКИ у
%TEMP%\\holos_smoke. Ні audio/, ні scenes.json, ні voice_refs/ не змінюються.

    python tools/holos_smoke.py
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys_path = ROOT / "tools"
import sys
sys.path.insert(0, str(sys_path))

from phonemize_uk import assert_vocab_coverage, to_phonemes  # noqa: E402

HOLOS_DIR = ROOT / "models" / "holos"
HOLOS_WEIGHTS = HOLOS_DIR / "holos.pt"
HOLOS_VOICES = HOLOS_DIR / "voices.pt"


def main() -> None:
    from holos.models import HolosTTS

    for path in (HOLOS_WEIGHTS, HOLOS_VOICES):
        if not path.exists():
            raise SystemExit(f"ERROR: {path} not found")

    model = HolosTTS(str(HOLOS_WEIGHTS), device="cpu", voices_path=str(HOLOS_VOICES))
    voices = model.list_voices()
    print(f"[holos] voices={len(voices)} first={voices[0]}")

    line = "Їжач+ок-хитряч+ок із гол+ок та шпич+ок"
    phonemes = to_phonemes(line)
    assert_vocab_coverage(phonemes, model.tokenizer.dict, "smoke")
    print(f"[holos] phonemes={phonemes.encode('unicode_escape').decode()}")

    started = time.time()
    audio = model.generate(phonemes, voice=voices[0], speed=1.0)
    elapsed = time.time() - started
    wav = audio.squeeze(0).detach().cpu().numpy().astype(np.float32)
    duration = wav.size / 24000.0

    out_dir = Path(tempfile.gettempdir()) / "holos_smoke"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "smoke.wav"
    sf.write(str(out_path), wav, 24000)
    print(f"[holos] dur={duration:.3f}s gen={elapsed:.2f}s rtf={elapsed / max(duration, 1e-6):.3f}")
    print(f"[holos] wrote={out_path} bytes={out_path.stat().st_size}")
    print("[holos] OK")


if __name__ == "__main__":
    main()
