"""Health, logs, backgrounds, video streaming and Edge login routes.

Each route is registered by register_system(); bodies were moved verbatim from create_app.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse

from autoshorts.core.logging_setup import get_log_stream_handler
from autoshorts.core.paths import get_assets_dir
from autoshorts.dashboard._shared import (
    _SAFE_CATEGORY_RE,
    MAX_BACKGROUND_UPLOAD_BYTES,
    logger,
)
from autoshorts.dashboard.schemas import (
    BackgroundDownloadRequest,
    LinkPreviewRequest,
)
from autoshorts.discovery.url_validator import parse_links_input
from autoshorts.media.encoder_probe import probe_encoder


def register_system(app: FastAPI, *, pipe: Any, state_mgr: Any) -> None:
    """Routes for the system area (moved verbatim from create_app)."""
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
            logger.error("Failed to save uploaded background file: %s", e, exc_info=True)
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
