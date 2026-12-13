"""Campaign persistence, source uploads and job-safe campaign rules."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from autoshorts.core import campaigns as campaign_mod
from autoshorts.core.campaigns import CampaignDraft, CampaignSource, CampaignStore
from autoshorts.core.state_manager import StateManager
from autoshorts.dashboard.routes.campaigns import register_campaigns

_CHANNEL_ID = "UC" + "a" * 22


@pytest.fixture
def campaign_db(tmp_path: Path) -> Path:
    return tmp_path / "state.db"


def _client(db_path: Path) -> TestClient:
    app = FastAPI()
    register_campaigns(app, campaigns=CampaignStore(StateManager(db_path)))
    return TestClient(app)


def test_campaign_rules_and_sources_roundtrip_without_private_links_in_snapshot(
    campaign_db: Path,
) -> None:
    client = _client(campaign_db)
    result = client.post(
        "/api/campaigns",
        json={
            "name": "Launch campaign",
            "provider": "Vyro",
            "external_reference": "https://example.test/private-campaign",
            "required_mentions": ["brand", "@BRAND"],
            "required_hashtags": ["launch", "#Launch"],
            "disclosure": "hashtag",
            "collaborators": [
                {"display_name": "Creator", "youtube_handle": "creator"},
                {"display_name": "Creator", "youtube_channel_id": _CHANNEL_ID},
                {
                    "display_name": "Creator duplicate",
                    "youtube_handle": "@CREATOR",
                    "youtube_channel_id": _CHANNEL_ID,
                    "role": "Host",
                },
            ],
            "sources": [
                {"url": "https://youtu.be/dQw4w9WgXcQ?si=example"},
                {"url": "https://f.io/placeholder", "allowed_start": 30, "allowed_end": 80},
            ],
        },
    )
    assert result.status_code == 201, result.text
    original = result.json()
    campaign_id = original["id"]
    campaign = CampaignStore(StateManager(campaign_db)).get(campaign_id)
    assert campaign is not None
    assert campaign.required_mentions == ["@BRAND"]
    assert campaign.required_hashtags == ["#Launch"]
    assert campaign.sources[0].youtube_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert not campaign.sources[0].needs_upload
    assert campaign.sources[1].needs_upload
    assert len(campaign.collaborators) == 1
    assert campaign.collaborators[0].role == "Host"
    assert campaign.collaborators[0].youtube_channel_id == _CHANNEL_ID
    snapshot = campaign.snapshot()
    assert snapshot.disclosure_hashtag == "#ad"
    assert "https://f.io/" not in snapshot.model_dump_json()
    assert "private-campaign" not in snapshot.model_dump_json()

    restarted = _client(campaign_db)
    changed = restarted.patch(f"/api/campaigns/{campaign_id}", json={"name": "New name"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["sources"] == original["sources"]
    assert snapshot.name == "Launch campaign"
    assert restarted.post(f"/api/campaigns/{campaign_id}/archive").json()["archived"]
    assert restarted.get("/api/campaigns").json() == {"campaigns": []}
    assert len(restarted.get("/api/campaigns?include_archived=true").json()["campaigns"]) == 1
    assert (
        restarted.patch(f"/api/campaigns/{campaign_id}", json={"name": "Hidden"}).status_code == 422
    )


def test_invalid_source_and_rules_do_not_update_campaign(campaign_db: Path) -> None:
    client = _client(campaign_db)
    created = client.post("/api/campaigns", json={"name": "Original"}).json()
    url = f"/api/campaigns/{created['id']}"
    for patch in [
        {"require_collaboration": True, "allow_collaborators": False},
        {"sources": [{"url": "file:///etc/hosts"}]},
        {"sources": [{"url": "https://f.io/example", "allowed_start": 5, "allowed_end": 3}]},
        {"sources": [{"media_id": "f" * 32}]},
        {"id": "f" * 32},
    ]:
        assert client.patch(url, json=patch).status_code == 422
        assert client.get(url).json() == created


def test_upload_requires_permission_and_rejects_disguised_media(
    campaign_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _client(campaign_db)
    files = {"file": ("source.mp4", b"https://private.example/source", "video/mp4")}
    endpoint = "/api/campaigns/media"
    assert client.post(endpoint, files=files, data={"authorized": "false"}).status_code == 422
    assert client.post(endpoint, files=files, data={"authorized": "true"}).status_code == 422
    assert list((campaign_db.parent / "campaign_media").iterdir()) == []

    monkeypatch.setattr(campaign_mod, "_MAX_MEDIA_BYTES", 8)
    assert client.post(endpoint, files=files, data={"authorized": "true"}).status_code == 413
    assert list((campaign_db.parent / "campaign_media").iterdir()) == []


@pytest.mark.ffmpeg
def test_frame_reference_can_use_authorized_local_mp4(campaign_db: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("ffmpeg unavailable")
    master = campaign_db.parent / "master.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:size=96x96:rate=10",
            "-t",
            "1",
            "-c:v",
            "mpeg4",
            str(master),
        ],
        check=True,
        timeout=20,
    )
    client = _client(campaign_db)
    media = client.post(
        "/api/campaigns/media",
        files={"file": ("..\\master.mp4", master.read_bytes(), "video/mp4")},
        data={"authorized": "true"},
    )
    assert media.status_code == 201, media.text
    assert media.json()["title"] == "master"
    assert media.json()["duration"] == 1

    store = CampaignStore(StateManager(campaign_db))
    source = CampaignSource(
        url="https://f.io/placeholder", media_id=media.json()["id"], allowed_end=1
    )
    assert not source.needs_upload
    assert source.youtube_url is None
    assert store.resolve_media(source.media_id).read_bytes() == master.read_bytes()
    campaign = store.create(CampaignDraft(name="Clipping", sources=[source]))
    assert campaign.snapshot().model_dump().keys().isdisjoint({"sources", "external_reference"})
