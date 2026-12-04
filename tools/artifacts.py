# -*- coding: utf-8 -*-
"""tools/artifacts.py — sidecar-метадані свіжості артефактів.

Кожен згенерований артефакт (keyframe, video, lipsync, final) отримує поруч
`<stem>.meta.json` з хешем самого артефакту та канонічним зліпком входів.
Кроки без --force перегенеровують артефакт, якщо зліпок входів не збігається,
а не просто «файл існує».
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def meta_path(artifact: Path) -> Path:
    artifact = Path(artifact)
    return artifact.with_name(artifact.stem + ".meta.json")


def canonical_inputs(inputs: dict) -> dict:
    return json.loads(json.dumps(inputs, ensure_ascii=False, sort_keys=True))


def write_meta(artifact: Path, inputs: dict) -> Path:
    artifact = Path(artifact)
    payload = {
        "artifact": artifact.name,
        "artifact_sha256": sha256_file(artifact),
        "inputs": canonical_inputs(inputs),
    }
    target = meta_path(artifact)
    tmp = target.with_name(target.name + ".tmp")
    try:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return target


def read_meta(artifact: Path) -> dict | None:
    target = meta_path(artifact)
    if not target.exists():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def is_fresh(artifact: Path, inputs: dict) -> bool:
    artifact = Path(artifact)
    if not artifact.exists():
        return False
    meta = read_meta(artifact)
    if not meta:
        return False
    if meta.get("inputs") != canonical_inputs(inputs):
        return False
    try:
        return meta.get("artifact_sha256") == sha256_file(artifact)
    except OSError:
        return False
