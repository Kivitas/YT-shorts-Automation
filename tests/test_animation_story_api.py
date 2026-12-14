from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from autoshorts.core.campaigns import CampaignMedia
from autoshorts.core.exceptions import AutoShortsError
from autoshorts.dashboard.routes import animations
from autoshorts.media.animation_story import parse_story_request, plan_animation_story


def test_story_planner_retries_untrusted_template_fields():
    name, story, folder = parse_story_request("/graph Counts rose from 2 to 5 to 9.", None)
    provider = Mock()
    provider.complete.side_effect = [
        '{"title":"Counts","scenes":[{"values":[2,5,9],"template":"external.html"}]}',
        '```json\n{"title":"Counts","scenes":[{"values":[2,5,9]}]}\n```',
    ]
    assert plan_animation_story(provider, name, story, folder, 1) == (
        "Counts",
        [{"values": [2, 5, 9]}],
    )
    assert provider.complete.call_count == 2
    assert "Counts rose from 2 to 5 to 9" in provider.complete.call_args.args[0]


@pytest.mark.parametrize("value", ["<img onerror=alert(1)>", {"src": "file:///tmp/private"}])
def test_story_planner_rejects_non_declarative_values(value):
    name, story, folder = parse_story_request("/vox An explainer about birds.", None)
    provider = Mock()
    provider.complete.return_value = json.dumps({"title": "Birds", "scenes": [{"title": value}]})
    with pytest.raises(AutoShortsError, match="short plain text"):
        plan_animation_story(provider, name, story, folder, 1)


def test_story_endpoint_selects_style_and_registers_rendered_source(tmp_path: Path, monkeypatch):
    provider = Mock()
    provider.complete.side_effect = [
        "/graph",
        '{"title":"Counts","scenes":[{"values":[2,5]},{"values":[5,9]}]}',
    ]
    campaigns = Mock()
    campaigns.import_media.return_value = CampaignMedia(id="f" * 32, title="Counts", duration=8)
    saved = tmp_path / "saved.mp4"
    saved.write_bytes(b"mock animation")
    campaigns.resolve_media.return_value = saved
    monkeypatch.setattr(animations, "get_work_dir", lambda: tmp_path)

    def render(folder, specs, output):
        assert folder.name == "graph"
        assert specs == [{"values": [2, 5]}, {"values": [5, 9]}]
        output.write_bytes(saved.read_bytes())

    monkeypatch.setattr(animations, "render_animation_story", render)
    app = FastAPI()
    animations.register_animations(
        app, cfg=Mock(), pipe=SimpleNamespace(llm_provider=provider), campaigns=campaigns
    )
    with TestClient(app) as client:
        assert "/graph" in client.get("/api/animations/commands").json()["commands"]
        submitted = client.post(
            "/api/animations/story", json={"story": "Counts rose from 2 to 5 to 9", "scenes": 2}
        )
        assert submitted.status_code == 202
        job_id = submitted.json()["id"]
        state = client.get(f"/api/animations/{job_id}").json()
        assert state["status"] == "ready"
        assert state["command"] == "/graph"
        assert state["media"]["id"] == "f" * 32
        assert client.get(state["video_url"]).content == saved.read_bytes()
        invalid = client.post("/api/animations/story", json={"story": "/stick-figure Make a reel"})
        assert invalid.status_code == 422
        assert "Claude Code" in invalid.json()["detail"]
