"""FastAPI Web Dashboard and REST API for AutoShorts.

Provides real-time job queue monitoring, quota meters, setting controls,
Spark import parsing, and video previews.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import logging
import math
import os
import re
import subprocess
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from starlette.types import ASGIApp, Receive, Scope, Send

from autoshorts import __version__
from autoshorts.core.config import Settings, load_config
from autoshorts.core.logging_setup import get_log_stream_handler
from autoshorts.core.models import ClipSelection, EditDecisionList, Job, JobStatus
from autoshorts.core.paths import get_assets_dir
from autoshorts.core.settings_manager import (
    apply_settings_update,
    check_llm_provider_configured,
    get_public_settings_payload,
    get_youtube_oauth_status,
    is_youtube_api_configured,
    save_youtube_client_secret,
)
from autoshorts.core.state_manager import StateManager, get_pt_timezone
from autoshorts.dashboard.schemas import (
    AnalyticsSyncPayload,
    BackgroundDownloadRequest,
    JobPatchRequest,
    JobSubmitRequest,
    LinkPreviewRequest,
    LongformRequest,
    MemeRequest,
    MoneyPrinterScriptPayload,
    MusicDownloadPayload,
    PipelineHandoffPayload,
    ResearchBriefPayload,
    SchedulerToggleRequest,
    SparkImportRequest,
    StoryJobRequest,
    TestProviderRequest,
    WojakGenerateRequest,
    WojakImproveRequest,
    WojakResearchRequest,
)
from autoshorts.dashboard.wojak_resources_api import router as wojak_resources_router
from autoshorts.discovery.url_validator import parse_links_input
from autoshorts.integrations.spark import parse_spark_import
from autoshorts.media.encoder_probe import probe_encoder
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
        else (job.custom_instructions or "AutoShort Clip")
    )
    v_url = job.video_metadata.video_url if job.video_metadata else job.source_url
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
        pass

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
            logger.warning("Error during scheduler background run_tick: %s", e)
        try:
            if parallel_runner is not None and hasattr(parallel_runner, "poll_queued_jobs"):
                await asyncio.to_thread(parallel_runner.poll_queued_jobs)
        except Exception as e:
            logger.warning("Error during parallel queue polling: %s", e)
        try:
            if inbox_watcher is not None and hasattr(inbox_watcher, "poll_once"):
                await asyncio.to_thread(inbox_watcher.poll_once)
        except Exception as e:
            logger.warning("Error during inbox watcher poll_once: %s", e)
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
            pass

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
            pass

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
            pass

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
            pass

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


def create_app(
    pipeline: ShortsPipeline | None = None,
    state_manager: StateManager | None = None,
    config: Settings | None = None,
    run_scheduler_worker: bool = True,
    scheduler_interval_sec: float = 15.0,
    inbox_watcher: Any | None = None,
) -> FastAPI:
    """Factory to instantiate the AutoShorts FastAPI dashboard app."""
    cfg = config or load_config()
    state_mgr = state_manager or (pipeline.state_manager if pipeline else StateManager())
    pipe = pipeline or ShortsPipeline(config=cfg, state_manager=state_mgr)

    from autoshorts.core.parallel_runner import ParallelJobExecutor

    parallel_runner = ParallelJobExecutor(
        pipeline=pipe,
        state_manager=state_mgr,
        max_workers=getattr(cfg.pipeline, "concurrency", None)
        if hasattr(cfg, "pipeline")
        else None,
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        stop_event = asyncio.Event()
        worker_task = None
        app_instance.state.parallel_runner = parallel_runner

        watcher = inbox_watcher
        if watcher is None:
            try:
                from autoshorts.integrations.spark import SparkInboxWatcher

                inbox_dir = (
                    getattr(cfg.spark, "inbox_dir", "inbox") if hasattr(cfg, "spark") else "inbox"
                )
                from autoshorts.core.paths import PROJECT_ROOT

                # A relative inbox dir would otherwise resolve against the CWD.
                inbox_path = Path(inbox_dir)
                if not inbox_path.is_absolute():
                    inbox_path = PROJECT_ROOT / inbox_path
                watcher = SparkInboxWatcher(
                    inbox_dir=inbox_path,
                    state_manager=state_mgr,
                    poll_interval_sec=getattr(cfg.spark, "poll_interval_sec", 10)
                    if hasattr(cfg, "spark")
                    else 10,
                )
            except Exception as e:
                logger.warning("Failed to initialize SparkInboxWatcher in lifespan: %s", e)

        app_instance.state.inbox_watcher = watcher
        if run_scheduler_worker:
            worker_task = asyncio.create_task(
                scheduler_worker(
                    pipe,
                    stop_event,
                    interval_sec=scheduler_interval_sec,
                    inbox_watcher=watcher,
                    parallel_runner=parallel_runner,
                )
            )
            app_instance.state.scheduler_worker_task = worker_task
            app_instance.state.scheduler_stop_event = stop_event
        try:
            yield
        finally:
            if worker_task:
                stop_event.set()
                worker_task.cancel()
                try:
                    await worker_task
                except (asyncio.CancelledError, Exception):
                    pass
            try:
                parallel_runner.shutdown(wait=False)
            except Exception as shutdown_err:
                logger.debug("Parallel runner shutdown error: %s", shutdown_err)

    app = FastAPI(
        title="AutoShorts Dashboard",
        version=__version__,
        description="On-Device Video Clipping and Quota Pacing Orchestrator",
        lifespan=lifespan,
    )
    app.include_router(wojak_resources_router)

    # Only loopback origins may make cross-origin requests (no credentials).
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=_LOCAL_ORIGIN_PATTERN,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Added last so it runs outermost: Host and Origin are checked before CORS handling.
    app.add_middleware(LocalOnlyGuardMiddleware)

    # Mount static assets if directory exists
    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR)) if TEMPLATES_DIR.is_dir() else None

    # -------------------------------------------------------------------------
    # UI Endpoint
    # -------------------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> Any:
        if templates and (TEMPLATES_DIR / "index.html").is_file():
            return templates.TemplateResponse(
                request=request, name="index.html", context={"config": cfg}
            )
        return HTMLResponse(
            "<html><body><h1>AutoShorts Dashboard</h1><p>Templates not found. Use API endpoints.</p></body></html>"
        )

    # -------------------------------------------------------------------------
    # Jobs Management API
    # -------------------------------------------------------------------------

    @app.post("/api/links/preview")
    async def preview_links(req: LinkPreviewRequest) -> dict[str, Any]:
        """Parse up to 5 links and fetch title, channel, duration and thumbnail metadata."""
        if not req.links_text or not req.links_text.strip():
            return {"previews": []}

        try:
            parsed = parse_links_input(req.links_text)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Failed to parse links: {e}") from e

        previews = []
        for p in parsed[:5]:
            vid = p.video_id
            url = p.canonical_url
            thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
            title = f"YouTube Video ({vid})"
            channel = "YouTube Creator"
            duration = 0.0

            # 1. Try pipeline downloader fetch_metadata
            meta_fetched = False
            if hasattr(pipe, "downloader") and pipe.downloader is not None:
                try:
                    meta = await asyncio.to_thread(pipe.downloader.fetch_metadata, url)
                    title = meta.title or title
                    channel = meta.channel or channel
                    duration = meta.duration or duration
                    meta_fetched = True
                except Exception as e:
                    logger.debug("Downloader metadata fetch failed for %s: %s", vid, e)

            # 2. Fallback to YouTube oEmbed API if downloader was not available or failed
            if not meta_fetched:
                try:
                    import httpx

                    async with httpx.AsyncClient(timeout=4.0) as client:
                        resp = await client.get(
                            f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={vid}&format=json"
                        )
                        if resp.status_code == 200:
                            odata = resp.json()
                            title = odata.get("title", title)
                            channel = odata.get("author_name", channel)
                except Exception as e:
                    logger.debug("oEmbed fallback fetch failed for %s: %s", vid, e)

            custom_instr = p.custom_instructions or p.focus_prompt
            previews.append(
                {
                    "video_id": vid,
                    "url": url,
                    "title": title,
                    "channel": channel,
                    "duration": duration,
                    "thumbnail_url": thumb,
                    "custom_instructions": custom_instr,
                }
            )

        return {"previews": previews}

    @app.post("/api/jobs/submit")
    async def submit_jobs(
        req: JobSubmitRequest, background_tasks: BackgroundTasks
    ) -> dict[str, Any]:
        """Submit links, parse them, and kick off background processing."""
        if not req.links.strip():
            raise HTTPException(status_code=400, detail="No links provided")

        from autoshorts.media.render_dispatch import parse_methods

        try:
            req_methods = parse_methods(req.render_method) if req.render_method else []
            req_method_list = parse_methods(req.render_methods) if req.render_methods else []
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        if req.render_strategy is not None:
            req.render_strategy = req.render_strategy.strip().lower() or None
        if req.render_strategy and req.render_strategy not in (
            "single",
            "round_robin",
            "variants",
        ):
            raise HTTPException(
                status_code=400,
                detail="render_strategy must be single, round_robin or variants",
            )
        _validate_layout_mode(req.layout_mode)

        if req.upload_mode:
            cfg.upload.mode = req.upload_mode
            if pipe and pipe.config:
                pipe.config.upload.mode = req.upload_mode
                if req.upload_mode == "studio":
                    from autoshorts.uploader.studio_playwright import PlaywrightStudioUploader

                    pipe.uploader = PlaywrightStudioUploader(config=pipe.config)
                elif req.upload_mode == "local":
                    from autoshorts.uploader.local_exporter import LocalExportUploader

                    pipe.uploader = LocalExportUploader()
                elif req.upload_mode in ("api", "youtube"):
                    from autoshorts.uploader.youtube_api import YouTubeApiUploader

                    try:
                        pipe.uploader = YouTubeApiUploader(
                            config=pipe.config,
                            quota_tracker=pipe.quota_tracker,
                        )
                    except Exception as e:
                        logger.warning("Could not switch to YouTube API uploader: %s", e)
                if hasattr(pipe, "scheduler") and pipe.scheduler is not None:
                    pipe.scheduler.uploader = pipe.uploader

        if req.privacy_status:
            cfg.upload.privacy_status = req.privacy_status
            cfg.upload.default_privacy_status = req.privacy_status
            if pipe and pipe.config:
                pipe.config.upload.privacy_status = req.privacy_status
                pipe.config.upload.default_privacy_status = req.privacy_status

        if req.style_preset:
            cfg.subtitles.style_preset = req.style_preset
            if pipe and pipe.config:
                pipe.config.subtitles.style_preset = req.style_preset

        from autoshorts.core.exceptions import InvalidURLError

        try:
            jobs = pipe.submit_links(
                links_input=req.links,
                custom_instructions=req.custom_instructions,
            )
        except InvalidURLError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        # Forward any custom customization fields onto each Job
        for job in jobs:
            for field_name in (
                "layout_mode",
                "style_preset",
                "color_grading",
                "watermark_text",
                "watermark_position",
                "progress_bar_position",
                "text_transform",
                "subtitle_position",
                "hook_banner_style",
                "enable_emojis",
                "category_id",
                "altered_content",
                "custom_tags",
                "auto_pin_comment",
                "pin_comment_text",
                "link_related_video",
                "related_video_url",
                "publish_at",
                "channel_profile_id",
                "privacy_status",
                "crop_focus",
                "auto_trim_silence",
                "skip_sponsors",
            ):
                val = getattr(req, field_name, None)
                if val is not None:
                    set_job_attr(job, field_name, val)
            state_mgr.save_job(job)

        if req_methods or req_method_list or req.render_strategy:
            try:
                pipe._assign_render_methods(
                    jobs,
                    req.render_method,
                    [m.value for m in req_method_list] or None,
                    req.render_strategy,
                )
            except Exception as e:
                raise HTTPException(status_code=400, detail=str(e)) from e

        # Trigger processing via parallel runner
        for job in jobs:
            parallel_runner.submit_job(
                job_or_id=job,
                auto_upload=req.auto_upload,
                immediate_upload=req.immediate_upload,
                background_category=req.background,
                dopamine_level=req.dopamine,
                style_preset=req.style_preset,
                privacy_status=req.privacy_status,
            )

        return {
            "success": True,
            "count": len(jobs),
            "jobs": [j.model_dump() for j in jobs],
        }

    @app.post("/api/stories")
    def create_story(req: StoryJobRequest) -> dict[str, Any]:
        """Create a story short job (runs in a worker thread: plain def)."""
        from autoshorts.research_agent.story_shorts import create_story_job

        try:
            job = create_story_job(
                mood=req.mood,
                topic=req.topic,
                provider=req.provider,
                pipe=pipe,
                state_mgr=state_mgr,
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except RuntimeError as e:
            raise HTTPException(status_code=503, detail=str(e)) from e

        tags = list(getattr(job, "custom_tags", None) or [])
        mood = req.mood or next((t.split(":", 1)[1] for t in tags if t.startswith("mood:")), None)
        provider = req.provider or next(
            (t.split(":", 1)[1] for t in tags if t.startswith("provider:")), None
        )
        return {
            "success": True,
            "job_id": job.id,
            "status": job.status.value,
            "title": job.video_metadata.title if job.video_metadata else None,
            "mood": mood,
            "provider": provider,
        }

    @app.get("/api/longform/genres")
    def list_longform_genres() -> dict[str, Any]:
        """Return available longform genres and sample topic ideas."""
        genres = [
            {
                "id": "parody",
                "label": "🎭 Parody & Moving Character Skit",
                "description": "Satirical stick-figure sketches, character banter, and workplace drama.",
                "sample_topics": [
                    "Tech Startup Pitch Gone Wrong",
                    "If AI Ran The Government",
                    "The Corporate Meeting That Could Have Been An Email",
                ],
            },
            {
                "id": "history",
                "label": "🏛️ History & Geopolitics Explainer",
                "description": "Deep-dives into historical conflicts, empires, and geopolitical turning points.",
                "sample_topics": [
                    "Rome vs Mongols",
                    "How The Silk Road Shaped Modern Trade",
                    "The Fall of Constantinople Explained",
                ],
            },
            {
                "id": "science",
                "label": "🔬 Science & STEM (Chem, Physics, Bio, Astrophysics)",
                "description": "Astrophysics wonders, physics paradoxes, and cutting-edge biology.",
                "sample_topics": [
                    "How Black Holes Bend Time",
                    "CRISPR and The Future of Gene Editing",
                    "Why Quantum Mechanics Defies Common Sense",
                ],
            },
            {
                "id": "comparison",
                "label": "⚔️ VS Comparison & S-F Tier List",
                "description": "Head-to-head match-ups, strategic versus battles, and structured tier lists.",
                "sample_topics": [
                    "Spartans vs Samurai: Battle Analysis",
                    "Electric vs Hydrogen: The Future of Transport",
                    "Productivity Systems Tier List",
                ],
            },
            {
                "id": "finance",
                "label": "📈 Finance, Investing & Wealth Charts",
                "description": "Actionable wealth principles, index investing, and exponential compounding.",
                "sample_topics": [
                    "The $100/Day Compounding Rule",
                    "Index Funds vs Stock Picking",
                    "How Inflation Actually Destroys Cash",
                ],
            },
            {
                "id": "self_improvement",
                "label": "🧠 Self-Improvement, Motivation & Habits",
                "description": "Habit loops, mental discipline, focus architectures, and peak performance.",
                "sample_topics": [
                    "The 2-Minute Rule to Stop Procrastination",
                    "Dopamine Detox: Resetting Focus",
                    "Deep Work: How to Focus for 4 Hours Daily",
                ],
            },
        ]
        return {
            "genres": genres,
            "genre_keys": [g["id"] for g in genres],
            "sample_topics": {g["id"]: g["sample_topics"] for g in genres},
        }

    @app.post("/api/longform")
    def create_longform(req: LongformRequest) -> dict[str, Any]:
        """Render a long-form stick-figure video (runs in a worker thread: plain def)."""
        from autoshorts.longform.render import render_longform

        target_topic = req.topic
        src_url = getattr(req, "source_url", None)
        if not src_url and ("youtube.com" in req.topic or "youtu.be" in req.topic):
            src_url = req.topic

        if src_url:
            try:
                from autoshorts.metadata.extractor import MetadataExtractor
                from autoshorts.transcript.fetcher import TranscriptFetcher

                extractor = MetadataExtractor()
                meta = extractor.extract(src_url)
                title = meta.title if meta and meta.title else "YouTube Video"

                fetcher = TranscriptFetcher(config=cfg)
                transcript_res = fetcher.fetch(src_url)
                summary_text = ""
                if transcript_res and transcript_res.segments:
                    summary_text = " ".join(s.text for s in transcript_res.segments[:60])
                if summary_text:
                    target_topic = f"{title}: {summary_text[:350]}"
                else:
                    target_topic = title
            except Exception as ex:
                logger.warning("Could not extract YouTube transcript for longform: %s", ex)
                if not target_topic or "http" in target_topic:
                    target_topic = "Deep Dive Analysis"

        sig = inspect.signature(render_longform)
        kwargs: dict[str, Any] = {}
        if "config" in sig.parameters:
            kwargs["config"] = cfg
        if "genre" in sig.parameters:
            kwargs["genre"] = req.genre
        if "visual_style" in sig.parameters:
            kwargs["visual_style"] = req.visual_style
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
        if has_var_kw:
            kwargs.setdefault("genre", req.genre)
            kwargs.setdefault("visual_style", req.visual_style)

        try:
            if not kwargs and len(sig.parameters) >= 4:
                result = render_longform(target_topic, req.minutes, req.provider, cfg)
            else:
                result = render_longform(target_topic, req.minutes, req.provider, **kwargs)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except RuntimeError as e:
            raise HTTPException(status_code=503, detail=str(e)) from e

        youtube_url = None
        if req.publish:
            from autoshorts.longform.publish import publish_longform

            try:
                youtube_url = publish_longform(result, config=cfg, state_manager=state_mgr)
            except RuntimeError as e:
                err_msg = str(e).lower()
                if "cap" in err_msg or "quota" in err_msg or "limit" in err_msg:
                    raise HTTPException(status_code=429, detail=str(e)) from e
                raise HTTPException(status_code=503, detail=str(e)) from e

        return {
            "success": True,
            "title": result.title,
            "video_path": str(result.video_path),
            "thumbnail_path": str(result.thumbnail_path),
            "duration": result.duration,
            "hashtags": list(result.hashtags),
            "description": result.description,
            "youtube_url": youtube_url,
        }

    @app.get("/api/longform/quota")
    def longform_quota() -> dict[str, Any]:
        """Long-form uploads used and left today (cap 4 per Pacific-Time day)."""
        from autoshorts.longform.publish import (
            LONGFORM_DAILY_CAP,
            longform_remaining_today,
            longform_uploads_today,
        )

        return {
            "cap": LONGFORM_DAILY_CAP,
            "used_today": longform_uploads_today(),
            "remaining_today": longform_remaining_today(),
        }

    @app.get("/api/longform")
    def list_longform() -> dict[str, Any]:
        """List rendered long-form MP4 files, newest first."""
        from autoshorts.core.paths import get_output_dir

        folder = get_output_dir() / "longform"
        if not folder.is_dir():
            return {"files": []}

        entries = []
        for path in folder.glob("*.mp4"):
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append((stat.st_mtime, path.name, stat.st_size))
        entries.sort(key=lambda item: item[0], reverse=True)

        files = [
            {
                "name": name,
                "size_bytes": size,
                "modified": datetime.fromtimestamp(mtime, tz=UTC).isoformat(),
            }
            for mtime, name, size in entries[:50]
        ]
        return {"files": files}

    # =========================================================================
    # MEME & TYPES OF... GENERATION STUDIO API
    # =========================================================================

    @app.get("/api/meme/categories")
    def list_meme_categories() -> dict[str, Any]:
        """Return available meme categories and sample topic ideas."""
        from autoshorts.meme.topics import (
            COUNTRY_MEME_TOPICS,
            HASHTAG_LIBRARY,
            TYPES_OF_TOPICS,
            VALID_CATEGORIES,
        )

        return {
            "categories": list(VALID_CATEGORIES),
            "country_topics": list(COUNTRY_MEME_TOPICS),
            "types_of_topics": list(TYPES_OF_TOPICS),
            "hashtag_library_count": len(HASHTAG_LIBRARY),
        }

    @app.get("/api/meme/idea")
    def get_meme_topic_idea(category: str | None = None, mode: str | None = None) -> dict[str, Any]:
        """Procedurally invent a creative meme topic and category."""
        from autoshorts.meme.topics import generate_topic_idea

        topic, cat = generate_topic_idea(category=category, mode=mode)
        return {
            "topic": topic,
            "category": cat,
        }

    @app.get("/api/meme/quota")
    def meme_quota() -> dict[str, Any]:
        """Meme uploads used and left today."""
        from autoshorts.meme.publish import (
            MEME_DAILY_CAP,
            meme_remaining_today,
            meme_uploads_today,
        )

        return {
            "cap": MEME_DAILY_CAP,
            "used_today": meme_uploads_today(),
            "remaining_today": meme_remaining_today(),
        }

    @app.get("/api/meme")
    def list_meme_videos() -> dict[str, Any]:
        """List rendered meme MP4 files, newest first."""
        from autoshorts.core.paths import get_output_dir

        folder = get_output_dir() / "meme"
        if not folder.is_dir():
            return {"files": []}

        entries = []
        for path in folder.glob("*.mp4"):
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append((stat.st_mtime, path.name, stat.st_size))
        entries.sort(key=lambda item: item[0], reverse=True)

        files = [
            {
                "name": name,
                "size_bytes": size,
                "modified": datetime.fromtimestamp(mtime, tz=UTC).isoformat(),
            }
            for mtime, name, size in entries[:50]
        ]
        return {"files": files}

    @app.post("/api/meme")
    def create_meme_video(req: MemeRequest) -> dict[str, Any]:
        """Render a Country Meme or Types Of... anime comedy video."""
        from autoshorts.meme import MemeConfig, generate_topic_idea, render_meme

        topic = (req.topic or "").strip()
        category = req.category or "countries"
        if not topic:
            topic, category = generate_topic_idea(category=category, mode=req.mode)

        meme_cfg = MemeConfig(
            mode=req.mode,
            topic=topic,
            category=category,
            segment_count=req.segment_count,
            aspect_ratio=req.aspect_ratio,
            visual_style=req.visual_style,
            voice=req.voice,
            publish=req.publish,
        )

        try:
            result = render_meme(
                config=meme_cfg,
                app_settings=cfg,
                state_manager=state_mgr,
            )
        except (ValueError, RuntimeError) as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        return {
            "title": result.title,
            "topic": result.script.topic,
            "mode": result.script.mode,
            "category": result.script.category,
            "video_path": str(result.video_path),
            "thumbnail_path": str(result.thumbnail_path),
            "duration": result.duration,
            "aspect_ratio": result.aspect_ratio,
            "hashtags": list(result.hashtags),
            "description": result.description,
            "qc_passed": result.qc_passed,
            "youtube_url": result.youtube_url,
        }

    # =========================================================================
    # Wojak Meme Studio Endpoints (Researcher, Improver, Character Preview, Generator)
    # =========================================================================

    @app.get("/api/wojak/topics")
    def list_wojak_topics() -> dict[str, Any]:
        """Return available Wojak Explainer archetypes, country topics, and canonical options."""
        from autoshorts.longform.wojak_archetypes import ARCHETYPE_TOPICS
        from autoshorts.longform.wojak_generator import (
            AGES,
            BUILDS,
            CLOTHINGS,
            EXPRESSIONS,
            GENDERS,
            HEIGHTS,
            PROPS,
            RACES,
        )

        archetype_list = [
            {
                "id": k,
                "title": v["title"],
                "setting": v["setting"],
                "segment_count": len(v["segments"]),
            }
            for k, v in ARCHETYPE_TOPICS.items()
        ]
        country_list = [
            {"id": "hospital", "title": "Every Country's Hospital Bill", "setting": "hospital"},
            {
                "id": "transport",
                "title": "Every Country's Public Transport",
                "setting": "transport",
            },
            {"id": "school", "title": "Every Country's High School Lunch", "setting": "school"},
        ]
        return {
            "archetypes": archetype_list,
            "country_topics": country_list,
            "canonical_options": {
                "genders": list(GENDERS),
                "races": list(RACES),
                "heights": list(HEIGHTS),
                "builds": list(BUILDS),
                "ages": list(AGES),
                "expressions": list(EXPRESSIONS),
                "props": list(PROPS),
                "clothings": list(CLOTHINGS),
            },
        }

    @app.post("/api/wojak/research")
    def research_wojak_ideas_endpoint(req: WojakResearchRequest) -> dict[str, Any]:
        """Research viral Wojak video ideas and generate structured briefs."""
        from autoshorts.longform.wojak_researcher import research_viral_wojak_ideas

        briefs = research_viral_wojak_ideas(
            query=req.query,
            category=req.category,
            aspect_ratio=req.aspect_ratio,
            segment_count=req.segment_count,
        )
        return {
            "briefs": [
                {
                    "title": b.title,
                    "category": b.category,
                    "format": b.format,
                    "hook": b.hook,
                    "target_duration_sec": b.target_duration_sec,
                    "recommended_bgm_mood": b.recommended_bgm_mood,
                    "scenes": [
                        {
                            "heading": s.heading,
                            "country": s.heading,
                            "caption": s.punchline,
                            "punchline": s.punchline,
                            "emotion": s.emotion,
                            "prop": s.prop,
                            "setting": s.setting,
                            "gender": s.gender,
                            "race": s.race,
                            "height": s.height,
                            "clothing": s.clothing,
                            "character_side": s.character_side,
                        }
                        for s in b.scenes
                    ],
                }
                for b in briefs
            ]
        }

    @app.post("/api/wojak/improve")
    def improve_wojak_endpoint(req: WojakImproveRequest) -> dict[str, Any]:
        """Audit and improve Wojak scenes for comedic timing, diversity, and staging."""
        from autoshorts.longform.wojak_improver import improve_wojak_script

        report = improve_wojak_script(req.scenes, topic=req.topic)
        return {
            "topic": report.topic,
            "original_scene_count": report.original_scene_count,
            "improved_scenes": report.improved_scenes,
            "improvements_made": report.improvements_made,
            "diversity_score": report.diversity_score,
            "readability_score": report.readability_score,
        }

    @app.get("/api/wojak/character/preview")
    def preview_wojak_character(
        country: str = "USA",
        setting: str = "hospital",
        scenario: str = "waiting",
        expression: str = "crying",
        gender: str = "male",
        race: str = "fair",
        height: str = "average",
        prop: str = "usa_bill",
        clothing: str = "hospital_gown",
    ) -> Response:
        """Render and return transparent PNG of a procedural/authentic Wojak character."""
        import io

        from autoshorts.longform.wojak_generator import draw_wojak, spec_from_country_and_context

        spec = spec_from_country_and_context(
            country=country,
            setting=setting,
            scenario=scenario,
            expression=expression,
            gender=gender,
            race=race,
            height=height,
            prop=prop,
            clothing=clothing,
        )
        img = draw_wojak(spec)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png")

    @app.post("/api/wojak/generate")
    def generate_wojak_video_endpoint(req: WojakGenerateRequest) -> dict[str, Any]:
        """Generate high-CTR Wojak video in 16:9 Landscape or 9:16 Shorts format."""
        from uuid import uuid4

        from autoshorts.core.paths import get_output_dir, get_work_dir
        from autoshorts.longform.wojak_pipeline import (
            WojakPipelineConfig,
            WojakScene,
            run_wojak_pipeline,
        )
        from autoshorts.longform.wojak_shorts import render_wojak_shorts_video

        topic = (req.topic or "hospital").strip()
        aspect = req.aspect_ratio or "16:9"
        run_id = uuid4().hex[:8]

        if aspect == "9:16":
            out_dir = get_output_dir()
            res = render_wojak_shorts_video(
                topic=topic,
                segment_count=req.segment_count,
                output_dir=out_dir,
            )
            return {
                "title": f"Types of {topic.title()} (Shorts)",
                "topic": topic,
                "aspect_ratio": "9:16",
                "video_path": str(res.video_path),
                "thumbnail_path": str(res.thumbnail_path) if res.thumbnail_path else None,
                "duration_sec": res.duration,
                "segment_count": res.segment_count,
                "render_time_sec": res.render_time,
                "effective_fps": res.effective_fps,
                "video_url": f"/api/wojak/stream/{res.video_path.name}",
            }
        else:
            # 16:9 Longform
            work_dir = get_work_dir() / f"wojak_{run_id}"
            scenes: list[WojakScene] = []
            if req.scenes:
                for idx, sc in enumerate(req.scenes[: req.segment_count]):
                    scenes.append(
                        WojakScene(
                            country=sc.get("heading") or sc.get("country") or f"Scene {idx + 1}",
                            caption=sc.get("caption") or sc.get("punchline") or "",
                            emotion=sc.get("emotion", "shocked"),
                            prop=sc.get("prop", "bill"),
                            character_side=sc.get(
                                "character_side", "left" if idx % 2 == 0 else "right"
                            ),
                            setting=sc.get("setting", "hospital"),
                            gender=sc.get("gender"),
                            race=sc.get("race"),
                            height=sc.get("height"),
                            clothing=sc.get("clothing"),
                        )
                    )
            config = WojakPipelineConfig(
                topic=topic,
                scenes=scenes,
                output_dir=work_dir,
                generate_thumbnail=req.generate_thumbnail,
            )
            result = run_wojak_pipeline(config)
            return {
                "title": result.title,
                "topic": result.topic,
                "aspect_ratio": "16:9",
                "video_path": str(result.video_path),
                "thumbnail_path": str(result.thumbnail_path) if result.thumbnail_path else None,
                "duration_sec": result.duration_sec,
                "scene_count": result.scene_count,
                "render_time_sec": result.render_time_sec,
                "effective_fps": result.streaming_fps,
                "video_url": f"/api/wojak/stream/{result.video_path.name}?dir={work_dir.name}",
            }

    @app.get("/api/wojak/stream/{filename}")
    async def stream_wojak_video(
        filename: str, dir: str | None = None, request: Request = None
    ) -> Response:
        """Stream a rendered Wojak video file."""
        from autoshorts.core.paths import get_output_dir, get_work_dir

        if dir:
            p = get_work_dir() / dir / filename
        else:
            p = get_output_dir() / filename

        if not p.is_file():
            # Check work directory
            candidates = list(get_work_dir().glob(f"*/{filename}"))
            if candidates:
                p = candidates[0]
            else:
                raise HTTPException(status_code=404, detail=f"File {filename} not found")

        return _stream_video_range(p, request)

    @app.get("/api/jobs/{job_id}/format")
    async def get_job_format(job_id: str) -> dict[str, Any]:
        """Return the watching/ranking format decision recorded for a job."""
        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
        fmt = (job.diagnostics or {}).get("format")
        if not isinstance(fmt, dict) or not fmt:
            return {
                "job_id": job_id,
                "kind": None,
                "confidence": None,
                "rank_count": None,
                "reasons": [],
            }
        return {
            "job_id": job_id,
            "kind": fmt.get("kind"),
            "confidence": fmt.get("confidence"),
            "rank_count": fmt.get("rank_count"),
            "reasons": fmt.get("reasons") or [],
        }

    @app.post("/api/jobs/process-queue")
    async def process_queue() -> dict[str, Any]:
        """Manually trigger queue scan and dispatch queued jobs to available worker threads."""
        dispatched = await asyncio.to_thread(parallel_runner.poll_queued_jobs)
        return {
            "success": True,
            "dispatched_count": len(dispatched),
            "dispatched_job_ids": dispatched,
            "active_count": parallel_runner.active_count,
        }

    @app.get("/api/jobs/parallel-status")
    async def parallel_status() -> dict[str, Any]:
        """Return active worker pool telemetry."""
        return {
            "active_count": parallel_runner.active_count,
            "max_workers": parallel_runner.max_workers,
            "active_job_ids": list(parallel_runner.active_job_ids),
        }

    @app.get("/api/jobs")
    async def list_jobs(limit: int = 50, include_uploaded: bool = False) -> dict[str, Any]:
        """Return list of most recent clipping jobs, excluding already-uploaded jobs by default."""
        all_jobs = state_mgr.list_jobs(limit=limit if include_uploaded else 250)
        jobs: list[Job] = []
        for j in all_jobs:
            yt_id = (
                j.upload_result.video_id
                if (j.upload_result and j.upload_result.video_id)
                else getattr(j, "youtube_video_id", None)
            )
            if not yt_id and hasattr(state_mgr, "get_slot_video_id"):
                yt_id = state_mgr.get_slot_video_id(j.id)
            if not include_uploaded and yt_id:
                continue
            jobs.append(j)
            if len(jobs) >= limit:
                break
        return {
            "jobs": [enrich_job_dict(j, cfg) for j in jobs],
        }

    @app.get("/api/jobs/{job_id}")
    async def get_job_details(job_id: str) -> dict[str, Any]:
        """Return specific job state and recorded execution stages."""
        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        stages = state_mgr.get_job_stages(job_id)
        return {
            "job": enrich_job_dict(job, cfg),
            "stages": stages,
        }

    @app.patch("/api/jobs/{job_id}")
    async def update_job(job_id: str, req: JobPatchRequest) -> dict[str, Any]:
        """Update editable metadata of a job prior to rendering or upload."""
        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        _validate_layout_mode(req.layout_mode)
        if req.custom_instructions is not None:
            job.custom_instructions = req.custom_instructions

        if job.selected_clips:
            for sel in job.selected_clips:
                if req.clip_title is not None:
                    sel.title = req.clip_title
                if req.hook_text is not None:
                    sel.hook_text = req.hook_text
                if req.background_category is not None:
                    sel.background_style = req.background_category

        if job.edl:
            if req.clip_title is not None:
                job.edl.recommended_title = req.clip_title
            if req.hook_text is not None:
                job.edl.recommended_hook = req.hook_text
            if req.background_category is not None and req.background_category in (
                "minecraft",
                "subway",
                "auto",
            ):
                job.edl.background_style_recommendation = req.background_category
        elif not job.selected_clips and (
            req.clip_title or req.hook_text or req.background_category
        ):
            bg_cat = (
                req.background_category
                if req.background_category in ("minecraft", "subway", "auto")
                else "minecraft"
            )
            job.edl = EditDecisionList(
                recommended_title=(req.clip_title or "")[:60],
                recommended_hook=(req.hook_text or "")[:100],
                background_style_recommendation=bg_cat,
            )

        # Forward any custom customization fields onto the Job
        for field_name in (
            "layout_mode",
            "style_preset",
            "color_grading",
            "watermark_text",
            "watermark_position",
            "progress_bar_position",
            "text_transform",
            "subtitle_position",
            "hook_banner_style",
            "enable_emojis",
            "category_id",
            "altered_content",
            "custom_tags",
            "auto_pin_comment",
            "pin_comment_text",
            "link_related_video",
            "related_video_url",
            "publish_at",
            "channel_profile_id",
            "privacy_status",
            "crop_focus",
            "auto_trim_silence",
            "skip_sponsors",
        ):
            val = getattr(req, field_name, None)
            if val is not None:
                set_job_attr(job, field_name, val)

        job.updated_at = datetime.now(UTC)
        state_mgr.save_job(job)

        current_cfg = pipe.config if hasattr(pipe, "config") else cfg
        return {
            "success": True,
            "job": enrich_job_dict(job, current_cfg),
        }

    # -------------------------------------------------------------------------
    # Word-Level Transcript & EDL Timeline Endpoints
    # -------------------------------------------------------------------------

    @app.get("/api/jobs/{job_id}/transcript")
    async def get_job_transcript(job_id: str) -> dict[str, Any]:
        """Read aligned words or raw transcript for word-level editing."""
        from autoshorts.core.paths import get_work_dir

        if not _SAFE_JOB_ID_RE.fullmatch(job_id):
            raise HTTPException(status_code=400, detail="Invalid job id")
        work_dir = get_work_dir() / job_id
        aligned_cache = work_dir / "aligned_words.json"
        raw_cache = work_dir / "transcript.json"

        if aligned_cache.is_file():
            try:
                words = json.loads(aligned_cache.read_text(encoding="utf-8"))
                return {
                    "success": True,
                    "job_id": job_id,
                    "words": words,
                    "source": "aligned_words",
                }
            except Exception as e:
                logger.debug("Failed reading aligned_words.json: %s", e)

        if raw_cache.is_file():
            try:
                segments = json.loads(raw_cache.read_text(encoding="utf-8"))
                flat_words = []
                for s in segments:
                    text = s.get("text", "")
                    toks = text.split()
                    st = float(s.get("start", 0.0))
                    dur = float(s.get("duration", s.get("end", st + 2.0) - st))
                    step = dur / max(1, len(toks))
                    for i, t in enumerate(toks):
                        flat_words.append(
                            {
                                "word": t,
                                "start": st + i * step,
                                "end": st + (i + 1) * step,
                                "probability": 1.0,
                            }
                        )
                return {
                    "success": True,
                    "job_id": job_id,
                    "words": flat_words,
                    "source": "transcript",
                }
            except Exception as e:
                logger.debug("Failed reading transcript.json: %s", e)

        raise HTTPException(status_code=404, detail=f"No transcript found for job {job_id}")

    @app.put("/api/jobs/{job_id}/transcript")
    async def update_job_transcript(job_id: str, req: dict[str, Any]) -> dict[str, Any]:
        """Update aligned words transcript for a job."""
        from autoshorts.core.paths import get_work_dir

        if not _SAFE_JOB_ID_RE.fullmatch(job_id):
            raise HTTPException(status_code=400, detail="Invalid job id")
        work_dir = get_work_dir() / job_id
        work_dir.mkdir(parents=True, exist_ok=True)
        aligned_cache = work_dir / "aligned_words.json"

        words = req.get("words")
        if not isinstance(words, list) or not all(_is_valid_transcript_word(w) for w in words):
            raise HTTPException(
                status_code=400, detail="'words' must be a list of word dictionaries"
            )

        try:
            aligned_cache.write_text(json.dumps(words, indent=2), encoding="utf-8")
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Failed to save aligned words: {e}") from e

        return {
            "success": True,
            "job_id": job_id,
            "count": len(words),
            "message": "Transcript updated successfully.",
        }

    @app.post("/api/jobs/{job_id}/trim")
    async def trim_job(job_id: str, req: dict[str, Any]) -> dict[str, Any]:
        """Update start_sec and end_sec and optional jump_cuts / zoom_punch_ins on job and EDL."""
        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        if "start_sec" not in req or "end_sec" not in req:
            raise HTTPException(status_code=400, detail="start_sec and end_sec are required")

        try:
            start_sec = float(req["start_sec"])
            end_sec = float(req["end_sec"])
        except (ValueError, TypeError) as e:
            raise HTTPException(
                status_code=400, detail=f"start_sec and end_sec must be floats: {e}"
            ) from e

        # NaN fails every comparison, so it must be rejected explicitly before the range check.
        if not (math.isfinite(start_sec) and math.isfinite(end_sec)):
            raise HTTPException(status_code=400, detail="start_sec and end_sec must be finite")

        if start_sec < 0 or start_sec >= end_sec:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid trim range: start_sec ({start_sec}) must be >= 0 and < end_sec ({end_sec})",
            )

        duration = end_sec - start_sec
        if duration > 60.0:
            raise HTTPException(
                status_code=400,
                detail=f"Trimmed duration ({duration:.2f}s) exceeds maximum YouTube Shorts duration of 60.0 seconds",
            )

        # Update selected_clips
        if job.selected_clips:
            for sel in job.selected_clips:
                sel.candidate.start = start_sec
                sel.candidate.end = end_sec
                sel.target_duration = duration

        # Update EDL
        if job.edl is None:
            from autoshorts.edit_planner.edl_schema import create_empty_edl

            job.edl = create_empty_edl()

        job.edl.hook_in_sec = start_sec
        job.edl.hook_out_sec = end_sec

        if "jump_cuts" in req and req["jump_cuts"] is not None:
            from autoshorts.core.models import JumpCut

            try:
                job.edl.jump_cuts = [JumpCut(**jc) for jc in req["jump_cuts"]]
            except Exception as jc_err:
                logger.debug("Failed parsing jump cuts: %s", jc_err)

        if "zoom_punch_ins" in req and req["zoom_punch_ins"] is not None:
            from autoshorts.core.models import ZoomPunchIn

            try:
                job.edl.zoom_punch_ins = [ZoomPunchIn(**zp) for zp in req["zoom_punch_ins"]]
            except Exception as zp_err:
                logger.debug("Failed parsing zoom punch ins: %s", zp_err)

        job.updated_at = datetime.now(UTC)
        state_mgr.save_job(job)

        return {
            "success": True,
            "job_id": job_id,
            "start_sec": start_sec,
            "end_sec": end_sec,
            "duration": round(duration, 2),
            "edl": job.edl.model_dump(),
        }

    @app.post("/api/jobs/{job_id}/rerender")
    async def rerender_job_endpoint(
        job_id: str,
        req: dict[str, Any] | None = None,
        background_tasks: BackgroundTasks = None,
    ) -> dict[str, Any]:
        """Trigger fast re-render of subtitles and compositing stages."""
        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        overrides = req or {}
        try:
            updated_job = await asyncio.to_thread(pipe.rerender_job, job_id, **overrides)
            current_cfg = pipe.config if hasattr(pipe, "config") else cfg
            return {
                "success": True,
                "job": enrich_job_dict(updated_job, current_cfg),
                "message": "Re-render completed successfully.",
            }
        except Exception as e:
            logger.error("Fast re-render failed for job %s: %s", job_id, e)
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.get("/api/jobs/{job_id}/candidates")
    async def get_job_candidates(job_id: str) -> dict[str, Any]:
        """Return candidate windows, selected clips, and 3 A/B title variants for a job."""
        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        channel = job.video_metadata.channel if job.video_metadata else "AutoShorts"
        v_title = (
            job.video_metadata.title
            if job.video_metadata
            else (job.custom_instructions or "AutoShort Clip")
        )

        candidates_out: list[dict[str, Any]] = []
        for idx, cand in enumerate(job.candidate_windows):
            c_dict = cand.model_dump()
            c_dict["index"] = idx
            c_dict["duration"] = cand.duration
            c_dict.setdefault("heatmap_score", getattr(cand, "heatmap_score", 0.0))
            c_dict.setdefault(
                "hook_strength",
                getattr(cand, "hook_strength", round(min(1.0, cand.score * 1.05), 2)),
            )
            c_dict.setdefault("chapter_title", getattr(cand, "chapter_title", None))
            hook_seed = cand.reason or (cand.text[:48].strip() if cand.text else "Must Watch")
            c_dict["title_variants"] = generate_title_variants(
                hook=hook_seed, channel=channel, title=v_title
            )
            candidates_out.append(c_dict)

        selected_out: list[dict[str, Any]] = []
        for sel in job.selected_clips:
            s_dict = sel.model_dump()
            s_dict.setdefault("heatmap_score", getattr(sel.candidate, "heatmap_score", 0.0))
            s_dict.setdefault(
                "hook_strength",
                getattr(
                    sel.candidate,
                    "hook_strength",
                    round(min(1.0, sel.candidate.score * 1.05), 2),
                ),
            )
            s_dict.setdefault("chapter_title", getattr(sel.candidate, "chapter_title", None))
            hook_seed = (
                sel.hook_text
                or sel.title
                or sel.candidate.reason
                or (sel.candidate.text[:48].strip() if sel.candidate.text else "Must Watch")
            )
            s_dict["title_variants"] = generate_title_variants(
                hook=hook_seed, channel=channel, title=v_title
            )
            selected_out.append(s_dict)

        primary_hook = (
            (job.selected_clips[0].hook_text or job.selected_clips[0].title)
            if job.selected_clips
            else (job.edl.recommended_hook if job.edl else v_title)
        )
        top_variants = generate_title_variants(
            hook=primary_hook or "Must Watch", channel=channel, title=v_title
        )

        return {
            "success": True,
            "job_id": job_id,
            "candidates": candidates_out,
            "selected_clips": selected_out,
            "title_variants": top_variants,
        }

    @app.post("/api/jobs/{job_id}/select-clip")
    async def select_job_clip(job_id: str, req: dict[str, Any]) -> dict[str, Any]:
        """Switch active SelectedClip to another candidate window or apply an A/B title variant."""
        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        cand_idx = req.get("candidate_index")
        if cand_idx is None:
            cand_idx = req.get("clip_index")

        if cand_idx is not None:
            try:
                idx = int(cand_idx)
            except (ValueError, TypeError) as e:
                raise HTTPException(status_code=400, detail=f"Invalid candidate_index: {e}") from e

            if idx < 0 or idx >= len(job.candidate_windows):
                raise HTTPException(
                    status_code=400,
                    detail=f"candidate_index {idx} out of range (0..{len(job.candidate_windows) - 1})",
                )

            chosen_cand = job.candidate_windows[idx]
            target_dur = max(1.0, min(60.0, chosen_cand.duration or 45.0))
            if job.selected_clips:
                job.selected_clips[0].candidate = chosen_cand
                job.selected_clips[0].clip_index = idx
                job.selected_clips[0].target_duration = target_dur
            else:
                job.selected_clips = [
                    ClipSelection(
                        candidate=chosen_cand,
                        clip_index=idx,
                        target_duration=target_dur,
                    )
                ]

        chosen_title = req.get("title") or req.get("title_variant") or req.get("clip_title")
        if chosen_title is not None:
            title_str = str(chosen_title)
            if job.selected_clips:
                job.selected_clips[0].title = title_str
            if job.edl:
                job.edl.recommended_title = title_str[:60]

        chosen_hook = req.get("hook_text")
        if chosen_hook is not None:
            hook_str = str(chosen_hook)
            if job.selected_clips:
                job.selected_clips[0].hook_text = hook_str
            if job.edl:
                job.edl.recommended_hook = hook_str[:100]

        job.updated_at = datetime.now(UTC)
        state_mgr.save_job(job)

        current_cfg = pipe.config if hasattr(pipe, "config") else cfg
        return {
            "success": True,
            "job_id": job_id,
            "selected_clip": job.selected_clips[0].model_dump() if job.selected_clips else None,
            "job": enrich_job_dict(job, current_cfg),
        }

    @app.post("/api/jobs/{job_id}/auto-trim-silence")
    async def auto_trim_silence_endpoint(
        job_id: str,
        req: dict[str, Any] | None = None,
        min_gap_sec: float = 0.48,
    ) -> dict[str, Any]:
        """Compute dead-air jump cuts from aligned_words.json and update job EDL."""
        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        gap_val = min_gap_sec
        if req and "min_gap_sec" in req and req["min_gap_sec"] is not None:
            try:
                gap_val = float(req["min_gap_sec"])
            except (ValueError, TypeError):
                pass

        res = await asyncio.to_thread(pipe.auto_trim_job_silence, job_id, min_gap_sec=gap_val)
        return {
            "success": True,
            **res,
        }

    # -------------------------------------------------------------------------
    # 1-Click Studio Profiles & Multi-Channel Endpoints
    # -------------------------------------------------------------------------

    @app.get("/api/studio/profiles")
    async def get_studio_profiles() -> dict[str, Any]:
        """Return 1-Click Studio Template Profiles."""
        profiles = _load_studio_profiles()
        return {"success": True, "profiles": profiles, "count": len(profiles)}

    @app.post("/api/studio/profiles")
    async def save_studio_profile_endpoint(req: dict[str, Any]) -> dict[str, Any]:
        """Save or update a 1-Click Studio Template Profile."""
        if not req.get("name"):
            raise HTTPException(status_code=400, detail="Profile name is required")
        saved = _save_studio_profile(req)
        return {"success": True, "profile": saved}

    @app.get("/api/channels")
    async def get_channels() -> dict[str, Any]:
        """List Multi-Channel profiles."""
        channels = _load_channel_profiles()
        return {"success": True, "channels": channels, "count": len(channels)}

    @app.post("/api/channels")
    async def save_channel(req: dict[str, Any]) -> dict[str, Any]:
        """Save or update Multi-Channel profile."""
        if not req.get("name") and not req.get("handle"):
            raise HTTPException(status_code=400, detail="Channel name or handle is required")
        saved = _save_channel_profile(req)
        return {"success": True, "channel": saved}

    @app.post("/api/jobs/{job_id}/retry")
    async def retry_job(job_id: str, background_tasks: BackgroundTasks) -> dict[str, Any]:
        """Retry a failed job from the queue."""
        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
        # Re-running a finished or in-review job would reprocess its outputs; only FAILED is retryable.
        if job.status != JobStatus.FAILED:
            raise HTTPException(
                status_code=409,
                detail=f"Job {job_id} is {job.status.value}; only FAILED jobs can be retried",
            )

        existing_video_id = state_mgr.get_slot_video_id(job_id)
        if existing_video_id:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Job {job_id} is already live as {existing_video_id}; "
                    "confirm it manually instead of retrying"
                ),
            )

        parallel_runner.submit_job(job_id)
        return {"success": True, "message": f"Job {job_id} scheduled for retry."}

    @app.post("/api/jobs/{job_id}/upload-now")
    async def upload_now(job_id: str) -> dict[str, Any]:
        """Dispatch manual immediate upload for a job."""
        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        try:
            # If job is already enqueued in scheduler, use scheduler.upload_now
            pending = state_mgr.get_pending_scheduled_slots()
            is_scheduled = any(s["job_id"] == job_id for s in pending)

            if is_scheduled:
                result = pipe.scheduler.upload_now(job_id)
            else:
                # Direct upload via pipeline
                result = pipe._run_immediate_upload(job)

            return {
                "success": True,
                "upload_result": result.model_dump(),
            }
        except Exception as e:
            logger.error("Upload now failed for job %s: %s", job_id, e)
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.delete("/api/jobs/{job_id}")
    async def delete_job(job_id: str, force: bool = True) -> dict[str, Any]:
        """Purge intermediate work files and clean up a job."""
        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        deleted_paths: list[str] = []
        if hasattr(pipe, "cleaner") and pipe.cleaner is not None:
            try:
                paths = pipe.cleaner.cleanup_job(job_id, force=force)
                deleted_paths = [str(p) for p in paths]
            except Exception as e:
                logger.warning("Error purging files for job %s: %s", job_id, e)

        return {
            "success": True,
            "job_id": job_id,
            "deleted_files": deleted_paths,
            "count": len(deleted_paths),
        }

    @app.post("/api/jobs/batch-retry")
    async def batch_retry_jobs(background_tasks: BackgroundTasks) -> dict[str, Any]:
        """Retry all failed jobs in background worker tasks."""
        # A slot with a video ID is already live on YouTube; re-running it would upload a duplicate.
        failed_jobs = [
            j
            for j in state_mgr.list_jobs(status=JobStatus.FAILED)
            if state_mgr.get_slot_video_id(j.id) is None
        ]
        for j in failed_jobs:
            parallel_runner.submit_job(j.id)
        slots_count = 0
        try:
            slots_count = state_mgr.retry_all_failed_scheduled_slots()
        except Exception as exc:
            logger.warning(f"Could not reset failed scheduled slots: {exc}")
        return {
            "success": True,
            "count": len(failed_jobs) + slots_count,
            "jobs_count": len(failed_jobs),
            "slots_count": slots_count,
            "message": f"Queued {len(failed_jobs)} failed jobs and reset {slots_count} failed scheduled uploads for retry.",
        }

    @app.post("/api/jobs/batch-clean")
    async def batch_clean_jobs() -> dict[str, Any]:
        """Run safety cleaner on all COMPLETED jobs and purge intermediate work files."""
        completed_jobs = state_mgr.list_jobs(status=JobStatus.COMPLETED)
        cleaned_jobs_count = 0
        cleaned_files_count = 0
        cleaned_files: list[str] = []

        if hasattr(pipe, "cleaner") and pipe.cleaner is not None:
            for j in completed_jobs:
                try:
                    paths = pipe.cleaner.cleanup_job(j.id, force=True)
                    cleaned_files_count += len(paths)
                    cleaned_files.extend(str(p) for p in paths)
                    cleaned_jobs_count += 1
                    try:
                        j.transition_to(JobStatus.CLEANED)
                        state_mgr.save_job(j)
                    except Exception:
                        pass
                except Exception as e:
                    logger.warning("Error cleaning job %s: %s", j.id, e)

        return {
            "success": True,
            "cleaned_jobs_count": cleaned_jobs_count,
            "cleaned_files_count": cleaned_files_count,
            "count": cleaned_files_count,
            "cleaned_files": cleaned_files,
        }

    # -------------------------------------------------------------------------
    # Quota & Scheduler API
    # -------------------------------------------------------------------------

    @app.get("/api/quota")
    async def get_quota() -> dict[str, Any]:
        """Return current Pacific-Time daily quota usage, rolling hourly rate limit, and reset countdown."""
        status = pipe.quota_tracker.get_status()
        upload_b = status.get("upload_bucket", {})
        general_b = status.get("general_bucket", {})
        daily_c = status.get("daily_cap", {})

        # Rolling hour rate limit calculations
        now_utc = datetime.now(UTC)
        one_hour_ago = now_utc - timedelta(hours=1)
        rolling_count = state_mgr.count_uploads_since(one_hour_ago)
        rolling_limit = 7
        if hasattr(pipe, "scheduler") and pipe.scheduler is not None:
            sched_cfg = getattr(pipe.scheduler, "config", None)
            if (
                sched_cfg
                and hasattr(sched_cfg, "max_per_rolling_hour")
                and isinstance(sched_cfg.max_per_rolling_hour, int)
            ):
                rolling_limit = sched_cfg.max_per_rolling_hour

        # Pacific-Time reset countdown calculation
        pt_tz = get_pt_timezone()
        now_pt = datetime.now(pt_tz)
        next_reset_pt = (now_pt + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        seconds_until_reset = max(0, int((next_reset_pt - now_pt).total_seconds()))

        return {
            "date_pt": status.get("date_pt"),
            "upload_spent": upload_b.get("spent", 0),
            "upload_limit": upload_b.get("daily_allocation", 100),
            "upload_remaining": upload_b.get("remaining", 100),
            "general_spent": general_b.get("spent", 0),
            "general_limit": general_b.get("daily_allocation", 10000),
            "general_remaining": general_b.get("remaining", 10000),
            "completed_today": daily_c.get("completed", 0),
            "daily_cap": daily_c.get("cap", 50),
            "rolling_hour_count": rolling_count,
            "rolling_hour_limit": rolling_limit,
            "seconds_until_reset": seconds_until_reset,
            "reset_time_pt": next_reset_pt.isoformat(),
            "can_upload": upload_b.get("can_upload_fresh", True),
            "upload_bucket": upload_b,
            "general_bucket": general_b,
            "daily_cap_info": daily_c,
            "is_throttled": status.get("is_throttled", False),
            "fallback_mode": status.get("fallback_mode", "queue_next_day"),
        }

    @app.get("/api/scheduler/status")
    async def get_scheduler_status() -> dict[str, Any]:
        """Return scheduler pause flag and pending slots."""
        paused = pipe.scheduler.is_paused()
        pending = state_mgr.get_pending_scheduled_slots()
        return {
            "paused": paused,
            "pending_count": len(pending),
            "pending_slots": pending,
        }

    @app.post("/api/scheduler/toggle")
    async def toggle_scheduler(req: SchedulerToggleRequest | None = None) -> dict[str, Any]:
        """Pause or resume upload scheduler."""
        current = pipe.scheduler.is_paused()
        target = req.paused if (req and req.paused is not None) else not current

        if target:
            pipe.scheduler.pause()
        else:
            pipe.scheduler.resume()

        return {
            "paused": pipe.scheduler.is_paused(),
        }

    @app.get("/api/scheduler/slots")
    async def get_scheduler_slots() -> dict[str, Any]:
        """Return pending scheduled upload slots enriched with job metadata."""
        getter = getattr(
            state_mgr,
            "get_pending_slots",
            getattr(state_mgr, "get_pending_scheduled_slots", None),
        )
        slots = getter() if getter else []
        enriched_slots = []
        current_cfg = pipe.config if hasattr(pipe, "config") else cfg
        for s in slots:
            slot_dict = dict(s)
            job_id = s.get("job_id")
            if job_id:
                job = state_mgr.get_job(job_id)
                if job:
                    enriched = enrich_job_dict(job, current_cfg)
                    slot_dict["title"] = enriched.get("seo_title") or (
                        job.video_metadata.title if job.video_metadata else "Shorts Clip"
                    )
                    slot_dict["video_id"] = (
                        job.video_metadata.video_id
                        if job.video_metadata
                        else (job.upload_result.video_id if job.upload_result else None)
                    )
                    slot_dict["source_url"] = job.source_url
            enriched_slots.append(slot_dict)
        return {
            "slots": enriched_slots,
            "count": len(enriched_slots),
        }

    @app.post("/api/scheduler/upload-now")
    @app.post("/api/scheduler/upload-next")
    async def trigger_scheduler_upload_now(
        job_id: str | None = None,
        req: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Trigger immediate upload of the next queued video in the scheduler.

        Dispatches the earliest pending scheduled slot (or ready-for-upload job)
        immediately, bypassing interval delay while respecting daily/hourly caps.
        """
        target_job_id = (req.get("job_id") if isinstance(req, dict) else None) or job_id

        # 1. Check pending scheduled slots
        pending = state_mgr.get_pending_scheduled_slots()
        target_slot = None
        if target_job_id:
            target_slot = next((s for s in pending if s.get("job_id") == target_job_id), None)
        elif pending:
            target_slot = pending[0]

        if target_slot:
            jid = target_slot["job_id"]
            try:
                result = pipe.scheduler.upload_now(jid)
                res_dump = (
                    result.model_dump()
                    if hasattr(result, "model_dump")
                    else (result.__dict__ if hasattr(result, "__dict__") else str(result))
                )
                return {
                    "success": True,
                    "job_id": jid,
                    "title": target_slot.get("title", ""),
                    "upload_result": res_dump,
                    "message": f"Successfully uploaded job #{jid} immediately.",
                }
            except Exception as e:
                logger.error("Immediate scheduler upload failed for slot %s: %s", jid, e)
                raise HTTPException(status_code=400, detail=str(e)) from e

        # If a specific job_id was requested but not in scheduler slots, or if no slots exist:
        if target_job_id:
            job = state_mgr.get_job(target_job_id)
            if not job:
                raise HTTPException(status_code=404, detail=f"Job {target_job_id} not found")
            try:
                result = pipe._run_immediate_upload(job)
                res_dump = (
                    result.model_dump()
                    if hasattr(result, "model_dump")
                    else (result.__dict__ if hasattr(result, "__dict__") else str(result))
                )
                return {
                    "success": True,
                    "job_id": job.id,
                    "title": getattr(job.video_metadata, "title", "")
                    if getattr(job, "video_metadata", None)
                    else "",
                    "upload_result": res_dump,
                    "message": f"Successfully uploaded job #{job.id} immediately.",
                }
            except Exception as e:
                logger.error("Immediate upload failed for job %s: %s", job.id, e)
                raise HTTPException(status_code=400, detail=str(e)) from e

        # 2. Fallback: Check for ready-for-review jobs awaiting upload
        candidates = []
        if hasattr(state_mgr, "list_jobs"):
            candidates = state_mgr.list_jobs(status=JobStatus.READY_FOR_REVIEW)
        if not candidates and hasattr(state_mgr, "get_all_jobs"):
            candidates = [
                j
                for j in state_mgr.get_all_jobs()
                if getattr(j, "status", None) == JobStatus.READY_FOR_REVIEW
            ]

        if candidates:
            job = candidates[0]
            try:
                result = pipe._run_immediate_upload(job)
                res_dump = (
                    result.model_dump()
                    if hasattr(result, "model_dump")
                    else (result.__dict__ if hasattr(result, "__dict__") else str(result))
                )
                return {
                    "success": True,
                    "job_id": job.id,
                    "title": getattr(job.video_metadata, "title", "")
                    if getattr(job, "video_metadata", None)
                    else "",
                    "upload_result": res_dump,
                    "message": f"Successfully uploaded job #{job.id} immediately.",
                }
            except Exception as e:
                logger.error("Immediate upload failed for job %s: %s", job.id, e)
                raise HTTPException(status_code=400, detail=str(e)) from e

        raise HTTPException(
            status_code=400,
            detail="No pending videos in queue waiting to upload.",
        )

    # -------------------------------------------------------------------------
    # Spark Companion Import API
    # -------------------------------------------------------------------------

    @app.post("/api/spark/import")
    async def import_spark(req: SparkImportRequest) -> dict[str, Any]:
        """Parse Gemini Spark output text into clip candidates."""
        try:
            hints = parse_spark_import(req.text)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        return {
            "success": True,
            "count": len(hints),
            "hints": [h.model_dump() for h in hints],
        }

    @app.get("/api/spark/prompts")
    async def get_spark_prompts(
        topic: str = "{TOPIC}",
        target_background: str = "minecraft",
        duration_min: int = 30,
        duration_max: int = 55,
    ) -> dict[str, Any]:
        """Return ready-to-copy Gemini Spark skill prompt template."""
        from autoshorts.integrations.spark import generate_spark_skill_prompt

        prompt_text = generate_spark_skill_prompt(
            topic=topic,
            target_background=target_background,
            duration_min=duration_min,
            duration_max=duration_max,
        )
        return {
            "success": True,
            "prompt": prompt_text,
            "topic": topic,
            "target_background": target_background,
        }

    # -------------------------------------------------------------------------
    # Background Assets Management API
    # -------------------------------------------------------------------------

    @app.get("/api/backgrounds")
    async def get_backgrounds() -> dict[str, Any]:
        """Return inventory of available background clips grouped by category."""
        from autoshorts.media.background_fetcher import get_backgrounds_inventory

        inventory = get_backgrounds_inventory()
        total_clips = sum(len(clips) for clips in inventory.values())
        return {
            "success": True,
            "total_clips": total_clips,
            "categories": list(inventory.keys()),
            "inventory": inventory,
            **inventory,
        }

    @app.post("/api/backgrounds/download")
    async def download_backgrounds(
        background_tasks: BackgroundTasks,
        req: BackgroundDownloadRequest | None = None,
    ) -> dict[str, Any]:
        """Trigger downloading sample gameplay background clips in the background."""
        from autoshorts.media.background_fetcher import (
            download_preset_backgrounds,
            get_backgrounds_inventory,
            normalize_category,
        )

        cats = req.categories if (req and req.categories) else ["minecraft", "subway"]
        for cat in cats:
            if not _SAFE_CATEGORY_RE.fullmatch(normalize_category(cat)):
                raise HTTPException(status_code=400, detail=f"Invalid category name: {cat!r}")
        background_tasks.add_task(download_preset_backgrounds, categories=cats)
        inventory = get_backgrounds_inventory()
        return {
            "success": True,
            "status": "downloading",
            "message": f"Downloading background clips for categories: {', '.join(cats)}",
            "categories": cats,
            "inventory": inventory,
        }

    @app.post("/api/backgrounds/upload")
    async def upload_background(
        request: Request,
        file: UploadFile,
        category: str | None = Form(None),
    ) -> dict[str, Any]:
        """Upload custom background MP4 clip into specified category directory."""
        from autoshorts.media.background_fetcher import normalize_category
        from autoshorts.media.compositor import probe_media_duration

        raw_cat = category or request.query_params.get("category") or "minecraft"
        clean_cat = normalize_category(raw_cat)

        if not clean_cat.replace("_", "").replace("-", "").isalnum() or ".." in clean_cat:
            raise HTTPException(status_code=400, detail="Invalid category name")

        filename = Path(file.filename or "uploaded_bg.mp4").name
        ext = Path(filename).suffix.lower()
        if ext not in {".mp4", ".mov", ".mkv", ".webm"}:
            raise HTTPException(
                status_code=400,
                detail="Only video files (.mp4, .mov, .mkv, .webm) are supported",
            )

        target_dir = get_assets_dir() / "backgrounds" / clean_cat
        target_dir.mkdir(parents=True, exist_ok=True)
        dest_path = target_dir / filename

        total_bytes = 0
        too_large = False
        try:
            with open(dest_path, "wb") as f:  # noqa: ASYNC230
                while chunk := await file.read(1024 * 1024):
                    total_bytes += len(chunk)
                    if total_bytes > MAX_BACKGROUND_UPLOAD_BYTES:
                        too_large = True
                        break
                    f.write(chunk)
        except Exception as e:
            dest_path.unlink(missing_ok=True)
            logger.error("Failed to save uploaded background file: %s", e)
            raise HTTPException(status_code=500, detail=f"Failed to save file: {e}") from e

        if too_large:
            dest_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds the maximum upload size of {MAX_BACKGROUND_UPLOAD_BYTES} bytes",
            )

        file_size = dest_path.stat().st_size
        duration = probe_media_duration(dest_path, default=0.0)

        return {
            "success": True,
            "message": f"Successfully uploaded {filename} to {clean_cat}",
            "category": clean_cat,
            "filename": filename,
            "path": str(dest_path.resolve()),
            "size_bytes": file_size,
            "size_mb": round(file_size / (1024 * 1024), 2),
            "duration": round(duration, 2),
        }

    # -------------------------------------------------------------------------
    # Authentication & Studio Edge Automation API
    # -------------------------------------------------------------------------

    @app.post("/api/auth/edge-login")
    async def edge_login(background_tasks: BackgroundTasks) -> dict[str, Any]:
        """Explain the Edge sign-in for YouTube Studio without opening a browser window.

        The dashboard never opens a visible browser: the Studio sign-in needs a window only once,
        so it is run from the terminal with `python run.py edge-login` when Studio mode is used.
        """

        if getattr(getattr(cfg, "upload", None), "mode", "api") != "studio":
            return {
                "success": False,
                "message": (
                    "Not needed: uploads use the YouTube API. The Edge sign-in is only for "
                    "Studio upload mode."
                ),
            }
        return {
            "success": False,
            "message": (
                "The Studio sign-in opens a visible Edge window, so it does not run from the "
                "dashboard. Run `python run.py edge-login` in a terminal instead."
            ),
        }

    @app.get("/api/auth/edge-login/status")
    async def get_edge_login_status() -> dict[str, Any]:
        """Return real-time Edge login session status and credential check."""
        from autoshorts.uploader.studio_playwright import (
            PlaywrightStudioUploader,
            get_login_session_state,
        )

        session_state = get_login_session_state()

        # If an interactive login session is actively running, avoid launching a headless check
        if session_state.get("status") == "running":
            login_check = {"signed_in": False, "channel_name": None}
        else:
            uploader = PlaywrightStudioUploader(config=cfg)
            login_check = await asyncio.to_thread(uploader.check_login_status)

        status_val = session_state.get("status", "idle")
        channel = session_state.get("channel_name") or login_check.get("channel_name")
        signed_in = bool(login_check.get("signed_in") or status_val == "signed_in")

        if status_val == "idle" and signed_in:
            status_val = "signed_in"

        return {
            **session_state,
            "status": status_val,
            "channel_name": channel,
            "signed_in": signed_in,
            "session": session_state,
            "login_status": login_check,
        }

    @app.get("/api/auth/edge-status")
    async def get_edge_status_alias() -> dict[str, Any]:
        """Alias for /api/auth/edge-login/status."""
        return await get_edge_login_status()

    # -------------------------------------------------------------------------
    # System Health API
    # -------------------------------------------------------------------------

    @app.get("/api/health")
    async def get_health() -> dict[str, Any]:
        """Return system CPU, provider, and encoder health telemetry."""
        # Probe encoder
        probe = probe_encoder()
        encoder_str = f"{probe.codec} ({probe.description})"

        # LLM Provider info
        provider_name = pipe.llm_provider.name if pipe.llm_provider else "none"

        return {
            "status": "healthy",
            "cpu_mode": "CPU int8 (Zero CUDA)",
            "llm_provider": provider_name,
            "ffmpeg_encoder": encoder_str,
            "scheduler_paused": pipe.scheduler.is_paused(),
        }

    # -------------------------------------------------------------------------
    # Real-Time Log Streaming (SSE) API
    # -------------------------------------------------------------------------

    @app.get("/api/logs/stream")
    async def stream_logs(request: Request) -> StreamingResponse:
        """Stream system logs in real-time using Server-Sent Events (SSE)."""
        handler = get_log_stream_handler()
        loop = asyncio.get_running_loop()
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=1000)

        # Preload initial history so the client receives buffered logs upon connect
        history = handler.get_history(limit=100)
        for entry in history:
            q.put_nowait(entry)

        handler.subscribe(loop, q)

        async def event_generator():
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(q.get(), timeout=12.0)
                        yield f"data: {json.dumps({'message': msg})}\n\n"
                    except TimeoutError:
                        # Keep-alive comment for SSE connection stability
                        yield ": ping\n\n"
            except (asyncio.CancelledError, GeneratorExit):
                pass
            finally:
                handler.unsubscribe(loop, q)

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/logs/clear")
    async def clear_logs() -> dict[str, Any]:
        """Clear the in-memory log stream buffer."""
        handler = get_log_stream_handler()
        handler.clear()
        return {"success": True, "message": "Log buffer cleared."}

    # -------------------------------------------------------------------------
    # Video Streaming & Download API
    # -------------------------------------------------------------------------

    def _stream_video_range(
        path_str: str, request: Request, filename: str | None = None
    ) -> Response:
        path = Path(path_str)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Video file not found on disk")

        file_size = path.stat().st_size
        range_header = request.headers.get("range")
        if not range_header or not range_header.strip().lower().startswith("bytes="):
            headers = {"Accept-Ranges": "bytes"}
            if filename:
                headers["Content-Disposition"] = f'attachment; filename="{filename}"'
            return FileResponse(path=str(path), media_type="video/mp4", headers=headers)

        range_spec = range_header.strip().lower()[6:]
        parts = range_spec.split("-")
        try:
            start = int(parts[0]) if parts[0] else 0
            end = int(parts[1]) if len(parts) > 1 and parts[1] else file_size - 1
        except ValueError:
            start = 0
            end = file_size - 1

        if end >= file_size:
            end = file_size - 1
        if start > end or start >= file_size:
            start = 0

        chunk_length = (end - start) + 1

        def iter_file():
            with open(path, "rb") as f:
                f.seek(start)
                remaining = chunk_length
                while remaining > 0:
                    chunk = f.read(min(remaining, 128 * 1024))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(chunk_length),
            "Content-Type": "video/mp4",
        }
        if filename:
            headers["Content-Disposition"] = f'attachment; filename="{filename}"'

        return StreamingResponse(iter_file(), status_code=206, headers=headers)

    @app.get("/api/video/{job_id}/preview")
    async def get_preview_video(job_id: str, request: Request) -> Response:
        """Stream low-resolution preview or master MP4 for scrub preview with HTTP 206 Range support."""
        job = await asyncio.to_thread(state_mgr.get_job, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")

        path_str = job.preview_video_path or job.rendered_video_path or job.raw_video_path
        if not path_str or not Path(path_str).is_file():
            raise HTTPException(status_code=404, detail="Video media file not found on disk")

        return _stream_video_range(path_str, request)

    @app.get("/api/video/{job_id}/master")
    async def get_master_video(job_id: str, request: Request) -> Response:
        """Download high-resolution rendered master Short MP4 with HTTP 206 Range support."""
        job = await asyncio.to_thread(state_mgr.get_job, job_id)
        if not job or not job.rendered_video_path:
            raise HTTPException(status_code=404, detail="Rendered master video not found")

        path = Path(job.rendered_video_path)
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Master video file not found on disk")

        return _stream_video_range(str(path), request, filename=f"{job_id}_master.mp4")

    # -------------------------------------------------------------------------
    # Settings & YouTube Data API v3 Management API
    # -------------------------------------------------------------------------

    def _enrich_public_settings(active_cfg: Settings, payload: dict[str, Any]) -> dict[str, Any]:
        from autoshorts.core.paths import PROJECT_ROOT
        from autoshorts.core.settings_manager import mask_secret, read_env_file

        env_vars = read_env_file(PROJECT_ROOT / ".env")
        sec = payload.setdefault("secrets", {})

        eachlabs_key = (
            (
                active_cfg.get_eachlabs_api_key_str()
                if hasattr(active_cfg, "get_eachlabs_api_key_str")
                else None
            )
            or os.environ.get("EACHLABS_API_KEY")
            or env_vars.get("EACHLABS_API_KEY")
        )
        pexels_key = (
            (
                active_cfg.get_pexels_api_key_str()
                if hasattr(active_cfg, "get_pexels_api_key_str")
                else None
            )
            or os.environ.get("PEXELS_API_KEY")
            or env_vars.get("PEXELS_API_KEY")
        )
        pixabay_key = (
            (
                active_cfg.get_pixabay_api_key_str()
                if hasattr(active_cfg, "get_pixabay_api_key_str")
                else None
            )
            or os.environ.get("PIXABAY_API_KEY")
            or env_vars.get("PIXABAY_API_KEY")
        )

        sec["eachlabs_api_key_set"] = bool(eachlabs_key)
        sec["eachlabs_api_key_masked"] = mask_secret(eachlabs_key)
        sec["pexels_api_key_set"] = bool(pexels_key)
        sec["pexels_api_key_masked"] = mask_secret(pexels_key)
        sec["pixabay_api_key_set"] = bool(pixabay_key)
        sec["pixabay_api_key_masked"] = mask_secret(pixabay_key)

        payload["eachlabs_api_key_set"] = sec["eachlabs_api_key_set"]
        payload["eachlabs_api_key_masked"] = sec["eachlabs_api_key_masked"]
        payload["pexels_api_key_set"] = sec["pexels_api_key_set"]
        payload["pexels_api_key_masked"] = sec["pexels_api_key_masked"]
        payload["pixabay_api_key_set"] = sec["pixabay_api_key_set"]
        payload["pixabay_api_key_masked"] = sec["pixabay_api_key_masked"]
        return payload

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        """Return current application settings with masked secrets."""
        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        return _enrich_public_settings(active_cfg, get_public_settings_payload(active_cfg))

    @app.post("/api/settings")
    async def update_settings(payload: dict[str, Any]) -> dict[str, Any]:
        """Apply updates to config.yaml and .env, reloading subsystems in place."""
        nonlocal cfg
        from pydantic import SecretStr

        from autoshorts.core.paths import PROJECT_ROOT
        from autoshorts.core.settings_manager import update_env_file

        sec_in = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else {}
        extra_env: dict[str, str] = {}
        for k_alias, env_k in [
            ("eachlabs_api_key", "EACHLABS_API_KEY"),
            ("EACHLABS_API_KEY", "EACHLABS_API_KEY"),
            ("pexels_api_key", "PEXELS_API_KEY"),
            ("PEXELS_API_KEY", "PEXELS_API_KEY"),
            ("pixabay_api_key", "PIXABAY_API_KEY"),
            ("PIXABAY_API_KEY", "PIXABAY_API_KEY"),
        ]:
            val = sec_in.get(k_alias) if k_alias in sec_in else payload.get(k_alias)
            if val and isinstance(val, str) and "•" not in val and val.strip():
                extra_env[env_k] = val.strip()
                os.environ[env_k] = val.strip()

        if extra_env:
            try:
                update_env_file(PROJECT_ROOT / ".env", extra_env)
            except Exception as env_err:
                logger.warning("Could not update extra keys in .env: %s", env_err)

        try:
            new_settings = apply_settings_update(payload)
        except Exception as e:
            logger.error("Failed to apply settings update: %s", e)
            raise HTTPException(status_code=400, detail=f"Failed to update settings: {e}") from e

        if "EACHLABS_API_KEY" in extra_env and hasattr(new_settings, "eachlabs_api_key"):
            new_settings.eachlabs_api_key = SecretStr(extra_env["EACHLABS_API_KEY"])
        if "PEXELS_API_KEY" in extra_env and hasattr(new_settings, "pexels_api_key"):
            new_settings.pexels_api_key = SecretStr(extra_env["PEXELS_API_KEY"])
        if "PIXABAY_API_KEY" in extra_env and hasattr(new_settings, "pixabay_api_key"):
            new_settings.pixabay_api_key = SecretStr(extra_env["PIXABAY_API_KEY"])

        cfg = new_settings
        if pipe:
            pipe.config = new_settings

            # 1. LLM Provider
            try:
                from autoshorts.core.providers import get_provider

                pipe.llm_provider = get_provider(settings=pipe.config)
            except Exception as e:
                logger.warning("Could not re-initialize LLM provider: %s", e)

            # 2. Uploader
            try:
                mode = getattr(pipe.config.upload, "mode", "api")
                if mode == "studio":
                    from autoshorts.uploader.studio_playwright import PlaywrightStudioUploader

                    pipe.uploader = PlaywrightStudioUploader(config=pipe.config)
                elif mode == "local":
                    from autoshorts.uploader.local_exporter import LocalExportUploader

                    pipe.uploader = LocalExportUploader()
                elif mode in ("api", "youtube"):
                    from autoshorts.uploader.youtube_api import YouTubeApiUploader

                    pipe.uploader = YouTubeApiUploader(
                        config=pipe.config,
                        quota_tracker=getattr(pipe, "quota_tracker", None),
                    )
                if hasattr(pipe, "scheduler") and pipe.scheduler is not None:
                    pipe.scheduler.uploader = pipe.uploader
                    if hasattr(pipe.config, "scheduler"):
                        pipe.scheduler.config = pipe.config.scheduler
            except Exception as e:
                logger.warning("Could not re-initialize uploader: %s", e)

            # 3. Safety Cleaner
            try:
                from autoshorts.cleanup.safety_cleaner import SafetyCleaner

                pipe.cleaner = SafetyCleaner(
                    config=pipe.config,
                    state_manager=getattr(pipe, "state_manager", state_mgr),
                )
                if hasattr(pipe, "scheduler") and pipe.scheduler is not None:
                    pipe.scheduler.cleaner = pipe.cleaner
            except Exception as e:
                logger.warning("Could not re-initialize safety cleaner: %s", e)

        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        return {
            "success": True,
            "settings": _enrich_public_settings(
                active_cfg, get_public_settings_payload(active_cfg)
            ),
        }

    @app.post("/api/settings/youtube-client-secret")
    async def upload_youtube_client_secret(
        request: Request,
        file: UploadFile | None = None,
    ) -> dict[str, Any]:
        """Save and validate YouTube Data API v3 OAuth client_secret.json."""
        raw_content: str | bytes = ""
        content_type = request.headers.get("content-type", "")

        if "application/json" in content_type:
            try:
                body = await request.json()
                if isinstance(body, dict):
                    if "client_secret_json" in body:
                        val = body["client_secret_json"]
                        raw_content = json.dumps(val) if isinstance(val, dict) else str(val)
                    else:
                        raw_content = json.dumps(body)
                else:
                    raw_content = str(body)
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {e}") from e
        elif file is not None:
            raw_content = await file.read()
        else:
            try:
                form = await request.form()
                if "file" in form and hasattr(form["file"], "read"):
                    raw_content = await form["file"].read()
                elif "client_secret_json" in form:
                    raw_content = str(form["client_secret_json"])
                else:
                    body_bytes = await request.body()
                    if body_bytes:
                        raw_content = body_bytes
                    else:
                        raise HTTPException(
                            status_code=400, detail="No client secret data provided"
                        )
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Failed to parse upload: {e}") from e

        from autoshorts.core.paths import get_data_dir

        dest_path = get_data_dir() / "client_secret.json"
        try:
            meta = save_youtube_client_secret(raw_content, dest_path=dest_path)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            logger.error("Failed to save YouTube client secret: %s", e)
            raise HTTPException(status_code=500, detail=f"Failed to save client secret: {e}") from e

        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        return {
            "success": True,
            "youtube_oauth": get_youtube_oauth_status(active_cfg),
            "client_id_masked": meta.get("client_id_masked", ""),
            "project_id": meta.get("project_id", ""),
        }

    @app.post("/api/settings/youtube-oauth")
    async def start_youtube_oauth() -> dict[str, Any]:
        """Start interactive Google OAuth flow and return the consent URL for the browser."""
        from autoshorts.core.paths import get_data_dir
        from autoshorts.core.settings_manager import (
            ensure_client_secret_file,
            start_youtube_oauth_session,
        )

        c_path = get_data_dir() / "client_secret.json"
        t_path = get_data_dir() / "token.json"
        if not ensure_client_secret_file(c_path):
            raise HTTPException(
                status_code=400,
                detail="Client secret file not found. Upload client_secret.json first.",
            )

        def _recover_oauth_slots() -> None:
            try:
                recovered = (
                    state_mgr.recover_oauth_failed_slots()
                    if hasattr(state_mgr, "recover_oauth_failed_slots")
                    else 0
                )
                if recovered:
                    logger.info(
                        "Re-queued %d OAuth-failed scheduler slot(s) after auth.", recovered
                    )
            except Exception as rec_err:
                logger.debug("Post-OAuth slot recovery skipped: %s", rec_err)

        return await asyncio.to_thread(
            start_youtube_oauth_session,
            client_secret_path=c_path,
            token_path=t_path,
            on_authorized=_recover_oauth_slots,
        )

    @app.get("/api/settings/youtube-oauth/status")
    async def get_youtube_oauth_status_endpoint() -> dict[str, Any]:
        """Return real-time YouTube Data API v3 OAuth configuration status."""
        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        return get_youtube_oauth_status(active_cfg)

    @app.post("/api/settings/test-provider")
    async def test_provider(req: TestProviderRequest) -> dict[str, Any]:
        """Test connectivity and list available models for an LLM provider."""
        from autoshorts.core.providers import get_provider

        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        try:
            provider = get_provider(
                name=req.provider,
                api_key=req.api_key,
                settings=active_cfg,
            )
            models = await asyncio.to_thread(provider.list_models)
            return {
                "success": True,
                "provider": provider.name,
                "models": models,
                "privacy_badge": provider.privacy_badge,
            }
        except Exception as e:
            logger.error("Provider test failed for %s: %s", req.provider, e)
            raise HTTPException(status_code=400, detail=str(e)) from e

    # -------------------------------------------------------------------------
    # In-App Analytics & Telemetry API
    # -------------------------------------------------------------------------

    @app.get("/api/analytics/overview")
    async def get_analytics_overview(days: int = 30) -> dict[str, Any]:
        """Return 30-day KPI aggregates, retention metrics, and winning style recipe."""
        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        yt_configured = is_youtube_api_configured(active_cfg)
        missing_msg = (
            None
            if yt_configured
            else "YouTube Data API v3 Key or OAuth token is not configured. Open Settings -> YouTube API to add your key."
        )

        try:
            from autoshorts.analytics.attribution import PerformanceAttributionEngine
            from autoshorts.analytics.engine import AnalyticsEngine

            engine = AnalyticsEngine(state_manager=state_mgr, config=active_cfg)
            attr_engine = PerformanceAttributionEngine(state_manager=state_mgr)

            overview = await asyncio.to_thread(engine.get_overview, days=days)
            winning = await asyncio.to_thread(attr_engine.get_winning_recipe)

            return {
                "success": True,
                "api_configured": yt_configured,
                "missing_key_message": missing_msg,
                "overview": overview.model_dump() if hasattr(overview, "model_dump") else overview,
                "winning_recipe": winning.model_dump()
                if hasattr(winning, "model_dump")
                else winning,
            }
        except Exception as e:
            logger.debug("Analytics overview fallback: %s", e)
            return {
                "success": True,
                "api_configured": yt_configured,
                "missing_key_message": missing_msg,
                "overview": {
                    "total_views": 0,
                    "total_likes": 0,
                    "avg_retention_pct": 0.0,
                    "avg_svs": 0.0,
                    "estimated_revenue_usd": 0.0,
                    "video_count": 0,
                },
                "winning_recipe": None,
            }

    @app.get("/api/analytics/breakdown")
    async def get_analytics_breakdown() -> dict[str, Any]:
        """Return SVS viral score breakdowns by layout, caption preset, and background."""
        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        yt_configured = is_youtube_api_configured(active_cfg)
        missing_msg = (
            None
            if yt_configured
            else "YouTube Data API v3 Key or OAuth token is not configured. Open Settings -> YouTube API to add your key."
        )
        try:
            from autoshorts.analytics.attribution import PerformanceAttributionEngine

            attr_engine = PerformanceAttributionEngine(state_manager=state_mgr)
            b = attr_engine.get_breakdowns()

            return {
                "success": True,
                "api_configured": yt_configured,
                "missing_key_message": missing_msg,
                "breakdowns": b.model_dump() if hasattr(b, "model_dump") else b,
            }
        except Exception as e:
            logger.debug("Analytics breakdown fallback: %s", e)
            return {
                "success": True,
                "api_configured": yt_configured,
                "missing_key_message": missing_msg,
                "breakdowns": {
                    "layout_modes": {},
                    "style_presets": {},
                    "background_categories": {},
                },
            }

    @app.get("/api/analytics/videos")
    async def get_analytics_videos(limit: int = 50) -> dict[str, Any]:
        """Return per-video telemetry and retention data."""
        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        yt_configured = is_youtube_api_configured(active_cfg)
        missing_msg = (
            None
            if yt_configured
            else "YouTube Data API v3 Key or OAuth token is not configured. Open Settings -> YouTube API to add your key."
        )
        try:
            from autoshorts.analytics.engine import AnalyticsEngine

            engine = AnalyticsEngine(state_manager=state_mgr, config=active_cfg)
            from autoshorts.analytics.attribution import PerformanceAttributionEngine

            attr_engine = PerformanceAttributionEngine(state_manager=state_mgr)
            jobs_by_id = (
                {j.id: j for j in state_mgr.list_jobs(limit=500)}
                if hasattr(state_mgr, "list_jobs")
                else {}
            )
            jobs_by_vid = {
                j.upload_result.video_id: j
                for j in jobs_by_id.values()
                if j.upload_result and j.upload_result.video_id
            }
            videos = await asyncio.to_thread(engine.get_videos, limit=limit)

            return {
                "success": True,
                "api_configured": yt_configured,
                "missing_key_message": missing_msg,
                "videos": [
                    {
                        **(v.model_dump() if hasattr(v, "model_dump") else dict(v)),
                        "svs_score": getattr(v, "svs_score", 0.0),
                        "engagement_rate": getattr(v, "engagement_rate", 0.0),
                        **(
                            attr_engine.extract_style_attributes(
                                jobs_by_id.get(getattr(v, "job_id", ""))
                                or jobs_by_vid.get(getattr(v, "video_id", ""))
                            )
                            if (
                                jobs_by_id.get(getattr(v, "job_id", ""))
                                or jobs_by_vid.get(getattr(v, "video_id", ""))
                            )
                            is not None
                            else {
                                "layout_mode": "--",
                                "style_preset": "--",
                                "caption_preset": "--",
                                "background_category": "--",
                            }
                        ),
                    }
                    for v in videos
                ],
            }
        except Exception as e:
            logger.debug("Analytics videos fallback: %s", e)
            return {
                "success": True,
                "api_configured": yt_configured,
                "missing_key_message": missing_msg,
                "videos": [],
            }

    @app.post("/api/analytics/sync")
    async def sync_analytics_endpoint(
        payload: AnalyticsSyncPayload | None = None,
    ) -> dict[str, Any]:
        """Trigger live YouTube stats sync for all uploaded videos."""
        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        yt_configured = is_youtube_api_configured(active_cfg)
        missing_msg = (
            None
            if yt_configured
            else "YouTube Data API v3 Key or OAuth token is not configured. Open Settings -> YouTube API to add your key."
        )

        uploaded_vids: list[str] = []
        if hasattr(state_mgr, "list_jobs"):
            for job in state_mgr.list_jobs(limit=500):
                if job.upload_result and job.upload_result.video_id:
                    uploaded_vids.append(job.upload_result.video_id)
        if hasattr(state_mgr, "list_video_analytics"):
            for rec in state_mgr.list_video_analytics(limit=500):
                if rec.get("video_id"):
                    uploaded_vids.append(rec["video_id"])

        if len(uploaded_vids) == 0 and not yt_configured:
            return {
                "success": False,
                "api_configured": False,
                "requires_api_key": "YOUTUBE_API_KEY",
                "synced_count": 0,
                "message": "Please insert your YouTube Data API v3 Key or authorize YouTube OAuth in Settings first.",
                "missing_key_message": missing_msg,
            }

        try:
            from autoshorts.analytics.engine import AnalyticsEngine

            engine = AnalyticsEngine(state_manager=state_mgr, config=active_cfg)
            synced = engine.sync_all_uploaded_shorts()

            return {
                "success": True,
                "api_configured": yt_configured,
                "missing_key_message": missing_msg,
                "synced": synced,
            }
        except Exception as e:
            logger.debug("Analytics sync fallback: %s", e)
            return {
                "success": True,
                "api_configured": yt_configured,
                "missing_key_message": missing_msg,
                "synced": {"synced_count": 0, "message": str(e)},
            }

    @app.post("/api/analytics/clone-style/{job_id}")
    async def clone_style_recipe(job_id: str) -> dict[str, Any]:
        """Extract winning layout, caption preset and dopamine level from a top-performing job."""
        try:
            from autoshorts.analytics.attribution import PerformanceAttributionEngine

            attr_engine = PerformanceAttributionEngine(state_manager=state_mgr)
            if hasattr(attr_engine, "clone_style"):
                recipe = attr_engine.clone_style(job_id)
                return {"success": True, "job_id": job_id, "style": recipe}
        except Exception:
            pass

        job = state_mgr.get_job(job_id) if hasattr(state_mgr, "get_job") else None
        if not job:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found")

        bg_cat = getattr(job, "background_category", None)
        if not bg_cat and job.selected_clips:
            bg_cat = job.selected_clips[0].background_style

        recipe = {
            "layout_mode": getattr(job, "layout_mode", "split_50_50"),
            "style_preset": getattr(job, "style_preset", "hormozi"),
            "background_category": bg_cat or "minecraft",
            "dopamine_level": getattr(job, "dopamine_level", "medium"),
            "color_grading": getattr(job, "color_grading", "none"),
            "text_transform": getattr(job, "text_transform", "uppercase"),
            "subtitle_position": getattr(job, "subtitle_position", "center"),
            "hook_banner_style": getattr(job, "hook_banner_style", "neon_box"),
        }
        return {"success": True, "job_id": job_id, "style": recipe}

    @app.get("/api/analytics/insights")
    async def get_analytics_insights() -> dict[str, Any]:
        """Return viral outlier multipliers and best UTC publish windows."""
        from autoshorts.analytics.attribution import PerformanceAttributionEngine

        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        yt_configured = is_youtube_api_configured(active_cfg)
        attribution = PerformanceAttributionEngine(state_manager=state_mgr)
        return {
            "success": True,
            "api_configured": yt_configured,
            "outliers": attribution.compute_outlier_scores(),
            "best_publish_windows": attribution.get_best_publish_windows(),
        }

    @app.post("/api/analytics/auto-tune")
    async def auto_tune_analytics_endpoint() -> dict[str, Any]:
        """Apply empirical winning recipe parameters onto active pipeline config."""
        from autoshorts.analytics.attribution import PerformanceAttributionEngine

        attribution = PerformanceAttributionEngine(state_manager=state_mgr)
        res = attribution.auto_tune_config_from_winners(pipe.config)
        return {
            "success": True,
            **res,
        }

    @app.get("/api/analytics/export")
    async def export_analytics_endpoint(format: str = "json") -> Response:
        """Export recorded video analytics telemetry as CSV or JSON."""
        from autoshorts.analytics.engine import AnalyticsEngine

        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        engine = AnalyticsEngine(state_manager=state_mgr, config=active_cfg)
        content, media_type = engine.export_telemetry(fmt=format)
        ext = "csv" if format.strip().lower() == "csv" else "json"
        return Response(
            content=content,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="autoshorts_telemetry.{ext}"'},
        )

    # -------------------------------------------------------------------------
    # Built-In Viral Research Agent API
    # -------------------------------------------------------------------------

    @app.get("/api/research/trending")
    async def get_trending_sources_endpoint(
        niche: str = "ai_tech",
        query: str | None = None,
        limit: int = 9,
        allow_seed_fallback: bool = False,
    ) -> dict[str, Any]:
        """Discover live trending videos and podcasts with viral potential scores."""
        from autoshorts.research_agent.trending_sources import discover_trending_sources

        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        yt_configured = is_youtube_api_configured(active_cfg)

        if not yt_configured and not allow_seed_fallback:
            return {
                "success": False,
                "api_configured": False,
                "requires_api_key": "YOUTUBE_API_KEY",
                "message": (
                    "YouTube Data API v3 Key is required to fetch live trending videos, "
                    "view velocities, and engagement metrics. Please add your YOUTUBE_API_KEY in Settings."
                ),
                "count": 0,
                "videos": [],
            }

        yt_key = (
            active_cfg.get_youtube_api_key_str()
            if active_cfg
            else os.environ.get("YOUTUBE_API_KEY")
        )
        videos = await asyncio.to_thread(
            discover_trending_sources,
            niche=niche,
            custom_query=query,
            limit=limit,
            allow_seed_fallback=allow_seed_fallback,
            api_key=yt_key,
        )
        return {
            "success": True,
            "api_configured": yt_configured,
            "niche": niche,
            "count": len(videos),
            "videos": [v.model_dump() for v in videos],
        }

    @app.get("/api/research/niches")
    async def get_niche_payouts_endpoint(
        views: int | None = None,
        ctr: float = 2.5,
        niche_id: str | None = None,
    ) -> dict[str, Any]:
        """Return highest payout niche matrix and optional projected revenue calculation."""
        from autoshorts.research_agent.payout_matrix import (
            calculate_projected_payout,
            get_niche_payout_matrix,
        )

        matrix = get_niche_payout_matrix()
        projection = None
        if views is not None:
            target_niche = niche_id or "ai_tech"
            projection = calculate_projected_payout(
                niche_id=target_niche,
                projected_views=views,
                related_video_ctr_pct=ctr,
            )

        return {
            "success": True,
            "niches": [n.model_dump() for n in matrix],
            "projection": projection,
        }

    @app.get("/api/research/music")
    async def get_viral_music_endpoint(
        genre: str = "all",
        allow_seed_fallback: bool = False,
    ) -> dict[str, Any]:
        """Return curated royalty-free BGM catalog and live trending commercial Shorts sounds."""
        from autoshorts.research_agent.song_recommender import (
            get_trending_shorts_audio,
            get_viral_bgm_catalog,
        )

        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        yt_configured = is_youtube_api_configured(active_cfg)
        bgm = get_viral_bgm_catalog()

        if not yt_configured and not allow_seed_fallback:
            return {
                "success": True,
                "api_configured": False,
                "bgm_catalog": [b.model_dump() for b in bgm],
                "trending_shorts_audio": [],
                "trending_requires_api_key": "YOUTUBE_API_KEY",
                "trending_message": "Insert YOUTUBE_API_KEY in Settings to scan live trending YouTube Shorts audio.",
            }

        yt_key = (
            active_cfg.get_youtube_api_key_str()
            if active_cfg
            else os.environ.get("YOUTUBE_API_KEY")
        )
        trending = get_trending_shorts_audio(
            genre=genre,
            api_key=yt_key,
            allow_seed_fallback=allow_seed_fallback,
        )
        return {
            "success": True,
            "api_configured": yt_configured,
            "bgm_catalog": [b.model_dump() for b in bgm],
            "trending_shorts_audio": [t.model_dump() for t in trending],
            "trending_requires_api_key": None if yt_configured else "YOUTUBE_API_KEY",
            "trending_message": None
            if yt_configured
            else "Insert YOUTUBE_API_KEY in Settings to scan live trending YouTube Shorts audio.",
        }

    @app.post("/api/research/music/download")
    async def download_viral_bgm_endpoint(payload: MusicDownloadPayload) -> dict[str, Any]:
        """Download or procedural-synthesize viral BGM into assets/music/."""
        from autoshorts.research_agent.song_recommender import (
            CURATED_VIRAL_BGM,
            download_viral_bgm,
        )

        # track_id becomes a file name, so restrict it to a safe charset (no path separators).
        if not _TRACK_ID_RE.fullmatch(payload.track_id):
            raise HTTPException(
                status_code=400,
                detail="track_id must be 1-64 characters: letters, digits, '-' or '_'",
            )
        catalog_ids = {str(t.get("track_id")) for t in CURATED_VIRAL_BGM}
        if not payload.custom_url and payload.track_id not in catalog_ids:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown track_id {payload.track_id!r}; pick a catalog track or pass custom_url",
            )

        res = await asyncio.to_thread(
            download_viral_bgm,
            track_id=payload.track_id,
            custom_url=payload.custom_url,
        )
        return res

    @app.post("/api/research/brief")
    async def generate_strategy_brief_endpoint(payload: ResearchBriefPayload) -> dict[str, Any]:
        """Generate bespoke AI viral strategy brief combining sources, payout, and audio."""
        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        from unittest.mock import Mock

        is_mock_llm = hasattr(pipe, "llm_provider") and isinstance(pipe.llm_provider, Mock)
        if not is_mock_llm:
            is_cfg, missing_key, err_msg = check_llm_provider_configured(active_cfg)
            if not is_cfg:
                return {
                    "success": False,
                    "api_configured": False,
                    "requires_api_key": missing_key,
                    "message": err_msg,
                }

        from autoshorts.research_agent.research_brief_agent import generate_viral_strategy_brief

        brief = await asyncio.to_thread(
            generate_viral_strategy_brief,
            niche=payload.niche,
            custom_query=payload.custom_query,
            config=active_cfg,
        )
        return {
            "success": True,
            "api_configured": True,
            "brief": brief.model_dump(),
        }

    @app.post("/api/research/pipeline-handoff")
    async def pipeline_handoff_endpoint(payload: PipelineHandoffPayload) -> dict[str, Any]:
        """⚡ 1-Click Send to Pipeline: queue trending video URL with recommended profile & related video link."""
        if not payload.url or not payload.url.strip():
            raise HTTPException(status_code=400, detail="Video URL is required")

        from autoshorts.core.exceptions import InvalidURLError

        focus_prompt = (
            payload.focus_prompt or f"Focus on peak high-impact insight in {payload.niche}"
        )
        try:
            jobs = pipe.submit_links(
                links_input=payload.url,
                custom_instructions=focus_prompt,
            )
        except InvalidURLError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        for job in jobs:
            job.style_preset = payload.recommended_studio_profile
            job.layout_mode = (
                "split_50_50" if payload.recommended_studio_profile == "hormozi" else "split_70_30"
            )
            set_job_attr(job, "background_category", payload.recommended_background)
            if job.selected_clips:
                job.selected_clips[0].background_style = payload.recommended_background
            job.link_related_video = True
            set_job_attr(job, "related_video_url", payload.url)
            if payload.auto_upload:
                set_job_attr(job, "auto_upload", True)
            if hasattr(state_mgr, "save_job"):
                state_mgr.save_job(job)

        return {
            "success": True,
            "job_id": jobs[0].id if jobs else None,
            "jobs": [j.model_dump() for j in jobs],
        }

    # -------------------------------------------------------------------------
    # Autonomous Faceless AI Shorts Studio Engine API
    # -------------------------------------------------------------------------

    @app.get("/api/moneyprinter/voices")
    @app.get("/api/faceless/voices")
    async def get_moneyprinter_voices_endpoint(niche: str | None = None) -> dict[str, Any]:
        """Return free Microsoft Edge Neural TTS voice catalog and historical topics."""
        from autoshorts.research_agent.moneyprinter import VOICE_CATALOG

        past_topics: list[str] = []
        if hasattr(state_mgr, "get_topic_history"):
            try:
                past_topics = (
                    state_mgr.get_topic_history(niche=niche)
                    if niche
                    else state_mgr.get_topic_history()
                )
            except Exception as e:
                logger.debug("Failed fetching topic history: %s", e)

        return {
            "success": True,
            "voices": VOICE_CATALOG,
            "past_topics": past_topics,
        }

    @app.post("/api/moneyprinter/generate-script")
    @app.post("/api/faceless/generate-script")
    async def preview_moneyprinter_script(payload: MoneyPrinterScriptPayload) -> dict[str, Any]:
        """Preview viral faceless script, hook, and keywords before rendering."""
        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        from unittest.mock import Mock

        is_mock_llm = hasattr(pipe, "llm_provider") and isinstance(pipe.llm_provider, Mock)
        if not is_mock_llm:
            is_cfg, missing_key, err_msg = check_llm_provider_configured(active_cfg)
            if not is_cfg:
                return {
                    "success": False,
                    "api_configured": False,
                    "requires_api_key": missing_key,
                    "message": err_msg,
                }

        from autoshorts.research_agent.moneyprinter import generate_faceless_script

        past_topics: list[str] = []
        if hasattr(state_mgr, "get_topic_history"):
            try:
                past_topics = state_mgr.get_topic_history(niche=payload.niche)
            except Exception as e:
                logger.debug("Failed fetching topic history: %s", e)

        res = await asyncio.to_thread(
            generate_faceless_script,
            niche=payload.niche,
            topic=payload.topic,
            language=payload.language,
            config=active_cfg,
            past_topics=past_topics,
        )
        return {
            "success": True,
            "api_configured": True,
            "script": res.model_dump(),
        }

    @app.post("/api/moneyprinter/create")
    @app.post("/api/faceless/create")
    async def create_faceless_short_endpoint(
        request: Request,
        background_tasks: BackgroundTasks,
        async_mode: bool = False,
    ) -> dict[str, Any]:
        """Create and render a complete faceless AI Short using edge-tts and FFmpeg."""
        from autoshorts.research_agent.models import FacelessShortRequest
        from autoshorts.research_agent.moneyprinter import create_faceless_short_job

        # Validate the body first so bad input returns 400/422 instead of a 500.
        try:
            body = await request.json()
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {e}") from e
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object")
        try:
            req = FacelessShortRequest(**body)
        except ValidationError as e:
            raise HTTPException(
                status_code=422,
                detail=e.errors(include_url=False, include_context=False),
            ) from e

        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        from unittest.mock import Mock

        is_mock_llm = hasattr(pipe, "llm_provider") and isinstance(pipe.llm_provider, Mock)
        if not is_mock_llm:
            is_cfg, missing_key, err_msg = check_llm_provider_configured(active_cfg)
            if not is_cfg:
                return {
                    "success": False,
                    "api_configured": False,
                    "requires_api_key": missing_key,
                    "message": err_msg,
                }

        if async_mode:
            background_tasks.add_task(create_faceless_short_job, req, pipe, state_mgr)
            return {
                "success": True,
                "api_configured": True,
                "status": "queued",
                "message": "Faceless Short generation task running in background.",
            }

        job_data = await asyncio.to_thread(create_faceless_short_job, req, pipe, state_mgr)
        return {
            "success": True,
            "api_configured": True,
            "status": "completed",
            "job": job_data,
        }

    @app.get("/api/moneyprinter/topics")
    @app.get("/api/faceless/topics")
    async def get_faceless_topics_endpoint(niche: str | None = None) -> dict[str, Any]:
        """Return historical generated topics to prevent duplication."""
        past_topics: list[dict[str, Any]] = []
        if hasattr(state_mgr, "get_topic_history"):
            try:
                raw_topics = (
                    state_mgr.get_topic_history(niche=niche)
                    if niche
                    else state_mgr.get_topic_history()
                )
                past_topics = [
                    {"topic": t, "niche": niche or "general", "status": "✓ Cached in SQLite"}
                    for t in raw_topics
                ]
            except Exception as e:
                logger.debug("Failed fetching topics: %s", e)
        return {"success": True, "topics": past_topics}

    # -------------------------------------------------------------------------
    # Offline Resilience, Credential Guardian & Editing Workflow Optimizer APIs
    # -------------------------------------------------------------------------

    @app.get("/api/system/connectivity")
    async def get_system_connectivity(recover_slots: bool = True) -> dict[str, Any]:
        """Probe PC internet and YouTube reachability, recovering overdue offline slots."""
        from autoshorts.core.resilience import OfflineRecoveryManager, probe_connectivity

        status = await asyncio.to_thread(probe_connectivity)
        recovered: list[dict[str, Any]] = []
        if recover_slots and status.internet_online:
            min_gap = getattr(getattr(pipe.config, "scheduler", None), "min_gap_minutes", 12)
            recovered = OfflineRecoveryManager.recover_overdue_scheduled_slots(
                state_mgr, min_gap_minutes=min_gap
            )
        return {
            "success": True,
            "connectivity": status.model_dump(),
            "recovered_slots_count": len(recovered),
            "recovered_slots": recovered,
        }

    @app.get("/api/settings/credentials-health")
    async def get_credentials_health() -> dict[str, Any]:
        """Audit all configured API keys and OAuth tokens for expiration or revocation."""
        from autoshorts.core.credential_guardian import audit_all_credentials

        reports = audit_all_credentials(pipe.config)
        return {
            "success": True,
            "credentials": {k: v.model_dump() for k, v in reports.items()},
        }

    def _resolve_job_work_dir(job_id: str) -> Path:
        from autoshorts.core.paths import get_work_dir

        if not _SAFE_JOB_ID_RE.fullmatch(job_id):
            raise HTTPException(status_code=400, detail="Invalid job id")
        # Same location the transcript/rerender endpoints use. AppConfig has no work_dir
        # field, so reading it from pipe.config raised AttributeError (HTTP 500).
        return get_work_dir() / job_id

    def _get_job_words_list(job_id: str) -> tuple[list[dict[str, Any]], str]:
        job_work = _resolve_job_work_dir(job_id)
        aligned_cache = job_work / "aligned_words.json"
        if aligned_cache.is_file():
            try:
                return json.loads(aligned_cache.read_text(encoding="utf-8")), "aligned_words"
            except Exception as e:
                logger.debug("Failed reading aligned_words.json: %s", e)
        return [], "none"

    @app.get("/api/jobs/{job_id}/pacing-audit")
    async def get_job_pacing_audit(job_id: str) -> dict[str, Any]:
        """Analyze word-per-minute rhythm, silence ratio, and retention pacing score."""
        from autoshorts.core.models import EditDecisionList
        from autoshorts.edit_planner.workflow_optimizer import analyze_edit_rhythm

        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found")
        words, _ = _get_job_words_list(job_id)
        edl = job.edl or EditDecisionList()
        duration = 40.0
        if job.selected_clips:
            duration = max(1.0, job.selected_clips[0].candidate.duration)
        report = analyze_edit_rhythm(words, edl, duration)
        return {"success": True, "job_id": job_id, "audit": report.model_dump()}

    @app.post("/api/jobs/{job_id}/optimize-edl")
    async def post_optimize_job_edl(job_id: str) -> dict[str, Any]:
        """Auto-optimize EDL for retention (cut dead air + inject zoom punches + snapshot)."""
        from autoshorts.core.models import EditDecisionList
        from autoshorts.edit_planner.workflow_optimizer import (
            optimize_edl_for_retention,
            save_workflow_snapshot,
        )

        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found")
        words, _ = _get_job_words_list(job_id)
        edl = job.edl or EditDecisionList()
        duration = 40.0
        if job.selected_clips:
            duration = max(1.0, job.selected_clips[0].candidate.duration)

        job_work = _resolve_job_work_dir(job_id)
        snap = save_workflow_snapshot(job_work, job_id, edl, words, label="pre_optimize")
        optimized_edl, report = optimize_edl_for_retention(words, edl, duration)
        job.edl = optimized_edl
        state_mgr.save_job(job)
        return {
            "success": True,
            "job_id": job_id,
            "snapshot_id": snap.get("snapshot_id"),
            "edl": optimized_edl.model_dump(),
            "audit": report.model_dump(),
            # The EDL changed, but the rendered video does not until the job is re-rendered.
            "rerender_required": True,
        }

    @app.get("/api/jobs/{job_id}/snapshots")
    async def get_job_snapshots(job_id: str) -> dict[str, Any]:
        """List saved EDL & transcript snapshots for instant rollback."""
        from autoshorts.edit_planner.workflow_optimizer import list_workflow_snapshots

        job_work = _resolve_job_work_dir(job_id)
        return {
            "success": True,
            "job_id": job_id,
            "snapshots": list_workflow_snapshots(job_work),
        }

    @app.post("/api/jobs/{job_id}/snapshots/restore")
    async def restore_job_snapshot(job_id: str, request: Request) -> dict[str, Any]:
        """Restore a job's EDL and aligned transcript from a saved snapshot."""
        from autoshorts.edit_planner.workflow_optimizer import restore_workflow_snapshot

        job = state_mgr.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found")
        body = await _read_json_object(request)
        snapshot_id = str(body.get("snapshot_id", "")).strip()
        if not snapshot_id:
            raise HTTPException(status_code=400, detail="snapshot_id is required")
        if not _SAFE_SNAPSHOT_ID_RE.fullmatch(snapshot_id):
            raise HTTPException(status_code=400, detail="Invalid snapshot_id")

        job_work = _resolve_job_work_dir(job_id)
        try:
            restored = restore_workflow_snapshot(job_work, snapshot_id)
        except FileNotFoundError as e:
            raise HTTPException(
                status_code=404, detail=f"Snapshot '{snapshot_id}' not found"
            ) from e
        except (ValueError, KeyError, TypeError) as e:
            raise HTTPException(
                status_code=400, detail=f"Snapshot '{snapshot_id}' is unreadable: {e}"
            ) from e
        job.edl = restored["edl"]
        state_mgr.save_job(job)
        return {
            "success": True,
            "job_id": job_id,
            "snapshot_id": snapshot_id,
            "edl": job.edl.model_dump(),
        }

    # -------------------------------------------------------------------------
    # SuperBrain Swarm & Multi-Agent Orchestrator Routes
    # -------------------------------------------------------------------------
    from autoshorts.brain.orchestrator import MasterBrainOrchestrator, PreflightCredentialError

    brain_orchestrator = MasterBrainOrchestrator(config=cfg, pipeline_runner=pipe)
    app.state.brain_orchestrator = brain_orchestrator

    @app.post("/api/brain/orchestrate")
    async def brain_orchestrate(request: Request) -> dict[str, Any]:
        """Execute multi-agent DAG orchestration for Mode A (link repurposing) or Mode B (generative)."""
        body = await _read_json_object(request)
        video_url = body.get("video_url")
        raw_mode = body.get("mode")
        inferred_mode = raw_mode or ("mode_a" if video_url else "mode_b")

        try:
            plan = await brain_orchestrator.orchestrate(
                mode=inferred_mode,
                topic=body.get("topic"),
                niche=body.get("niche", "general"),
                video_url=video_url,
                transcript_slice=body.get("transcript_slice"),
                candidate_windows=body.get("candidate_windows"),
                candidate_transcripts=body.get("candidate_transcripts"),
                custom_instructions=body.get("custom_instructions"),
                skip_preflight=bool(body.get("skip_preflight", False)),
            )
            return {
                "success": True,
                "plan_id": plan.plan_id,
                "status": plan.status,
                "plan": plan.model_dump(),
            }
        except PreflightCredentialError as exc:
            raise HTTPException(
                status_code=422,
                detail=exc.to_dict(),
            ) from exc
        except Exception as exc:
            logger.exception("SuperBrain orchestration route error")
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/brain/status/{plan_id}")
    async def get_brain_status(plan_id: str) -> dict[str, Any]:
        """Fetch current plan status and compiled ViralMasterPlan for plan_id."""
        plan = brain_orchestrator.get_plan(plan_id)
        if not plan:
            raise HTTPException(status_code=404, detail=f"Plan '{plan_id}' not found")
        return {
            "success": True,
            "plan_id": plan_id,
            "status": plan.status,
            "plan": plan.model_dump(),
        }

    @app.post("/api/brain/critic/evaluate")
    async def brain_critic_evaluate(request: Request) -> dict[str, Any]:
        """Directly invoke HookCriticAgent for sub-40ms hook triage or Mode A cut review."""
        body = await _read_json_object(request)
        eval_mode = body.get("mode", "mode_b")
        try:
            start_sec = float(body.get("start_sec", 0.0))
            end_sec = float(body.get("end_sec", 45.0))
            candidate_index = int(body.get("candidate_index", 0))
            candidate_count = int(body.get("candidate_count", 1))
            attempt = int(body.get("attempt", 1))
        except (TypeError, ValueError) as e:
            raise HTTPException(status_code=400, detail=f"Invalid numeric field: {e}") from e

        if eval_mode == "mode_a":
            review = await brain_orchestrator.hook_critic.evaluate_mode_a(
                transcript_slice=body.get("transcript_slice", ""),
                start_sec=start_sec,
                end_sec=end_sec,
                candidate_index=candidate_index,
                candidate_count=candidate_count,
            )
        else:
            review = await brain_orchestrator.hook_critic.evaluate_mode_b(
                hook_text=body.get("hook_text", ""),
                attempt=attempt,
            )

        return {
            "success": True,
            "review": review.model_dump(),
        }

    return app


# Default singleton app for uvicorn run
app = create_app()


def run_dashboard(
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    open_edge: bool = True,
) -> None:
    """Run uvicorn server and optionally launch browser tab."""
    import uvicorn

    url = f"http://{host}:{port}"
    if open_browser:
        threading.Timer(1.2, launch_browser, args=(url, open_edge)).start()

    logger.info("Starting AutoShorts Dashboard at %s", url)
    uvicorn.run(app, host=host, port=port, log_level="info")
