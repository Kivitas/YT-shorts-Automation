"""Local campaign records and authorized source media for Shorts Studio."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, BinaryIO, Literal
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from autoshorts.core.exceptions import InvalidURLError

if TYPE_CHECKING:
    import sqlite3

    from autoshorts.core.state_manager import StateManager

_CAMPAIGN_ID = re.compile(r"[a-f0-9]{32}\Z")
_HANDLE = re.compile(r"[\w.\-·]{3,30}\Z")
_CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}\Z")
_HASHTAG = re.compile(r"\w{1,90}\Z")
_VIDEO_TYPES = {".mp4", ".mov", ".mkv", ".webm"}
_MAX_MEDIA_BYTES = 2 * 1024**3
_MAX_CLIP_TIME = 30 * 24 * 60 * 60


class CampaignValidationError(ValueError):
    """A campaign command references an invalid or unavailable source."""


class CampaignMediaTooLarge(CampaignValidationError):
    """An authorized local source exceeds the upload size limit."""


def _normalize_handle(raw: str) -> str:
    value = raw.strip().removeprefix("@")
    if not _HANDLE.fullmatch(value) or not any(ch.isalnum() for ch in value):
        raise ValueError("Enter a YouTube handle such as @creator")
    return f"@{value}"


def _normalize_hashtag(raw: str) -> str:
    value = raw.strip().removeprefix("#")
    if not _HASHTAG.fullmatch(value):
        raise ValueError("Enter a hashtag without spaces, such as #Shorts")
    return f"#{value}"


def _web_reference(raw: str | None) -> str | None:
    if not raw:
        return None
    parsed = urlsplit(raw)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or re.search(r"\s", raw)
    ):
        raise ValueError("Enter an HTTP or HTTPS source link without login credentials")
    return raw


def _new_id() -> str:
    return uuid4().hex


class CampaignCollaborator(BaseModel):
    """Local collaborator identity and optional YouTube channel destination."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    display_name: str = Field(min_length=1, max_length=100)
    role: str | None = Field(default=None, max_length=100)
    youtube_handle: str | None = Field(default=None, max_length=31)
    youtube_channel_id: str | None = Field(default=None, max_length=24)

    @field_validator("youtube_handle")
    @classmethod
    def normalize_handle(cls, value: str | None) -> str | None:
        return _normalize_handle(value) if value else None

    @field_validator("youtube_channel_id")
    @classmethod
    def validate_channel(cls, value: str | None) -> str | None:
        if value and not _CHANNEL_ID.fullmatch(value):
            raise ValueError("Enter a YouTube channel ID starting with UC")
        return value or None


def unique_collaborators(
    collaborators: list[CampaignCollaborator],
) -> list[CampaignCollaborator]:
    """Preserve roster order and combine rows with the same known channel or handle."""
    deduped: dict[int, CampaignCollaborator] = {}
    indexes: dict[tuple[str, str], int] = {}
    for next_index, collaborator in enumerate(collaborators):
        keys = _collaborator_keys(collaborator)
        matched = sorted({indexes[key] for key in keys if key in indexes})
        if not matched:
            deduped[next_index] = collaborator
            indexes.update(dict.fromkeys(keys, next_index))
            continue

        index = matched[0]
        existing = deduped[index]
        for duplicate in matched[1:]:
            existing = _merge_collaborators(existing, deduped.pop(duplicate))
            indexes = {
                key: (index if prior == duplicate else prior) for key, prior in indexes.items()
            }
        deduped[index] = _merge_collaborators(existing, collaborator)
        indexes.update(dict.fromkeys(keys, index))
    return list(deduped.values())


def _merge_collaborators(
    existing: CampaignCollaborator, other: CampaignCollaborator
) -> CampaignCollaborator:
    if (
        existing.youtube_channel_id
        and other.youtube_channel_id
        and existing.youtube_channel_id != other.youtube_channel_id
    ):
        raise ValueError("A YouTube handle is linked to conflicting channel IDs")
    return existing.model_copy(
        update={
            "role": existing.role or other.role,
            "youtube_handle": existing.youtube_handle or other.youtube_handle,
            "youtube_channel_id": existing.youtube_channel_id or other.youtube_channel_id,
        }
    )


