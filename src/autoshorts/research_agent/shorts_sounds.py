"""Rank explicitly sourced YouTube Shorts chart observations."""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import httpx
from pydantic import BaseModel, Field, field_validator

if TYPE_CHECKING:
    from autoshorts.quota.quota_tracker import QuotaTracker

CHART_URL = "https://artists.youtube.com/charts/tracks"
CHART_METHOD = "https://support.google.com/youtube/answer/9014376"
FRESH_DAYS = 8
WEEKLY_GLOBAL_PLAYLIST = "PL4fGSI1pDJn6H1adzIM6ez64e8bHXKNTj"
WEEKLY_GLOBAL_TITLE = "Weekly Top Songs on Shorts - Global"
WEEKLY_GLOBAL_URL = f"https://www.youtube.com/playlist?list={WEEKLY_GLOBAL_PLAYLIST}"
YOUTUBE_API = "https://www.googleapis.com/youtube/v3"
PLAYLIST_CACHE_SECONDS = 15 * 60


class SoundObservation(BaseModel):
    """One track entry copied from an official public Shorts chart."""

    track: str = Field(min_length=1, max_length=200)
    artist: str = Field(min_length=1, max_length=200)
    region: str = Field(default="GLOBAL", pattern=r"^(GLOBAL|[A-Z]{2})$")
    chart_date: date
    rank: int = Field(ge=1, le=50)
    sound_url: str | None = Field(default=None, max_length=400)

    @field_validator("track", "artist", mode="before")
    @classmethod
    def trim_label(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("region", mode="before")
    @classmethod
    def normalize_region(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("chart_date")
    @classmethod
    def check_date(cls, value: date) -> date:
        if value > datetime.now(UTC).date():
            raise ValueError("Chart date cannot be in the future.")
        return value

    @field_validator("sound_url", mode="before")
    @classmethod
    def check_sound_page(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        if not (value := value.strip()):
            return None
        url = urlsplit(value)
        segments = url.path.strip("/").split("/")
        if (
            url.scheme != "https"
            or url.netloc not in {"www.youtube.com", "m.youtube.com", "youtube.com"}
            or len(segments) != 3
            or segments[0] != "source"
            or segments[2] != "shorts"
            or not segments[1]
        ):
            raise ValueError("Enter the native YouTube sound page URL, ending in /source/…/shorts.")
        sound_context = [(key, value) for key, value in parse_qsl(url.query) if key == "bp"]
        return url._replace(query=urlencode(sound_context), fragment="").geturl()


class ShortsSoundStore:
    """Use the same SQLite file as job state so chart observations survive restarts."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def initialize(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS shorts_sound_observations (
                    region TEXT NOT NULL,
                    chart_date TEXT NOT NULL,
                    rank INTEGER NOT NULL,
                    observation TEXT NOT NULL,
                    PRIMARY KEY (region, chart_date, rank)
                )
                """
            )

    def record(self, observation: SoundObservation) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(
                """
                INSERT INTO shorts_sound_observations (region, chart_date, rank, observation)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(region, chart_date, rank) DO UPDATE SET observation=excluded.observation
                """,
                (
                    observation.region,
                    observation.chart_date.isoformat(),
                    observation.rank,
                    observation.model_dump_json(),
                ),
            )

    def recommendations(self, region: str, *, today: date | None = None) -> dict[str, Any]:
        now = today or datetime.now(UTC).date()
        start = (now - timedelta(days=FRESH_DAYS)).isoformat()
        with closing(sqlite3.connect(self.db_path)) as conn:
            rows = conn.execute(
                """
                SELECT observation FROM shorts_sound_observations
                WHERE region IN (?, 'GLOBAL') AND chart_date >= ? AND chart_date <= ?
                ORDER BY region <> ?, chart_date DESC, rank
                """,
                (region, start, now.isoformat(), region),
            ).fetchall()

        candidates = []
        seen = set()
        for (raw,) in rows:
            observation = SoundObservation.model_validate_json(raw)
            key = (observation.track.casefold(), observation.artist.casefold())
            if key in seen:
                continue
            candidates.append(
                dict(
                    observation.model_dump(mode="json"),
                    source_url=CHART_URL,
                    source="uploader_chart_observation",
                )
            )
            seen.add(key)
            if len(candidates) == 3:
                break
        return {
            "candidates": candidates,
            "region": region,
            "chart_url": CHART_URL,
            "methodology_url": CHART_METHOD,
            "freshness_days": FRESH_DAYS,
            "message": (
                None
                if candidates
                else "No recent chart observations. Enter chart tracks or choose a sound in YouTube."
            ),
        }


class VerifiedWeeklyShortsPlaylist:
    """Read an opt-in pinned public playlist through YouTube's supported Data API."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._owner = ""
        self._expires = 0.0
        self._items: list[dict[str, Any]] = []

    def candidates(
        self, api_key: str | None, trusted_owner: str | None, quota: QuotaTracker | None
    ) -> list[dict[str, Any]]:
        owner = (trusted_owner or "").strip()
        if not api_key or not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", owner):
            return []
        with self._lock:
            now = time.monotonic()
            if self._owner == owner and now < self._expires:
                return self._items
            result = self._load(api_key, owner, quota)
            self._owner = owner
            self._items = result
            self._expires = now + PLAYLIST_CACHE_SECONDS
            return result

    @staticmethod
    def _load(api_key: str, owner: str, quota: QuotaTracker | None) -> list[dict[str, Any]]:
        if quota is not None and not quota.can_verify(2):
            return []
        try:
            with httpx.Client(timeout=5.0, headers={"X-Goog-Api-Key": api_key}) as client:
                response = client.get(
                    f"{YOUTUBE_API}/playlists",
                    params={"part": "snippet,status", "id": WEEKLY_GLOBAL_PLAYLIST},
                )
                if quota is not None:
                    quota.record_general(1)
                response.raise_for_status()
                records = response.json().get("items", [])
                if len(records) != 1 or not _pinned_playlist(records[0], owner):
                    return []
                response = client.get(
                    f"{YOUTUBE_API}/playlistItems",
                    params={
                        "part": "snippet,status",
                        "playlistId": WEEKLY_GLOBAL_PLAYLIST,
                        "maxResults": 50,
                    },
                )
                if quota is not None:
                    quota.record_general(1)
                response.raise_for_status()
                return _playlist_candidates(response.json().get("items", []))
        except (httpx.HTTPError, ValueError, AttributeError, TypeError):
            return []


def _pinned_playlist(item: dict[str, Any], owner: str) -> bool:
    snippet = item.get("snippet", {})
    return (
        item.get("id") == WEEKLY_GLOBAL_PLAYLIST
        and item.get("status", {}).get("privacyStatus") == "public"
        and snippet.get("channelId") == owner
        and snippet.get("title") == WEEKLY_GLOBAL_TITLE
    )


def _playlist_candidates(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates = []
    last_new_entry = date.min
    today = datetime.now(UTC).date()
    for item in items:
        snippet = item.get("snippet", {})
        position = snippet.get("position")
        title = snippet.get("title")
        if (
            item.get("status", {}).get("privacyStatus") != "public"
            or type(position) is not int
            or not 0 <= position < 50
            or not isinstance(title, str)
            or not title.strip()
        ):
            continue
        added = snippet.get("publishedAt", "")
        try:
            activity = date.fromisoformat(added[:10])
        except (ValueError, TypeError):
            activity = date.min
        if activity <= today:
            last_new_entry = max(last_new_entry, activity)
        candidates.append(
            {
                "track": title,
                "artist": None,
                "publisher": snippet.get("videoOwnerChannelTitle"),
                "position": position + 1,
                "rank": None,
                "region": "GLOBAL",
                "chart_date": None,
                "sound_url": None,
                "source_url": WEEKLY_GLOBAL_URL,
                "source": "verified_youtube_playlist",
            }
        )
    if (today - last_new_entry).days > FRESH_DAYS:
        return []
    distinct = {}
    for row in sorted(candidates, key=lambda candidate: candidate["position"]):
        distinct.setdefault(row["track"].strip().casefold(), row)
        if len(distinct) == 3:
            break
    return [dict(row, freshness_date=last_new_entry.isoformat()) for row in distinct.values()]
