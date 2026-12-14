"""Streamer-cam (top) + gameplay (bottom) layout: spec resolution and filtergraph stages.

Pure helpers used by ``dopamine_effects.build_complex_filtergraph`` (geometry, filter strings)
and ``FFmpegCompositor`` (turning config/auto-detection into a usable ``CamLayoutSpec`` or
degrading to the split layout).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from autoshorts.core.render_spec import CAM_GAMEPLAY_LAYOUT, CamLayoutSpec, NormRect
from autoshorts.media.cam_detect import clamp_rect

logger = logging.getLogger(__name__)

MIN_TOP_RATIO = 0.2
MAX_TOP_RATIO = 0.8
MIN_RECT_SIDE = 0.02


def panel_heights(height: int, top_ratio: float) -> tuple[int, int]:
    """Exact (top, bottom) panel heights: both even, summing to ``height``."""
    ratio = min(max(float(top_ratio), MIN_TOP_RATIO), MAX_TOP_RATIO)
    top_h = int(round(height * ratio / 2)) * 2
    return top_h, height - top_h


def caption_margin_v(
    top_ratio: float, font_size: int = 76, height: int = 1920, gap: int = 56
) -> int:
    """ASS bottom ``MarginV`` that seats captions just below the cam/gameplay seam.

    Captions never sit on the seam or over the streamer's face: they go in the gameplay panel,
    ``gap`` px under the seam, and are kept clear of the bottom UI safe zone (the lowest 12%).
    At the default top_ratio 0.5 this lands at about 810, next to the usual 780.
    """
    seam = panel_heights(height, top_ratio)[0]
    line_h = int(font_size * 1.25)
    text_bottom = min(seam + gap + line_h, int(height * 0.88))
    return max(40, height - text_bottom)


def caption_top_percent(top_ratio: float, font_size: int = 76, height: int = 1920) -> float:
    """Top edge (percent of height) for a caption block that starts below the seam."""
    seam = panel_heights(height, top_ratio)[0]
    return round(min(seam + 40, int(height * 0.84)) / height * 100.0, 1)


def remap_punch_ins_for_cuts(punch_ins: Sequence[Any], cuts: Sequence[Any]) -> list[Any]:
    """Move zoom punch-ins onto the timeline that remains after the jump cuts are excised.

    Punch-ins are authored on the pre-cut timeline; the cam panel is built after the cut, so
    each start/end shifts earlier by the cut time that precedes it. Punches that collapse to
    nothing are dropped.
    """
    spans = sorted(
        (float(c.cut_start), float(c.cut_end)) for c in cuts if c.cut_end > c.cut_start >= 0
    )

    def removed(t: float) -> float:
        return sum(min(max(t - a, 0.0), b - a) for a, b in spans)

    out: list[Any] = []
    for p in punch_ins:
        start = float(p.timestamp) - removed(float(p.timestamp))
        end = float(p.timestamp + p.duration) - removed(float(p.timestamp + p.duration))
        if end - start < 0.1:
            continue
        out.append(p.model_copy(update={"timestamp": max(0.0, start), "duration": end - start}))
    return out


def valid_rect(rect: NormRect | None) -> NormRect | None:
    """A clamped copy of ``rect``, or None when it is missing, malformed or too small."""
    if rect is None:
        return None
    try:
        x, y, w, h = (float(v) for v in rect)
    except (TypeError, ValueError):
        return None
    clamped = clamp_rect((x, y, w, h))
    if clamped[2] < MIN_RECT_SIDE or clamped[3] < MIN_RECT_SIDE:
        return None
    return clamped


def _is_full_frame(rect: NormRect) -> bool:
    return rect[0] <= 0.0 and rect[1] <= 0.0 and rect[2] >= 1.0 and rect[3] >= 1.0


def crop_rect_filter(rect: NormRect) -> str:
    """Crop filter cutting a normalized rect out of the input (empty for the whole frame)."""
    if _is_full_frame(rect):
        return ""
    x, y, w, h = rect
    return f"crop=w=iw*{w:.4f}:h=ih*{h:.4f}:x=iw*{x:.4f}:y=ih*{y:.4f},"


def _panel_chain(rect: NormRect | None, w: int, h: int, fps: int, mirror: bool) -> str:
    """crop region -> scale to cover -> center crop to exact panel size -> SAR 1 -> fps."""
    pre = crop_rect_filter(rect) if rect is not None else ""
    flip = "hflip," if mirror else ""
    return (
        f"{pre}scale={w}:{h}:force_original_aspect_ratio=increase,"
        f"crop={w}:{h},{flip}setsar=1,fps={fps}"
    )


def build_cam_gameplay_stages(
    spec: CamLayoutSpec,
    *,
    source_label: str,
    cam_label: str | None,
    width: int,
    height: int,
    fps: int,
    punch_ins: Sequence[Any] = (),
    crop_focus: str = "center",
) -> tuple[list[str], str]:
    """Filter stages composing camera (top) over gameplay (bottom). Returns (stages, label).

    ``source_label`` is the (possibly jump-cut) source video. ``cam_label`` is the separate
    camera input for ``cam_source="file"``; None means the camera is cropped out of the source.
    ``punch_ins`` are zoom punch-ins already on the post-cut timeline; they zoom the camera
    panel only (the gameplay panel never zooms).
    """
    top_h, bottom_h = panel_heights(height, spec.top_ratio)
    game_rect = valid_rect(spec.gameplay_rect)
    stages: list[str] = []
    if cam_label is None:
        cam_rect = valid_rect(spec.cam_rect)
        if cam_rect is None:
            raise ValueError("cam_gameplay with cam_source='crop' needs a valid cam_rect")
        stages.append(f"[{source_label}]split=2[cam_src][game_src]")
        cam_in, game_in = "cam_src", "game_src"
    else:
        cam_rect = None
        cam_in, game_in = cam_label, source_label
    cam_chain = _panel_chain(cam_rect, width, top_h, fps, spec.mirror_cam)
    if punch_ins:
        from autoshorts.media.dopamine_effects import build_zoom_punch_filter

        stages.append(f"[{cam_in}]{cam_chain}[cam_pre_zoom]")
        zoom_stage, _ = build_zoom_punch_filter(
            punch_ins,
            input_label="cam_pre_zoom",
            output_label="cam_panel",
            target_w=width,
            target_h=top_h,
            crop_focus=crop_focus,
            fps=fps,
        )
        stages.append(zoom_stage)
    else:
        stages.append(f"[{cam_in}]{cam_chain}[cam_panel]")
    stages.append(f"[{game_in}]{_panel_chain(game_rect, width, bottom_h, fps, False)}[game_panel]")
    # A separate camera recording may outlast (or fall short of) the source: stop at the shorter.
    vstack_opts = ":shortest=1" if cam_label is not None else ""
    stages.append(f"[cam_panel][game_panel]vstack=inputs=2{vstack_opts}[stacked]")
    return stages, "stacked"


def cam_layout_from_config(cfg: Any) -> CamLayoutSpec:
    """Build the render-contract spec from a ``CamLayoutConfig`` (or any object with its fields)."""
    cam_file = getattr(cfg, "cam_file", None)
    return CamLayoutSpec(
        top_ratio=float(getattr(cfg, "top_ratio", 0.5)),
        cam_source=getattr(cfg, "cam_source", "crop"),
        cam_rect=_as_rect(getattr(cfg, "cam_rect", None)),
        cam_file=Path(cam_file) if cam_file else None,
        gameplay_rect=_as_rect(getattr(cfg, "gameplay_rect", None)),
        mirror_cam=bool(getattr(cfg, "mirror_cam", False)),
        exclude_cam_from_gameplay=bool(getattr(cfg, "exclude_cam_from_gameplay", False)),
    )


def gameplay_rect_excluding_cam(cam_rect: NormRect, min_area: float = 0.35) -> NormRect | None:
    """Largest full-height or full-width strip of the frame that does not touch ``cam_rect``.

    A rectangular crop cannot cut a corner overlay out of the middle of a frame, but it can drop
    the side (or the band) the overlay sits in. Returns None when no strip keeps at least
    ``min_area`` of the frame (a camera that fills most of the frame): the caller then keeps the
    whole frame rather than a sliver of gameplay.
    """
    x, y, w, h = cam_rect
    candidates: list[NormRect] = [
        (0.0, 0.0, x, 1.0),  # left of the camera
        (x + w, 0.0, 1.0 - (x + w), 1.0),  # right of the camera
        (0.0, 0.0, 1.0, y),  # above the camera
        (0.0, y + h, 1.0, 1.0 - (y + h)),  # below the camera
    ]
    best = max(candidates, key=lambda r: r[2] * r[3])
    if best[2] * best[3] < min_area:
        return None
    return tuple(round(max(0.0, v), 4) for v in best)  # type: ignore[return-value]


def _as_rect(value: Any) -> NormRect | None:
    if value is None:
        return None
    x, y, w, h = (float(v) for v in value)
    return (x, y, w, h)


def resolve_cam_layout(
    spec: CamLayoutSpec | None,
    *,
    source: Path,
    auto_detect: bool = True,
    detect: Callable[[Path], NormRect | None] | None = None,
    cam_file_ok: Callable[[Path], bool] | None = None,
) -> CamLayoutSpec | None:
    """Return a spec the filtergraph can render, or None to fall back to the split layout.

    Camera region: explicit ``cam_rect``; else (when ``auto_detect``) a detected facecam; else
    None. A ``file`` source needs an existing video ``cam_file``; if it is unusable the
    ``cam_rect`` crop path is tried before giving up. Never raises.
    """
    if spec is None:
        logger.warning("cam_gameplay requested without a cam layout; using split layout.")
        return None
    try:
        top = min(max(float(spec.top_ratio), MIN_TOP_RATIO), MAX_TOP_RATIO)
        if top != spec.top_ratio:
            logger.warning("cam_layout top_ratio %.2f clamped to %.2f", spec.top_ratio, top)
        spec = replace(spec, top_ratio=top, gameplay_rect=valid_rect(spec.gameplay_rect))
        if spec.cam_source == "file":
            cam_file = Path(spec.cam_file) if spec.cam_file else None
            usable = cam_file is not None and cam_file.is_file()
            if usable and cam_file_ok is not None:
                usable = cam_file_ok(cam_file)
            if usable:
                return spec
            logger.warning("cam_layout cam_file %s is unusable; trying crop mode.", spec.cam_file)
            spec = replace(spec, cam_source="crop", cam_file=None)
        rect = valid_rect(spec.cam_rect)
        if rect is None and auto_detect:
            if detect is None:
                from autoshorts.media.cam_detect import detect_facecam_rect as detect
            rect = valid_rect(detect(source))
            if rect is not None:
                logger.info("cam_layout: auto-detected facecam rect %s", rect)
        if rect is None:
            logger.warning(
                "cam_gameplay: no facecam region (set branding.cam_layout.cam_rect or install "
                "opencv for auto-detect); falling back to split layout."
            )
            return None
        gameplay_rect = spec.gameplay_rect
        if spec.exclude_cam_from_gameplay and gameplay_rect is None:
            gameplay_rect = gameplay_rect_excluding_cam(rect)
            if gameplay_rect is not None:
                logger.info("cam_layout: gameplay panel excludes the facecam: %s", gameplay_rect)
        return replace(spec, cam_source="crop", cam_rect=rect, gameplay_rect=gameplay_rect)
    except Exception as exc:  # never crash a render over layout resolution
        logger.warning(
            "cam_gameplay resolution failed (%s); using split layout.", exc, exc_info=True
        )
        return None


__all__ = [
    "CAM_GAMEPLAY_LAYOUT",
    "build_cam_gameplay_stages",
    "cam_layout_from_config",
    "caption_margin_v",
    "caption_top_percent",
    "crop_rect_filter",
    "gameplay_rect_excluding_cam",
    "panel_heights",
    "remap_punch_ins_for_cuts",
    "resolve_cam_layout",
    "valid_rect",
]
