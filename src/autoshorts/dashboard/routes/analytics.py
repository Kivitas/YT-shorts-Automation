"""YouTube Shorts analytics, telemetry and auto-tune routes.

Each route is registered by register_analytics(); bodies were moved verbatim from create_app.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import FastAPI, HTTPException, Response

from autoshorts.core.config import Settings
from autoshorts.core.settings_manager import (
    is_youtube_api_configured,
)
from autoshorts.dashboard._shared import (
    logger,
)
from autoshorts.dashboard.schemas import (
    AnalyticsSyncPayload,
)


def register_analytics(app: FastAPI, *, cfg: Any, pipe: Any, state_mgr: Any) -> None:
    """Routes for the analytics area (moved verbatim from create_app)."""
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
            logger.debug("Ignored error in clone_style_recipe", exc_info=True)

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
