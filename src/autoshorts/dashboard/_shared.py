"""Module-level state, models and helpers shared by create_app and the route modules."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import re
import subprocess
import time
import webbrowser
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from autoshorts.core.config import Settings
from autoshorts.core.models import Job, JobStatus
from autoshorts.pipeline import ShortsPipeline
from autoshorts.uploader.description_builder import build_short_description, build_short_title

logger = logging.getLogger("autoshorts.dashboard")

DASHBOARD_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = DASHBOARD_DIR / "templates"
STATIC_DIR = DASHBOARD_DIR / "static"

# Maximum size accepted by POST /api/backgrounds/upload (2 GiB).
MAX_BACKGROUND_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024

# Loopback-only access. The dashboard is a local tool, so only requests whose Host is a
# loopback name and whose cross-site writes come from a loopback origin are accepted.
_LOCAL_ORIGIN_PATTERN = r"http://(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?"
_LOCAL_ORIGIN_RE = re.compile(_LOCAL_ORIGIN_PATTERN)
_LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "[::1]"})
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _host_name_if_valid(host_value: str) -> str | None:
    """Return the hostname part of a Host header (port stripped), or None if malformed."""
    value = host_value.strip().lower()
    if value.startswith("["):
        close = value.find("]")
        if close == -1:
            return None
        name, rest = value[: close + 1], value[close + 1 :]
        if rest and not rest.startswith(":"):
            return None
        port = rest[1:]
    else:
        name, _, port = value.partition(":")
    if port and not (port.isdigit() and len(port) <= 5):
        return None
    return name


class LocalOnlyGuardMiddleware:
    """Reject DNS-rebinding requests (non-local Host) and cross-site writes (foreign Origin)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers: dict[bytes, bytes] = {}
        for key, value in scope.get("headers", []):
            headers.setdefault(key.lower(), value)

        host = (headers.get(b"host") or b"").decode("latin-1")
        name = _host_name_if_valid(host)
        if name is None or name not in _LOCAL_HOSTNAMES:
            await self._reject(scope, receive, send, "Host header is not a local address")
            return

        origin = headers.get(b"origin")
        if (
            origin is not None
            and scope.get("method", "GET") not in _SAFE_METHODS
            and not _LOCAL_ORIGIN_RE.fullmatch(origin.decode("latin-1"))
        ):
            await self._reject(scope, receive, send, "Cross-origin write request rejected")
            return

        await self.app(scope, receive, send)

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send, detail: str) -> None:
        response = JSONResponse({"detail": detail}, status_code=403)
        await response(scope, receive, send)


# -----------------------------------------------------------------------------
# Metadata Enrichment Helper
# -----------------------------------------------------------------------------


