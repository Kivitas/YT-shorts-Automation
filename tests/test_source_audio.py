"""Regression coverage for measured de-hum and the original-audio-only render path."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from autoshorts.media import compositor as compositor_mod
from autoshorts.media.compositor import FFmpegCompositor
from autoshorts.media.encoder_probe import EncoderInfo
from autoshorts.media.source_audio import prepare_source_audio


@pytest.fixture
def ffmpeg(monkeypatch: pytest.MonkeyPatch) -> str:
    binary = shutil.which("ffmpeg")
    if binary is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg and ffprobe are required")
    monkeypatch.setattr("autoshorts.media.source_audio.get_ffmpeg_path", lambda: binary)
    return binary


def _video(ffmpeg: str, destination: Path, audio: str | None, *, audio_duration: float = 6) -> Path:
    cmd = [ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=96x64:r=24:d=6"]
    if audio is not None:
        cmd += ["-f", "lavfi", "-i", f"aevalsrc={audio}:s=48000:d={audio_duration}", "-c:a", "alac"]
    subprocess.run(
        [*cmd, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(destination)],
        check=True,
        capture_output=True,
        timeout=15,
    )
    return destination


def _spectral_peaks(
    ffmpeg: str, path: Path, frequencies: tuple[int, ...], *, start: float = 1, duration: float = 4
) -> list[float]:
    sample_rate = 4800
    cmd = [
        ffmpeg, "-v", "error", "-ss", str(start), "-i", str(path), "-t", str(duration),
        "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "-",
    ]  # fmt: skip
    proc = subprocess.run(cmd, check=True, capture_output=True, timeout=15)
    pcm = np.frombuffer(proc.stdout, dtype="<f4")
    window = np.hanning(len(pcm))
    spectrum = np.abs(np.fft.rfft(window * pcm)) * (2 / window.sum())
    return [float(spectrum[round(frequency * len(pcm) / sample_rate)]) for frequency in frequencies]


@pytest.mark.ffmpeg
@pytest.mark.parametrize("mains", [50, 60])
def test_hum_removal_preserves_other_audio_and_is_reused(
    ffmpeg: str, tmp_path: Path, mains: int
) -> None:
    source = _video(
        ffmpeg,
        tmp_path / "room.mp4",
        f"0.05*sin(2*PI*{mains}*t)+0.012*sin(4*PI*{mains}*t)+0.15*sin(2*PI*431*t)",
    )
    cache = tmp_path / "job"
    cleanup = prepare_source_audio(source, cache)
    assert cleanup.status == "cleaned"
    assert cleanup.frequencies_hz == (float(mains), float(mains * 2))
    assert cleanup.path != source
    saved_time = cleanup.path.stat().st_mtime_ns

    frequencies = (mains, mains * 2, 431)
    before = _spectral_peaks(ffmpeg, source, frequencies)
    after = _spectral_peaks(ffmpeg, cleanup.path, frequencies)
    assert after[0] < before[0] / 20
    assert after[1] < before[1] / 20
    assert after[2] == pytest.approx(before[2], rel=0.02)
    assert prepare_source_audio(source, cache) == cleanup
    assert cleanup.path.stat().st_mtime_ns == saved_time
    assert prepare_source_audio(source, cache, mode="off").path == source

    replacement = _video(ffmpeg, tmp_path / "replacement.mp4", "0.15*sin(2*PI*431*t)")
    replacement.replace(source)
    assert prepare_source_audio(source, cache).status == "no_hum"


@pytest.mark.ffmpeg
@pytest.mark.parametrize(
    ("audio", "status"),
    [(None, "no_audio"), ("0", "no_hum"), ("0.11*sin(2*PI*431*t)", "no_hum")],
)
def test_clean_silent_and_video_only_sources_are_left_untouched(
    ffmpeg: str, tmp_path: Path, audio: str | None, status: str
) -> None:
    source = _video(ffmpeg, tmp_path / "clean.mp4", audio)
    cache = tmp_path / "job"
    before = source.read_bytes()
    result = prepare_source_audio(source, cache)
    assert result.path == source
    assert result.status == status
    assert source.read_bytes() == before
    assert not cache.exists()


@pytest.mark.ffmpeg
def test_source_only_compositor_keeps_video_after_original_audio_ends(
    ffmpeg: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _video(ffmpeg, tmp_path / "short-audio.mp4", "0.15*sin(2*PI*431*t)", audio_duration=1)
    subtitles = tmp_path / "captions.ass"
    subtitles.write_text("[Script Info]\nPlayResX: 1080\nPlayResY: 1920\n", encoding="utf-8")
    compositor = FFmpegCompositor(ffmpeg_binary=ffmpeg)
    monkeypatch.setattr(
        compositor, "_get_encoder", lambda: EncoderInfo("libx264", ["-preset", "ultrafast"])
    )

    output = compositor.compose(
        job_id="short-audio",
        source_clip=source,
        background_path=None,
        edl=None,
        subtitles_path=subtitles,
        output_path=tmp_path / "short.mp4",
        layout_mode="full_center_crop",
        dopamine_level="none",
        source_only_audio=True,
    )
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)],
        check=True,
        capture_output=True,
        timeout=15,
    )
    streams = json.loads(probe.stdout)["streams"]
    durations = {stream["codec_type"]: float(stream["duration"]) for stream in streams}
    assert durations == pytest.approx({"video": 6, "audio": 6}, abs=0.06)
    assert _spectral_peaks(ffmpeg, output, (431,), start=0.25, duration=0.5)[0] > 0.05
    assert _spectral_peaks(ffmpeg, output, (431,))[0] < 1e-4


def test_source_only_compositor_suppresses_asset_fallback_and_explicit_bgm(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "source.mp4"
    source.touch()
    subs = tmp_path / "captions.ass"
    subs.touch()
    destination = tmp_path / "output.mp4"
    explicit_bgm = tmp_path / "explicit.wav"
    monkeypatch.setattr(compositor_mod, "has_audio_stream", lambda _path: True)
    monkeypatch.setattr(compositor_mod, "has_video_stream", lambda _path: True)
    monkeypatch.setattr(compositor_mod, "probe_media_duration", lambda _path: 8.0)
    selected_assets: list[str] = []

    def assets(asset_type: str) -> list[Path]:
        selected_assets.append(asset_type)
        return [tmp_path / f"{asset_type}.wav"]

    monkeypatch.setattr(compositor_mod, "find_user_audio_assets", assets)
    compositor = FFmpegCompositor(ffmpeg_binary="test-ffmpeg")
    monkeypatch.setattr(compositor, "_get_encoder", lambda: EncoderInfo("libx264"))
    commands: list[list[str]] = []

    def capture(cmd: list[str], *args: object) -> Path:
        commands.append(cmd)
        return destination

    monkeypatch.setattr(compositor, "_render_and_publish", capture)
    kwargs = dict(
        job_id="audio-test",
        source_clip=source,
        background_path=None,
        edl=None,
        subtitles_path=subs,
        output_path=destination,
        layout_mode="full_center_crop",
        dopamine_level="high",
    )
    compositor.compose(**kwargs, source_only_audio=True, bg_music_path=explicit_bgm)
    assert selected_assets == []
    assert str(explicit_bgm) not in commands[-1]
    assert all("amix=" not in arg for arg in commands[-1])

    compositor.compose(**kwargs)
    assert selected_assets == ["music", "sfx"]
    assert any("amix=" in arg for arg in commands[-1])
