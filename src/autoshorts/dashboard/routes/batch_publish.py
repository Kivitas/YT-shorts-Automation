"""Explicitly dispatch a bounded selection from the existing publishing queue."""

from __future__ import annotations

from copy import deepcopy
from threading import Lock
from typing import Any, Literal
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from autoshorts.core.exceptions import AutoShortsError
from autoshorts.core.job_lock import JobLockedError, job_lock
from autoshorts.core.models import Job, JobStatus
from autoshorts.dashboard._shared import logger
from autoshorts.scheduler.scheduler import SchedulerClaimError
from autoshorts.uploader.handoff import (
    YouTubeUploadUnavailable,
    approved_video,
    automatic_upload_blocker,
    require_youtube_uploader,
    select_job_uploader,
)

Scope = Literal["shorts", "videos", "all"]
ELIGIBLE_STATES = {JobStatus.READY_FOR_REVIEW, JobStatus.SCHEDULED}


class BatchRequest(BaseModel):
    scope: Scope = "all"
    count: int | None = Field(default=None, ge=1)


def register_batch_publish(
    app: FastAPI, *, cfg: Any, pipe: Any, state_mgr: Any, resolve_work_dir: Any
) -> None:
    lock = Lock()
    batches: dict[str, dict[str, Any]] = {}
    active: str | None = None

    def blocker(job: Job) -> str | None:
        config = getattr(pipe, "config", cfg)
        mode = config.upload.mode
        reason = automatic_upload_blocker(job, default_upload_mode=mode)
        if reason:
            return reason
        if approved_video(job) is None:
            return "Render the clip before publishing."
        uploader = select_job_uploader(
            job.upload_mode, pipe.scheduler.uploader, config, pipe.quota_tracker
        )
        try:
            require_youtube_uploader(job, default_mode=mode, uploader=uploader)
        except YouTubeUploadUnavailable as exc:
            return str(exc)
        return None

    def candidates(scope: Scope) -> tuple[list[Job], int]:
        slots = state_mgr.get_pending_scheduled_slots()
        ordered = [state_mgr.get_job(slot["job_id"]) for slot in slots]
        ordered.extend(reversed(state_mgr.list_jobs(status=JobStatus.READY_FOR_REVIEW, limit=-1)))
        unique = {
            job.id: job for job in ordered if job is not None and job.status in ELIGIBLE_STATES
        }
        matched = [
            job for job in unique.values() if scope == "all" or job.is_short == (scope == "shorts")
        ]
        ready = [job for job in matched if not blocker(job)]
        return ready, len(matched) - len(ready)

    def update(batch_id: str, **fields: Any) -> None:
        with lock:
            batches[batch_id].update(fields)

    def execute(batch_id: str, ids: list[str]) -> None:
        nonlocal active
        outcomes: list[dict[str, Any]] = []
        failure = None
        try:
            update(batch_id, status="running")
            for job_id in ids:
                try:
                    with job_lock(resolve_work_dir(job_id), job_id):
                        job = state_mgr.get_job(job_id)
                        reason = (
                            blocker(job)
                            if job and job.status in ELIGIBLE_STATES
                            else "The clip is no longer eligible."
                        )
                        if reason or job is None:
                            outcome = {"job_id": job_id, "status": "skipped", "detail": reason}
                        else:
                            scheduler = pipe.scheduler
                            if job.status == JobStatus.READY_FOR_REVIEW:
                                if (
                                    not scheduler.check_daily_cap()
                                    or not scheduler.check_rolling_hour_limit()
                                ):
                                    raise AutoShortsError(
                                        "The upload limit has been reached. Unsent clips remain in the queue."
                                    )
                                mode = job.upload_mode or getattr(pipe, "config", cfg).upload.mode
                                if mode != "studio" and not pipe.quota_tracker.can_upload():
                                    raise AutoShortsError(
                                        "The upload quota is unavailable. Unsent clips remain in the queue."
                                    )
                                pipe._run_schedule_upload(job)
                            result = scheduler.upload_now(job_id, require_youtube=True)
                            outcome = {
                                "job_id": job_id,
                                "status": "exported"
                                if result.verification_kind == "local_export"
                                else "dispatched",
                                "video_id": result.video_id,
                                "upload_status": result.status,
                                "verification_kind": result.verification_kind,
                            }
                except JobLockedError:
                    outcome = {
                        "job_id": job_id,
                        "status": "skipped",
                        "detail": "The clip is being processed.",
                    }
                except (SchedulerClaimError, YouTubeUploadUnavailable) as exc:
                    outcome = {"job_id": job_id, "status": "skipped", "detail": str(exc)}
                outcomes.append(outcome)
                update(batch_id, results=outcomes.copy())
        except AutoShortsError as exc:
            failure = str(exc)
        except Exception:
            logger.exception("Bulk upload %s stopped", batch_id)
            failure = "The upload stopped. Check the queue before retrying."
        finally:
            with lock:
                batches[batch_id].update(
                    status="stopped" if failure else "completed", error=failure
                )
                active = None

    @app.get("/api/scheduler/upload-batch")
    def batch_options(scope: Scope = "all") -> dict[str, Any]:
        ready, held = candidates(scope)
        return {"eligible": len(ready), "held": held, "scope": scope}

    @app.post("/api/scheduler/upload-batch", status_code=202)
    def enqueue_batch(request: BatchRequest, tasks: BackgroundTasks) -> dict[str, Any]:
        nonlocal active
        with lock:
            if active is not None:
                raise HTTPException(409, "A batch upload is already running.")
            ready, held = candidates(request.scope)
            ids = [job.id for job in ready[: request.count]]
            if not ids:
                raise HTTPException(
                    409, "There are no eligible YouTube uploads for this selection."
                )
            batch_id = uuid4().hex
            if len(batches) >= 30:
                batches.pop(next(iter(batches)))
            batch = {
                "id": batch_id,
                "status": "queued",
                "scope": request.scope,
                "requested": len(ids),
                "held": held,
                "results": [],
                "error": None,
            }
            batches[batch_id] = batch.copy()
            active = batch_id
        tasks.add_task(execute, batch_id, ids)
        return batch

    @app.get("/api/scheduler/upload-batch/{batch_id}")
    def batch_status(batch_id: str) -> dict[str, Any]:
        with lock:
            if batch_id not in batches:
                raise HTTPException(404, "Upload batch not found.")
            return deepcopy(batches[batch_id])
