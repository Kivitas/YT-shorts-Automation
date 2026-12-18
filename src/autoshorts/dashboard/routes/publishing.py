"""Manual YouTube publishing handoff and recent Shorts sound observations."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from autoshorts.core.exceptions import UploadError
from autoshorts.core.job_lock import JobLockedError, job_lock
from autoshorts.core.models import Job, JobStatus, UploadResult
from autoshorts.core.paths import get_output_dir, get_work_dir
from autoshorts.discovery.url_validator import extract_video_id
from autoshorts.research_agent.shorts_sounds import (
    ShortsSoundStore,
    SoundObservation,
    VerifiedWeeklyShortsPlaylist,
)
from autoshorts.uploader.handoff import (
    approved_video,
    automatic_upload_blocker,
    confirmed_video_url,
    creator_invites,
    handoff_state,
    has_paid_promotion,
    publication_lock,
    published_video_url,
)

SoundStatus = Literal["pending", "applied", "skipped"]
InviteStatus = Literal["pending", "invited", "accepted", "skipped"]


class HandoffUpdate(BaseModel):
    sound_status: SoundStatus | None = None
    invites: dict[str, InviteStatus] | None = None
    video_url: str | None = Field(default=None, max_length=500)
    paid_promotion_confirmed: bool | None = None
    previous_upload_absent: bool = False
    variant: Literal["ffmpeg", "raea", "remotion"] | None = None


def _validate_required_invite(job: Job, state: dict[str, Any]) -> None:
    if not job.campaign or not job.campaign.require_collaboration:
        return
    statuses = state.get("invites", {})
    if not any(
        statuses.get(invite["key"]) in ("invited", "accepted") for invite in creator_invites(job)
    ):
        raise HTTPException(
            status_code=422, detail="Confirm that you sent at least one required creator invite."
        )


def _record_manual_publish(job: Job, url: str, state: dict[str, Any]) -> bool:
    prior = published_video_url(job)
    if prior and prior != url:
        raise HTTPException(
            status_code=409, detail="This clip already has a different YouTube URL."
        )
    if prior:
        return False
    if not approved_video(job) and (
        not state.get("delivery_unknown") or job.status != JobStatus.FAILED
    ):
        raise HTTPException(
            status_code=409, detail="Render the approved clip before confirming publication."
        )
    if job.native_sound_mode in ("recommend", "manual") and state.get("sound_status") not in (
        "applied",
        "skipped",
    ):
        raise HTTPException(status_code=422, detail="Confirm whether you added the Shorts sound.")
    if has_paid_promotion(job) and state.get("paid_promotion_confirmed") is not True:
        raise HTTPException(status_code=422, detail="Confirm the paid promotion label in YouTube.")
    _validate_required_invite(job, state)
    job.upload_result = UploadResult(
        video_id=extract_video_id(url),
        url=url,
        quota_spent=0,
        privacy_status=job.privacy_status or "unlisted",
        raw_response={"source": "manual_handoff"},
        verification_note="URL provided by the uploader. YouTube verification was not performed.",
    )
    job.status = JobStatus.COMPLETED
    job.error_message = None
    state["delivery_unknown"] = False
    return True


def _variants(job: Job) -> dict[str, Path]:
    if approved_video(job) is None:
        return {}
    records = job.diagnostics.get("render_variants")
    if not isinstance(records, dict) or not records:
        return {}
    output_dir = get_output_dir()
    candidates = {}
    for method, details in records.items():
        if method not in {"ffmpeg", "raea", "remotion"} or not isinstance(details, dict):
            continue
        value = details.get("path")
        if details.get("ok") is not True or not isinstance(value, str):
            continue
        path = Path(value).resolve()
        if (
            path.parent == output_dir
            and path.name.startswith(f"{job.id}_")
            and path.suffix.lower() == ".mp4"
            and path.is_file()
        ):
            candidates[method] = path
    return candidates


def register_publishing(app: FastAPI, *, pipe: Any, state_mgr: Any) -> None:
    weekly_playlist = VerifiedWeeklyShortsPlaylist()

    def get_job(job_id: str) -> Job:
        job = state_mgr.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Clip not found.")
        return job

    def sound_store() -> ShortsSoundStore:
        store = ShortsSoundStore(state_mgr.db_path)
        store.initialize()
        return store

    def sound_recommendations(region: str) -> dict[str, Any]:
        result = sound_store().recommendations(region)
        candidates = result["candidates"]
        get_api_key = getattr(pipe.config, "get_youtube_api_key_str", None)
        owner = getattr(pipe.config, "youtube_shorts_chart_owner", None)
        if len(candidates) < 3 and callable(get_api_key) and isinstance(owner, str):
            playlist = weekly_playlist.candidates(
                get_api_key(), owner, getattr(pipe, "quota_tracker", None)
            )
            used = {candidate["track"].casefold() for candidate in candidates}
            for candidate in playlist:
                key = candidate["track"].casefold()
                if key not in used:
                    candidates.append(candidate)
                    used.add(key)
                if len(candidates) == 3:
                    break
            if candidates:
                result["message"] = None
        return result

    def handoff_response(job: Job) -> dict[str, Any]:
        path = approved_video(job)
        state = handoff_state(job)
        campaign = job.campaign
        region = job.native_sound_region or "GLOBAL"
        title = description = ""
        if job.selected_clips:
            title, description = pipe._prepare_upload_metadata(job)
        blocker = automatic_upload_blocker(job, default_upload_mode=pipe.config.upload.mode)
        suggestions = sound_recommendations(region) if job.native_sound_mode == "recommend" else {}
        published = published_video_url(job)
        action = "review"
        if published:
            action = "recorded"
        elif state.get("delivery_unknown"):
            action = "check_previous_upload"
        elif path:
            action = "finish_in_youtube" if blocker else "publish"
        return {
            "title": title,
            "description": description,
            "blocker": blocker,
            "ready": path is not None,
            "action": action,
            "video_path": f"/api/jobs/{job.id}/publish-handoff/video" if path else None,
            "variants": [
                {"method": method, "label": method, "selected": candidate == path}
                for method, candidate in _variants(job).items()
            ],
            "native_sound_mode": job.native_sound_mode,
            "native_sound_track": job.native_sound_track,
            "native_sound_region": region,
            "native_collaboration": job.native_collaboration,
            "required_mentions": campaign.required_mentions if campaign else [],
            "required_hashtags": campaign.required_hashtags if campaign else [],
            "allow_collaborators": campaign.allow_collaborators if campaign else True,
            "required_collaboration": campaign.require_collaboration if campaign else False,
            "disclosure": campaign.disclosure if campaign else "none",
            "paid_promotion_confirmed": state.get("paid_promotion_confirmed", False),
            "delivery_unknown": state.get("delivery_unknown", False),
            "collaborators": creator_invites(job),
            "candidates": suggestions.get("candidates", []),
            "sound_message": suggestions.get("message"),
            "sound_status": state.get("sound_status", "pending"),
            "video_url": published,
        }

    @app.get("/api/shorts/sounds")
    def recommend_sounds(region: str = Query(default="GLOBAL", pattern=r"^(GLOBAL|[A-Z]{2})$")):
        return sound_recommendations(region)

    @app.post("/api/shorts/sounds", status_code=201)
    def save_sound_observation(observation: SoundObservation):
        store = sound_store()
        store.record(observation)
        return store.recommendations(observation.region)

    @app.get("/api/jobs/{job_id}/publish-handoff")
    def publishing_handoff(job_id: str) -> dict[str, Any]:
        return handoff_response(get_job(job_id))

    @app.get("/api/jobs/{job_id}/publish-handoff/video")
    def download_approved_clip(job_id: str) -> FileResponse:
        job = get_job(job_id)
        path = approved_video(job)
        if path is None:
            raise HTTPException(status_code=404, detail="The approved MP4 is unavailable.")
        return FileResponse(path, media_type="video/mp4", filename=f"{job.id}.mp4")

    @app.patch("/api/jobs/{job_id}/publish-handoff")
    def update_handoff(job_id: str, request: HandoffUpdate) -> dict[str, Any]:
        get_job(job_id)
        try:
            with job_lock(get_work_dir() / job_id, job_id), publication_lock(job_id):
                job = get_job(job_id)
                state = handoff_state(job).copy()
                manually_published = False
                if request.previous_upload_absent:
                    if (
                        request.video_url
                        or published_video_url(job)
                        or not state.get("delivery_unknown")
                    ):
                        raise HTTPException(
                            status_code=409, detail="There is no uncertain upload to clear."
                        )
                    state["delivery_unknown"] = False
                    if (
                        job.status in (JobStatus.FAILED, JobStatus.COMPLETED)
                        and job.rendered_video_path
                    ):
                        job.status = JobStatus.READY_FOR_REVIEW
                        job.upload_result = None
                        job.error_message = None
                updating_native_steps = any(
                    value is not None
                    for value in (
                        request.sound_status,
                        request.invites,
                        request.paid_promotion_confirmed,
                    )
                )
                published = published_video_url(job)
                reconciling_upload = (
                    state.get("delivery_unknown") and job.status == JobStatus.FAILED
                )
                if updating_native_steps and not (
                    approved_video(job) or published or reconciling_upload
                ):
                    raise HTTPException(
                        status_code=409,
                        detail="Render the approved clip before saving YouTube progress.",
                    )
                if request.sound_status is not None:
                    if job.native_sound_mode not in ("manual", "recommend"):
                        raise HTTPException(
                            status_code=422, detail="This clip has no native sound step."
                        )
                    state["sound_status"] = request.sound_status
                if request.paid_promotion_confirmed is not None:
                    state["paid_promotion_confirmed"] = request.paid_promotion_confirmed
                if request.invites is not None:
                    invites = creator_invites(job)
                    updates = {invite["key"]: invite["status"] for invite in invites}
                    if set(request.invites) - updates.keys():
                        raise HTTPException(
                            status_code=422, detail="A collaborator is not selected on this clip."
                        )
                    updates.update(request.invites)
                    if (
                        job.campaign
                        and job.campaign.require_collaboration
                        and all(status == "skipped" for status in updates.values())
                    ):
                        raise HTTPException(
                            status_code=422, detail="This campaign requires a collaborator."
                        )
                    state["invites"] = updates
                    if published:
                        _validate_required_invite(job, state)
                if request.variant:
                    if (
                        job.status != JobStatus.READY_FOR_REVIEW
                        or published_video_url(job)
                        or state.get("delivery_unknown")
                    ):
                        raise HTTPException(
                            status_code=409, detail="Select the approved render before publishing."
                        )
                    path = _variants(job).get(request.variant)
                    if path is None:
                        raise HTTPException(status_code=422, detail="This render is unavailable.")
                    job.rendered_video_path = str(path)
                    job.preview_video_path = str(path)
                if request.video_url is not None:
                    try:
                        url = confirmed_video_url(request.video_url, is_short=job.is_short)
                    except ValueError as exc:
                        raise HTTPException(status_code=422, detail=str(exc)) from exc
                    manually_published = _record_manual_publish(job, url, state)
                job.record_diagnostic("publish_handoff", **state)
                state_mgr.save_job(job)
                if manually_published:
                    state_mgr.update_scheduled_slot_status(job_id, "SKIPPED")
            return handoff_response(job)
        except (JobLockedError, UploadError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