def enrich_job_dict(job: Job, cfg: Settings) -> dict[str, Any]:
    """Augment job dictionary with SEO title, full description, tags, video ID, origin, and QC telemetry."""
    data = job.model_dump()

    # YouTube short ID if uploaded
    yt_id = (
        job.upload_result.video_id if (job.upload_result and job.upload_result.video_id) else None
    )
    data["youtube_video_id"] = yt_id

    # Explicit origin kind
    data["origin_kind"] = getattr(job, "origin_kind", None) or data.get("origin_kind")

    # YouTube upload verification kind (e.g. api_confirmed, studio_dom, local_export, unverified)
    v_kind = None
    if job.upload_result:
        v_kind = getattr(job.upload_result, "verification_kind", None)
        if not v_kind and isinstance(data.get("upload_result"), dict):
            v_kind = data["upload_result"].get("verification_kind")
    data["verification_kind"] = v_kind

    # Comprehensive diagnostics payload (delivery QC, edit_plan source, subtitle_timing source)
    raw_diag = dict(getattr(job, "diagnostics", {}) or {})
    diag = copy.deepcopy(raw_diag)

    # Delivery QC status
    if "delivery" in raw_diag:
        diag["delivery"] = raw_diag["delivery"]
    elif job.rendered_video_path or getattr(job, "status", None) in (
        JobStatus.COMPLETED,
        JobStatus.CLEANED,
    ):
        diag["delivery"] = {"ok": True, "issues": []}

    # Edit plan source
    edl_src = (
        (raw_diag.get("editing", {}).get("edl_source"))
        or (
            raw_diag.get("edit_plan", {}).get("source")
            if isinstance(raw_diag.get("edit_plan"), dict)
            else raw_diag.get("edit_plan")
        )
        or (getattr(job.edl, "source", None) if job.edl else None)
        or "heuristic"
    )
    if "edit_plan" not in diag:
        diag["edit_plan"] = {"source": edl_src}
    elif isinstance(diag["edit_plan"], str):
        diag["edit_plan"] = {"source": diag["edit_plan"]}

    # Subtitle timing source
    sub_timing = (
        (raw_diag.get("subtitles", {}).get("timing_source"))
        or (
            raw_diag.get("subtitle_timing", {}).get("source")
            if isinstance(raw_diag.get("subtitle_timing"), dict)
            else raw_diag.get("subtitle_timing")
        )
        or raw_diag.get("subtitle_timing_source")
        or "whisper"
    )
    if "subtitle_timing" not in diag:
        diag["subtitle_timing"] = {"source": sub_timing}
    elif isinstance(diag["subtitle_timing"], str):
        diag["subtitle_timing"] = {"source": diag["subtitle_timing"]}

    data["diagnostics"] = diag

    # Formatting attributes
    channel = job.video_metadata.channel if job.video_metadata else "AutoShorts"
    v_title = (
        job.video_metadata.title
        if job.video_metadata
        else (job.source_label or job.custom_instructions or "AutoShort Clip")
    )
    v_url = (
        ""
        if job.is_local_source
        else (job.video_metadata.video_url if job.video_metadata else job.source_url)
    )
    ch_url = job.video_metadata.channel_url if job.video_metadata else "https://youtube.com"

    hook = "Must Watch"
    start_sec = 0.0
    end_sec = 45.0
    if job.selected_clips:
        sel = job.selected_clips[0]
        hook = sel.hook_text or sel.title or hook
        start_sec = sel.candidate.start
        end_sec = sel.candidate.end
    elif job.edl and job.edl.recommended_hook:
        hook = job.edl.recommended_hook

    seo_title = build_short_title(
        hook=hook,
        channel=channel,
        title=v_title,
        template=cfg.upload.title_template,
    )
    full_description = build_short_description(
        title=v_title,
        channel=channel,
        channel_url=ch_url,
        video_url=v_url,
        hook=hook,
        start=start_sec,
        end=end_sec,
        template=cfg.upload.description_template,
    )

    data["seo_title"] = seo_title
    data["full_description"] = full_description
    data["hashtags"] = "#Shorts #Podcasts #Education"
    return data


def generate_title_variants(
    hook: str,
    channel: str = "AutoShorts",
    title: str = "",
) -> list[str]:
    """Generate 3 A/B title variants for a Short candidate clip."""
    try:
        from autoshorts.uploader import description_builder as _db

        if hasattr(_db, "generate_title_variants"):
            res = _db.generate_title_variants(hook=hook, channel=channel, title=title)
            if isinstance(res, list) and len(res) >= 3:
                return res[:3]
    except Exception:
        logger.debug("Ignored error in generate_title_variants", exc_info=True)

    base_hook = (hook or title or "Must Watch Insight").strip()
    v1 = build_short_title(hook=base_hook, channel=channel, title=title)
    v2_hook = (
        f"Why {base_hook}" if not base_hook.lower().startswith("why") else f"The Truth: {base_hook}"
    )
    v2 = build_short_title(hook=v2_hook, channel=channel, title=title)
    v3_hook = f"{base_hook} (Watch Until The End)"
    v3 = build_short_title(hook=v3_hook, channel=channel, title=title)
    return [v1, v2, v3]


# -----------------------------------------------------------------------------
# Background Scheduler Worker
# -----------------------------------------------------------------------------


async def scheduler_worker(
    pipe: ShortsPipeline,
    stop_event: asyncio.Event,
    interval_sec: float = 15.0,
    inbox_watcher: Any | None = None,
    parallel_runner: Any | None = None,
) -> None:
    """Async background worker that calls pipe.scheduler.run_tick(), polls queued jobs, and polls inbox."""
    logger.info("Scheduler background worker started (interval=%.1fs)", interval_sec)
    while not stop_event.is_set():
        try:
            if hasattr(pipe, "scheduler") and pipe.scheduler is not None:
                await asyncio.to_thread(pipe.scheduler.run_tick)
        except Exception as e:
            logger.warning("Error during scheduler background run_tick: %s", e, exc_info=True)
        try:
            if parallel_runner is not None and hasattr(parallel_runner, "poll_queued_jobs"):
                await asyncio.to_thread(parallel_runner.poll_queued_jobs)
        except Exception as e:
            logger.warning("Error during parallel queue polling: %s", e, exc_info=True)
        try:
            if inbox_watcher is not None and hasattr(inbox_watcher, "poll_once"):
                await asyncio.to_thread(inbox_watcher.poll_once)
        except Exception as e:
            logger.warning("Error during inbox watcher poll_once: %s", e, exc_info=True)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_sec)
        except TimeoutError:
            pass
    logger.info("Scheduler background worker stopped")


