from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from autoshorts.core.campaigns import CampaignCollaborator, CampaignSnapshot
from autoshorts.core.exceptions import UploadError
from autoshorts.core.models import Job, JobStatus
from autoshorts.core.state_manager import StateManager
from autoshorts.dashboard.routes.publishing import register_publishing
from autoshorts.pipeline.stages_upload import UploadMixin
from autoshorts.quota.quota_tracker import QuotaTracker
from autoshorts.research_agent.shorts_sounds import (
    WEEKLY_GLOBAL_PLAYLIST,
    WEEKLY_GLOBAL_TITLE,
    VerifiedWeeklyShortsPlaylist,
)
from autoshorts.scheduler.scheduler import SpreadScheduler
from autoshorts.uploader.handoff import (
    apply_campaign_metadata,
    automatic_upload_blocker,
    published_video_url,
)
from autoshorts.uploader.youtube_api import YouTubeApiUploader


@pytest.fixture
def job(tmp_path: Path) -> Job:
    media = tmp_path / "approved.mp4"
    media.write_bytes(b"rendered mp4")
    return Job(
        id="handoff_one",
        source_url="https://youtu.be/abc123XYZ00",
        rendered_video_path=str(media),
        status=JobStatus.READY_FOR_REVIEW,
        native_sound_mode="recommend",
        native_sound_region="US",
        native_collaboration=True,
        collaborators=[CampaignCollaborator(display_name="Editor", youtube_handle="@editor")],
    )


