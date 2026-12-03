"""Frame-level regression checks for the longform renderer (no golden images, font-independent)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import ImageStat

from autoshorts.longform.drawer import HEIGHT, WIDTH, render_scene_frame
from autoshorts.longform.types import Section, SectionAudio


def _audio() -> SectionAudio:
    return SectionAudio(
        section=Section(heading="Day 14 - Breakthrough", narration="We broke through on day 14"),
        audio_path=Path("unused.wav"),
        words=[],
        duration=2.0,
    )


@pytest.mark.parametrize("t", [0.1, 1.0, 1.9])
def test_frame_is_landscape_not_blank_and_not_clipped_white(t: float) -> None:
    frame = render_scene_frame(_audio(), title="Discipline", index=0, t=t)
    assert frame.size == (WIDTH, HEIGHT)
    assert (WIDTH, HEIGHT) == (1920, 1080)  # 16:9 longform delivery
    stat = ImageStat.Stat(frame.convert("L"))
    assert stat.stddev[0] > 8, "frame looks blank / flat"
    assert 10 < stat.mean[0] < 245, "frame is essentially all black or all white"


def test_same_inputs_render_identical_frames() -> None:
    a = render_scene_frame(_audio(), title="Discipline", index=0, t=0.5)
    b = render_scene_frame(_audio(), title="Discipline", index=0, t=0.5)
    assert a.tobytes() == b.tobytes()


def test_frames_change_over_time() -> None:
    a = render_scene_frame(_audio(), title="Discipline", index=0, t=0.2)
    b = render_scene_frame(_audio(), title="Discipline", index=0, t=1.5)
    assert a.tobytes() != b.tobytes()
