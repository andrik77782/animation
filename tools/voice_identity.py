"""tools/voice_identity.py — об'єктивна перевірка «це голос власника».

Використовує той самий VoiceEncoder, що й клонування HolosTTS (256-вимірний
спікер-ембединг). Порівняння — косинус.

Пороги відкалібровані на реальному записі власника (26.3 с) і першому прогоні
HolosTTS: cos(scene, ref) = 0.531..0.680; cos(ref, найближчий пресет) = 0.476;
cos(scene, найближчий пресет) = 0.342..0.372. Тому:
    IDENTITY_MIN_COS = 0.45          (нижче за мінімум 0.531, вище за будь-який пресет)
    IDENTITY_PRESET_MARGIN = 0.10    (фактичний margin 0.189..0.318)
    REFERENCE_MAX_PRESET_COS = 0.85  (фактичний 0.476 — референс не пресетний)

Якщо запис замінять, пороги треба перекалібрувати і зафіксувати тут.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

IDENTITY_MIN_COS = 0.45
IDENTITY_PRESET_MARGIN = 0.10
REFERENCE_MAX_PRESET_COS = 0.85


def cos(a: np.ndarray, b: np.ndarray) -> float:
    a = np.asarray(a, dtype=np.float32).reshape(-1)
    b = np.asarray(b, dtype=np.float32).reshape(-1)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denom) if denom > 1e-9 else 0.0


def load_encoder(encoder_path, device: str = "cpu"):
    from holos.models import VoiceEncoder

    return VoiceEncoder(str(encoder_path), device=device)


def embed_with(encoder, wav_path) -> np.ndarray:
    import torch

    with torch.inference_mode():
        vector = encoder(str(wav_path))
    return vector.squeeze(0).detach().cpu().numpy().astype(np.float32)


def embed(wav_path, encoder_path, device: str = "cpu") -> np.ndarray:
    """Зручність для одиничного виклику; для багатьох файлів тримай один encoder."""
    import torch

    encoder = load_encoder(encoder_path, device=device)
    try:
        return embed_with(encoder, wav_path)
    finally:
        del encoder
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


def load_presets(voices_path) -> dict[str, np.ndarray]:
    import torch

    data = torch.load(str(voices_path), map_location="cpu")
    return {name: tensor.detach().cpu().numpy().astype(np.float32).reshape(-1)
            for name, tensor in data.items()}


def nearest_preset(embedding: np.ndarray, presets: dict[str, np.ndarray]) -> tuple[float, str]:
    if not presets:
        return 0.0, ""
    return max((cos(embedding, vector), name) for name, vector in presets.items())


def analyze(reference_wav, scene_wavs: dict, encoder_path, voices_path) -> dict:
    """Повертає звіт ідентичності; не кидає винятків на невідповідність — це робить verify."""
    presets = load_presets(voices_path)
    encoder = load_encoder(encoder_path, device="cpu")
    try:
        ref_embedding = embed_with(encoder, reference_wav)
        ref_top_cos, ref_top_name = nearest_preset(ref_embedding, presets)

        rows = []
        for scene_id, path in sorted(scene_wavs.items()):
            scene_embedding = embed_with(encoder, path)
            preset_cos, preset_name = nearest_preset(scene_embedding, presets)
            ref_cos = cos(scene_embedding, ref_embedding)
            rows.append({
                "id": scene_id,
                "cos_to_reference": round(ref_cos, 6),
                "nearest_preset": preset_name,
                "cos_to_nearest_preset": round(preset_cos, 6),
                "preset_margin": round(ref_cos - preset_cos, 6),
            })
    finally:
        del encoder

    return {
        "thresholds": {
            "identity_min_cos": IDENTITY_MIN_COS,
            "identity_preset_margin": IDENTITY_PRESET_MARGIN,
            "reference_max_preset_cos": REFERENCE_MAX_PRESET_COS,
        },
        "reference": {
            "path": str(reference_wav),
            "nearest_preset": ref_top_name,
            "cos_to_nearest_preset": round(ref_top_cos, 6),
        },
        "scenes": rows,
    }


def write_report(report: dict, path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
