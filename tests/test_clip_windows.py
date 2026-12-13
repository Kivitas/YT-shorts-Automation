"""Campaign time bounds and accurate re-cutting of imported media."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from autoshorts.core.models import ClipCandidate, ClipSelection, Job, JobStatus
from autoshorts.decision.window_slicer import generate_candidate_windows
from autoshorts.media.downloader import format_section_arg
from autoshorts.pipeline.clip_windows import mark_clip_window_changed, validate_clip_window
from autoshorts.pipeline.stages_media import MediaMixin


def test_bounded_slicer_uses_complete_words_on_original_timeline() -> None:
    candidates = generate_candidate_windows(
        [
            {
                "start": 100.0,
                "end": 119.0,
                "text": "Before. Inside approved footage. After.",
                "words": [
                    {"start": 100.0, "end": 103.0, "word": "Before."},
                    {"start": 104.0, "end": 106.0, "word": "Inside"},
                    {"start": 106.0, "end": 108.0, "word": "approved"},
                    {"start": 108.0, "end": 112.0, "word": "footage."},
                    {"start": 112.0, "end": 119.0, "word": "After."},
                ],
            }
        ],
        start_seconds=102.001,
        end_seconds=112.001,
    )
    assert len(candidates) == 1
    assert (candidates[0].start, candidates[0].end) == (104.0, 112.0)
    assert candidates[0].text == "Inside approved footage."


def test_clip_window_validation_never_rounds_outside_approved_bounds() -> None:
    job = Job(
        source_url="https://www.youtube.com/watch?v=abcdefghijk",
        source_start_seconds=18.0001,
        source_end_seconds=34.1234,
    )
    validate_clip_window(job, 18.0001, 34.1234)
    with pytest.raises(ValueError, match="approved source range"):
        validate_clip_window(job, 18.0, 34.1234)
    with pytest.raises(ValueError, match="approved source range"):
        validate_clip_window(job, 20.0, 34.124)
    assert format_section_arg(18.0001, 34.1234, exact_bounds=True) == "*00:18.001-00:34.123"


@pytest.mark.ffmpeg
def test_recut_local_source_uses_original_media_and_fails_closed(tmp_path, monkeypatch) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("ffmpeg is not installed")

    from autoshorts import pipeline
    from autoshorts.core.exceptions import DownloadError
    from autoshorts.pipeline import stages_media

    monkeypatch.setattr(pipeline, "get_work_dir", lambda: tmp_path / "work")
    monkeypatch.setattr(stages_media, "get_ffmpeg_path", lambda: ffmpeg)

    source = tmp_path / "source.mp4"
    subprocess.run(
        [
            ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=96x64:r=12:d=2",
            "-f", "lavfi", "-i", "color=c=blue:s=96x64:r=12:d=2",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0", "-c:v", "libx264",
            "-g", "120", str(source),
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip

    def first_pixel(cut: Path) -> bytes:
        return subprocess.check_output(
            [
                ffmpeg, "-v", "error", "-i", str(cut), "-vf", "scale=1:1",
                "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
            ]
        )  # fmt: skip

    host = SimpleNamespace(
        state_manager=MagicMock(), _resolve_local_source=MediaMixin._resolve_local_source
    )
    job = Job(
        source_url=str(source),
        origin_kind="local_file",
        source_start_seconds=1.0,
        source_end_seconds=4.0,
        selected_clips=[ClipSelection(candidate=ClipCandidate(start=1.1, end=1.9, text=""))],
        status=JobStatus.SEMIF_EVALUATED,
    )
    MediaMixin._run_download_stage(host, job)
    assert job.raw_video_path is not None
    cut = Path(job.raw_video_path)
    assert first_pixel(cut)[0] > 200

    job.selected_clips[0].candidate = ClipCandidate(start=2.4, end=3.2, text="")
    job.status = JobStatus.SEMIF_EVALUATED
    mark_clip_window_changed(job, manual_trim=True)
    MediaMixin._run_download_stage(host, job)
    assert first_pixel(cut)[2] > 200

    job.selected_clips[0].candidate = ClipCandidate(start=0.5, end=1.5, text="")
    job.status = JobStatus.SEMIF_EVALUATED
    with pytest.raises(DownloadError, match="approved source range"):
        MediaMixin._run_download_stage(host, job)
    assert first_pixel(cut)[2] > 200
