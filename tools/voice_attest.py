"""tools/voice_attest.py — атестація реального запису голосу.

Створює voice_refs/my_voice.json з sha256/duration. Без --consent не працює:
клонування дозволене лише з явною згодою власника голосу.

    python tools/voice_attest.py --wav voice_refs/my_voice.wav ^
        --recorded-by "<ім'я>" --source voice_refs/my_voice.m4a --consent
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

import soundfile as sf


def main() -> None:
    parser = argparse.ArgumentParser(description="Атестація референсного запису голосу")
    parser.add_argument("--wav", default="voice_refs/my_voice.wav")
    parser.add_argument("--recorded-by", required=True)
    parser.add_argument("--source", default=None)
    parser.add_argument("--consent", action="store_true")
    args = parser.parse_args()

    if not args.consent:
        raise SystemExit("ERROR: потрібен --consent (згода власника голосу на клонування)")

    wav_path = Path(args.wav)
    if not wav_path.exists():
        raise SystemExit(f"ERROR: {wav_path} not found")
    if not args.recorded_by.strip():
        raise SystemExit("ERROR: --recorded-by не може бути порожнім")

    info = sf.info(str(wav_path))
    duration = info.frames / float(info.samplerate)
    digest = hashlib.sha256(wav_path.read_bytes()).hexdigest()
    payload = {
        "recorded_by": args.recorded_by.strip(),
        "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "consent": True,
        "source_file": args.source,
        "sha256": digest,
        "duration": round(duration, 3),
        "sample_rate": info.samplerate,
        "channels": info.channels,
    }
    out_path = wav_path.with_suffix(".json")
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[attest] {out_path} sha256={digest} duration={duration:.3f}s")


if __name__ == "__main__":
    main()