def _collaborator_keys(collaborator: CampaignCollaborator) -> list[tuple[str, str]]:
    keys = []
    if collaborator.youtube_handle:
        keys.append(("handle", collaborator.youtube_handle.casefold()))
    if collaborator.youtube_channel_id:
        keys.append(("channel", collaborator.youtube_channel_id))
    return keys


SourceId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
ClipTime = Annotated[float, Field(ge=0, le=_MAX_CLIP_TIME, allow_inf_nan=False)]


class CampaignSource(BaseModel):
    """Approved source reference, optional uploaded master, and permitted time bounds."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    id: SourceId = Field(default_factory=_new_id)
    url: str | None = Field(default=None, max_length=2048, repr=False)
    title: str = Field(default="", max_length=200)
    allowed_start: ClipTime | None = None
    allowed_end: ClipTime | None = None
    media_id: SourceId | None = None

    _validate_url = field_validator("url")(_web_reference)

    @model_validator(mode="after")
    def validate_source(self) -> CampaignSource:
        if not self.url and not self.media_id:
            raise ValueError("Add a source link or upload an authorized video")
        if self.allowed_end is not None and self.allowed_end <= (self.allowed_start or 0):
            raise ValueError("Source end time must be after its start time")
        return self

    @property
    def youtube_url(self) -> str | None:
        """Return a canonical YouTube ingestion URL for directly supported references."""
        if not self.url:
            return None
        from autoshorts.discovery.url_validator import extract_video_id

        try:
            video_id = extract_video_id(self.url)
        except InvalidURLError:
            return None
        return f"https://www.youtube.com/watch?v={video_id}"

    @property
    def needs_upload(self) -> bool:
        """Indicate when the source needs an authorized local video, such as Frame.io."""
        return not self.media_id and self.youtube_url is None


class CampaignRules(BaseModel):
    """Brief settings that may be copied into a clip's campaign snapshot."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    provider: str = Field(default="other", min_length=1, max_length=60)
    brief: str = Field(default="", max_length=12000)
    required_mentions: list[str] = Field(default_factory=list, max_length=30)
    required_hashtags: list[str] = Field(default_factory=list, max_length=30)
    disclosure: Literal["none", "hashtag", "paid_promotion"] = "none"
    disclosure_hashtag: str = "#ad"
    allow_collaborators: bool = True
    require_collaboration: bool = False
    post_type: Literal["short"] = "short"

    @field_validator("required_mentions")
    @classmethod
    def normalize_mentions(cls, values: list[str]) -> list[str]:
        return list(
            {
                _normalize_handle(value).casefold(): _normalize_handle(value) for value in values
            }.values()
        )

    @field_validator("required_hashtags")
    @classmethod
    def normalize_hashtags(cls, values: list[str]) -> list[str]:
        return list(
            {
                _normalize_hashtag(value).casefold(): _normalize_hashtag(value) for value in values
            }.values()
        )

    @field_validator("disclosure_hashtag")
    @classmethod
    def normalize_disclosure_hashtag(cls, value: str) -> str:
        return _normalize_hashtag(value)

    @model_validator(mode="after")
    def validate_collaboration_rules(self) -> CampaignRules:
        if self.require_collaboration and not self.allow_collaborators:
            raise ValueError("Required collaboration must also be allowed")
        return self


class CampaignSnapshot(CampaignRules):
    """Job-specific rules without the campaign roster, source URLs, or external reference."""

    id: SourceId


