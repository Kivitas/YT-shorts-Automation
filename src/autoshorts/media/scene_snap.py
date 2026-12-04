"""Scene-cut aware clip boundaries.

A clip that starts a few frames before a hard cut flashes the tail of the previous shot; one that
ends just after a cut flashes the first frames of the next. ``snap_boundaries`` nudges the trim
points inward onto those cuts (never into spoken words, never by more than ``max_shift``), and
``detect_scene_cuts`` finds the cuts with a single low-resolution ffmpeg pass over the clip.
"""

from __future__ import annotations

import logging
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from autoshorts.media.encoder_probe import get_ffmpeg_path

logger = logging.getLogger(__name__)

SCENE_THRESHOLD = 0.35
MAX_SHIFT_SECONDS = 0.6
MIN_CLIP_SECONDS = 5.0
_PTS_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")


def detect_scene_cuts(
    video_path: Path | str, threshold: float = SCENE_THRESHOLD, timeout_sec: float = 60.0
) -> list[float]:
    """Timestamps (seconds) of hard scene cuts in ``video_path``; [] on any failure."""
    try:
        proc = subprocess.run(
            [
                get_ffmpeg_path(),
                "-v",
                "info",
                "-i",
                str(video_path),
                "-an",
                "-vf",
                f"scale=320:-2,select='gt(scene,{threshold})',showinfo",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        logger.debug("Scene cut detection failed for %s", video_path, exc_info=True)
        return []
    cuts = [
        float(m.group(1)) for line in proc.stderr.splitlines() for m in [_PTS_RE.search(line)] if m
    ]
    return sorted(set(round(c, 3) for c in cuts))


def _inside_word(t: float, words: Sequence[Any]) -> bool:
    for w in words:
        start = float(w["start"] if isinstance(w, dict) else getattr(w, "start", 0.0))
        end = float(w["end"] if isinstance(w, dict) else getattr(w, "end", 0.0))
        if start < t < end:
            return True
    return False


def snap_boundaries(
    start: float,
    end: float,
    cuts: Sequence[float],
    words: Sequence[Any] = (),
    max_shift: float = MAX_SHIFT_SECONDS,
    margin: float = 0.04,
) -> tuple[float, float]:
    """Move ``start``/``end`` inward onto a nearby scene cut so no neighbour-shot frames leak in.

    - start: a cut in (start, start + max_shift] becomes the new start (plus ``margin``).
    - end: a cut in [end - max_shift, end) becomes the new end (minus ``margin``).
    A move is skipped when it would land inside a spoken word or leave under 5 s of clip.
    """
    new_start, new_end = start, end
    for c in sorted(cuts):
        if start < c <= start + max_shift:
            cand = c + margin
            if not _inside_word(cand, words) and new_end - cand >= MIN_CLIP_SECONDS:
                new_start = cand
            break
    for c in sorted(cuts, reverse=True):
        if end - max_shift <= c < end:
            cand = c - margin
            if not _inside_word(cand, words) and cand - new_start >= MIN_CLIP_SECONDS:
                new_end = cand
            break
    return round(new_start, 3), round(new_end, 3)


__all__ = ["detect_scene_cuts", "snap_boundaries"]
