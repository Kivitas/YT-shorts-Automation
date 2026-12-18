"""Remotion caption overlay: render word-by-word captions with React, then composite with FFmpeg.

The pipeline keeps FFmpeg as the only compositor. Remotion is used for one job only: rendering a
transparent caption track (VP9 with alpha) from word timings. FFmpeg then overlays that track onto
the finished Short, so layouts, audio, and encoding are unchanged.
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from autoshorts.core.models import JumpCut
from autoshorts.core.paths import PROJECT_ROOT
from autoshorts.media.ass_styler import (
    CAPTION_PRESETS,
    TimedWord,
    is_audio_event_token,
    offset_words_for_hook,
    remap_words_for_jump_cuts,
    shift_jump_cuts_for_hook,
    strip_emojis,
)
from autoshorts.media.downloader import run_command_with_cleanup

logger = logging.getLogger("autoshorts.remotion_overlay")

REMOTION_PROJECT_DIR = PROJECT_ROOT / "remotion"
COMPOSITION_ID = "CaptionOverlay"
OVERLAY_FPS = 30
RENDER_TIMEOUT_SEC = 900.0


class RemotionUnavailableError(RuntimeError):
    """Raised when the Remotion project has not been installed (npm install)."""


class RemotionRenderError(RuntimeError):
    """Raised when the Remotion render or the FFmpeg overlay step fails."""


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    """Format an RGB theme token as '#RRGGBB' for Remotion props."""
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def _ass_color_to_hex(color: str) -> str:
    bgr = bytes.fromhex(color.rstrip("&")[-6:])
    return rgb_to_hex((bgr[2], bgr[1], bgr[0]))


def _subtitle_top_percent(position: str) -> float:
    margins = {
        "top_safe": 1450,
        "bottom_safe": 420,
        "safe_zone": 670,
        "shorts_safe": 670,
        "mobile_safe": 670,
        "shorts": 670,
    }
    position = position.strip().lower()
    if position in margins:
        margin = margins[position]
    elif position.isdigit():
        margin = int(position)
    else:
        return 38.0
    # ASS places the baseline above its lower margin; set the top of the Remotion line just above it.
    return (1.0 - margin / 1920) * 100 - 4.0


def _remotion_binary(project_dir: Path) -> Path:
    name = "remotion.cmd" if os.name == "nt" else "remotion"
    return project_dir / "node_modules" / ".bin" / name


def is_remotion_ready(project_dir: Path = REMOTION_PROJECT_DIR) -> bool:
    """Check that the local CLI and renderer match the project's pinned versions."""
    if not _remotion_binary(project_dir).is_file():
        return False
    try:
        required = json.loads((project_dir / "package.json").read_text(encoding="utf-8"))[
            "dependencies"
        ]
        for name in ("@remotion/cli", "remotion", "satori"):
            package = project_dir / "node_modules" / name / "package.json"
            actual = json.loads(package.read_text(encoding="utf-8"))["version"]
            if actual != required[name]:
                return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


def _browser_executable() -> str | None:
    """Reuse an installed browser when the render host has one."""
    requested = os.environ.get("AUTOSHORTS_REMOTION_BROWSER", "").strip()
    if requested:
        executable = shutil.which(requested)
        if executable is None:
            raise RemotionUnavailableError(
                f"AUTOSHORTS_REMOTION_BROWSER does not point to an executable: {requested}"
            )
        return executable
    return (
        shutil.which("chromium")
        or shutil.which("chromium-browser")
        or shutil.which("google-chrome-stable")
        or shutil.which("google-chrome")
    )


def build_caption_timeline(
    words: Sequence[TimedWord | dict[str, Any]],
    *,
    hook_in_sec: float = 0.0,
    jump_cuts: Sequence[Any] | None = None,
    total_duration_sec: float | None = None,
) -> tuple[list[TimedWord], float | None]:
    """Map source-clip word timings onto the final Short's timeline.

    Applies the same hook trim and jump-cut remapping as the ASS subtitle writer, so the Remotion
    captions stay in sync with the rest of the edit.
    """
    timed = offset_words_for_hook(words, hook_in_sec) if hook_in_sec > 0 else list(words)
    duration = total_duration_sec
    cuts = shift_jump_cuts_for_hook(jump_cuts, hook_in_sec)
    if duration is not None:
        cuts = [
            JumpCut(cut_start=cut.cut_start, cut_end=duration) if cut.cut_end > duration else cut
            for cut in cuts
            if cut.cut_start < duration
        ]
    if cuts:
        timed = remap_words_for_jump_cuts(timed, cuts)
        if duration is not None:
            cut_total = sum(c.cut_end - c.cut_start for c in cuts)
            duration = max(0.0, duration - cut_total)
    else:
        timed = [w if isinstance(w, TimedWord) else TimedWord.from_dict(w) for w in timed]
    return timed, duration