class CampaignDraft(CampaignRules):
    """Editable campaign settings."""

    external_reference: str | None = Field(default=None, max_length=2048, repr=False)
    sources: list[CampaignSource] = Field(default_factory=list, max_length=100)
    collaborators: list[CampaignCollaborator] = Field(default_factory=list, max_length=100)

    _normalize_collaborators = field_validator("collaborators")(unique_collaborators)

    @field_validator("sources")
    @classmethod
    def validate_source_ids(cls, sources: list[CampaignSource]) -> list[CampaignSource]:
        if len({source.id for source in sources}) != len(sources):
            raise ValueError("Each campaign source must have a unique ID")
        return sources


class Campaign(CampaignDraft):
    """A saved campaign with timestamps and a soft archive flag."""

    id: SourceId
    archived: bool = False
    created_at: datetime
    updated_at: datetime

    def snapshot(self) -> CampaignSnapshot:
        payload = self.model_dump(include=set(CampaignSnapshot.model_fields))
        return CampaignSnapshot.model_validate(payload)


class CampaignMedia(BaseModel):
    """Public metadata for locally imported source media."""

    id: SourceId
    title: str
    duration: float


class CampaignStore:
    """SQLite campaign persistence with private media beside the state database."""

    def __init__(self, state_manager: StateManager) -> None:
        self._state = state_manager
        self._media_dir = state_manager.db_path.parent / "campaign_media"
        with self._write() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS campaigns (
                    id TEXT PRIMARY KEY,
                    archived INTEGER NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS campaign_media (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    duration REAL NOT NULL,
                    suffix TEXT NOT NULL
                );
                """
            )

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with closing(self._state._get_connection()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn

    def list(self, *, include_archived: bool = False) -> list[Campaign]:
        with closing(self._state._get_connection()) as conn:
            rows = conn.execute(
                """
                SELECT payload_json FROM campaigns
                WHERE (? OR archived = 0)
                ORDER BY updated_at DESC, id;
                """,
                (include_archived,),
            ).fetchall()
        return [Campaign.model_validate_json(row["payload_json"]) for row in rows]

    def get(self, campaign_id: str) -> Campaign | None:
        with closing(self._state._get_connection()) as conn:
            return self._get(conn, campaign_id)

    @staticmethod
    def _get(conn: sqlite3.Connection, campaign_id: str) -> Campaign | None:
        row = conn.execute(
            "SELECT payload_json FROM campaigns WHERE id = ?;", (campaign_id,)
        ).fetchone()
        return Campaign.model_validate_json(row["payload_json"]) if row else None

    @staticmethod
    def _save(conn: sqlite3.Connection, campaign: Campaign) -> None:
        conn.execute(
            """
            INSERT INTO campaigns (id, archived, updated_at, payload_json) VALUES (?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET archived = excluded.archived,
                updated_at = excluded.updated_at, payload_json = excluded.payload_json;
            """,
            (
                campaign.id,
                campaign.archived,
                campaign.updated_at.isoformat(),
                campaign.model_dump_json(),
            ),
        )

    def _validate_media(self, conn: sqlite3.Connection, sources: Sequence[CampaignSource]) -> None:
        for source in sources:
            if not source.media_id:
                continue
            record = self._media_record(conn, source.media_id)
            if record is None or not self._media_path(record).is_file():
                raise CampaignValidationError(
                    "An uploaded source file is missing. Upload it again."
                )
            duration = record["duration"]
            if (source.allowed_start or 0) >= duration or (source.allowed_end or 0) > duration:
                raise CampaignValidationError("The allowed source range exceeds the uploaded video")

    def create(self, request: CampaignDraft) -> Campaign:
        now = datetime.now(UTC)
        campaign = Campaign(**request.model_dump(), id=_new_id(), created_at=now, updated_at=now)
        with self._write() as conn:
            self._validate_media(conn, request.sources)
            self._save(conn, campaign)
        return campaign

    def update(self, campaign_id: str, patch: Mapping[str, Any]) -> Campaign | None:
        with self._write() as conn:
            previous = self._get(conn, campaign_id)
            if previous is None:
                return None
            if previous.archived:
                raise CampaignValidationError("Archived campaigns can't be edited")
            draft = CampaignDraft.model_validate(
                previous.model_dump(include=set(CampaignDraft.model_fields)) | dict(patch)
            )
            self._validate_media(conn, draft.sources)
            campaign = Campaign(
                **draft.model_dump(),
                id=previous.id,
                created_at=previous.created_at,
                updated_at=datetime.now(UTC),
            )
            self._save(conn, campaign)
        return campaign

    def archive(self, campaign_id: str) -> Campaign | None:
        with self._write() as conn:
            campaign = self._get(conn, campaign_id)
            if campaign is not None and not campaign.archived:
                campaign = campaign.model_copy(
                    update={"archived": True, "updated_at": datetime.now(UTC)}
                )
                self._save(conn, campaign)
        return campaign

    @staticmethod
    def _media_record(conn: sqlite3.Connection, media_id: str) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT id, title, duration, suffix FROM campaign_media WHERE id = ?;", (media_id,)
        ).fetchone()

    def _media_path(self, record: sqlite3.Row) -> Path:
        return self._media_dir / f"{record['id']}{record['suffix']}"

    def resolve_media(self, media_id: str) -> Path:
        """Resolve a registered upload, never a caller-supplied filesystem path."""
        if not _CAMPAIGN_ID.fullmatch(media_id):
            raise CampaignValidationError("Unknown uploaded source. Upload the video again.")
        with closing(self._state._get_connection()) as conn:
            record = self._media_record(conn, media_id)
        if record is not None:
            path = self._media_path(record)
            if not path.is_symlink() and path.is_file():
                return path.resolve()
        raise CampaignValidationError("Unknown uploaded source. Upload the video again.")

    def import_media(self, content: BinaryIO, filename: str) -> CampaignMedia:
        name = Path(filename.replace("\\", "/").rsplit("/", 1)[-1])
        suffix = name.suffix.lower()
        if suffix not in _VIDEO_TYPES:
            raise CampaignValidationError("Choose an MP4, MOV, MKV, or WebM video")
        title = "".join(char for char in name.stem if char.isprintable()).strip()[:200]
        media_id = _new_id()
        self._media_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        destination = self._media_dir / f"{media_id}{suffix}"
        staged = self._media_dir / f".{media_id}.part{suffix}"
        try:
            with staged.open("xb") as output:
                size = 0
                while chunk := content.read(1024 * 1024):
                    size += len(chunk)
                    if size > _MAX_MEDIA_BYTES:
                        raise CampaignMediaTooLarge("The source video exceeds the 2 GiB limit")
                    output.write(chunk)
            duration = _probe_media(staged)
            record = CampaignMedia(id=media_id, title=title or "Local Video", duration=duration)
            with self._write() as conn:
                conn.execute(
                    "INSERT INTO campaign_media (id, title, duration, suffix) VALUES (?, ?, ?, ?);",
                    (media_id, record.title, duration, suffix),
                )
                staged.rename(destination)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        finally:
            staged.unlink(missing_ok=True)
        return record


def _probe_media(path: Path) -> float:
    # Reject disguised playlists and other text-based formats before probing local media.
    with path.open("rb") as media:
        header = media.read(12)
    if path.suffix in {".mp4", ".mov"}:
        valid_container = header[4:8] in {b"ftyp", b"moov", b"wide", b"mdat", b"free", b"skip"}
    else:
        valid_container = header.startswith(b"\x1aE\xdf\xa3")
    if not valid_container:
        raise CampaignValidationError("The uploaded file is not a supported video container")

    from autoshorts.media.downloader import probe_video_stream_info

    data = probe_video_stream_info(path)
    duration = float(data.get("duration") or 0)
    if not data.get("has_video") or not math.isfinite(duration) or duration <= 0:
        raise CampaignValidationError("The uploaded file is unreadable or lacks a video stream")
    return duration
