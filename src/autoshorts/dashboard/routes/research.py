"""Viral research, trending, payout, music, brain and faceless-short routes.

Each route is registered by register_research(); bodies were moved verbatim from create_app.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from pydantic import ValidationError

from autoshorts.brain.orchestrator import PreflightCredentialError
from autoshorts.core.config import Settings
from autoshorts.core.exceptions import MediaError
from autoshorts.core.settings_manager import (
    check_llm_provider_configured,
    is_youtube_api_configured,
)
from autoshorts.dashboard._shared import (
    _TRACK_ID_RE,
    _read_json_object,
    logger,
    set_job_attr,
)
from autoshorts.dashboard.schemas import (
    MoneyPrinterScriptPayload,
    MusicDownloadPayload,
    PipelineHandoffPayload,
    ResearchBriefPayload,
    SparkImportRequest,
)
from autoshorts.integrations.spark import parse_spark_import


def register_research(
    app: FastAPI, *, brain_orchestrator: Any, cfg: Any, pipe: Any, state_mgr: Any
) -> None:
    """Routes for the research area (moved verbatim from create_app)."""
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
        if not is_mock_llm and not req.script_body.strip():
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

        try:
            job_data = await asyncio.to_thread(create_faceless_short_job, req, pipe, state_mgr)
        except MediaError as exc:
            raise HTTPException(422, str(exc)) from exc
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
