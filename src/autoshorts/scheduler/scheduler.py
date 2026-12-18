"""Daily Cap and Persistent Spread Scheduler for AutoShorts.

Enforces 50 Shorts/day cap, rolling max 7 uploads/hour limit, uniform random gaps,
active daytime window, sleep prevention, and catch-up rescheduling without bursting
(PLAN.md section 8.2 & 8.3).
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from autoshorts.core.config import SchedulerConfig, Settings, UploadConfig
from autoshorts.core.contracts import Cleaner, Uploader
from autoshorts.core.exceptions import AutoShortsError, QuotaExhaustedError, UploadError
from autoshorts.core.models import JobStatus, UploadResult, resolve_verification
from autoshorts.core.state_manager import StateManager
from autoshorts.quota.quota_tracker import QuotaTracker
from autoshorts.scheduler.originality import find_similar_title, resolve_altered_content
from autoshorts.scheduler.power_management import allow_system_sleep, prevent_system_sleep
from autoshorts.scheduler.slot_generator import SlotGenerator
from autoshorts.uploader.errors import QuotaExceededError
from autoshorts.uploader.handoff import (
    automatic_upload_blocker,
    handoff_state,
    has_paid_promotion,
    publication_lock,
    published_video_url,
    require_youtube_uploader,
    select_job_uploader,
    track_remote_upload,
)
from autoshorts.uploader.studio_playwright import PlaywrightStudioUploader
from autoshorts.uploader.verifier import YouTubeVerifier
from autoshorts.uploader.youtube_api import YouTubeApiUploader

logger = logging.getLogger(__name__)


class SchedulerRateLimitError(AutoShortsError):
    """Raised when an operation would violate the rolling hourly rate limit."""


class SchedulerCapError(AutoShortsError):
    """Raised when an operation would violate the daily upload ceiling."""


class SchedulerQuotaError(AutoShortsError):
    """Raised when an operation is attempted without available quota."""


class SchedulerClaimError(AutoShortsError):
    """Raised when a queue slot was claimed by another worker."""


class SpreadScheduler:
    """Persistent upload pacing and dispatch engine."""

    def __init__(
        self,
        state_manager: StateManager | None = None,
        quota_tracker: QuotaTracker | None = None,
        uploader: Uploader | None = None,
        config: Settings | None = None,
        scheduler_config: SchedulerConfig | None = None,
        clock: Callable[[], datetime] | None = None,
        rng: random.Random | None = None,
        state_mgr: StateManager | None = None,
        cleaner: Cleaner | None = None,
    ) -> None:
        """Initialize SpreadScheduler.

        Args:
            state_manager: SQLite StateManager for persistent queue storage.
            quota_tracker: Dual-bucket QuotaTracker for quota accounting.
            uploader: Configured Uploader implementation.
            config: Full application Settings.
            scheduler_config: Dedicated SchedulerConfig (optional).
            clock: Injectable clock returning datetime (defaults to UTC now).
            rng: Injectable random.Random instance for deterministic jitter.
            state_mgr: Alias for state_manager.
            cleaner: Optional transactional cleaner for post-upload deletion.
        """
        resolved_mgr = state_manager or state_mgr
        if resolved_mgr is None:
            raise ValueError("state_manager must be provided to SpreadScheduler")
        self.state_manager = resolved_mgr
        if quota_tracker is None:
            raise ValueError("quota_tracker must be provided to SpreadScheduler")
        self.quota_tracker = quota_tracker
        self.uploader = uploader
        self.cleaner = cleaner
        self.clock = clock or (lambda: datetime.now(UTC))
        self.rng = rng or random.Random()

        if scheduler_config is not None:
            self.settings = None
            self.config = scheduler_config
        elif config is not None:
            if hasattr(config, "scheduler"):
                self.settings = config
                self.config = config.scheduler
            elif isinstance(config, SchedulerConfig):
                self.settings = None
                self.config = config
            else:
                self.settings = config
                self.config = SchedulerConfig()
        else:
            self.settings = None
            self.config = SchedulerConfig()

        if self.settings and hasattr(self.settings, "upload") and hasattr(self.config, "upload"):
            try:
                self.config.upload = self.settings.upload
            except Exception:
                logger.debug("Ignored error", exc_info=True)

        self.slot_generator = SlotGenerator(
            config=self.config,
            min_gap_minutes=self.config.min_gap_minutes,
            max_gap_minutes=self.config.max_gap_minutes,
            active_window=self.config.active_window,
            rng=self.rng,
            clock=self.clock,
        )

    @property
    def upload_config(self) -> UploadConfig:
        """Return active UploadConfig from settings or scheduler config."""
        if self.settings and hasattr(self.settings, "upload"):
            return self.settings.upload
        if hasattr(self.config, "upload") and self.config.upload is not None:
            return self.config.upload
        return UploadConfig()

    def _upload_mode(self) -> str:
        """Return the active upload mode ('api', 'studio' or 'local')."""
        return str(getattr(self.upload_config, "mode", "api"))

    def _quota_fallback_mode(self) -> str:
        """Return the quota-exhaustion fallback that applies to scheduler dispatch.

        An explicit upload.quota_exhausted_fallback wins. Otherwise the documented
        quota.exhaustion_fallback setting applies (it was previously ignored because
        UploadConfig has no value for it and the getattr default 'studio' was used).
        """
        upload_cfg = self.upload_config
        if "quota_exhausted_fallback" in getattr(upload_cfg, "model_fields_set", set()):
            return str(upload_cfg.quota_exhausted_fallback)
        return str(self.quota_tracker.fallback_mode)

    # -------------------------------------------------------------------------
    # Core Constraints Checks
    # -------------------------------------------------------------------------

    def check_rolling_hour_limit(self, now: datetime | None = None) -> bool:
        """Return True if completed uploads in the preceding 60 minutes are < max_per_rolling_hour (7)."""
        current_time = now or self.clock()
        one_hour_ago = current_time - timedelta(hours=1)
        recent_count = self.state_manager.count_uploads_since(one_hour_ago)
        return recent_count < self.config.max_per_rolling_hour

    def check_daily_cap(self, date_pt: str | None = None) -> bool:
        """Return True if uploads on current Pacific Time date are < daily_upload_cap (50)."""
        completed = self.quota_tracker.get_completed_uploads_today(date_pt)
        return completed < self.effective_daily_cap()

    def effective_daily_cap(self) -> int:
        """Daily cap after applying the originality budget (the stricter limit wins)."""
        cap = self.config.daily_upload_cap
        orig = getattr(self.config, "originality", None)
        if orig is not None and orig.enabled:
            cap = min(cap, orig.max_daily_uploads)
        return cap

    def is_within_active_window(self, dt: datetime | None = None) -> bool:
        """Return True if given timestamp falls within active daytime window."""
        return self.slot_generator.is_within_active_window(dt or self.clock())

    # -------------------------------------------------------------------------
    # Queue Management
    # -------------------------------------------------------------------------

    def enqueue(
        self,
        job_id: str,
        video_path: Path | str,
        title: str,
        description: str,
        tags: list[str] | None = None,
        privacy_status: str = "unlisted",
        target_time: datetime | None = None,
        **kwargs: Any,
    ) -> datetime:
        """Enqueue a rendered Short for upload.

        If target_time is None, computes a jittered slot after the last pending slot or now.
        Returns the assigned scheduled_time.
        """
        blocker = automatic_upload_blocker(
            self.state_manager.get_job(job_id), default_upload_mode=self._upload_mode()
        )
        if blocker:
            raise UploadError(blocker)
        now = self.clock()
        similar_delay = self._originality_delay(job_id, title)
        if target_time is None:
            pending = self.state_manager.get_pending_scheduled_slots()
            if pending:
                # Anchor after the last scheduled slot
                last_slot_str = pending[-1]["scheduled_time"]
                last_time = datetime.fromisoformat(last_slot_str)
                if last_time.tzinfo is None and now.tzinfo is not None:
                    last_time = last_time.replace(tzinfo=UTC)
                # Never anchor in the past: a stale tail slot would yield an already-overdue slot.
                if last_time.tzinfo is not None and now.tzinfo is None:
                    now_cmp = now.replace(tzinfo=UTC)
                else:
                    now_cmp = now
                anchor = max(last_time, now_cmp)
                scheduled_time = self.slot_generator.next_slot_after(anchor)
            else:
                scheduled_time = self.slot_generator.next_slot_after(now)
        else:
            scheduled_time = target_time
        if similar_delay:
            scheduled_time = scheduled_time + similar_delay

        jitter_min = int((self.config.max_gap_minutes + self.config.min_gap_minutes) / 2)
        self.state_manager.enqueue_for_upload(
            job_id=job_id,
            video_path=str(video_path),
            title=title,
            description=description,
            scheduled_time=scheduled_time,
            slot_jitter_minutes=jitter_min,
            privacy_status=privacy_status,
            tags=tags,
        )
        logger.info(f"Enqueued job {job_id} for upload at {scheduled_time.isoformat()}.")
        return scheduled_time

    def _originality_delay(self, job_id: str, title: str) -> timedelta | None:
        """Flag a near-duplicate title; return a delay when ``block_similar`` is enabled."""
        orig = getattr(self.config, "originality", None)
        if orig is None or not orig.enabled:
            return None
        recent = self.state_manager.get_recent_slot_titles(
            limit=orig.similarity_lookback, exclude_job_id=job_id
        )
        match = find_similar_title(title, recent, orig.max_title_similarity)
        if match is None:
            return None
        logger.warning(
            "Job %s title %r is %.0f%% similar to recent upload %r (repetitive-content risk).",
            job_id,
            title,
            match[1] * 100,
            match[0],
        )
        job = self.state_manager.get_job(job_id)
        if job is not None:
            job.diagnostics["originality_flag"] = {
                "similar_to": match[0],
                "score": round(match[1], 3),
            }
            self.state_manager.save_job(job)
        # Push the duplicate a few hours back so similar posts are not published back-to-back.
        return timedelta(hours=4) if orig.block_similar else None

    # -------------------------------------------------------------------------
    # Controls (Pause, Resume, Upload Now)
    # -------------------------------------------------------------------------

    def is_paused(self) -> bool:
        """Return True if scheduler is paused."""
        return self.state_manager.is_scheduler_paused()

    def pause(self) -> None:
        """Pause scheduler and release OS sleep lock."""
        self.state_manager.set_scheduler_paused(True)
        allow_system_sleep()
        logger.info("Scheduler paused; system sleep allowed.")

    def resume(self) -> None:
        """Resume scheduler."""
        self.state_manager.set_scheduler_paused(False)
        logger.info("Scheduler resumed.")

    def upload_now(self, job_id: str, *, require_youtube: bool = False) -> UploadResult:
        """Force-dispatch a queued upload immediately, strictly respecting caps."""
        now = self.clock()

        # Enforce rate limits and caps
        if not self.check_daily_cap():
            raise SchedulerCapError(
                f"Cannot upload now: Daily cap ({self.config.daily_upload_cap}) reached for today."
            )

        if not self.check_rolling_hour_limit(now):
            raise SchedulerRateLimitError(
                f"Cannot upload now: Rolling hourly limit ({self.config.max_per_rolling_hour}/hr) reached."
            )

        job = self.state_manager.get_job(job_id)
        blocker = automatic_upload_blocker(job, default_upload_mode=self._upload_mode())
        if blocker:
            raise UploadError(blocker)
        mode = getattr(job, "upload_mode", None) or self._upload_mode()
        if mode not in ("local", "studio") and not self.quota_tracker.can_upload():
            raise SchedulerQuotaError(
                "Cannot upload now: Upload quota bucket exhausted or reserved for retries."
            )

        if not self.uploader:
            raise AutoShortsError("No Uploader configured for scheduler.")

        # Find slot in database
        pending = self.state_manager.get_pending_scheduled_slots()
        slot = next((s for s in pending if s["job_id"] == job_id), None)
        if not slot:
            raise AutoShortsError(f"Job {job_id} not found in pending scheduler queue.")

        return self._dispatch_slot(slot, require_youtube=require_youtube)

    # -------------------------------------------------------------------------
    # Catch-Up Logic After PC Sleep / Wake
    # -------------------------------------------------------------------------

    def sanitize_missed_slots(self, now: datetime | None = None) -> int:
        """Identify slots that expired in the past and reschedule without bursting.

        Returns:
            Number of overdue slots adjusted.
        """
        current_time = now or self.clock()
        pending = self.state_manager.get_pending_scheduled_slots()
        if not pending:
            return 0

        # Define expiration threshold: slot is > 15 minutes in the past
        threshold = current_time - timedelta(minutes=15)
        overdue_slots = []
        for s in pending:
            slot_time = datetime.fromisoformat(s["scheduled_time"])
            if slot_time.tzinfo is None and current_time.tzinfo is not None:
                slot_time = slot_time.replace(tzinfo=UTC)
            elif slot_time.tzinfo is not None and current_time.tzinfo is None:
                current_time = current_time.replace(tzinfo=UTC)
            if slot_time < threshold:
                overdue_slots.append(s)

        if not overdue_slots:
            return 0

        logger.warning(
            f"Detected {len(overdue_slots)} overdue slot(s) after system downtime or sleep. "
            f"Applying catch-up policy '{self.config.catch_up_policy}'."
        )

        if self.config.catch_up_policy == "drop_expired":
            for s in overdue_slots:
                self.state_manager.update_scheduled_slot_status(s["job_id"], "SKIPPED")
            return len(overdue_slots)

        # Reschedule policy: spread overdue items into future slots starting from now + random gap
        rescheduled_anchor = current_time
        for s in overdue_slots:
            next_time = self.slot_generator.next_slot_after(rescheduled_anchor)
            # Re-enqueue with updated scheduled_time
            tags_list = s["tags"].split(",") if s.get("tags") else []
            self.state_manager.enqueue_for_upload(
                job_id=s["job_id"],
                video_path=s["video_path"],
                title=s["title"],
                description=s["description"],
                scheduled_time=next_time,
                slot_jitter_minutes=s["slot_jitter_minutes"],
                privacy_status=s["privacy_status"],
                tags=tags_list,
            )
            rescheduled_anchor = next_time

        return len(overdue_slots)

    # -------------------------------------------------------------------------
    # Scheduler Tick
    # -------------------------------------------------------------------------

    def run_tick(self) -> UploadResult | None:
        """Execute a single scheduler loop iteration.

        Checks power management, active window, rate limits, quota, and dispatches due slot.
        """
        # 1. Check if paused
        if self.is_paused():
            allow_system_sleep()
            return None

        pending = self._automatic_slots()
        if not pending:
            allow_system_sleep()
            return None

        now = self.clock()

        # 2. Check active daytime window
        if not self.is_within_active_window(now):
            logger.debug("Outside active daytime window; idling.")
            allow_system_sleep()
            return None

        # 3. Inside active window with pending slots: prevent PC sleep
        if self.config.prevent_sleep:
            prevent_system_sleep()

        # 4. Handle any overdue slots (catch-up logic after PC sleep)
        self.sanitize_missed_slots(now)

        # Refresh pending slots after sanitization
        pending = self._automatic_slots()
        if not pending:
            return None

        next_slot = pending[0]
        slot_time = datetime.fromisoformat(next_slot["scheduled_time"])
        if slot_time.tzinfo is None and now.tzinfo is not None:
            slot_time = slot_time.replace(tzinfo=UTC)
        elif slot_time.tzinfo is not None and now.tzinfo is None:
            now = now.replace(tzinfo=UTC)

        # Check if earliest slot is due
        if now < slot_time:
            logger.debug(f"Earliest slot {next_slot['job_id']} not due yet ({slot_time} > {now}).")
            return None

        # Slot is due! Check constraints before dispatch
        if not self.check_daily_cap():
            logger.warning("Daily upload cap (50) reached for quota day. Holding queue.")
            return None

        if not self.check_rolling_hour_limit(now):
            logger.info("Rolling hourly rate limit (7/hr) reached. Deferring dispatch.")
            return None

        # Local export never spends the YouTube upload bucket, so it is not quota-gated.
        queued_job = self.state_manager.get_job(next_slot["job_id"])
        mode = getattr(queued_job, "upload_mode", None) or self._upload_mode()
        if mode != "local" and not self.quota_tracker.can_upload():
            fallback_mode = self._quota_fallback_mode()
            if fallback_mode != "studio":
                logger.warning(f"Upload bucket budget unavailable. Fallback: {fallback_mode}.")
                return None
            logger.info(
                "Upload bucket quota exhausted, but fallback is 'studio'. Proceeding with Studio dispatch."
            )

        if not self.uploader:
            logger.error("No Uploader configured for scheduler. Cannot dispatch slot.")
            return None

        try:
            return self._dispatch_slot(next_slot)
        except SchedulerClaimError as exc:
            logger.info("%s", exc)
            return None

    def _automatic_slots(self) -> list[dict[str, Any]]:
        return [
            slot
            for slot in self.state_manager.get_pending_scheduled_slots()
            if not automatic_upload_blocker(
                self.state_manager.get_job(slot["job_id"]), default_upload_mode=self._upload_mode()
            )
        ]

    def _dispatch_slot(
        self, slot: dict[str, Any], *, require_youtube: bool = False
    ) -> UploadResult:
        """Internal worker method to upload and record results for a slot."""
        job_id = slot["job_id"]
        with publication_lock(job_id):
            job = self.state_manager.get_job(job_id)
            blocker = automatic_upload_blocker(job, default_upload_mode=self._upload_mode())
            if blocker:
                raise UploadError(blocker)
            uploader = select_job_uploader(
                getattr(job, "upload_mode", None),
                self.uploader,
                self.settings or self.config,
                self.quota_tracker,
            )
            if require_youtube:
                require_youtube_uploader(job, default_mode=self._upload_mode(), uploader=uploader)
            slot_id = slot.get("id") or job_id
            claim = getattr(self.state_manager, "claim_scheduled_slot", None)
            if claim is not None and not claim(slot_id):
                raise SchedulerClaimError(f"Job {job_id} queue slot is no longer available.")
            return self._dispatch_slot_locked(slot, uploader)

    def _dispatch_slot_locked(
        self, slot: dict[str, Any], uploader_to_use: Uploader
    ) -> UploadResult:
        job_id = slot["job_id"]
        video_path = Path(slot["video_path"])
        title = slot["title"]
        description = slot["description"]
        tags = slot["tags"].split(",") if slot.get("tags") else []
        privacy = slot["privacy_status"]

        self.state_manager.update_scheduled_slot_status(job_id, "UPLOADING")
        job = self.state_manager.get_job(job_id)
        if job:
            if job.status == JobStatus.SCHEDULED:
                self.state_manager.update_job_status(job_id, JobStatus.UPLOADING)
            elif job.status != JobStatus.UPLOADING:
                # Force status to SCHEDULED then UPLOADING if test or queue set it otherwise
                job.status = JobStatus.SCHEDULED
                self.state_manager.save_job(job)
                self.state_manager.update_job_status(job_id, JobStatus.UPLOADING)

        upload_cfg = self.upload_config
        fallback_mode = self._quota_fallback_mode()
        default_privacy = (
            getattr(upload_cfg, "default_privacy_status", None)
            or getattr(upload_cfg, "privacy_status", None)
            or privacy
            or "unlisted"
        )

        paid = has_paid_promotion(job)
        fell_back_to_studio = False
        effective_privacy = privacy

        is_yt_api = (
            isinstance(uploader_to_use, YouTubeApiUploader)
            or type(uploader_to_use).__name__ == "YouTubeApiUploader"
        )

        # Pre-upload check: if API quota exhausted and fallback is studio
        if (
            is_yt_api
            and not self.quota_tracker.can_upload()
            and fallback_mode == "studio"
            and not paid
        ):
            logger.warning(
                "YouTube API quota exhausted (can_upload is False) for job %s. "
                "Falling back to YouTube Studio automation.",
                job_id,
            )
            self.state_manager.record_stage_start(job_id, "studio_fallback")
            uploader_to_use = PlaywrightStudioUploader(config=self.settings or self.config)
            fell_back_to_studio = True
            effective_privacy = default_privacy

        # Collect job metadata for complete forwarding
        job_obj = self.state_manager.get_job(job_id)
        category_id = getattr(job_obj, "category_id", None) or getattr(
            upload_cfg, "category_id", "24"
        )
        altered_content = resolve_altered_content(job_obj, upload_cfg)
        publish_at = getattr(job_obj, "publish_at", None) or getattr(upload_cfg, "publish_at", None)
        playlist_id = getattr(job_obj, "playlist_id", None) or getattr(
            upload_cfg, "playlist_id", None
        )
        auto_pin_comment = getattr(job_obj, "auto_pin_comment", None)
        if auto_pin_comment is None:
            auto_pin_comment = getattr(upload_cfg, "auto_pin_comment", False)
        pin_comment_text = getattr(job_obj, "pin_comment_text", None) or getattr(
            upload_cfg, "pin_comment_text", None
        )
        thumbnail_path = None
        if (
            hasattr(job_obj, "thumbnail_path")
            and job_obj.thumbnail_path
            and Path(job_obj.thumbnail_path).is_file()
        ):
            thumbnail_path = Path(job_obj.thumbnail_path)
        elif (
            job_obj
            and job_obj.selected_clips
            and getattr(job_obj.selected_clips[0], "thumbnail_path", None)
        ):
            tp = Path(job_obj.selected_clips[0].thumbnail_path)
            if tp.is_file():
                thumbnail_path = tp

        try:
            try:
                kwargs: dict[str, Any] = {
                    "path": video_path,
                    "title": title,
                    "description": description,
                    "tags": tags,
                    "privacy": effective_privacy,
                }
                if isinstance(uploader_to_use, PlaywrightStudioUploader):
                    kwargs["privacy_status"] = effective_privacy

                is_short = getattr(job_obj, "is_short", True) if job_obj is not None else True
                extra_sched_kwargs = {
                    "category_id": category_id,
                    "altered_content": altered_content,
                    "publish_at": publish_at,
                    "playlist_id": playlist_id,
                    "auto_pin_comment": auto_pin_comment,
                    "pin_comment_text": pin_comment_text,
                    "thumbnail_path": thumbnail_path,
                    "is_short": is_short,
                }
                if paid:
                    extra_sched_kwargs["paid_product_placement"] = True
                try:
                    import inspect

                    sig = inspect.signature(uploader_to_use.upload)
                    has_varkw = any(
                        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                    )
                    for k, v in extra_sched_kwargs.items():
                        if v is not None and (has_varkw or k in sig.parameters):
                            kwargs[k] = v
                except Exception:
                    kwargs.update({k: v for k, v in extra_sched_kwargs.items() if v is not None})

                with track_remote_upload(job_obj, uploader_to_use, self.state_manager):
                    result = uploader_to_use.upload(**kwargs)
            except Exception as up_err:
                is_quota_err = isinstance(up_err, (QuotaExceededError, QuotaExhaustedError))
                if (
                    is_quota_err
                    and fallback_mode == "studio"
                    and not fell_back_to_studio
                    and not paid
                ):
                    logger.warning(
                        "Encountered quota exhaustion error (%s) for job %s. "
                        "Falling back to YouTube Studio automation.",
                        up_err,
                        job_id,
                    )
                    self.state_manager.record_stage_start(job_id, "studio_fallback")
                    uploader_to_use = PlaywrightStudioUploader(config=self.settings or self.config)
                    fell_back_to_studio = True
                    effective_privacy = default_privacy
                    with track_remote_upload(job_obj, uploader_to_use, self.state_manager):
                        result = uploader_to_use.upload(
                            path=video_path,
                            title=title,
                            description=description,
                            tags=tags,
                            privacy=effective_privacy,
                            privacy_status=effective_privacy,
                        )
                else:
                    raise

            if not result.video_id or getattr(result, "success", True) is False:
                raise UploadError(f"Uploader returned no successful upload for job {job_id}.")
            if job_obj:
                job_obj.upload_result = result
                if published_video_url(job_obj) and handoff_state(job_obj).get("delivery_unknown"):
                    job_obj.record_diagnostic("publish_handoff", delivery_unknown=False)
                self.state_manager.save_job(job_obj)

            # Record quota spend if API quota was consumed
            # Only a YouTube API upload spends quota; local export and Studio automation do not.
            api_quota_spent = is_yt_api and not fell_back_to_studio
            if api_quota_spent and getattr(uploader_to_use, "quota_tracker", None) is None:
                self.quota_tracker.record_upload(1)

            # Verify if applicable
            job = self.state_manager.get_job(job_id)
            if job and job.status == JobStatus.UPLOADING:
                self.state_manager.update_job_status(job_id, JobStatus.VERIFYING)

            # The video is already live: a verification error must never fail the slot, because a
            # retry would upload the same video a second time.
            try:
                if type(uploader_to_use).__name__ == "FakeUploader":
                    verified = uploader_to_use.verify(result.video_id)
                else:
                    verifier = YouTubeVerifier(uploader_to_use)
                    verified = verifier.poll_until_verified(
                        result.video_id, max_retries=6, delay_sec=3.0
                    )
            except Exception as verify_err:
                logger.warning(
                    "Verification raised after upload of %s: %s",
                    result.video_id,
                    verify_err,
                    exc_info=True,
                )
                verified = False
                result.verification_note = f"Upload succeeded but verification failed: {verify_err}"

            # Same verification contract as the immediate-upload path: a DOM-scraped Studio
            # result is "queried", never "confirmed".
            declared_kind = getattr(uploader_to_use, "last_verification_kind", None)
            kind, confirmed = resolve_verification(declared_kind, bool(verified))
            result.verified = confirmed
            result.verification_kind = kind  # type: ignore[assignment]
            if kind == "studio_dom":
                result.verification_note = (
                    "Studio browser automation succeeded but the result was read from the "
                    "Studio DOM. Confirm the video manually before treating it as published."
                )

            if (
                verified
                and api_quota_spent
                and getattr(uploader_to_use, "quota_tracker", None) is None
            ):
                self.quota_tracker.record_general(1)

            if fell_back_to_studio:
                if isinstance(result.raw_response, dict):
                    result.raw_response["fallback"] = "studio_automation"
                    result.raw_response["fallback_reason"] = "quota_exhausted"

            quota_spent = 1 if api_quota_spent else 0
            # Branch on the raw check, not result.verified: a Studio DOM check is "queried" (not
            # confirmed) yet still a successful upload. Cleanup below stays gated on confirmation.
            if not verified:
                # The video is live, so the slot is not re-queued (that would upload a duplicate).
                # It is not COMPLETED either: it stays in the non-complete FAILED slot status so
                # an operator can confirm the video manually.
                logger.warning(
                    "Job %s: upload %s is NOT verified (verification=%s); slot marked FAILED "
                    "instead of COMPLETED. Confirm the video manually.",
                    job_id,
                    result.video_id,
                    result.verification_kind,
                )
                self.state_manager.update_scheduled_slot_status(
                    job_id=job_id,
                    status="FAILED",
                    youtube_video_id=result.video_id,
                    quota_spent=quota_spent,
                )
                job = self.state_manager.get_job(job_id)
                if job:
                    job.upload_result = result
                    job.error_message = (
                        f"Uploaded as {result.video_id} but not verified; confirm manually."
                    )
                    job.status = JobStatus.FAILED
                    self.state_manager.save_job(job)
                return result

            # Mark slot and job completed
            self.state_manager.update_scheduled_slot_status(
                job_id=job_id,
                status="COMPLETED",
                youtube_video_id=result.video_id,
                quota_spent=quota_spent,
            )
            job = self.state_manager.get_job(job_id)
            if job:
                job.upload_result = result
                job.status = JobStatus.COMPLETED
                self.state_manager.save_job(job)

            # Post-upload cleanup: delete video files from PC once verified
            if result.verified and self.cleaner:
                try:
                    self.cleaner.cleanup_job(
                        job_id, verified=True, upload_result=result, keep_master_mp4=False
                    )
                    job = self.state_manager.get_job(job_id)
                    if job:
                        job.rendered_video_path = None
                        job.preview_video_path = None
                        job.status = JobStatus.CLEANED
                        self.state_manager.save_job(job)
                    logger.info(f"Post-upload cleanup completed for job {job_id}.")
                except Exception as c_err:
                    logger.warning(
                        f"Post-upload cleanup encountered error for job {job_id}: {c_err}",
                        exc_info=True,
                    )

            logger.info(f"Successfully uploaded and verified job {job_id} as {result.video_id}.")
            return result
        except Exception as e:
            if isinstance(e, (QuotaExceededError, QuotaExhaustedError)):
                # The channel's daily upload limit is not a failure of this video. Keep the slot
                # queued and leave the job alone; the exhausted bucket stops dispatch until the reset.
                self.state_manager.update_scheduled_slot_status(job_id, "SCHEDULED")
                job = self.state_manager.get_job(job_id)
                if job:
                    job.status = JobStatus.SCHEDULED
                    self.state_manager.save_job(job)
                logger.warning(
                    "Upload limit reached for job %s; slot kept queued until the quota resets: %s",
                    job_id,
                    e,
                )
                raise
            self.state_manager.update_scheduled_slot_status(job_id, "FAILED")
            job = self.state_manager.get_job(job_id)
            if job:
                job.status = JobStatus.FAILED
                job.error_message = str(e)
                self.state_manager.save_job(job)
            logger.error(f"Failed to upload scheduled slot for job {job_id}: {e}", exc_info=True)
            raise
