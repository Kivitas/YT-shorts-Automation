"""Scene-cut aware clip boundaries."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from autoshorts.media.scene_snap import detect_scene_cuts, snap_boundaries


def test_start_and_end_move_inward_onto_nearby_cuts() -> None:
    assert snap_boundaries(10.0, 50.0, [10.3, 49.7, 30.0]) == (10.34, 49.66)


def test_far_cuts_are_ignored() -> None:
    assert snap_boundaries(10.0, 50.0, [12.0, 47.0]) == (10.0, 50.0)


def test_never_snaps_into_a_spoken_word() -> None:
    words = [{"word": "hello", "start": 10.2, "end": 10.6}]
    assert snap_boundaries(10.0, 50.0, [10.3], words=words) == (10.0, 50.0)


def test_never_leaves_less_than_five_seconds() -> None:
    assert snap_boundaries(10.0, 15.2, [10.5, 14.9]) == (10.0, 15.2)
    assert snap_boundaries(10.0, 16.0, [10.4, 15.7]) == (10.44, 15.66)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_detects_a_real_hard_cut(tmp_path) -> None:
    out = tmp_path / "cut.mp4"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=s=320x240:d=2:r=25",
            "-f", "lavfi", "-i", "color=c=red:s=320x240:d=2:r=25",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", str(out),
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    cuts = detect_scene_cuts(out)
    assert len(cuts) == 1
    assert abs(cuts[0] - 2.0) < 0.1


def test_detect_returns_empty_for_missing_file(tmp_path) -> None:
    assert detect_scene_cuts(tmp_path / "nope.mp4") == []
