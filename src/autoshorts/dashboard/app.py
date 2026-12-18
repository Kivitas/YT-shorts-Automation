"""FastAPI Web Dashboard and REST API for AutoShorts.

Provides real-time job queue monitoring, quota meters, setting controls,
Spark import parsing, and video previews.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from autoshorts import __version__
from autoshorts.core.campaigns import CampaignStore
from autoshorts.core.config import Settings, load_config
from autoshorts.core.state_manager import StateManager
from autoshorts.dashboard._shared import (
    _LOCAL_ORIGIN_PATTERN,
    _SAFE_JOB_ID_RE,
    STATIC_DIR,
    TEMPLATES_DIR,
    LocalOnlyGuardMiddleware,
    launch_browser,
    logger,
    scheduler_worker,
)
from autoshorts.dashboard.routes.analytics import register_analytics
from autoshorts.dashboard.routes.animations import register_animations
from autoshorts.dashboard.routes.batch_publish import register_batch_publish
from autoshorts.dashboard.routes.campaigns import register_campaigns
from autoshorts.dashboard.routes.jobs import register_jobs
from autoshorts.dashboard.routes.longform import register_longform
from autoshorts.dashboard.routes.publishing import register_publishing
from autoshorts.dashboard.routes.research import register_research
from autoshorts.dashboard.routes.scheduler import register_scheduler
from autoshorts.dashboard.routes.settings import register_settings
from autoshorts.dashboard.routes.studio_assist import register_studio_assist
from autoshorts.dashboard.routes.system import register_system
from autoshorts.dashboard.wojak_resources_api import router as wojak_resources_router
from autoshorts.pipeline import ShortsPipeline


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
    campaigns = CampaignStore(state_mgr)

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
                logger.warning(
                    "Failed to initialize SparkInboxWatcher in lifespan: %s", e, exc_info=True
                )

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
                except (asyncio.CancelledError, Exception):  # noqa: S110 - expected on shutdown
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

    @app.get("/help", response_class=HTMLResponse, include_in_schema=False)
    async def help_page(request: Request) -> HTMLResponse:
        if templates is None or not (TEMPLATES_DIR / "help.html").is_file():
            return HTMLResponse("<h1>Help is unavailable.</h1>", status_code=404)
        return templates.TemplateResponse(request=request, name="help.html")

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

    # -------------------------------------------------------------------------
    # SuperBrain Swarm & Multi-Agent Orchestrator Routes
    # -------------------------------------------------------------------------
    from autoshorts.brain.orchestrator import MasterBrainOrchestrator

    brain_orchestrator = MasterBrainOrchestrator(config=cfg, pipeline_runner=pipe)
    app.state.brain_orchestrator = brain_orchestrator

    # Per-area routers, registered after every helper above is defined.
    register_campaigns(app, campaigns=campaigns)
    register_animations(app, cfg=cfg, pipe=pipe, campaigns=campaigns)
    register_studio_assist(app, cfg=cfg, pipe=pipe, state_mgr=state_mgr)
    register_batch_publish(
        app, cfg=cfg, pipe=pipe, state_mgr=state_mgr, resolve_work_dir=_resolve_job_work_dir
    )
    register_jobs(
        app,
        _get_job_words_list=_get_job_words_list,
        _resolve_job_work_dir=_resolve_job_work_dir,
        _stream_video_range=_stream_video_range,
        cfg=cfg,
        campaigns=campaigns,
        parallel_runner=parallel_runner,
        pipe=pipe,
        state_mgr=state_mgr,
    )
    register_publishing(app, pipe=pipe, state_mgr=state_mgr)
    register_longform(app, _stream_video_range=_stream_video_range, cfg=cfg, state_mgr=state_mgr)
    register_research(
        app, brain_orchestrator=brain_orchestrator, cfg=cfg, pipe=pipe, state_mgr=state_mgr
    )
    register_analytics(app, cfg=cfg, pipe=pipe, state_mgr=state_mgr)
    register_settings(
        app,
        _enrich_public_settings=_enrich_public_settings,
        cfg=cfg,
        pipe=pipe,
        state_mgr=state_mgr,
    )
    register_scheduler(app, cfg=cfg, pipe=pipe, state_mgr=state_mgr)
    register_system(app, pipe=pipe, state_mgr=state_mgr)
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
