"""Campaign metadata and safeguards for completing native YouTube actions."""

from __future__ import annotations

import re
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from autoshorts.core.exceptions import InvalidURLError, QuotaExhaustedError, UploadError
from autoshorts.core.job_lock import JobLockedError, job_lock
from autoshorts.core.models import JobStatus, UploadResult
from autoshorts.core.paths import get_work_dir
from autoshorts.discovery.url_validator import extract_video_id, normalize_youtube_url
from autoshorts.uploader.description_builder import MAX_DESCRIPTION_BYTES
from autoshorts.uploader.errors import AuthError, QuotaExceededError

if TYPE_CHECKING:
    from collections.abc import Iterator

    from autoshorts.core.models import Job


def handoff_state(job: Job | None) -> dict[str, Any]:
    diagnostics = getattr(job, "diagnostics", None)
    if not isinstance(diagnostics, dict):
        return {}
    value = diagnostics.get("publish_handoff")
    return value if isinstance(value, dict) else {}


@contextmanager
def publication_lock(job_id: str) -> Iterator[Path]:
    """Serialize handoff confirmations and uploader dispatch for each clip."""
    try:
        # The pipeline can upload while it is still holding the render lock.
        with job_lock(get_work_dir() / job_id, f"{job_id}.publish") as path:
            yield path
    except JobLockedError as exc:
        raise UploadError("This clip already has a publishing operation in progress.") from exc


def creator_invites(job: Job | None) -> list[dict[str, Any]]:
    invites = handoff_state(job).get("invites", {})
    entries = []
    for collaborator in getattr(job, "collaborators", ()) or ():
        handle = collaborator.youtube_handle
        channel_id = collaborator.youtube_channel_id
        if not (handle or channel_id):
            continue
        key = channel_id or (handle or "").casefold()
        entries.append(
            {
                "key": key,
                "display_name": collaborator.display_name,
                "youtube_handle": handle,
                "youtube_channel_id": channel_id,
                "status": invites.get(key, "pending"),
            }
        )
    return entries


def has_paid_promotion(job: Job | None) -> bool:
    return getattr(getattr(job, "campaign", None), "disclosure", None) == "paid_promotion"


def published_video_url(job: Job | None) -> str | None:
    result = getattr(job, "upload_result", None)
    if isinstance(result, UploadResult) and result.verification_kind != "local_export":
        try:
            return f"https://youtube.com/shorts/{extract_video_id(result.video_id)}"
        except InvalidURLError:
            return None
    return None


def automatic_upload_blocker(
    job: Job | None, *, default_upload_mode: str | None = None
) -> str | None:
    """Return the backend reason a job must stay out of automatic upload."""
    if job is None:
        return None
    if render_is_stale(job):
        return "Render the edited clip before publishing."
    if published_video_url(job):
        return "A YouTube video is already recorded for this clip."
    state = handoff_state(job)
    if state.get("delivery_unknown") is True:
        return "Check YouTube for the previous upload before trying again."
    if getattr(job, "native_sound_mode", None) in ("manual", "recommend"):
        if state.get("sound_status") != "skipped":
            return "Finish in YouTube to add the selected Shorts sound."
    campaign = getattr(job, "campaign", None)
    require_collaboration = getattr(campaign, "require_collaboration", False) is True
    if require_collaboration or getattr(job, "native_collaboration", False) is True:
        invites = creator_invites(job)
        if require_collaboration or not invites or any(i["status"] != "skipped" for i in invites):
            return "Finish in YouTube Studio to invite the selected collaborators."
    mode = getattr(job, "upload_mode", None) or default_upload_mode
    if has_paid_promotion(job) and mode == "studio":
        return "Apply the paid promotion label in YouTube Studio before confirming publication."
    return None


def render_is_stale(job: Job | None) -> bool:
    diagnostics = getattr(job, "diagnostics", None)
    if not isinstance(diagnostics, dict):
        return False
    clip_window = diagnostics.get("clip_window")
    review = diagnostics.get("studio_review")
    return (isinstance(clip_window, dict) and clip_window.get("pending") is True) or (
        isinstance(review, dict) and review.get("rerender_required") is True
    )


def approved_video(job: Job) -> Path | None:
    if render_is_stale(job):
        return None
    if job.status not in (JobStatus.READY_FOR_REVIEW, JobStatus.SCHEDULED, JobStatus.COMPLETED):
        return None
    if not job.rendered_video_path:
        return None
    path = Path(job.rendered_video_path)
    return path if path.suffix.lower() == ".mp4" and path.is_file() else None


def public_source_link(value: str | None) -> str:
    """Use a canonical YouTube watch URL or omit the source from public metadata."""
    if not value:
        return ""
    try:
        return normalize_youtube_url(value)
    except InvalidURLError:
        return ""