# -----------------------------------------------------------------------------
# Request & Response Models
# -----------------------------------------------------------------------------


def _validate_layout_mode(value: str | None) -> None:
    """400 on a layout the renderers do not know (None/empty means "not provided")."""
    if value is None or value == "":
        return
    from typing import get_args

    from autoshorts.core.config import LayoutMode

    valid = get_args(LayoutMode)
    if value not in valid:
        raise HTTPException(
            status_code=400, detail=f"layout_mode must be one of: {', '.join(valid)}"
        )


def set_job_attr(job: Job, attr: str, val: Any) -> None:
    """Safely set an attribute on a Job instance, supporting dynamic fallback."""
    try:
        setattr(job, attr, val)
    except (ValueError, TypeError, AttributeError):
        if hasattr(job, "__dict__"):
            job.__dict__[attr] = val


DEFAULT_STUDIO_PROFILES = [
    {
        "id": "viral_split",
        "name": "⚡ Viral Split",
        "description": "50/50 split with neon karaoke pop captions and vibrant color grade",
        "layout_mode": "split_50_50",
        "style_preset": "neon",
        "color_grading": "vibrant",
        "dopamine_level": "high",
        "background_category": "minecraft",
        "subtitle_position": "center",
        "text_transform": "uppercase",
    },
    {
        "id": "podcast_blur",
        "name": "🎙️ Podcast Blur",
        "description": "Blurred background with centered 16:9 video and clean minimal captions",
        "layout_mode": "full_blur_bg",
        "style_preset": "minimal",
        "color_grading": "warm",
        "dopamine_level": "low",
        "background_category": "none",
        "subtitle_position": "bottom_safe",
        "text_transform": "title",
    },
    {
        "id": "gaming_max",
        "name": "🎮 Gaming Max Dopamine",
        "description": "Explosive Hormozi-style captions with subway surfers background",
        "layout_mode": "split_50_50",
        "style_preset": "hormozi",
        "color_grading": "vibrant",
        "dopamine_level": "ultra",
        "background_category": "subway",
        "subtitle_position": "center",
        "text_transform": "uppercase",
    },
    {
        "id": "cinematic",
        "name": "🎬 Cinematic Full Crop",
        "description": "Immersive 9:16 vertical crop with elegant cinematic lower-third captions",
        "layout_mode": "full_center_crop",
        "style_preset": "cinematic",
        "color_grading": "cinematic",
        "dopamine_level": "none",
        "background_category": "none",
        "subtitle_position": "bottom_safe",
        "text_transform": "none",
    },
    {
        "id": "pip_reaction",
        "name": "📱 PiP Reaction",
        "description": "Picture-in-picture commentary style with MrBeast tilted pop captions",
        "layout_mode": "pip_gameplay",
        "style_preset": "mrbeast",
        "color_grading": "crisp",
        "dopamine_level": "medium",
        "background_category": "minecraft",
        "subtitle_position": "center",
        "text_transform": "uppercase",
    },
    {
        "id": "rapid_kinetic",
        "name": "⚡ Rapid Kinetic",
        "description": "High-velocity word-by-word kinetic captions with extreme dopamine pacing",
        "layout_mode": "split_50_50",
        "style_preset": "kurz",
        "color_grading": "vibrant",
        "dopamine_level": "extreme",
        "background_category": "subway",
        "subtitle_position": "center",
        "text_transform": "uppercase",
    },
]


def _get_studio_profiles_file() -> Path:
    from autoshorts.core.paths import get_data_dir

    return get_data_dir() / "studio_profiles.json"


