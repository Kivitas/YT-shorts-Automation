"""Resolve Shorts Studio inputs before handing a job to the pipeline."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from autoshorts.core.campaigns import (
    CampaignCollaborator,
    CampaignSnapshot,
    CampaignSource,
    CampaignStore,
    CampaignValidationError,
    unique_collaborators,
)
from autoshorts.core.exceptions import InvalidURLError
from autoshorts.core.models import Job
from autoshorts.dashboard.schemas import JobPatchRequest, JobSubmitRequest, ShortsOptions
from autoshorts.discovery.url_validator import extract_video_id

STUDIO_RENDER_FIELDS = {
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
    "crop_focus",
    "auto_trim_silence",
    "skip_sponsors",
}
JOB_FIELDS = STUDIO_RENDER_FIELDS | {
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
    "upload_mode",
}


def job_preferences(req: JobSubmitRequest | JobPatchRequest) -> dict[str, Any]:
    shared = req.model_dump(include=JOB_FIELDS, exclude_none=True)
    if isinstance(shared.get("custom_tags"), str):
        shared["custom_tags"] = [
            tag.strip() for tag in shared["custom_tags"].split(",") if tag.strip()
        ]
    if shared.get("upload_mode") == "youtube":
        shared["upload_mode"] = "api"
    if "upload_mode" in req.model_fields_set and req.upload_mode is None:
        shared["upload_mode"] = None
    if "publish_at" in req.model_fields_set:
        shared["publish_at"] = req.publish_at or None
    return shared


def _matches(source: CampaignSource, links: str, media_id: str | None) -> bool:
    if media_id:
        return source.media_id == media_id
    if not source.youtube_url or "\n" in links.strip():
        return False
    try:
        return extract_video_id(source.youtube_url) == extract_video_id(links.strip())
    except InvalidURLError:
        return False


def _source_range(
    req: JobSubmitRequest,
    source: CampaignSource | None,
) -> tuple[float | None, float | None]:
    start, end = req.source_start_seconds, req.source_end_seconds
    if source is not None:
        if source.allowed_start is not None:
            if start is not None and start < source.allowed_start:
                raise HTTPException(422, "Clip start is outside the campaign's approved range")
            start = source.allowed_start if start is None else start
        if source.allowed_end is not None:
            if end is not None and end > source.allowed_end:
                raise HTTPException(422, "Clip end is outside the campaign's approved range")
            end = source.allowed_end if end is None else end
    if end is not None and end <= (start or 0):
        raise HTTPException(422, "Source end time must be after its start time")
    return start, end


def validate_collaboration(
    campaign: CampaignSnapshot | None,
    collaborators: list[CampaignCollaborator],
    requested: bool,
) -> list[CampaignCollaborator]:
    try:
        deduped = unique_collaborators(collaborators)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if campaign and requested and not campaign.allow_collaborators:
        raise HTTPException(422, "This campaign does not allow YouTube collaboration")
    if campaign and campaign.require_collaboration and not requested:
        raise HTTPException(422, "This campaign requires YouTube collaboration")
    if requested:
        channels = sum(
            bool(person.youtube_handle or person.youtube_channel_id) for person in deduped
        )
        if not 1 <= channels <= 10:
            raise HTTPException(422, "Choose one to ten YouTube channels for collaboration")
    return deduped


def shorts_options(req: ShortsOptions) -> dict[str, Any]:
    options = req.model_dump(
        include=set(ShortsOptions.model_fields) - {"upload_mode"},
        exclude_unset=True,
    )
    for key in (
        "collaborators",
        "clips_only",
        "native_collaboration",
        "native_sound_mode",
        "audio_cleanup",
    ):
        if options.get(key) is None:
            options.pop(key, None)
    if "collaborators" in options:
        options["collaborators"] = req.collaborators
    for key in ("native_sound_track", "publish_title", "publish_description"):
        if isinstance(options.get(key), str):
            options[key] = options[key].strip() or None
    if req.native_sound_region:
        options["native_sound_region"] = req.native_sound_region.upper()
    if req.publish_hashtags is not None:
        tags: dict[str, str] = {}
        for raw in req.publish_hashtags:
            tag = raw.strip().removeprefix("#")
            if not re.fullmatch(r"\w{1,90}", tag):
                raise HTTPException(422, "Enter hashtags without spaces or punctuation")
            tags.setdefault(tag.casefold(), f"#{tag}")
        options["publish_hashtags"] = list(tags.values())
    return options


def resolve_submission(
    req: JobSubmitRequest,
    campaigns: CampaignStore,
) -> tuple[str, Path | None, dict[str, Any]]:
    links, media_id = req.links.strip(), req.media_id
    campaign_source = None
    options = job_preferences(req) | shorts_options(req)
    if req.campaign_id:
        campaign = campaigns.get(req.campaign_id)
        if campaign is None or campaign.archived:
            raise HTTPException(404, "Active campaign not found")
        approved = [
            source
            for source in campaign.sources
            if (
                source.id == req.campaign_source_id
                if req.campaign_source_id
                else _matches(source, links, media_id)
            )
        ]
        if len(approved) != 1:
            raise HTTPException(422, "Select an approved campaign source")
        campaign_source = approved[0]
        if media_id and (campaign_source.media_id or campaign_source.youtube_url):
            if media_id != campaign_source.media_id:
                raise HTTPException(422, "The uploaded video is not the approved campaign source")
        media_id = campaign_source.media_id or media_id
        links = campaign_source.youtube_url or ""
        if not links and not media_id:
            raise HTTPException(422, "Upload the authorized video from the campaign's source share")
        options["campaign"] = campaign.snapshot()
        options["campaign_source_id"] = campaign_source.id
        options["source_label"] = campaign_source.title or None
        options.setdefault("clips_only", True)
        options.setdefault("collaborators", campaign.collaborators)
        options.setdefault("native_collaboration", campaign.require_collaboration)
    elif req.campaign_source_id:
        raise HTTPException(422, "Select a campaign for this source")

    if not links and not media_id:
        raise HTTPException(400, "No links or source video provided")
    if links and media_id and not campaign_source:
        raise HTTPException(422, "Choose a source link or an uploaded video")
    if media_id:
        try:
            local = campaigns.resolve_media(media_id)
        except CampaignValidationError as exc:
            raise HTTPException(422, str(exc)) from exc
    else:
        local = None

    start, end = _source_range(req, campaign_source)
    options.update(
        source_start_seconds=start,
        source_end_seconds=end,
        clips_per_video=req.clips_per_video,
        background_category=req.background,
        dopamine_level=req.dopamine,
        auto_upload_requested=req.auto_upload if "auto_upload" in req.model_fields_set else None,
        immediate_upload_requested=req.immediate_upload,
    )
    options["collaborators"] = validate_collaboration(
        options.get("campaign"),
        options.get("collaborators", []),
        options.get("native_collaboration", False),
    )
    return links, local, options


def review_updates(req: JobPatchRequest, job: Job) -> tuple[dict[str, Any], bool]:
    options = job_preferences(req) | shorts_options(req)
    if "collaborators" in options or "native_collaboration" in options:
        options["collaborators"] = validate_collaboration(
            job.campaign,
            options.get("collaborators", job.collaborators),
            options.get("native_collaboration", job.native_collaboration),
        )
    native_audio = job.native_sound_mode != "off"
    next_native_audio = options.get("native_sound_mode", job.native_sound_mode) != "off"
    needs_rerender = (
        any(
            getattr(job, key) != options[key]
            for key in (STUDIO_RENDER_FIELDS | {"clips_only", "audio_cleanup"}) & options.keys()
        )
        or native_audio != next_native_audio
    )
    return options, needs_rerender
