"""Job queue, submission, editing, transcript, candidate and upload routes.

Each route is registered by register_jobs(); bodies were moved verbatim from create_app.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response

from autoshorts.core.campaigns import CampaignStore
from autoshorts.core.exceptions import UploadError
from autoshorts.core.job_lock import JobLockedError, job_lock
from autoshorts.core.models import (
    ClipCandidate,
    ClipSelection,
    EditDecisionList,
    Job,
    JobStatus,
    JumpCut,
    ZoomPunchIn,
)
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
)
from autoshorts.dashboard.schemas import (
    JobPatchRequest,
    JobSubmitRequest,
    StoryJobRequest,
)
from autoshorts.dashboard.shorts_setup import (
    resolve_submission,
    review_updates,
    validate_collaboration,
)
from autoshorts.pipeline.clip_windows import (
    clip_window_pending,
    mark_clip_window_changed,
    validate_clip_window,
)
from autoshorts.uploader.handoff import automatic_upload_blocker, handoff_state, publication_lock


def _check_clip_editable(job: Job) -> None:
    if (
        job.status
        not in {
            JobStatus.READY_FOR_REVIEW,
            JobStatus.FAILED,
            JobStatus.SEMIF_EVALUATED,
        }
        or job.upload_result is not None
        or handoff_state(job).get("delivery_unknown")
    ):
        raise HTTPException(
            status_code=409, detail="This clip is currently unavailable for timeline edits."
        )


def register_jobs(
    app: FastAPI,
    *,
    _get_job_words_list: Any,
    _resolve_job_work_dir: Any,
    _stream_video_range: Any,
    cfg: Any,
    campaigns: CampaignStore,
    parallel_runner: Any,
    pipe: Any,
    state_mgr: Any,
) -> None:
    """Routes for the jobs area (moved verbatim from create_app)."""

    @contextmanager
    def lock_current_job(job_id: str, *, protect_publish: bool = False):
        if not _SAFE_JOB_ID_RE.fullmatch(job_id):
            raise HTTPException(400, "Invalid job id")
        if state_mgr.get_job(job_id) is None:
            raise HTTPException(404, f"Job {job_id} not found")
        try:
            guard = publication_lock(job_id) if protect_publish else nullcontext()
            with job_lock(_resolve_job_work_dir(job_id), job_id), guard:
                job = state_mgr.get_job(job_id)
                if job is None:
                    raise HTTPException(404, f"Job {job_id} not found")
                yield job
        except (JobLockedError, UploadError) as exc:
            raise HTTPException(
                409, "This clip is being processed. Try again when it finishes."
            ) from exc

    @app.post("/api/jobs/submit")
    async def submit_jobs(
        req: JobSubmitRequest, background_tasks: BackgroundTasks
    ) -> dict[str, Any]:
        """Submit links, parse them, and kick off background processing."""
        from autoshorts.core.exceptions import InvalidURLError
        from autoshorts.media.render_dispatch import parse_methods

        try:
            req_methods = parse_methods(req.render_method) if req.render_method else []
            req_method_list = parse_methods(req.render_methods) if req.render_methods else []
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        strategy = req.render_strategy.strip().lower() if req.render_strategy else None
        if strategy and strategy not in ("single", "round_robin", "variants"):
            raise HTTPException(400, "render_strategy must be single, round_robin or variants")
        _validate_layout_mode(req.layout_mode)
        links, local_source, options = resolve_submission(req, campaigns)

        try:
            if local_source is not None:
                jobs = pipe.submit_local_source(
                    local_source,
                    custom_instructions=req.custom_instructions,
                    job_options=options,
                )
            else:
                jobs = pipe.submit_links(
                    links_input=links,
                    custom_instructions=req.custom_instructions,
                    job_options=options,
                )
        except InvalidURLError as exc:
            raise HTTPException(400, str(exc)) from exc

        if req_methods or req_method_list or strategy:
            try:
                pipe._assign_render_methods(
                    jobs,
                    req.render_method,
                    [m.value for m in req_method_list] or None,
                    strategy,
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
            "jobs": [enrich_job_dict(job, cfg) for job in jobs],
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
    def update_job(job_id: str, req: JobPatchRequest) -> dict[str, Any]:
        """Update editable metadata of a job prior to rendering or upload."""
        with lock_current_job(job_id, protect_publish=True) as job:
            if job.status in {
                JobStatus.SCHEDULED,
                JobStatus.UPLOADING,
                JobStatus.VERIFYING,
                JobStatus.COMPLETED,
                JobStatus.CLEANED,
            }:
                raise HTTPException(409, "This clip can no longer be edited")
            options, needs_rerender = review_updates(req, job)
            handoff = handoff_state(job)
            if handoff.get("delivery_unknown"):
                raise HTTPException(
                    409, "Check YouTube for the previous upload before editing this clip"
                )
            if any(
                key in options and options[key] != getattr(job, key)
                for key in ("native_sound_mode", "native_sound_track", "native_sound_region")
            ):
                handoff.pop("sound_status", None)
            if any(
                key in options and options[key] != getattr(job, key)
                for key in ("collaborators", "native_collaboration")
            ):
                handoff.pop("invites", None)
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

            for key, value in options.items():
                setattr(job, key, value)
            if job.rendered_video_path and needs_rerender:
                job.record_diagnostic("studio_review", rerender_required=True)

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
        """Read aligned words or the selected range of the source transcript."""
        work_dir = _resolve_job_work_dir(job_id)
        job = state_mgr.get_job(job_id)
        if job and clip_window_pending(job):
            raise HTTPException(409, "Re-render to align captions for the selected source range.")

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
            except (OSError, ValueError) as exc:
                logger.debug("Failed reading aligned_words.json: %s", exc)

        if raw_cache.is_file():
            try:
                segments = json.loads(raw_cache.read_text(encoding="utf-8"))
                candidate = job.selected_clips[0].candidate if job and job.selected_clips else None
                lower = candidate.start if candidate else 0.0
                upper = candidate.end if candidate else float("inf")
                flat_words = []
                for segment in segments:
                    start = float(segment.get("start", 0.0))
                    tokens = segment.get("text", "").split()
                    duration = float(
                        segment.get("duration", segment.get("end", start + 2.0) - start)
                    )
                    step = duration / max(1, len(tokens))
                    words = segment.get("words") or [
                        {"word": token, "start": start + i * step, "end": start + (i + 1) * step}
                        for i, token in enumerate(tokens)
                    ]
                    for word in words:
                        first, last = float(word["start"]), float(word["end"])
                        if lower <= first < last <= upper:
                            flat_words.append(
                                {
                                    **word,
                                    "word": word.get("word") or word.get("text") or "",
                                    "start": first - lower,
                                    "end": last - lower,
                                }
                            )
                return {
                    "success": True,
                    "job_id": job_id,
                    "words": flat_words,
                    "source": "transcript",
                }
            except (OSError, ValueError, KeyError, TypeError) as exc:
                logger.debug("Failed reading transcript.json: %s", exc)

        raise HTTPException(status_code=404, detail=f"No transcript found for job {job_id}")

    @app.put("/api/jobs/{job_id}/transcript")
    async def update_job_transcript(job_id: str, req: dict[str, Any]) -> dict[str, Any]:
        """Persist clip-relative captions and invalidate any earlier render."""
        words = req.get("words")
        if not isinstance(words, list) or not all(
            _is_valid_transcript_word(word) for word in words
        ):
            raise HTTPException(400, "'words' must be a list of word dictionaries")

        with lock_current_job(job_id, protect_publish=True) as job:
            if clip_window_pending(job):
                raise HTTPException(
                    409, "Re-render to align captions for the selected source range."
                )
            if job.status in {
                JobStatus.SCHEDULED,
                JobStatus.UPLOADING,
                JobStatus.VERIFYING,
                JobStatus.COMPLETED,
                JobStatus.CLEANED,
            } or handoff_state(job).get("delivery_unknown"):
                raise HTTPException(409, "This clip can no longer be edited.")

            if job.selected_clips:
                duration = job.selected_clips[0].candidate.duration
                if any(float(word.get("end", 0.0)) > duration + 0.001 for word in words):
                    raise HTTPException(400, "Caption times must be inside the clip timeline.")
            work_dir = _resolve_job_work_dir(job_id)
            still_renderable = job.rendered_video_path is not None
            if still_renderable:
                job.record_diagnostic("studio_review", rerender_required=True)
                state_mgr.save_job(job)
            aligned_cache = work_dir / "aligned_words.json"
            temporary_cache = work_dir / ".aligned_words.tmp"
            try:
                temporary_cache.write_text(json.dumps(words, indent=2), encoding="utf-8")
                temporary_cache.replace(aligned_cache)
            except OSError as exc:
                raise HTTPException(500, f"Failed to save aligned words: {exc}") from exc
            finally:
                temporary_cache.unlink(missing_ok=True)

        return {
            "success": True,
            "job_id": job_id,
            "count": len(words),
            "message": "Transcript updated successfully.",
            "rerender_required": still_renderable,
        }

    @app.post("/api/jobs/{job_id}/trim")
    async def trim_job(job_id: str, req: dict[str, Any]) -> dict[str, Any]:
        """Save a source-relative range and edits relative to the resulting cut."""
        try:
            start_sec = float(req["start_sec"])
            end_sec = float(req["end_sec"])
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(
                status_code=400, detail="Valid start_sec and end_sec are required."
            ) from exc

        try:
            with lock_current_job(job_id, protect_publish=True) as job:
                _check_clip_editable(job)
                validate_clip_window(job, start_sec, end_sec)
                duration = end_sec - start_sec

                selected = job.selected_clips[0] if job.selected_clips else None
                current = selected.candidate if selected else None
                changed = current is None or (current.start, current.end) != (start_sec, end_sec)
                if changed or job.edl is None:
                    edl = EditDecisionList(
                        hook_out_sec=duration,
                        recommended_title=selected.title[:60] if selected else "",
                        recommended_hook=selected.hook_text[:100] if selected else "",
                    )
                else:
                    edl = job.edl
                if req.get("jump_cuts") is not None:
                    cuts = [JumpCut.model_validate(cut) for cut in req["jump_cuts"]]
                    ordered = sorted(cuts, key=lambda cut: cut.cut_start)
                    if any(
                        cut.cut_start >= cut.cut_end or cut.cut_end > duration for cut in ordered
                    ) or any(left.cut_end > right.cut_start for left, right in pairwise(ordered)):
                        raise ValueError(
                            "Jump cuts must be non-overlapping and inside the clip timeline."
                        )
                    if sum(cut.cut_end - cut.cut_start for cut in ordered) >= duration:
                        raise ValueError("Jump cuts cannot remove the entire clip.")
                    edl.jump_cuts = ordered
                if req.get("zoom_punch_ins") is not None:
                    zooms = [ZoomPunchIn.model_validate(zoom) for zoom in req["zoom_punch_ins"]]
                    if any(zoom.timestamp >= duration for zoom in zooms):
                        raise ValueError("Zoom timestamps must be inside the clip timeline.")
                    edl.zoom_punch_ins = zooms

                job.edl = edl
                if changed:
                    # A new excerpt requires new aligned words, including when it overlaps the old one.
                    candidate = ClipCandidate(start=start_sec, end=end_sec, text="")
                    if selected is None:
                        job.selected_clips = [
                            ClipSelection(candidate=candidate, target_duration=max(1.0, duration))
                        ]
                    else:
                        selected.candidate = candidate
                        selected.target_duration = max(1.0, duration)
                    mark_clip_window_changed(job, manual_trim=True)
                elif req.get("jump_cuts") is not None or req.get("zoom_punch_ins") is not None:
                    job.record_diagnostic("studio_review", rerender_required=True)
                job.updated_at = datetime.now(UTC)
                state_mgr.save_job(job)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return {
            "success": True,
            "job_id": job_id,
            "start_sec": start_sec,
            "end_sec": end_sec,
            "duration": round(duration, 2),
            "edl": job.edl.model_dump(),
            "rerender_required": clip_window_pending(job)
            or job.diagnostics.get("studio_review", {}).get("rerender_required", False),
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
        """Switch the active source interval or apply an A/B title variant."""
        cand_idx = req.get("candidate_index", req.get("clip_index"))
        try:
            with lock_current_job(job_id, protect_publish=True) as job:
                if cand_idx is not None:
                    _check_clip_editable(job)
                    idx = int(cand_idx)
                    if idx < 0 or idx >= len(job.candidate_windows):
                        raise ValueError(f"Candidate {idx} is outside the available range.")

                    chosen = job.candidate_windows[idx].model_copy(deep=True)
                    validate_clip_window(job, chosen.start, chosen.end)
                    current = job.selected_clips[0].candidate if job.selected_clips else None
                    duration = max(1.0, min(60.0, chosen.duration))
                    if job.selected_clips:
                        selected = job.selected_clips[0]
                        selected.candidate = chosen
                        selected.clip_index = idx
                        selected.target_duration = duration
                    else:
                        job.selected_clips = [
                            ClipSelection(
                                candidate=chosen, clip_index=idx, target_duration=duration
                            )
                        ]
                    if current is None or (current.start, current.end) != (
                        chosen.start,
                        chosen.end,
                    ):
                        mark_clip_window_changed(job, manual_trim=False)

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
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        current_cfg = pipe.config if hasattr(pipe, "config") else cfg
        return {
            "success": True,
            "job_id": job_id,
            "selected_clip": job.selected_clips[0].model_dump() if job.selected_clips else None,
            "job": enrich_job_dict(job, current_cfg),
            "rerender_required": clip_window_pending(job),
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
    def upload_now(job_id: str) -> dict[str, Any]:
        """Dispatch manual immediate upload for a job."""
        with lock_current_job(job_id) as job:
            if job.status not in {JobStatus.READY_FOR_REVIEW, JobStatus.SCHEDULED}:
                raise HTTPException(409, "Only a reviewed or scheduled clip can be uploaded")
            if reason := automatic_upload_blocker(job, default_upload_mode=cfg.upload.mode):
                raise HTTPException(409, reason)
            try:
                pending = state_mgr.get_pending_scheduled_slots()
                if any(slot["job_id"] == job_id for slot in pending):
                    result = pipe.scheduler.upload_now(job_id)
                else:
                    result = pipe._run_immediate_upload(job)
            except Exception as exc:
                logger.error("Upload now failed for job %s: %s", job_id, exc, exc_info=True)
                raise HTTPException(400, str(exc)) from exc
        return {"success": True, "upload_result": result.model_dump()}

    @app.post("/api/jobs/{job_id}/schedule")
    def schedule_reviewed_clip(job_id: str) -> dict[str, Any]:
        with lock_current_job(job_id) as job:
            if job.status == JobStatus.SCHEDULED:
                return {"success": True, "scheduled_time": job.scheduled_time}
            if job.status != JobStatus.READY_FOR_REVIEW:
                raise HTTPException(409, "Only a reviewed clip can be scheduled")
            if reason := automatic_upload_blocker(job, default_upload_mode=cfg.upload.mode):
                raise HTTPException(409, reason)
            if job.publish_at:
                try:
                    target = datetime.fromisoformat(job.publish_at)
                    if target.tzinfo is None:
                        target = target.astimezone()
                    if target <= datetime.now(UTC):
                        raise ValueError("Publish time must be in the future")
                except ValueError as exc:
                    raise HTTPException(422, "Choose a valid future publish time") from exc
            try:
                pipe._run_schedule_upload(job)
            except Exception as exc:
                raise HTTPException(400, str(exc)) from exc
        return {"success": True, "scheduled_time": job.scheduled_time}

    @app.post("/api/jobs/{job_id}/refresh-campaign")
    def refresh_campaign_rules(job_id: str) -> dict[str, Any]:
        with lock_current_job(job_id, protect_publish=True) as job:
            if job.status not in {JobStatus.QUEUED, JobStatus.READY_FOR_REVIEW, JobStatus.FAILED}:
                raise HTTPException(409, "Only a draft clip can refresh its campaign rules")
            if handoff_state(job).get("delivery_unknown"):
                raise HTTPException(
                    409, "Check YouTube for the previous upload before editing this clip"
                )
            if not job.campaign:
                raise HTTPException(409, "This clip has no campaign")
            campaign = campaigns.get(job.campaign.id)
            if not campaign or campaign.archived:
                raise HTTPException(404, "Active campaign not found")
            source = next(
                (src for src in campaign.sources if src.id == job.campaign_source_id), None
            )
            if not source:
                raise HTTPException(409, "This clip's source was removed from the campaign")
            if (source.allowed_start or 0) > (job.source_start_seconds or 0) or (
                source.allowed_end is not None
                and (job.source_end_seconds is None or source.allowed_end < job.source_end_seconds)
            ):
                raise HTTPException(
                    409, "The approved source range changed. Start a clip with the current range."
                )
            snapshot = campaign.snapshot()
            native = snapshot.require_collaboration or (
                job.native_collaboration and snapshot.allow_collaborators
            )
            job.collaborators = validate_collaboration(snapshot, job.collaborators, native)
            job.native_collaboration = native
            job.campaign = snapshot
            job.diagnostics.pop("publish_handoff", None)
            job.updated_at = datetime.now(UTC)
            state_mgr.save_job(job)
        return {"success": True, "job": enrich_job_dict(job, cfg)}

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
        if clip_window_pending(job):
            raise HTTPException(
                status_code=409, detail="Re-render to preview the selected source range."
            )

        path_str = job.preview_video_path or job.rendered_video_path or job.raw_video_path
        if not path_str or not Path(path_str).is_file():
            raise HTTPException(status_code=404, detail="Video media file not found on disk")

        return _stream_video_range(path_str, request)

    @app.get("/api/video/{job_id}/master")
    async def get_master_video(job_id: str, request: Request) -> Response:
        """Download high-resolution rendered master Short MP4 with HTTP 206 Range support."""
        job = await asyncio.to_thread(state_mgr.get_job, job_id)
        if job and clip_window_pending(job):
            raise HTTPException(
                status_code=409, detail="Re-render to export the selected source range."
            )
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
