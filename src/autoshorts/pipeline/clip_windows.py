"""Validation and provenance for the source interval selected for a Short."""

from __future__ import annotations

import math

from autoshorts.core.models import Job


def source_bounds(job: Job) -> tuple[float, float | None]:
    """Resolve campaign permission and known source duration on the same timeline."""
    lower = getattr(job, "source_start_seconds", None)
    upper = getattr(job, "source_end_seconds", None)
    metadata = job.video_metadata
    if metadata is not None and metadata.duration > 0:
        upper = min(upper, metadata.duration) if upper is not None else metadata.duration
    return (0.0 if lower is None else lower), upper


def validate_clip_window(job: Job, start: float, end: float) -> None:
    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
        raise ValueError("Clip times must be finite, with 0 ≤ start < end.")
    if end - start > 60.000001:
        raise ValueError("A clip cannot exceed 60 seconds.")
    lower, upper = source_bounds(job)
    if start < lower or (upper is not None and end > upper):
        limit = f"{lower:g}–{upper:g}s" if upper is not None else f"after {lower:g}s"
        raise ValueError(f"The clip must stay within the approved source range ({limit}).")


def clip_window_pending(job: Job) -> bool:
    detail = job.diagnostics.get("clip_window")
    return isinstance(detail, dict) and detail.get("pending") is True


def mark_clip_window_changed(job: Job, *, manual_trim: bool) -> None:
    """Make earlier previews and renders unavailable until the new cut succeeds."""
    job.record_diagnostic("clip_window", pending=True, manual_trim=manual_trim)
    job.rendered_video_path = None
    job.preview_video_path = None
    job.subtitles_path = None
    job.diagnostics.pop("render_variants", None)
    if job.selected_clips:
        job.selected_clips[0].thumbnail_path = None