@pytest.fixture
def app_client(job: Job, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("autoshorts.uploader.handoff.get_work_dir", lambda: tmp_path)
    monkeypatch.setattr("autoshorts.dashboard.routes.publishing.get_work_dir", lambda: tmp_path)
    monkeypatch.setattr("autoshorts.dashboard.routes.publishing.get_output_dir", lambda: tmp_path)
    state = StateManager(tmp_path / "state.db")
    state.save_job(job)
    app = FastAPI()
    pipe = SimpleNamespace(config=SimpleNamespace(upload=SimpleNamespace(mode="api")))
    register_publishing(app, pipe=pipe, state_mgr=state)
    with TestClient(app) as client:
        yield client, state


def test_native_finish_requires_sound_confirmation_and_is_idempotent(job: Job, app_client):
    client, state = app_client
    base = f"/api/jobs/{job.id}/publish-handoff"
    response = client.get(base).json()
    assert response["action"] == "finish_in_youtube"
    assert client.get(response["video_path"]).content == b"rendered mp4"

    video = "https://youtu.be/dQw4w9WgXcQ?si=unneeded"
    assert client.patch(base, json={"video_url": video}).status_code == 422
    data = {"video_url": video, "sound_status": "applied", "invites": {"@editor": "invited"}}
    assert client.patch(base, json=data).status_code == 200
    response = client.patch(base, json=data).json()
    assert response["video_url"] == "https://youtube.com/shorts/dQw4w9WgXcQ"
    assert response["collaborators"][0]["status"] == "invited"
    assert client.patch(base, json={"video_url": "https://youtu.be/abc123XYZ00"}).status_code == 409

    persisted = state.get_job(job.id)
    assert persisted.status == JobStatus.COMPLETED
    assert not persisted.upload_result.verified
    assert published_video_url(persisted) == response["video_url"]
    assert automatic_upload_blocker(persisted)


def test_stale_edits_block_download_and_valid_variants_can_be_selected(job: Job, app_client):
    client, state = app_client
    base = f"/api/jobs/{job.id}/publish-handoff"
    variant = Path(job.rendered_video_path).with_name(f"{job.id}_master_raea.mp4")
    variant.write_bytes(b"raea mp4")
    job.record_diagnostic("render_variants", raea={"ok": True, "path": str(variant)})
    state.save_job(job)
    selected = client.patch(base, json={"variant": "raea"}).json()
    assert selected["variants"] == [{"method": "raea", "label": "raea", "selected": True}]
    assert client.get(selected["video_path"]).content == b"raea mp4"

    updated = state.get_job(job.id)
    updated.record_diagnostic("studio_review", rerender_required=True)
    state.save_job(updated)
    assert client.get(base + "/video").status_code == 404
    assert client.patch(base, json={"variant": "raea"}).status_code == 422
    assert "Render" in client.get(base).json()["blocker"]


def test_native_progress_requires_approved_render(job: Job, app_client):
    client, state = app_client
    base = f"/api/jobs/{job.id}/publish-handoff"
    job.record_diagnostic("studio_review", rerender_required=True)
    state.save_job(job)

    response = client.patch(base, json={"sound_status": "skipped"})
    assert response.status_code == 409
    assert state.get_job(job.id).diagnostics.get("publish_handoff") is None


def test_required_invite_must_be_sent_to_finish_campaign_publication(job: Job, app_client):
    client, state = app_client
    base = f"/api/jobs/{job.id}/publish-handoff"
    job.campaign = CampaignSnapshot(id="a" * 32, name="Campaign", require_collaboration=True)
    state.save_job(job)

    assert client.patch(base, json={"invites": {"@editor": "pending"}}).status_code == 200
    result = {"video_url": "https://youtu.be/dQw4w9WgXcQ", "sound_status": "applied"}
    assert client.patch(base, json=result).status_code == 422
    assert state.get_job(job.id).status == JobStatus.READY_FOR_REVIEW

    result["invites"] = {"@editor": "invited"}
    assert client.patch(base, json=result).status_code == 200
    assert client.patch(base, json={"invites": {"@editor": "pending"}}).status_code == 422
    assert client.patch(base, json={"invites": {"@editor": "accepted"}}).status_code == 200


def test_chart_observations_prefer_recent_regional_tracks_and_fallback(app_client):
    client, _ = app_client
    today = datetime.now(UTC).date()

    def entry(track: str, region: str, rank: int, age: int = 0):
        return {
            "track": track,
            "artist": "Example",
            "region": region,
            "rank": rank,
            "chart_date": str(today - timedelta(days=age)),
        }

    for row in (entry("Global", "GLOBAL", 1), entry("Local", "US", 2), entry("Stale", "US", 1, 12)):
        assert client.post("/api/shorts/sounds", json=row).status_code == 201
    suggestions = client.get("/api/shorts/sounds?region=US").json()["candidates"]
    assert [track["track"] for track in suggestions] == ["Local", "Global"]
    assert (
        client.post(
            "/api/shorts/sounds",
            json={**entry("Invalid", "GLOBAL", 1), "sound_url": "https://example.com/fake"},
        ).status_code
        == 422
    )


def test_campaign_terms_survive_byte_budget_with_single_occurrences(job: Job):
    job.campaign = CampaignSnapshot(
        id="f" * 32,
        name="Example",
        required_mentions=["@partner"],
        required_hashtags=["#Campaign"],
        disclosure="hashtag",
    )
    desc = apply_campaign_metadata(
        job,
        "@PARTNER said #campaign #campaignExtra #Ad\n" + "🎙" * 2000,
        ["#Shorts"],
    )
    assert len(desc.encode("utf-8")) <= 5000
    assert desc.lower().split().count("@partner") == 1
    assert desc.lower().split().count("#campaign") == 1
    assert desc.lower().split().count("#ad") == 1
    assert "#campaignExtra" in desc
    assert desc.endswith("@partner #Campaign #ad #Shorts")


def test_pending_native_actions_block_immediate_and_scheduled_dispatch(job: Job, tmp_path: Path):
    state = StateManager(tmp_path / "state.db")
    state.save_job(job)
    pipe = UploadMixin()
    pipe.state_manager = state
    pipe.config = SimpleNamespace(upload=SimpleNamespace(mode="api"))
    with pytest.raises(UploadError, match="Finish in YouTube"):
        pipe._run_immediate_upload(job)
    with pytest.raises(UploadError, match="Finish in YouTube"):
        pipe._run_schedule_upload(job)

    scheduler = SpreadScheduler(state, QuotaTracker(state), uploader=MagicMock())
    with pytest.raises(UploadError, match="Finish in YouTube"):
        scheduler.enqueue(job.id, job.rendered_video_path, "title", "description")
    state.enqueue_for_upload(
        job_id=job.id,
        video_path=job.rendered_video_path,
        title="title",
        description="description",
        scheduled_time=datetime.now(UTC) - timedelta(minutes=1),
        slot_jitter_minutes=1,
    )
    assert scheduler.run_tick() is None
    scheduler.uploader.upload.assert_not_called()

    job.record_diagnostic("publish_handoff", sound_status="skipped", invites={"@editor": "skipped"})
    assert automatic_upload_blocker(job) is None


def test_paid_promotion_uses_real_youtube_api_part(job: Job):
    service = MagicMock()
    service.videos().insert.return_value.next_chunk.return_value = (None, {"id": "abc123XYZ00"})
    uploader = YouTubeApiUploader(youtube_service=service)
    uploader.upload(Path(job.rendered_video_path), "title", paid_product_placement=True)
    upload = service.videos().insert.call_args.kwargs
    assert upload["part"] == "snippet,status,paidProductPlacementDetails"
    assert upload["body"]["paidProductPlacementDetails"] == {"hasPaidProductPlacement": True}


def test_public_playlist_validates_owner_and_freshness(monkeypatch: pytest.MonkeyPatch):
    owner = "UC" + "a" * 22
    requests = []
    today = datetime.now(UTC).date()

    def youtube_api(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/playlists"):
            data = {
                "id": WEEKLY_GLOBAL_PLAYLIST,
                "status": {"privacyStatus": "public"},
                "snippet": {"title": WEEKLY_GLOBAL_TITLE, "channelId": owner},
            }
        else:
            data = {
                "status": {"privacyStatus": "public"},
                "snippet": {
                    "publishedAt": f"{today.isoformat()}T00:00:00Z",
                    "title": "Example Music Video",
                    "position": 1,
                },
            }
            duplicate = {**data, "snippet": {**data["snippet"], "position": 0}}
            second = {
                **data,
                "snippet": {**data["snippet"], "position": 2, "title": "Different Track"},
            }
            return httpx.Response(200, json={"items": [data, duplicate, second]})
        return httpx.Response(200, json={"items": [data]})

    client_cls = httpx.Client
    monkeypatch.setattr(
        "autoshorts.research_agent.shorts_sounds.httpx.Client",
        lambda **kwargs: client_cls(transport=httpx.MockTransport(youtube_api), **kwargs),
    )
    playlist = VerifiedWeeklyShortsPlaylist()
    assert playlist.candidates("mock-key", None, None) == []
    assert not requests
    assert playlist.candidates("mock-key", "UC" + "b" * 22, None) == []
    assert len(requests) == 1

    result, second = playlist.candidates("mock-key", owner, None)
    assert result["rank"] is None
    assert result["position"] == 1
    assert second["position"] == 3
    assert result["region"] == "GLOBAL"
    assert result["freshness_date"] == today.isoformat()
    assert result["source"] == "verified_youtube_playlist"
    assert result["sound_url"] is None
    assert len(requests) == 3
    assert playlist.candidates("mock-key", owner, None)
    assert len(requests) == 3

    today -= timedelta(days=30)
    assert VerifiedWeeklyShortsPlaylist().candidates("mock-key", owner, None) == []