def apply_campaign_metadata(job: Job, description: str, hashtags: list[str] | None = None) -> str:
    """Dedupe protected metadata and keep it inside YouTube's description byte limit."""
    campaign = getattr(job, "campaign", None)
    mentions = list(getattr(campaign, "required_mentions", ()))
    required_hashtags = list(getattr(campaign, "required_hashtags", ()))
    if getattr(campaign, "disclosure", None) == "hashtag":
        required_hashtags.append(campaign.disclosure_hashtag)

    protected: dict[str, str] = {}
    for tag in [*mentions, *required_hashtags, *(hashtags or ())]:
        protected.setdefault(tag.casefold(), tag)
    if not protected and campaign is None:
        return description

    # Only remove full tags/mentions. An address or a more specific tag can share a prefix.
    for tag in protected.values():
        pattern = (
            rf"(?<![\w#@]){re.escape(tag)}(?![\w.-])"
            if tag.startswith("@")
            else (rf"(?<![\w#@]){re.escape(tag)}(?!\w)")
        )
        description = re.sub(pattern, "", description, flags=re.IGNORECASE)
    description = "\n".join(line.strip() for line in description.splitlines()).strip()
    footer = ("\n\n" if description else "") + " ".join(protected.values())
    budget = MAX_DESCRIPTION_BYTES - len(footer.encode("utf-8"))
    if budget < 0:
        raise UploadError("The campaign's required metadata exceeds YouTube's description limit.")
    return description.encode("utf-8")[:budget].decode("utf-8", "ignore").rstrip() + footer


def confirmed_video_url(value: str) -> str:
    """Validate the submitted final URL without fetching it or retaining tracking data."""
    try:
        parsed = urlparse(value.strip())
        if parsed.scheme != "https" or parsed.username or parsed.password:
            raise ValueError
        video_id = extract_video_id(value)
    except (InvalidURLError, ValueError) as exc:
        raise ValueError("Enter a valid HTTPS link to the uploaded YouTube Short.") from exc
    return f"https://youtube.com/shorts/{video_id}"


def select_job_uploader(mode: str | None, current: Any, config: Any, quota: Any) -> Any:
    """Honor an explicit job override without changing global runtime configuration."""
    from autoshorts.uploader.local_exporter import LocalExportUploader
    from autoshorts.uploader.studio_playwright import PlaywrightStudioUploader
    from autoshorts.uploader.youtube_api import YouTubeApiUploader

    if mode == "api" and not isinstance(current, YouTubeApiUploader):
        return YouTubeApiUploader(config=config, quota_tracker=quota)
    if mode == "studio" and not isinstance(current, PlaywrightStudioUploader):
        return PlaywrightStudioUploader(config=config)
    if mode == "local" and not isinstance(current, LocalExportUploader):
        return LocalExportUploader()
    return current


class YouTubeUploadUnavailable(UploadError):
    """The job has no locally configured YouTube upload target."""


def require_youtube_uploader(job: Job | None, *, default_mode: str | None, uploader: Any) -> None:
    """Check local upload prerequisites without refreshing a token or opening a browser."""
    from autoshorts.uploader.local_exporter import LocalExportUploader
    from autoshorts.uploader.studio_playwright import PlaywrightStudioUploader
    from autoshorts.uploader.youtube_api import YouTubeApiUploader

    if job is None:
        raise YouTubeUploadUnavailable("The clip is no longer available.")
    mode = job.upload_mode or default_mode
    if mode not in ("api", "youtube", "studio"):
        raise YouTubeUploadUnavailable("Choose a YouTube upload mode.")
    if uploader is None or isinstance(uploader, LocalExportUploader):
        raise YouTubeUploadUnavailable("Connect a YouTube uploader in Settings.")
    if isinstance(uploader, YouTubeApiUploader):
        if mode == "studio":
            raise YouTubeUploadUnavailable("Connect the YouTube Studio uploader in Settings.")
        if not uploader.has_local_authorization():
            raise YouTubeUploadUnavailable("Authorize the YouTube Data API in Settings.")
    if isinstance(uploader, PlaywrightStudioUploader):
        if mode != "studio":
            raise YouTubeUploadUnavailable("Connect the YouTube Data API uploader in Settings.")
        if not uploader.profile_dir.is_dir():
            raise YouTubeUploadUnavailable("Sign in to the YouTube Studio browser profile.")


@contextmanager
def track_remote_upload(job: Job | None, uploader: Any, state_mgr: Any) -> Iterator[None]:
    """Retain an uncertainty marker until a real published video ID is saved."""
    from autoshorts.uploader.studio_playwright import PlaywrightStudioUploader
    from autoshorts.uploader.youtube_api import YouTubeApiUploader

    network_upload = job is not None and isinstance(
        uploader, (YouTubeApiUploader, PlaywrightStudioUploader)
    )
    if network_upload and job is not None:
        job.record_diagnostic("publish_handoff", delivery_unknown=True)
        state_mgr.save_job(job)
    try:
        yield
    except (AuthError, QuotaExceededError, QuotaExhaustedError, FileNotFoundError):
        if network_upload and job is not None:
            job.record_diagnostic("publish_handoff", delivery_unknown=False)
            state_mgr.save_job(job)
        raise