def _load_studio_profiles() -> list[dict[str, Any]]:
    import autoshorts.core.settings_manager as sm

    if hasattr(sm, "get_studio_profiles"):
        try:
            res = sm.get_studio_profiles()
            if isinstance(res, dict):
                return list(res.values())
            elif isinstance(res, list):
                return res
        except Exception:
            logger.debug("Ignored error in _load_studio_profiles", exc_info=True)

    prof_file = _get_studio_profiles_file()
    if prof_file.is_file():
        try:
            with open(prof_file, encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
                elif isinstance(data, dict):
                    return list(data.values())
        except Exception as e:
            logger.debug("Failed loading studio profiles: %s", e)

    return list(DEFAULT_STUDIO_PROFILES)


def _save_studio_profile(profile: dict[str, Any]) -> dict[str, Any]:
    import autoshorts.core.settings_manager as sm

    if hasattr(sm, "save_studio_profile"):
        try:
            return sm.save_studio_profile(profile)
        except Exception:
            logger.debug("Ignored error in _save_studio_profile", exc_info=True)

    prof_file = _get_studio_profiles_file()
    prof_file.parent.mkdir(parents=True, exist_ok=True)
    current = _load_studio_profiles()

    prof_id = profile.get("id") or f"profile_{int(time.time())}"
    profile["id"] = prof_id

    updated = False
    for idx, p in enumerate(current):
        if p.get("id") == prof_id:
            current[idx] = {**p, **profile}
            updated = True
            break
    if not updated:
        current.append(profile)

    with open(prof_file, "w", encoding="utf-8") as f:
        json.dump(current, f, indent=2)

    return profile


def _get_channel_profiles_file() -> Path:
    from autoshorts.core.paths import get_data_dir

    return get_data_dir() / "channel_profiles.json"


def _load_channel_profiles() -> list[dict[str, Any]]:
    import autoshorts.core.settings_manager as sm

    if hasattr(sm, "get_channel_profiles"):
        try:
            return sm.get_channel_profiles()
        except Exception:
            logger.debug("Ignored error in _load_channel_profiles", exc_info=True)

    chan_file = _get_channel_profiles_file()
    if chan_file.is_file():
        try:
            with open(chan_file, encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return data
        except Exception as e:
            logger.debug("Failed loading channel profiles: %s", e)
    return []


def _save_channel_profile(channel: dict[str, Any]) -> dict[str, Any]:
    import autoshorts.core.settings_manager as sm

    if hasattr(sm, "save_channel_profile"):
        try:
            return sm.save_channel_profile(channel)
        except Exception:
            logger.debug("Ignored error in _save_channel_profile", exc_info=True)

    chan_file = _get_channel_profiles_file()
    chan_file.parent.mkdir(parents=True, exist_ok=True)
    current = _load_channel_profiles()

    chan_id = channel.get("id") or f"channel_{int(time.time())}"
    channel["id"] = chan_id

    updated = False
    for idx, c in enumerate(current):
        if c.get("id") == chan_id:
            current[idx] = {**c, **channel}
            updated = True
            break
    if not updated:
        current.append(channel)

    with open(chan_file, "w", encoding="utf-8") as f:
        json.dump(current, f, indent=2)

    return channel


_TRACK_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
# Job ids name work/<job_id> folders, so only plain id characters are accepted.
_SAFE_JOB_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,96}")
# Background category names become folder names under assets/backgrounds/.
_SAFE_CATEGORY_RE = re.compile(r"[a-z0-9_-]{1,40}")
_SAFE_SNAPSHOT_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")


async def _read_json_object(request: Request) -> dict[str, Any]:
    """Parse a JSON request body that must be an object; malformed bodies become HTTP 400."""
    try:
        body = await request.json()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {e}") from e
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object")
    return body


def _is_valid_transcript_word(item: Any) -> bool:
    """A word entry needs a string ``word`` and numeric ``start``/``end`` (bools rejected)."""
    if not isinstance(item, dict) or not isinstance(item.get("word"), str):
        return False
    for key in ("start", "end"):
        value = item.get(key)
        if isinstance(value, bool) or not isinstance(value, int | float):
            return False
    return True


# -----------------------------------------------------------------------------
# Browser Launcher Helper
# -----------------------------------------------------------------------------


def launch_browser(url: str, prefer_edge: bool = True) -> None:
    """Launch Microsoft Edge or default browser on startup (safely guarded)."""
    if prefer_edge and os.name == "nt":
        edge_candidates = [
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
        ]
        for p in edge_candidates:
            if Path(p).is_file():
                try:
                    subprocess.Popen([p, url])
                    return
                except Exception as e:
                    logger.debug("Edge launch failed on %s: %s", p, e)

    try:
        webbrowser.open(url)
    except Exception as e:
        logger.debug("Standard browser open failed: %s", e)


# -----------------------------------------------------------------------------
# FastAPI Application Factory
# -----------------------------------------------------------------------------
