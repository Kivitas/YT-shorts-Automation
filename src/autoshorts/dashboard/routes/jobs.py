"""Job queue, submission, editing, transcript, candidate and upload routes.

Each route is registered by register_jobs(); bodies were moved verbatim from create_app.
"""

from __future__ import annotations

import asyncio
import json
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response

from autoshorts.core.models import ClipSelection, EditDecisionList, Job, JobStatus
from autoshorts.dashboard._shared import (
    _SAFE_JOB_ID_RE,
    _SAFE_SNAPSHOT_ID_RE,
    _is_valid_transcript_word,
    _load_channel_profiles,
    _load_studio_profiles,
    _read_json_object,
    _save_channel_profile,
    _save_studio_profile,
    _validate_layout_mode,
    enrich_job_dict,
    generate_title_variants,
    logger,
    set_job_attr,
)
from autoshorts.dashboard.schemas import (
    JobPatchRequest,
    JobSubmitRequest,
    StoryJobRequest,
)


def register_jobs(
    app: FastAPI,
    *,
    _get_job_words_list: Any,
    _resolve_job_work_dir: Any,
    _stream_video_range: Any,
    cfg: Any,
    parallel_runner: Any,
    pipe: Any,
    state_mgr: Any,
) -> None:
    """Routes for the jobs area (moved verbatim from create_app)."""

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
                        logger.warning(
                            "Could not switch to YouTube API uploader: %s", e, exc_info=True
                        )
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
            logger.error("Fast re-render failed for job %s: %s", job_id, e, exc_info=True)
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
            logger.error("Upload now failed for job %s: %s", job_id, e, exc_info=True)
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
                logger.warning("Error purging files for job %s: %s", job_id, e, exc_info=True)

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
            logger.warning(f"Could not reset failed scheduled slots: {exc}", exc_info=True)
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
                        logger.debug("Ignored error in batch_clean_jobs", exc_info=True)
                except Exception as e:
                    logger.warning("Error cleaning job %s: %s", j.id, e, exc_info=True)

        return {
            "success": True,
            "cleaned_jobs_count": cleaned_jobs_count,
            "cleaned_files_count": cleaned_files_count,
            "count": cleaned_files_count,
            "cleaned_files": cleaned_files,
        }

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
