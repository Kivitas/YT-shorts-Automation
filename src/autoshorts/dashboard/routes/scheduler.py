"""Scheduler status, slots and quota routes.

Each route is registered by register_scheduler(); bodies were moved verbatim from create_app.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI, HTTPException

from autoshorts.core.models import JobStatus
from autoshorts.core.state_manager import get_pt_timezone
from autoshorts.dashboard._shared import (
    enrich_job_dict,
    logger,
)
from autoshorts.dashboard.schemas import (
    SchedulerToggleRequest,
)
from autoshorts.uploader.handoff import automatic_upload_blocker


def register_scheduler(app: FastAPI, *, cfg: Any, pipe: Any, state_mgr: Any) -> None:
    """Routes for the scheduler area (moved verbatim from create_app)."""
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
        mode = getattr(getattr(getattr(pipe, "config", cfg), "upload", None), "mode", None)

        def upload_blocker(jid: str) -> str | None:
            return automatic_upload_blocker(state_mgr.get_job(jid), default_upload_mode=mode)

        if target_job_id and (blocker := upload_blocker(target_job_id)):
            raise HTTPException(status_code=409, detail=blocker)

        # 1. Check pending scheduled slots
        pending = state_mgr.get_pending_scheduled_slots()
        target_slot = None
        if target_job_id:
            target_slot = next((s for s in pending if s.get("job_id") == target_job_id), None)
        elif pending:
            target_slot = next(
                (slot for slot in pending if not upload_blocker(slot["job_id"])), None
            )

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
                logger.error(
                    "Immediate scheduler upload failed for slot %s: %s", jid, e, exc_info=True
                )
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
                logger.error("Immediate upload failed for job %s: %s", job.id, e, exc_info=True)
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
        candidates = [
            job for job in candidates if not automatic_upload_blocker(job, default_upload_mode=mode)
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
                logger.error("Immediate upload failed for job %s: %s", job.id, e, exc_info=True)
                raise HTTPException(status_code=400, detail=str(e)) from e

        raise HTTPException(
            status_code=400,
            detail="No pending videos in queue waiting to upload.",
        )
