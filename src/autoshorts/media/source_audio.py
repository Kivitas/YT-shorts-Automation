"""Measure steady electrical hum and prepare an optional lossless source-audio intermediate."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

import numpy as np

from autoshorts.media.downloader import run_command_with_cleanup
from autoshorts.media.encoder_probe import get_ffmpeg_path

logger = logging.getLogger(__name__)

_SAMPLE_RATE = 4000
_ANALYSIS_SEC = 60
_WINDOW_SEC = 2
_CHANNELS = 2
_CACHE_VERSION = 1


@dataclass(frozen=True)
class SourceAudio:
    path: Path
    status: Literal["off", "no_audio", "no_hum", "cleaned", "unavailable"]
    frequencies_hz: tuple[float, ...] = ()


def _steady_peak(spectra: np.ndarray, frequency: int) -> float | None:
    """Find a stable narrow peak within 1 Hz of a mains frequency or harmonic."""
    center = frequency * _WINDOW_SEC
    observed = spectra[:, center - 2 : center + 3]
    index = int(np.argmax(np.median(observed, axis=0)))
    amplitudes = observed[:, index]
    median = float(np.median(amplitudes))
    if median < 0.0006 or np.percentile(amplitudes, 20) < median * 0.5:
        return None

    # Compare with local low-frequency energy so speech, rumble, and other broad noise
    # do not trigger a notch just because they occupy the same frequency range.
    neighborhood = np.concatenate(
        (spectra[:, center - 16 : center - 5], spectra[:, center + 6 : center + 17]), axis=1
    )
    floor = np.maximum(np.median(neighborhood, axis=1), 0.00001)
    if np.percentile(amplitudes / floor, 20) < 6:
        return None
    return frequency + (index - 2) / _WINDOW_SEC


def _hum_frequencies(samples: np.ndarray) -> tuple[float, ...]:
    """Require a persistent 50/60 Hz fundamental before cutting its measured harmonics."""
    window_size = _SAMPLE_RATE * _WINDOW_SEC
    if len(samples) < 4 * _SAMPLE_RATE:
        return ()

    # Select the quieter windows per channel. A stereo downmix can cancel a hum whose
    # phase differs between channels. The overlap gives even a 4-second clip three windows.
    windows = np.lib.stride_tricks.sliding_window_view(samples, window_size, axis=0)[::_SAMPLE_RATE]
    window = np.hanning(window_size)
    count = max(3, (len(windows) * 3 + 4) // 5)
    found: dict[int, float] = {}
    for channel in range(samples.shape[1]):
        channel_windows = windows[:, channel]
        rms_order = np.argsort(np.mean(channel_windows**2, axis=1))[:count]
        spectra = np.abs(np.fft.rfft(channel_windows[rms_order] * window)) * (2 / window.sum())
        for fundamental in (50, 60):
            if (peak := _steady_peak(spectra, fundamental)) is None:
                continue
            found.setdefault(fundamental, peak)
            for multiple in (2, 3, 4):
                harmonic = fundamental * multiple
                if (peak := _steady_peak(spectra, harmonic)) is not None:
                    found.setdefault(harmonic, peak)
    return tuple(found[key] for key in sorted(found))


@lru_cache(maxsize=128)
def _measure_source(
    source: Path, source_signature: tuple[int, int, int], ffmpeg: str
) -> tuple[float, ...]:
    # The signature is part of the cache key so a re-download cannot reuse old measurements.
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-t",
            str(_ANALYSIS_SEC),
            "-ac",
            str(_CHANNELS),
            "-ar",
            str(_SAMPLE_RATE),
            "-f",
            "f32le",
            "-",
        ],  # fmt: skip
        check=True,
        capture_output=True,
        timeout=30,
    )
    samples = np.frombuffer(proc.stdout, dtype="<f4").reshape(-1, _CHANNELS)
    return _hum_frequencies(samples)


def prepare_source_audio(source: Path, work_dir: Path, *, mode: str = "auto") -> SourceAudio:
    """Share one cleaned source across all renderers while retaining the original for edits.

    Copy the video stream and keep the cleaned audio losslessly until the final encode.
    A narrow 4 Hz notch per detected peak avoids removing an entire bass band or delaying
    the track with a forward/reverse filter. Leave the original in place on failed analysis.
    """
    if mode == "off":
        return SourceAudio(source, "off")

    tmp: Path | None = None
    try:
        from autoshorts.media.ffmpeg_tools import probe_media_cached

        info = probe_media_cached(source)
        if not info.get("has_audio") and info.get("has_video"):
            return SourceAudio(source, "no_audio")
        stats = source.stat()
        signature = (stats.st_mtime_ns, stats.st_size, stats.st_ino)
        ffmpeg = get_ffmpeg_path()
        peaks = _measure_source(source.resolve(), signature, ffmpeg)
        if not peaks:
            return SourceAudio(source, "no_hum")

        cache_key = repr((source.resolve(), signature, peaks, _CACHE_VERSION)).encode("utf-8")
        cleaned = work_dir / f"source_audio_{hashlib.sha256(cache_key).hexdigest()[:20]}.mp4"
        if cleaned.is_file() and cleaned.stat().st_size > 0:
            return SourceAudio(cleaned, "cleaned", peaks)

        filters = ",".join(f"bandreject=f={peak:g}:t=h:w=4" for peak in peaks)
        work_dir.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=".clean_audio_", suffix=".mp4", dir=work_dir)
        os.close(fd)
        tmp = Path(name)
        proc = run_command_with_cleanup(
            [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-nostdin",
                "-loglevel",
                "error",
                "-i",
                str(source),
                "-map",
                "0:v:0",
                "-map",
                "0:a:0",
                "-c:v",
                "copy",
                "-af",
                filters,
                "-c:a",
                "alac",
                str(tmp),
            ],  # fmt: skip
            timeout=180,
        )
        if proc.returncode or tmp.stat().st_size == 0:
            raise RuntimeError("FFmpeg failed to create the cleaned source")
        os.replace(tmp, cleaned)
        return SourceAudio(cleaned, "cleaned", peaks)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        logger.debug("Source audio cleanup unavailable", exc_info=True)
        return SourceAudio(source, "unavailable")
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
