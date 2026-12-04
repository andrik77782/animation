"""Резолв робочої теки пайплайну: корінь репозиторію або тека епізоду.

Пріоритет:
    1) явний аргумент resolve("<path>")   (run_pipeline --episode)
    2) env ANIM_EPISODE                    (окремий крок вручну)
    3) корінь репозиторію                  (legacy-режим)

Базові імена артефактів не змінюються: audio/scene_N.wav, images/scene_N.png,
videos/scene_N.mp4, output/cartoon.mp4, scenes.json, poem.txt, promts.txt.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_VAR = "ANIM_EPISODE"
SERIES_MARKER = "series.json"
_MAX_ASCENT = 6


def _as_path(value) -> Path:
    p = Path(value).expanduser()
    if not p.is_absolute():
        p = REPO_ROOT / p
    return p.resolve()


def _find_series(root: Path) -> Path | None:
    cur = root
    for _ in range(_MAX_ASCENT):
        if (cur / SERIES_MARKER).is_file():
            return cur
        if cur == REPO_ROOT or cur.parent == cur:
            return None
        cur = cur.parent
    return None


class Workspace:
    def __init__(self, root: Path, series: Path | None = None) -> None:
        self.root = Path(root).resolve()
        self.series = Path(series).resolve() if series else None

    def collection(self, name: str) -> Path:
        return self.root / name

    @property
    def audio_dir(self) -> Path:
        return self.collection("audio")

    @property
    def images_dir(self) -> Path:
        return self.collection("images")

    @property
    def videos_dir(self) -> Path:
        return self.collection("videos")

    @property
    def output_dir(self) -> Path:
        return self.collection("output")

    @property
    def logs_dir(self) -> Path:
        return self.collection("logs")

    @property
    def scenes_json(self) -> Path:
        return self.collection("scenes.json")

    @property
    def poem(self) -> Path:
        return self.collection("poem.txt")

    @property
    def promts(self) -> Path:
        return self.collection("promts.txt")

    @property
    def episode_json(self) -> Path:
        return self.collection("episode.json")

    @property
    def workflows_dir(self) -> Path:
        return REPO_ROOT / "workflows"

    @property
    def characters_dir(self) -> Path:
        if self.series is not None:
            return self.series / "characters"
        return self.collection("characters")

    def _input_bases(self) -> list[Path]:
        bases = [self.root]
        if self.series is not None and self.series != self.root:
            bases.append(self.series)
        if REPO_ROOT not in bases:
            bases.append(REPO_ROOT)
        return bases

    def input_path(self, name: str) -> Path:
        """Перший існуючий: епізод -> франшиза -> репо; інакше root/name."""
        rel = Path(name)
        if rel.is_absolute():
            return rel
        for base in self._input_bases():
            cand = base / rel
            if cand.exists():
                return cand
        return self.root / rel

    def expected_scenes(self, default: int = 5) -> int:
        ep = self.episode_json
        if ep.is_file():
            try:
                data = json.loads(ep.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                data = {}
            n = data.get("scenes") if isinstance(data, dict) else None
            if isinstance(n, int) and n > 0:
                return n
        poem = self.poem
        if poem.is_file():
            n = sum(1 for line in poem.read_text(encoding="utf-8-sig").splitlines() if line.strip())
            if n > 0:
                return n
        return default

    def __repr__(self) -> str:
        return f"Workspace(root={self.root!s}, series={self.series!s})"


def resolve(explicit=None) -> Workspace:
    raw = explicit if explicit is not None else os.environ.get(ENV_VAR)
    root = _as_path(raw) if raw else REPO_ROOT
    series = None if root == REPO_ROOT else _find_series(root)
    return Workspace(root, series)