def write_caption_plan(
    path: Path,
    words: Sequence[TimedWord],
    *,
    duration_sec: float,
    style_preset: str = "rapid",
    fps: int = OVERLAY_FPS,
    top_percent: float | None = None,
    font_size: int | None = None,
    words_per_page: int | None = None,
    subtitle_position: str | None = None,
    text_transform: str | None = None,
    enable_emojis: bool = True,
    width: int = 1080,
    height: int = 1920,
) -> Path:
    """Write the Remotion input props as JSON.

    Presets only change the caption look; 'rapid' shows 1-2 words at a time, others show 3.
    A ``top_percent`` for camera layouts takes priority over subtitle positioning. Older consumers
    can still read ``bottomPercent``.
    """
    style_preset = style_preset.strip().lower()
    if words_per_page is None:
        words_per_page = 2 if style_preset == "rapid" else 3
    resolved_font_size = font_size if font_size is not None else 46
    style = CAPTION_PRESETS.get(style_preset, CAPTION_PRESETS["rapid"])
    duration = max(0.5, float(duration_sec))
    clean_words: list[dict[str, str | float]] = []
    for word in words:
        if not (math.isfinite(word.start) and math.isfinite(word.end)):
            continue
        label = " ".join(word.word.split())
        if not label or is_audio_event_token(label):
            continue
        if not enable_emojis:
            label = strip_emojis(label)
        if text_transform == "uppercase":
            label = label.upper()
        elif text_transform == "title":
            label = label.title()
        start = max(0.0, word.start)
        end = min(duration, word.end)
        if label and end > start:
            clean_words.append({"text": label, "start": start, "end": end})
    clean_words.sort(key=lambda word: float(word["start"]))

    if top_percent is None and subtitle_position is not None:
        top_percent = _subtitle_top_percent(subtitle_position)
    caption_top = 38.0 if top_percent is None else min(max(top_percent, 5.0), 85.0)
    payload = {
        "words": clean_words,
        "durationSec": duration,
        "fps": fps,
        "wordsPerPage": words_per_page,
        "activeColor": _ass_color_to_hex(style["active_color"]),
        "primaryColor": _ass_color_to_hex(style["primary_color"]),
        "fontSize": resolved_font_size,
        "bottomPercent": caption_top,
        "stylePreset": style_preset,
    }
    if (width, height) != (1080, 1920):
        payload.update(width=width, height=height)
    if top_percent is not None:
        payload["topPercent"] = caption_top
    if text_transform is not None:
        payload["textTransform"] = text_transform
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def render_caption_overlay(
    props_path: Path,
    output_path: Path,
    *,
    project_dir: Path = REMOTION_PROJECT_DIR,
    timeout_sec: float = RENDER_TIMEOUT_SEC,
) -> Path:
    """Render the transparent caption track (VP9 + alpha) with the Remotion CLI."""
    binary = _remotion_binary(project_dir)
    if not binary.is_file():
        raise RemotionUnavailableError(
            f"Remotion is not installed in {project_dir}. Run `npm install` in that folder."
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    render_args = [
        str(binary.resolve()),
        "render",
        COMPOSITION_ID,
    ]
    options = [
        f"--props={props_path.resolve()}",
        "--codec=vp9",
        "--pixel-format=yuva420p",
        "--image-format=png",
        "--overwrite",
        "--log=error",
    ]
    if browser := _browser_executable():
        options.append(f"--browser-executable={browser}")
    try:
        with TemporaryDirectory(prefix=".remotion-", dir=output_path.parent) as directory:
            staged = Path(directory).resolve() / output_path.name
            # The timeout cleans up the entire browser process tree on Windows as well.
            proc = run_command_with_cleanup(
                [*render_args, str(staged), *options],
                timeout=timeout_sec,
                cwd=str(project_dir),
            )
            if proc.returncode != 0 or not staged.is_file() or staged.stat().st_size == 0:
                tail = (proc.stderr or proc.stdout or "").strip()[-800:]
                raise RemotionRenderError(
                    f"Remotion render failed (exit {proc.returncode}): {tail}"
                )
            staged.replace(output_path)
    except subprocess.TimeoutExpired as exc:
        raise RemotionRenderError(f"Remotion render timed out after {timeout_sec:.0f}s") from exc
    except OSError as exc:
        raise RemotionUnavailableError(
            f"Remotion could not render to {output_path}: {exc}"
        ) from exc
    return output_path


def overlay_captions(
    base_video: Path,
    caption_track: Path,
    output_path: Path,
    *,
    ffmpeg_path: str,
    timeout_sec: float = 900.0,
    encoder_args: list[str] | None = None,
) -> Path:
    """Composite the transparent caption track over the finished Short. Audio is copied as-is."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.resolve() in (base_video.resolve(), caption_track.resolve()):
        raise RemotionRenderError("Caption overlay output must differ from its inputs")

    enc_args = (
        encoder_args
        if encoder_args is not None
        else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"]
    )

    cmd = [
        ffmpeg_path,
        "-y",
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-i",
        str(base_video),
        # The native VP9 decoder drops the alpha plane and paints the captions over black.
        # libvpx-vp9 keeps it, so the transparent background shows the video underneath.
        "-c:v",
        "libvpx-vp9",
        "-i",
        str(caption_track),
        "-filter_complex",
        "[0:v][1:v]overlay=0:0:format=auto:eof_action=pass,format=yuv420p[v]",
        "-map",
        "[v]",
        "-map",
        "0:a?",
        *enc_args,
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
    ]
    try:
        with TemporaryDirectory(prefix=".caption-overlay-", dir=output_path.parent) as directory:
            staged = Path(directory).resolve() / output_path.name
            proc = run_command_with_cleanup([*cmd, str(staged)], timeout=timeout_sec)
            if proc.returncode != 0 or not staged.is_file() or staged.stat().st_size == 0:
                tail = (proc.stderr or proc.stdout or "").strip()[-800:]
                raise RemotionRenderError(
                    f"Caption overlay failed (exit {proc.returncode}): {tail}"
                )
            staged.replace(output_path)
    except subprocess.TimeoutExpired as exc:
        raise RemotionRenderError(f"Caption overlay timed out after {timeout_sec:.0f}s") from exc
    except OSError as exc:
        raise RemotionRenderError(f"Caption overlay failed: {exc}") from exc
    return output_path
