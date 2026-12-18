"""High-Dopamine filtergraph builder and effects engine for 9:16 vertical Shorts.

Implements:
- 5 Layout Modes: split_50_50, split_70_30, full_blur_bg, full_center_crop, pip_gameplay
- Color grading LUT filters: vibrant, cinematic, warm, crisp, none
- Channel watermark branding filter with configurable position and opacity
- Dynamic progress bar overlay (top, bottom, seam, none)
- Zoom punch-ins synchronized with emphasis words from EDL
- Jump cuts excising dead air/silence from EDL
- Audio normalization (voice boost + loudnorm + EBU R128 mastering)
- Ducked background music and event-synced transition SFX (adelay)
- User-supplied background asset picker with random temporal offsets
- Procedural lavfi fallback background when user assets are empty
- Dopamine presets: low, medium, high
"""

from __future__ import annotations

import logging
import random
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from autoshorts.core.models import EditDecisionList, JumpCut, ZoomPunchIn
from autoshorts.core.paths import escape_ffmpeg_filter_path, get_assets_dir
from autoshorts.core.render_spec import CAM_GAMEPLAY_LAYOUT, CamLayoutSpec
from autoshorts.media.ass_styler import shift_jump_cuts_for_hook
from autoshorts.media.audio_master import build_loudnorm_filter
from autoshorts.media.cam_layout import (
    build_cam_gameplay_stages,
    panel_heights,
    remap_punch_ins_for_cuts,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DopaminePreset:
    """Feature toggles corresponding to dopamine presets."""

    level: str
    enable_progress_bar: bool
    enable_zoom_punch_ins: bool
    enable_loudnorm: bool
    enable_music_ducking: bool
    enable_sfx: bool
    enable_hook_card: bool
    enable_split_separator: bool = False
    split_separator_style: str = "none"
    enable_chyron: bool = False
    chyron_badge: str = "BREAKING NEWS"
    chyron_style: str = "broadcast_red"


DOPAMINE_PRESETS: dict[str, DopaminePreset] = {
    "none": DopaminePreset(
        level="none",
        enable_progress_bar=False,
        enable_zoom_punch_ins=False,
        enable_loudnorm=False,
        enable_music_ducking=False,
        enable_sfx=False,
        enable_hook_card=False,
        enable_split_separator=False,
        split_separator_style="none",
        enable_chyron=False,
        chyron_badge="BREAKING NEWS",
        chyron_style="broadcast_red",
    ),
    "low": DopaminePreset(
        level="low",
        enable_progress_bar=False,
        enable_zoom_punch_ins=False,
        enable_loudnorm=False,
        enable_music_ducking=False,
        enable_sfx=False,
        enable_hook_card=False,
        enable_split_separator=False,
        split_separator_style="none",
        enable_chyron=False,
        chyron_badge="BREAKING NEWS",
        chyron_style="broadcast_red",
    ),
    "medium": DopaminePreset(
        level="medium",
        enable_progress_bar=True,
        enable_zoom_punch_ins=False,
        enable_loudnorm=True,
        enable_music_ducking=False,
        enable_sfx=False,
        enable_hook_card=True,
        enable_split_separator=False,
        split_separator_style="none",
        enable_chyron=False,
        chyron_badge="BREAKING NEWS",
        chyron_style="broadcast_red",
    ),
    "high": DopaminePreset(
        level="high",
        enable_progress_bar=True,
        enable_zoom_punch_ins=True,
        enable_loudnorm=True,
        enable_music_ducking=True,
        enable_sfx=True,
        enable_hook_card=True,
        enable_split_separator=False,
        split_separator_style="none",
        enable_chyron=False,
        chyron_badge="BREAKING NEWS",
        chyron_style="broadcast_red",
    ),
    "ultra": DopaminePreset(
        level="ultra",
        enable_progress_bar=True,
        enable_zoom_punch_ins=True,
        enable_loudnorm=True,
        enable_music_ducking=True,
        enable_sfx=True,
        enable_hook_card=True,
        enable_split_separator=True,
        split_separator_style="glow",
        enable_chyron=False,
        chyron_badge="BREAKING NEWS",
        chyron_style="broadcast_red",
    ),
    "extreme": DopaminePreset(
        level="extreme",
        enable_progress_bar=True,
        enable_zoom_punch_ins=True,
        enable_loudnorm=True,
        enable_music_ducking=True,
        enable_sfx=True,
        enable_hook_card=True,
        enable_split_separator=True,
        split_separator_style="glow",
        enable_chyron=False,
        chyron_badge="BREAKING NEWS",
        chyron_style="broadcast_red",
    ),
}


def get_dopamine_preset(level: str = "medium") -> DopaminePreset:
    """Retrieve the DopaminePreset for the specified level ('none', 'low', 'medium', 'high', 'ultra', 'extreme')."""
    normalized = (level or "medium").strip().lower()
    return DOPAMINE_PRESETS.get(normalized, DOPAMINE_PRESETS["medium"])


def build_color_grading_filter(preset: str = "none") -> str:
    """Generate color grading filter expression.

    Supported presets: 'none', 'vibrant', 'cinematic', 'warm', 'crisp'.
    """
    clean_preset = (preset or "none").strip().lower()
    if clean_preset == "none" or not clean_preset:
        return ""
    elif clean_preset == "vibrant":
        return "eq=saturation=1.28:contrast=1.08:brightness=0.02,unsharp=5:5:0.8:5:5:0.0"
    elif clean_preset == "cinematic":
        return "eq=contrast=1.12:saturation=0.92:gamma_r=1.04:gamma_b=0.96,colorbalance=rs=0.04:bs=-0.04:rh=-0.03:bh=0.05"
    elif clean_preset == "warm":
        return "eq=gamma_r=1.08:gamma_g=1.02:gamma_b=0.92:saturation=1.14:contrast=1.04"
    elif clean_preset == "crisp":
        return "unsharp=5:5:1.2:5:5:0.0,eq=contrast=1.06:saturation=1.06"
    return ""


@lru_cache(maxsize=1)
def _watermark_font_path() -> Path | None:
    """Prefer a scalable system font FFmpeg can load without a fontconfig substitution."""
    for name in ("DejaVuSans.ttf", "LiberationSans-Regular.ttf", "Arial.ttf", "arial.ttf"):
        try:
            path = Path(ImageFont.truetype(name, size=32).path)
        except OSError:
            continue
        if path.is_file():
            return path
    return None


def build_watermark_filter(
    watermark_text: str | None,
    position: str = "top_right",
    opacity: float = 0.65,
    width: int = 1080,
    height: int = 1920,
) -> str:
    """Generate drawtext filter string for channel handle watermark branding."""
    if not watermark_text:
        return ""

    # Two-level FFmpeg escaping, unquoted: option level (backslash, apostrophe, colon) first, then
    # filtergraph level (backslash, apostrophe, brackets, comma, semicolon). Quoting the text and
    # using a backslash-apostrophe inside the quotes is unreliable: a following escaped colon or the quote gets
    # mis-parsed and swallows the remaining drawtext options. expansion=none makes '%' literal.
    bs = "\\"
    escaped_text = watermark_text.replace(bs, bs * 2).replace("'", bs + "'").replace(":", bs + ":")
    escaped_text = escaped_text.replace(bs, bs * 2).replace("'", bs + "'")
    for ch in "[],;":
        escaped_text = escaped_text.replace(ch, bs + ch)

    pos = (position or "top_right").strip().lower()
    if pos == "top_left":
        x_expr = "60" if width == 1080 else f"{int(60 * width / 1080)}"
        y_expr = "180" if height == 1920 else f"{int(180 * height / 1920)}"
    elif pos == "bottom_right":
        x_expr = "w-tw-160" if width == 1080 else f"w-tw-{int(160 * width / 1080)}"
        y_expr = "h-th-420" if height == 1920 else f"h-th-{int(420 * height / 1920)}"
    elif pos == "bottom_center":
        x_expr = "(w-tw)/2"
        y_expr = "h-th-380" if height == 1920 else f"h-th-{int(380 * height / 1920)}"
    else:  # top_right (default)
        x_expr = "w-tw-60" if width == 1080 else f"w-tw-{int(60 * width / 1080)}"
        y_expr = "180" if height == 1920 else f"{int(180 * height / 1920)}"

    fontsize = max(18, int(32 * width / 1080))
    alpha_val = max(0.05, min(1.0, opacity))
    font_path = _watermark_font_path()
    font_option = f"fontfile={escape_ffmpeg_filter_path(font_path)}:" if font_path else ""

    return (
        f"drawtext=text={escaped_text}:expansion=none:{font_option}fontcolor=white@{alpha_val:.2f}:"
        f"fontsize={fontsize}:x={x_expr}:y={y_expr}:shadowcolor=black@0.5:shadowx=2:shadowy=2"
    )


def calculate_optical_center(
    crop_focus: str = "center",
    *,
    width_delta: str = "(iw-ow)",
    height_delta: str = "(ih-oh)",
    clock: str = "t",
) -> tuple[str, str]:
    """Calculate optical (x, y) crop expressions for speaker-centered zoom punches.

    Aligns zoom center directly with the active speaker's face based on crop_focus:
    - 'left': speaker framed on left side (x='(iw-ow)*0.22', y='(ih-oh)*0.40')
    - 'right': speaker framed on right side (x='(iw-ow)*0.78', y='(ih-oh)*0.40')
    - 'dynamic': horizontal sinusoidal tracking matching moving speaker
    - 'center': centered framing (x='(iw-ow)/2', y='(ih-oh)/2')
    """
    focus = (crop_focus or "center").strip().lower()
    if focus == "left":
        return f"{width_delta}*0.22", f"{height_delta}*0.40"
    if focus == "right":
        return f"{width_delta}*0.78", f"{height_delta}*0.40"
    if focus == "dynamic":
        return f"{width_delta}*(0.5+0.25*sin({clock}*0.35))", f"{height_delta}/2"
    return f"{width_delta}/2", f"{height_delta}/2"


def build_zoom_punch_filter(
    zoom_punch_ins: Sequence[ZoomPunchIn],
    input_label: str = "top_scaled",
    output_label: str = "top",
    ramp_duration_sec: float = 0.15,
    target_w: int = 1080,
    target_h: int = 960,
    crop_focus: str = "center",
    fps: int = 30,
) -> tuple[str, str]:
    """Animate a fixed-size video with eased, frame-evaluated foreground punch-ins."""
    if not zoom_punch_ins:
        return f"[{input_label}]copy[{output_label}]", output_label

    # FFmpeg's crop dimensions are evaluated only at initialization. zoompan can
    # evaluate the scale each frame while emitting one frame per input frame.
    strongest = "0"
    for punch in zoom_punch_ins:
        start = punch.timestamp
        end = start + punch.duration
        ramp = min(ramp_duration_sec, punch.duration / 2.0)
        if ramp > 0.001:
            phase = f"clip(min(ot-{start:.6f},{end:.6f}-ot)/{ramp:.6f},0,1)"
            envelope = f"(1-cos(PI*{phase}))/2"
        else:
            envelope = f"between(ot,{start:.6f},{end:.6f})"
        strongest = f"max({strongest},{punch.scale - 1.0:.6f}*({envelope}))"

    x, y = calculate_optical_center(
        crop_focus, width_delta="(iw-iw/zoom)", height_delta="(ih-ih/zoom)", clock="ot"
    )
    return (
        f"[{input_label}]zoompan=z='1+{strongest}':x='{x}':y='{y}':"
        f"d=1:s={target_w}x{target_h}:fps={fps},setsar=1[{output_label}]",
        output_label,
    )


def _post_cut_seam_timestamps(jump_cuts: Sequence[JumpCut]) -> list[float]:
    """Compute the post-cut timeline timestamps where each jump-cut seam lands.

    When ``select='not(between(t, cut_start, cut_end))',setpts=N/FRAME_RATE/TB`` runs,
    each cut interval ``[cut_start, cut_end]`` collapses to a single seam at
    ``cut_start - cumulative_prior_removed``.
    """
    sorted_cuts = shift_jump_cuts_for_hook(jump_cuts, 0.0)
    seams: list[float] = []
    removed_so_far = 0.0
    for cut in sorted_cuts:
        c_start, c_end = cut.cut_start, cut.cut_end
        seam_t = max(0.0, c_start - removed_so_far)
        seams.append(round(seam_t, 3))
        removed_so_far += c_end - c_start
    return seams


def build_visual_momentum_filter(
    jump_cuts: Sequence[JumpCut],
    input_label: str = "top",
    output_label: str = "top_momentum",
    whip_duration_sec: float = 0.08,
    target_w: int = 1080,
    target_h: int = 960,
    post_cut_timeline: bool = True,
) -> tuple[str, str]:
    """Generate subtle whip-pan micro-transitions at jump cuts to maintain visual momentum.

    Applies a dynamic horizontal micro-shift during the transition boundaries of each cut
    to hide audio/visual seams with energetic motion. When ``post_cut_timeline=True``
    (the default, as this filter runs after ``build_jumpcut_select_filter``), cut timestamps
    are mapped to their collapsed post-cut seam times so the whip-pan fires on the actual seam.
    """
    if not jump_cuts:
        return f"[{input_label}]copy[{output_label}]", output_label

    terms = ["0"]
    dur = max(0.01, whip_duration_sec)
    if post_cut_timeline:
        for seam_t in _post_cut_seam_timestamps(jump_cuts):
            st = max(0.0, seam_t - dur)
            et = seam_t + dur
            shift_expr = f"(sin(3.14159*(t-{st:.2f})/{dur:.2f})*between(t,{st:.2f},{seam_t:.2f}))"
            shift_expr_post = (
                f"(-sin(3.14159*(t-{seam_t:.2f})/{dur:.2f})*between(t,{seam_t:.2f},{et:.2f}))"
            )
            terms.append(f"({shift_expr}+{shift_expr_post})")
    else:
        for cut in jump_cuts:
            st = max(0.0, cut.cut_start - dur)
            et = cut.cut_end + dur
            shift_expr = (
                f"(sin(3.14159*(t-{st:.2f})/{dur:.2f})*between(t,{st:.2f},{cut.cut_start:.2f}))"
            )
            shift_expr_post = f"(-sin(3.14159*(t-{cut.cut_end:.2f})/{dur:.2f})*between(t,{cut.cut_end:.2f},{et:.2f}))"
            terms.append(f"({shift_expr}+{shift_expr_post})")

    impulse_expr = "+".join(terms)
    momentum_str = (
        f"[{input_label}]crop=w='iw*0.96':h='ih*0.96':"
        f"x='(iw-ow)/2+(iw-ow)*0.4*({impulse_expr})':y='(ih-oh)/2',"
        f"scale={target_w}:{target_h}[{output_label}]"
    )
    return momentum_str, output_label


def build_split_separator_filter(
    input_label: str = "stacked",
    output_label: str = "stacked_sep",
    seam_y: int = 960,
    width: int = 1080,
    duration_sec: float = 45.0,
    style: str = "glow",
) -> tuple[str, str]:
    """Generate sleek glowing separator line or subtle shadow depth at split-screen seam.

    Supported styles:
    - 'glow': Modern cyan/white glowing separator line with subtle gradient depth
    - 'drawbox' / 'neon': 4px glowing neon divider via drawbox filter
    - 'dark': Clean dark border divider via drawbox filter
    - 'shadow': Soft drop-shadow bar creating visual elevation between top and bottom clips
    - 'line': Clean minimalist neutral line
    - 'none': Pass through unchanged
    """
    clean_style = (style or "glow").strip().lower()
    if clean_style == "none":
        return f"[{input_label}]copy[{output_label}]", output_label

    dur = max(1.0, duration_sec)

    if clean_style in ("drawbox", "neon"):
        line_filter = f"[{input_label}]drawbox=x=0:y={seam_y - 2}:w=iw:h=4:color=0x00E5FF@0.9:t=fill[{output_label}]"
        return line_filter, output_label

    elif clean_style == "dark":
        line_filter = f"[{input_label}]drawbox=x=0:y={seam_y - 2}:w=iw:h=4:color=black@0.85:t=fill[{output_label}]"
        return line_filter, output_label

    elif clean_style == "shadow":
        line_filter = (
            f"color=c=black@0.45:s={width}x8:d={dur:.2f}[shadow_bar]; "
            f"[{input_label}][shadow_bar]overlay=x=0:y={seam_y - 4}[{output_label}]"
        )
        return line_filter, output_label

    elif clean_style == "line":
        line_filter = (
            f"color=c=white@0.80:s={width}x2:d={dur:.2f}[sep_line]; "
            f"[{input_label}][sep_line]overlay=x=0:y={seam_y - 1}[{output_label}]"
        )
        return line_filter, output_label

    else:  # 'glow' (default)
        halo_h = 6
        core_h = 2
        line_filter = (
            f"color=c=0x00E5FF@0.40:s={width}x{halo_h}:d={dur:.2f}[sep_halo]; "
            f"color=c=white@0.90:s={width}x{core_h}:d={dur:.2f}[sep_core]; "
            f"[{input_label}][sep_halo]overlay=x=0:y={seam_y - halo_h // 2}[with_halo]; "
            f"[with_halo][sep_core]overlay=x=0:y={seam_y - core_h // 2}[{output_label}]"
        )
        return line_filter, output_label


SEAM_FADE_SECONDS = 0.012  # each side of a jump-cut seam; inaudible but removes the click
MAX_DECLICK_SEAMS = 60  # keep the filter expression short for very heavily cut clips


def _seam_declick_filter(jump_cuts: Sequence[JumpCut]) -> str:
    """Audio filter suffix that dips the volume to zero exactly at each post-cut seam.

    ``aselect`` joins two audio fragments with a hard edge, which clicks when the waveform is not
    at zero. A 12 ms V-shaped dip around every seam (``min`` of per-seam ramps, sample-accurate) removes the click
    without audibly changing speech. Returns "" when there is nothing to fix.
    """
    seams = [t for t in _post_cut_seam_timestamps(jump_cuts) if t > 0.0][:MAX_DECLICK_SEAMS]
    if not seams:
        return ""
    ramps = ",".join(f"clip(abs(t-{t:.3f})/{SEAM_FADE_SECONDS},0,1)" for t in seams)
    expr = ramps if len(seams) == 1 else f"min({ramps})"
    # aeval is sample-accurate (volume eval=frame only updates once per audio frame); val(ch)
    # keeps every channel independent so stereo is not collapsed.
    return f",aeval='val(ch)*{expr}':c=same"


def build_jumpcut_select_filter(
    jump_cuts: Sequence[JumpCut],
    v_in: str = "v_in",
    v_out: str = "v_cut",
    a_in: str = "a_in",
    a_out: str = "a_cut",
) -> tuple[str, str, str]:
    """Generate select/aselect filter expressions excising dead air intervals from EDL.

    Returns:
        (filter_string, final_v_out, final_a_out)
    """
    if not jump_cuts:
        return "", v_in, a_in

    # Intervals to drop: between(t, cut_start, cut_end)
    drop_conditions = [f"between(t,{cut.cut_start:.2f},{cut.cut_end:.2f})" for cut in jump_cuts]
    cond_str = "+".join(drop_conditions)

    seam_fade = _seam_declick_filter(jump_cuts)
    filter_str = (
        f"[{v_in}]select='not({cond_str})',setpts=N/FRAME_RATE/TB[{v_out}]; "
        f"[{a_in}]aselect='not({cond_str})',asetpts=N/SR/TB{seam_fade}[{a_out}]"
    )
    return filter_str, v_out, a_out


def build_progress_bar_filter(
    duration_sec: float,
    input_label: str = "stacked",
    output_label: str = "with_bar",
    color: str = "red@0.8",
    height: int = 12,
    width: int = 1080,
    position: str = "top",
    total_height: int = 1920,
    layout_mode: str = "split_50_50",
    seam_y: int | None = None,
) -> tuple[str, str]:
    """Generate dynamic progress bar overlay moving across the video duration.

    Supports positions: 'top' (y=0), 'bottom' (y=total_height - height),
    'seam' (y at split seam), 'none' (disabled).
    """
    pos = (position or "top").strip().lower()
    if pos == "none":
        return f"[{input_label}]copy[{output_label}]", output_label

    if pos == "bottom":
        y_coord = total_height - height
    elif pos == "seam":
        if seam_y is not None:
            y_coord = seam_y - height // 2
        elif layout_mode == "split_70_30":
            y_coord = int(total_height * 0.70) - height // 2
        else:
            y_coord = total_height // 2 - height // 2
    else:  # top (default)
        y_coord = 0

    safe_duration = max(1.0, duration_sec)
    bar_filter = (
        f"color=c={color}:s={width}x{height}:d={safe_duration:.2f}[bar_color]; "
        f"[{input_label}][bar_color]overlay=x='-{width}+({width}*t/{safe_duration:.2f})':y={y_coord}[{output_label}]"
    )
    return bar_filter, output_label


def find_user_background_videos(
    category: str = "minecraft",
    assets_dir: Path | None = None,
) -> list[Path]:
    """Find all valid video files in assets/backgrounds/<category>/."""
    from autoshorts.media.background_fetcher import (
        BACKGROUND_VIDEO_EXTENSIONS,
        is_valid_background_file,
        normalize_category,
    )

    base = assets_dir or get_assets_dir()
    clean_cat = normalize_category(category)
    bg_dir = base / "backgrounds" / clean_cat
    if not bg_dir.is_dir():
        literal_dir = base / "backgrounds" / category
        if not literal_dir.is_dir():
            return []
        bg_dir = literal_dir

    return [
        p
        for p in bg_dir.iterdir()
        if p.suffix.lower() in BACKGROUND_VIDEO_EXTENSIONS and is_valid_background_file(p)
    ]


def pick_background_asset(
    category: str = "minecraft",
    assets_dir: Path | None = None,
    total_clip_duration: float = 45.0,
    auto_fetch: bool = True,
) -> tuple[Path | None, float]:
    """Pick a user background video and compute a random start offset.

    When category is selected (or 'auto') and no video files exist, automatically
    invokes ensure_backgrounds_available(category) to download a clip on the fly
    before falling back to procedural lavfi gradient.

    Returns:
        (video_path, start_offset_seconds)
        If no user video is found, returns (None, 0.0) signaling procedural lavfi fallback.
    """
    from autoshorts.media.background_fetcher import (
        ensure_backgrounds_available,
        normalize_category,
    )

    raw_cat = (category or "minecraft").strip().lower()

    if raw_cat == "auto":
        # Check if any category already has candidates
        mc = find_user_background_videos(category="minecraft", assets_dir=assets_dir)
        sw = find_user_background_videos(category="subway", assets_dir=assets_dir)
        if mc and not sw:
            target_cat = "minecraft"
            candidates = mc
        elif sw and not mc:
            target_cat = "subway"
            candidates = sw
        elif mc and sw:
            target_cat = random.choice(["minecraft", "subway"])
            candidates = mc if target_cat == "minecraft" else sw
        else:
            target_cat = "minecraft"
            candidates = []
    else:
        target_cat = normalize_category(raw_cat)
        candidates = find_user_background_videos(category=target_cat, assets_dir=assets_dir)

    if not candidates and auto_fetch:
        try:
            logger.info(
                "No background video found for '%s'. Attempting on-demand auto-fetch...",
                target_cat,
            )
            ensure_backgrounds_available(
                category=target_cat,
                min_clips=1,
                assets_dir=assets_dir,
            )
            candidates = find_user_background_videos(category=target_cat, assets_dir=assets_dir)
        except Exception as exc:
            logger.warning(
                "Failed to auto-fetch background clips for category '%s': %s",
                target_cat,
                exc,
                exc_info=True,
            )

    if not candidates:
        logger.warning(
            "No background videos found in assets/backgrounds/%s. Falling back to lavfi background.",
            target_cat,
        )
        return None, 0.0

    chosen = random.choice(candidates)
    random_offset = random.uniform(0.0, 180.0)
    return chosen, random_offset


def find_user_audio_assets(
    subfolder: str,
    assets_dir: Path | None = None,
) -> list[Path]:
    """Find audio files (.mp3, .wav, .aac, .ogg) in assets/<subfolder>/."""
    base = assets_dir or get_assets_dir()
    target_dir = base / subfolder
    if not target_dir.is_dir():
        return []
    valid_exts = {".mp3", ".wav", ".aac", ".ogg", ".m4a"}
    return [p for p in target_dir.iterdir() if p.is_file() and p.suffix.lower() in valid_exts]


def build_speaker_crop_filter(
    width: int,
    height: int,
    crop_focus: str = "center",
) -> str:
    """Build FFmpeg crop filter expression for speaker framing.

    Supports:
    - 'center': standard centered crop (crop=w:h)
    - 'left': left-speaker focused crop (crop=w:h:x='(in_w-out_w)*0.22':y='(in_h-out_h)/2')
    - 'right': right-speaker focused crop (crop=w:h:x='(in_w-out_w)*0.78':y='(in_h-out_h)/2')
    - 'dynamic': slow sinusoidal horizontal pan across speakers
      (crop=w:h:x='(in_w-out_w)*(0.5+0.25*sin(t*0.35))':y='(in_h-out_h)/2')
    """
    focus = (crop_focus or "center").strip().lower()
    if focus == "left":
        return f"crop={width}:{height}:x='(in_w-out_w)*0.22':y='(in_h-out_h)/2'"
    if focus == "right":
        return f"crop={width}:{height}:x='(in_w-out_w)*0.78':y='(in_h-out_h)/2'"
    if focus == "dynamic":
        return f"crop={width}:{height}:x='(in_w-out_w)*(0.5+0.25*sin(t*0.35))':y='(in_h-out_h)/2'"
    return f"crop={width}:{height}"


def build_complex_filtergraph(
    source_clip_has_audio: bool,
    subtitles_path: Path | str,
    duration_sec: float,
    dopamine_preset: DopaminePreset,
    edl: EditDecisionList | None = None,
    fonts_dir: Path | str | None = None,
    has_background_video: bool = True,
    music_input_index: int | None = None,
    sfx_input_index: int | None = None,
    layout_mode: str = "split_50_50",
    color_grading: str = "none",
    watermark_text: str | None = None,
    watermark_position: str = "top_right",
    watermark_opacity: float = 0.65,
    progress_bar_position: str = "bottom",
    progress_bar_color: str = "red@0.8",
    voice_boost: bool = True,
    target_lufs: float = -14.0,
    bg_music_volume: float = 0.18,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    crop_focus: str = "center",
    split_separator: str = "none",
    source_clip_has_video: bool = True,
    rhythm_ducking_release: float | None = None,
    enable_visual_momentum: bool | None = None,
    skip_in_graph_loudnorm: bool = False,
    enable_chyron: bool = False,
    chyron_badge: str | None = None,
    chyron_text: str | None = None,
    chyron_style: str = "broadcast_red",
    cam_layout: CamLayoutSpec | None = None,
    chyron_in_subtitles: bool = False,
) -> tuple[str, str, str]:
    """Construct the complete FFmpeg -filter_complex string for 9:16 Shorts compositing.

    Supports 5 layout modes:
    - 'split_50_50': Top 50% speaker + Bottom 50% gameplay
    - 'split_70_30': Top 70% speaker + Bottom 30% gameplay
    - 'full_blur_bg': Single-source blurred background + centered 16:9 foreground
    - 'full_center_crop': Single-source full vertical center crop
    - 'pip_gameplay': Full vertical speaker + Picture-in-Picture gameplay box
    - 'cam_gameplay': Streamer camera (top, cropped from the source or input 1) + gameplay
      (bottom, from the source). Needs ``cam_layout``; without it the default split is built.

    ``chyron_in_subtitles``: the ASS file already carries the chyron badge/headline events, so
    the drawbox/drawtext chyron is skipped (otherwise both would be drawn on top of each other).

    Returns:
        (filter_complex_string, out_video_label, out_audio_label)
    """
    filter_stages: list[str] = []
    mode = (layout_mode or "split_50_50").strip().lower()
    cam_seam_y: int | None = None

    # Pre-extract valid jump cuts
    valid_cuts = shift_jump_cuts_for_hook(edl.jump_cuts, 0.0) if edl else []
    current_a = "0:a" if source_clip_has_audio else None
    wire_momentum = (
        enable_visual_momentum
        if enable_visual_momentum is not None
        else (dopamine_preset.level in ("ultra", "extreme"))
    )

    # Determine effective split separator style across layout and preset
    eff_sep = (
        split_separator
        if split_separator != "none"
        else (
            dopamine_preset.split_separator_style
            if getattr(dopamine_preset, "enable_split_separator", False)
            else "none"
        )
    )

    # -------------------------------------------------------------------------
    # 1. Video Layout Composition
    # -------------------------------------------------------------------------
    if not source_clip_has_video:
        # Audio-only source clip: use background video or black canvas as full vertical canvas
        if has_background_video:
            filter_stages.append(
                f"[1:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},setsar=1,fps={fps}[bg_full]"
            )
            top_final = "bg_full"
        else:
            filter_stages.append(
                f"color=c=black:s={width}x{height}:r={fps}:d={duration_sec}[bg_full]"
            )
            top_final = "bg_full"

        if valid_cuts:
            if source_clip_has_audio:
                jc_filter, top_cut, audio_cut = build_jumpcut_select_filter(
                    valid_cuts,
                    v_in=top_final,
                    v_out="v_cut",
                    a_in="0:a",
                    a_out="a_cut",
                )
                filter_stages.append(jc_filter)
                current_v = top_cut
                current_a = audio_cut
            else:
                drop_conds = [f"between(t,{c.cut_start:.2f},{c.cut_end:.2f})" for c in valid_cuts]
                filter_stages.append(
                    f"[{top_final}]select='not({'+'.join(drop_conds)})',setpts=N/FRAME_RATE/TB[v_cut]"
                )
                current_v = "v_cut"
        else:
            current_v = top_final

    elif mode == "split_70_30":
        # 70/30 split: top 70% (1344 @ 1080p), bottom 30% (576 @ 1080p)
        top_h = int(height * 0.70) // 2 * 2
        bottom_h = height - top_h
        speaker_crop = build_speaker_crop_filter(width, top_h, crop_focus=crop_focus)

        filter_stages.append(
            f"[0:v]scale={width}:{top_h}:force_original_aspect_ratio=increase,"
            f"{speaker_crop},setsar=1,fps={fps}[top_scaled]"
        )

        if dopamine_preset.enable_zoom_punch_ins and edl and edl.zoom_punch_ins:
            zoom_str, top_final = build_zoom_punch_filter(
                edl.zoom_punch_ins,
                input_label="top_scaled",
                output_label="top_zoomed",
                target_w=width,
                target_h=top_h,
                crop_focus=crop_focus,
                fps=fps,
            )
            filter_stages.append(zoom_str)
        else:
            top_final = "top_scaled"

        if valid_cuts:
            if source_clip_has_audio:
                jc_filter, top_cut, audio_cut = build_jumpcut_select_filter(
                    valid_cuts,
                    v_in=top_final,
                    v_out="top_cut",
                    a_in="0:a",
                    a_out="a_cut",
                )
                filter_stages.append(jc_filter)
                top_final = top_cut
                current_a = audio_cut
            else:
                drop_conds = [f"between(t,{c.cut_start:.2f},{c.cut_end:.2f})" for c in valid_cuts]
                filter_stages.append(
                    f"[{top_final}]select='not({'+'.join(drop_conds)})',setpts=N/FRAME_RATE/TB[top_cut]"
                )
                top_final = "top_cut"

            if wire_momentum:
                mom_str, mom_out = build_visual_momentum_filter(
                    valid_cuts,
                    input_label=top_final,
                    output_label="top_momentum",
                    target_w=width,
                    target_h=top_h,
                )
                filter_stages.append(mom_str)
                top_final = mom_out

        filter_stages.append(
            f"[1:v]scale={width}:{bottom_h}:force_original_aspect_ratio=increase,"
            f"crop={width}:{bottom_h},setsar=1,fps={fps}[bottom]"
        )
        vstack_opts = ":shortest=1" if valid_cuts else ""
        filter_stages.append(f"[{top_final}][bottom]vstack=inputs=2{vstack_opts}[stacked]")
        current_v = "stacked"
        if eff_sep != "none":
            sep_str, sep_out = build_split_separator_filter(
                input_label=current_v,
                output_label="stacked_sep",
                seam_y=top_h,
                width=width,
                duration_sec=duration_sec,
                style=eff_sep,
            )
            filter_stages.append(sep_str)
            current_v = sep_out

    elif mode == CAM_GAMEPLAY_LAYOUT and cam_layout is not None:
        # Streamer camera on top, gameplay below; both come from the source unless a separate
        # camera file is input 1. Jump cuts are applied to every video stream before panelling.
        cam_from_file = cam_layout.cam_source == "file"
        cuts_cond = "+".join(f"between(t,{c.cut_start:.2f},{c.cut_end:.2f})" for c in valid_cuts)
        src_v, cam_v = "0:v", ("1:v" if cam_from_file else None)
        if valid_cuts:
            if source_clip_has_audio:
                jc_filter, src_v, current_a = build_jumpcut_select_filter(
                    valid_cuts, v_in="0:v", v_out="v_base", a_in="0:a", a_out="a_cut"
                )
                filter_stages.append(jc_filter)
            else:
                filter_stages.append(
                    f"[0:v]select='not({cuts_cond})',setpts=N/FRAME_RATE/TB[v_base]"
                )
                src_v = "v_base"
            if cam_from_file:
                filter_stages.append(
                    f"[1:v]select='not({cuts_cond})',setpts=N/FRAME_RATE/TB[cam_base]"
                )
                cam_v = "cam_base"
        cam_punches = (
            remap_punch_ins_for_cuts(edl.zoom_punch_ins, valid_cuts)
            if (dopamine_preset.enable_zoom_punch_ins and edl and edl.zoom_punch_ins)
            else []
        )
        cam_stages, current_v = build_cam_gameplay_stages(
            cam_layout,
            source_label=src_v,
            cam_label=cam_v,
            width=width,
            height=height,
            fps=fps,
            punch_ins=cam_punches,
            crop_focus=crop_focus,
        )
        filter_stages.extend(cam_stages)
        cam_seam_y = panel_heights(height, cam_layout.top_ratio)[0]
        if eff_sep != "none":
            sep_str, sep_out = build_split_separator_filter(
                input_label=current_v,
                output_label="stacked_sep",
                seam_y=cam_seam_y,
                width=width,
                duration_sec=duration_sec,
                style=eff_sep,
            )
            filter_stages.append(sep_str)
            current_v = sep_out

    elif mode == "full_blur_bg":
        # Single-source: blurred 9:16 background with sharp centered 16:9 foreground
        if valid_cuts:
            if source_clip_has_audio:
                jc_filter, v_base, audio_cut = build_jumpcut_select_filter(
                    valid_cuts,
                    v_in="0:v",
                    v_out="v_base",
                    a_in="0:a",
                    a_out="a_cut",
                )
                filter_stages.append(jc_filter)
                current_a = audio_cut
            else:
                drop_conds = [f"between(t,{c.cut_start:.2f},{c.cut_end:.2f})" for c in valid_cuts]
                filter_stages.append(
                    f"[0:v]select='not({'+'.join(drop_conds)})',setpts=N/FRAME_RATE/TB[v_base]"
                )
                v_base = "v_base"
        else:
            v_base = "0:v"

        filter_stages.append(f"[{v_base}]split=2[bg_src][fg_src]")
        filter_stages.append(
            f"[bg_src]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},boxblur=40:5,setsar=1,fps={fps}[bg_blur]"
        )

        fg_h = round(width * 9 / 16) // 2 * 2
        filter_stages.append(
            f"[fg_src]scale={width}:{fg_h}:force_original_aspect_ratio=decrease,"
            f"setsar=1,fps={fps}[fg_scaled]"
        )

        fg_final = "fg_scaled"
        punches = []
        if dopamine_preset.enable_zoom_punch_ins and edl and edl.zoom_punch_ins:
            punches = remap_punch_ins_for_cuts(edl.zoom_punch_ins, valid_cuts)
        momentum = bool(valid_cuts and wire_momentum)
        if punches or momentum:
            # Give motion filters a fixed canvas without stretching a narrow foreground.
            filter_stages.append(
                f"[fg_scaled]format=yuva420p,"
                f"pad={width}:{fg_h}:(ow-iw)/2:(oh-ih)/2:color=black@0[fg_canvas]"
            )
            fg_final = "fg_canvas"
        if punches:
            zoom_str, fg_final = build_zoom_punch_filter(
                punches,
                input_label=fg_final,
                output_label="fg_zoomed",
                target_w=width,
                target_h=fg_h,
                crop_focus=crop_focus,
                fps=fps,
            )
            filter_stages.append(zoom_str)

        if momentum:
            mom_str, mom_out = build_visual_momentum_filter(
                valid_cuts,
                input_label=fg_final,
                output_label="fg_momentum",
                target_w=width,
                target_h=fg_h,
            )
            filter_stages.append(mom_str)
            fg_final = mom_out

        filter_stages.append(f"[bg_blur][{fg_final}]overlay=x=(W-w)/2:y=(H-h)/2[stacked]")
        current_v = "stacked"

    elif mode == "full_center_crop":
        # Single-source: full 9:16 vertical crop with speaker focus
        speaker_crop = build_speaker_crop_filter(width, height, crop_focus=crop_focus)
        filter_stages.append(
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"{speaker_crop},setsar=1,fps={fps}[full_scaled]"
        )

        if dopamine_preset.enable_zoom_punch_ins and edl and edl.zoom_punch_ins:
            zoom_str, full_final = build_zoom_punch_filter(
                edl.zoom_punch_ins,
                input_label="full_scaled",
                output_label="full_zoomed",
                target_w=width,
                target_h=height,
                crop_focus=crop_focus,
                fps=fps,
            )
            filter_stages.append(zoom_str)
        else:
            full_final = "full_scaled"

        if valid_cuts:
            if source_clip_has_audio:
                jc_filter, full_cut, audio_cut = build_jumpcut_select_filter(
                    valid_cuts,
                    v_in=full_final,
                    v_out="full_cut",
                    a_in="0:a",
                    a_out="a_cut",
                )
                filter_stages.append(jc_filter)
                full_final = full_cut
                current_a = audio_cut
            else:
                drop_conds = [f"between(t,{c.cut_start:.2f},{c.cut_end:.2f})" for c in valid_cuts]
                filter_stages.append(
                    f"[{full_final}]select='not({'+'.join(drop_conds)})',setpts=N/FRAME_RATE/TB[full_cut]"
                )
                full_final = "full_cut"

            if wire_momentum:
                mom_str, mom_out = build_visual_momentum_filter(
                    valid_cuts,
                    input_label=full_final,
                    output_label="full_momentum",
                    target_w=width,
                    target_h=height,
                )
                filter_stages.append(mom_str)
                full_final = mom_out

        current_v = full_final

    elif mode == "pip_gameplay":
        # Full primary video with bordered PiP inset from gameplay [1:v]
        speaker_crop = build_speaker_crop_filter(width, height, crop_focus=crop_focus)
        filter_stages.append(
            f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"{speaker_crop},setsar=1,fps={fps}[main_scaled]"
        )

        if dopamine_preset.enable_zoom_punch_ins and edl and edl.zoom_punch_ins:
            zoom_str, main_final = build_zoom_punch_filter(
                edl.zoom_punch_ins,
                input_label="main_scaled",
                output_label="main_zoomed",
                target_w=width,
                target_h=height,
                crop_focus=crop_focus,
                fps=fps,
            )
            filter_stages.append(zoom_str)
        else:
            main_final = "main_scaled"

        if valid_cuts:
            if source_clip_has_audio:
                jc_filter, main_cut, audio_cut = build_jumpcut_select_filter(
                    valid_cuts,
                    v_in=main_final,
                    v_out="main_cut",
                    a_in="0:a",
                    a_out="a_cut",
                )
                filter_stages.append(jc_filter)
                main_final = main_cut
                current_a = audio_cut
            else:
                drop_conds = [f"between(t,{c.cut_start:.2f},{c.cut_end:.2f})" for c in valid_cuts]
                filter_stages.append(
                    f"[{main_final}]select='not({'+'.join(drop_conds)})',setpts=N/FRAME_RATE/TB[main_cut]"
                )
                main_final = "main_cut"

            if wire_momentum:
                mom_str, mom_out = build_visual_momentum_filter(
                    valid_cuts,
                    input_label=main_final,
                    output_label="main_momentum",
                    target_w=width,
                    target_h=height,
                )
                filter_stages.append(mom_str)
                main_final = mom_out

        pip_w = int(380 * width / 1080) // 2 * 2
        pip_h = pip_w
        filter_stages.append(
            f"[1:v]scale={pip_w}:{pip_h}:force_original_aspect_ratio=increase,"
            f"crop={pip_w}:{pip_h},setsar=1,fps={fps}[pip_scaled]"
        )

        if eff_sep != "none":
            box_col = "black@0.85" if eff_sep == "dark" else "0x00E5FF@0.9"
            filter_stages.append(
                f"[pip_scaled]drawbox=x=0:y=0:w=iw:h=ih:color={box_col}:t=4[pip_bordered]"
            )
            pip_in = "pip_bordered"
        else:
            pip_in = "pip_scaled"

        pip_x = "W-w-48" if width == 1080 else f"W-w-{int(48 * width / 1080)}"
        pip_y = "H-h-420" if height == 1920 else f"H-h-{int(420 * height / 1920)}"
        filter_stages.append(f"[{main_final}][{pip_in}]overlay=x={pip_x}:y={pip_y}[stacked]")
        current_v = "stacked"

    else:
        # Default split_50_50
        top_h = height // 2
        bottom_h = height - top_h
        speaker_crop = build_speaker_crop_filter(width, top_h, crop_focus=crop_focus)

        filter_stages.append(
            f"[0:v]scale={width}:{top_h}:force_original_aspect_ratio=increase,"
            f"{speaker_crop},setsar=1,fps={fps}[top_scaled]"
        )

        if dopamine_preset.enable_zoom_punch_ins and edl and edl.zoom_punch_ins:
            zoom_str, top_final = build_zoom_punch_filter(
                edl.zoom_punch_ins,
                input_label="top_scaled",
                output_label="top_zoomed",
                target_w=width,
                target_h=top_h,
                crop_focus=crop_focus,
                fps=fps,
            )
            filter_stages.append(zoom_str)
        else:
            top_final = "top_scaled"

        if valid_cuts:
            if source_clip_has_audio:
                jc_filter, top_cut, audio_cut = build_jumpcut_select_filter(
                    valid_cuts,
                    v_in=top_final,
                    v_out="top_cut",
                    a_in="0:a",
                    a_out="a_cut",
                )
                filter_stages.append(jc_filter)
                top_final = top_cut
                current_a = audio_cut
            else:
                drop_conds = [f"between(t,{c.cut_start:.2f},{c.cut_end:.2f})" for c in valid_cuts]
                filter_stages.append(
                    f"[{top_final}]select='not({'+'.join(drop_conds)})',setpts=N/FRAME_RATE/TB[top_cut]"
                )
                top_final = "top_cut"

            if wire_momentum:
                mom_str, mom_out = build_visual_momentum_filter(
                    valid_cuts,
                    input_label=top_final,
                    output_label="top_momentum",
                    target_w=width,
                    target_h=top_h,
                )
                filter_stages.append(mom_str)
                top_final = mom_out

        filter_stages.append(
            f"[1:v]scale={width}:{bottom_h}:force_original_aspect_ratio=increase,"
            f"crop={width}:{bottom_h},setsar=1,fps={fps}[bottom]"
        )
        vstack_opts = ":shortest=1" if valid_cuts else ""
        filter_stages.append(f"[{top_final}][bottom]vstack=inputs=2{vstack_opts}[stacked]")
        current_v = "stacked"
        if eff_sep != "none":
            sep_str, sep_out = build_split_separator_filter(
                input_label=current_v,
                output_label="stacked_sep",
                seam_y=top_h,
                width=width,
                duration_sec=duration_sec,
                style=eff_sep,
            )
            filter_stages.append(sep_str)
            current_v = sep_out

    # -------------------------------------------------------------------------
    # 2. Color Grading LUT
    # -------------------------------------------------------------------------
    if color_grading and color_grading != "none":
        cg_filter = build_color_grading_filter(color_grading)
        if cg_filter:
            filter_stages.append(f"[{current_v}]{cg_filter}[graded]")
            current_v = "graded"

    # -------------------------------------------------------------------------
    # 3. Watermark (@Handle)
    # -------------------------------------------------------------------------
    if watermark_text:
        wm_filter = build_watermark_filter(
            watermark_text=watermark_text,
            position=watermark_position,
            opacity=watermark_opacity,
            width=width,
            height=height,
        )
        if wm_filter:
            filter_stages.append(f"[{current_v}]{wm_filter}[watermarked]")
            current_v = "watermarked"

    # -------------------------------------------------------------------------
    # 4. Progress Bar
    # -------------------------------------------------------------------------
    if dopamine_preset.enable_progress_bar and progress_bar_position != "none":
        bar_filter, bar_out = build_progress_bar_filter(
            duration_sec=duration_sec,
            input_label=current_v,
            output_label="with_bar",
            color=progress_bar_color,
            height=max(6, int(12 * height / 1920)),
            width=width,
            position=progress_bar_position,
            total_height=height,
            layout_mode=mode,
            seam_y=cam_seam_y,
        )
        filter_stages.append(bar_filter)
        current_v = bar_out

    # -------------------------------------------------------------------------
    # 5. Broadcast Lower-Third Chyron Overlay
    # -------------------------------------------------------------------------
    eff_chyron_text = (chyron_text or "").strip()
    preset_enable_chyron = getattr(dopamine_preset, "enable_chyron", False)
    should_enable_chyron = (
        bool(enable_chyron) or bool(preset_enable_chyron) or bool(eff_chyron_text)
    )
    if should_enable_chyron and not chyron_in_subtitles:
        from autoshorts.media.chyron_overlay import ChyronData, build_chyron_filter

        eff_badge = (
            chyron_badge or getattr(dopamine_preset, "chyron_badge", None) or "BREAKING NEWS"
        )
        eff_style = (
            chyron_style
            if (chyron_style and chyron_style != "broadcast_red")
            else (getattr(dopamine_preset, "chyron_style", None) or chyron_style or "broadcast_red")
        )
        pos = (
            "seam" if mode in ("split_50_50", "split_70_30", CAM_GAMEPLAY_LAYOUT) else "lower_third"
        )
        chyron_obj = ChyronData(
            category_badge=eff_badge,
            headline_text=eff_chyron_text,
            style=eff_style,
            position=pos,
            duration_sec=duration_sec,
        )
        chyron_filter, chyron_out = build_chyron_filter(
            chyron=chyron_obj,
            input_label=current_v,
            output_label="with_chyron",
            width=width,
            height=height,
            layout_mode=mode,
            duration_sec=duration_sec,
            seam_y=cam_seam_y,
        )
        if chyron_filter:
            filter_stages.append(chyron_filter)
            current_v = chyron_out

    # -------------------------------------------------------------------------
    # 6. ASS Subtitle Burn-In
    # -------------------------------------------------------------------------
    escaped_subs = escape_ffmpeg_filter_path(subtitles_path)
    subtitles_filter = f"subtitles={escaped_subs}"
    if fonts_dir:
        escaped_fonts = escape_ffmpeg_filter_path(fonts_dir)
        subtitles_filter += f":fontsdir={escaped_fonts}"

    filter_stages.append(f"[{current_v}]{subtitles_filter}[outv]")
    out_video_label = "[outv]"

    # -------------------------------------------------------------------------
    # 7. Audio Mastering: Voice Boost EQ, Loudnorm, Ducked Music, Event SFX, Limiter
    # -------------------------------------------------------------------------
    if source_clip_has_audio:
        if current_a is None:
            current_a = "0:a"

        voice_chain: list[str] = []
        if voice_boost:
            voice_chain.append("highpass=f=85,equalizer=f=3200:width_type=o:width=1.5:g=3.5")
        if dopamine_preset.enable_loudnorm and not skip_in_graph_loudnorm:
            # Single-pass loudnorm plus a -1 dBTP limiter. The two-pass form is applied to the
            # finished file by audio_master.normalize_two_pass, not in this graph.
            voice_chain.append(build_loudnorm_filter(None, float(target_lufs)))

        if voice_chain:
            filter_stages.append(f"[{current_a}]{','.join(voice_chain)}[voice]")
            voice_label = "voice"
        else:
            voice_label = current_a

        # Mix background music if available using sidechain compression
        if dopamine_preset.enable_music_ducking and music_input_index is not None:
            duck_release = (
                int(rhythm_ducking_release) if rhythm_ducking_release is not None else 300
            )
            filter_stages.append(
                f"[{voice_label}]asplit=2[v_main][v_side]; "
                f"[{music_input_index}:a]volume={bg_music_volume:.2f}[bg_raw]; "
                f"[bg_raw][v_side]sidechaincompress=threshold=0.08:ratio=3.5:attack=15:release={duck_release}:knee=2.5:link=average[bg_ducked]; "
                f"[v_main][bg_ducked]amix=inputs=2:duration=first:dropout_transition=2[mixed_a]"
            )
            voice_label = "mixed_a"

        # Mix SFX if available (with event-synced adelay aligned to first punch-in on post-cut timeline)
        if dopamine_preset.enable_sfx and sfx_input_index is not None:
            active_punches = (
                remap_punch_ins_for_cuts(edl.zoom_punch_ins, valid_cuts)
                if (edl and edl.zoom_punch_ins and valid_cuts)
                else (edl.zoom_punch_ins if (edl and edl.zoom_punch_ins) else [])
            )
            if active_punches and active_punches[0].timestamp > 0:
                delay_ms = int(active_punches[0].timestamp * 1000)
                sfx_chain = f"volume=0.4,adelay={delay_ms}|{delay_ms}"
            else:
                sfx_chain = "volume=0.4"
            filter_stages.append(
                f"[{sfx_input_index}:a]{sfx_chain}[sfx_audio]; "
                f"[{voice_label}][sfx_audio]amix=inputs=2:duration=first[sfx_mixed_a]"
            )
            voice_label = "sfx_mixed_a"

        # Master audio limiting: protect against clipping and maintain -1.0dB true peak
        limiter_extra = ""
        if rhythm_ducking_release is not None and not (
            dopamine_preset.enable_music_ducking and music_input_index is not None
        ):
            limiter_rel = min(1000, max(10, int(rhythm_ducking_release)))
            limiter_extra = f":release={limiter_rel}"
        filter_stages.append(
            f"[{voice_label}]alimiter=limit=0.8414:level=disabled{limiter_extra}[master_a]"
        )
        out_audio_label = "[master_a]"
    else:
        # Generate silent audio if source has no audio track
        # Jump cuts shorten the picture, so the silence must be as short or the encoder holds
        # the last video frame until the (longer) silent track ends.
        silent_sec = max(1.0, duration_sec - sum(c.cut_end - c.cut_start for c in valid_cuts))
        filter_stages.append(
            f"anullsrc=channel_layout=stereo:sample_rate=44100:d={silent_sec:.2f}[outa]"
        )
        out_audio_label = "[outa]"

    filter_complex_str = "; ".join(filter_stages)
    return filter_complex_str, out_video_label, out_audio_label


__all__ = [
    "DOPAMINE_PRESETS",
    "DopaminePreset",
    "build_color_grading_filter",
    "build_complex_filtergraph",
    "build_jumpcut_select_filter",
    "build_progress_bar_filter",
    "build_speaker_crop_filter",
    "build_split_separator_filter",
    "build_visual_momentum_filter",
    "build_watermark_filter",
    "build_zoom_punch_filter",
    "calculate_optical_center",
    "find_user_audio_assets",
    "find_user_background_videos",
    "get_dopamine_preset",
    "pick_background_asset",
]
