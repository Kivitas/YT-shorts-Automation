from __future__ import annotations

from html.parser import HTMLParser
from unittest.mock import Mock

from fastapi.testclient import TestClient

from autoshorts.core.config import Settings
from autoshorts.core.state_manager import StateManager
from autoshorts.dashboard.app import create_app


class HelpLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids: set[str] = set()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if values.get("id"):
            self.ids.add(values["id"])
        if tag == "a" and values.get("href"):
            self.links.append(values["href"])


def test_help_is_discoverable_and_topics_resolve(tmp_path):
    state = StateManager(db_path=tmp_path / "state.db")
    app = create_app(
        pipeline=Mock(), state_manager=state, config=Settings(), run_scheduler_worker=False
    )
    with TestClient(app, base_url="http://localhost:8765") as client:
        dashboard = client.get("/")
        assert 'href="/help">Help</a>' in dashboard.text
        response = client.get("/help")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
        help_links = HelpLinks()
        help_links.feed(response.text)
        topics = {
            "video-types",
            "editing",
            "api-setup",
            "collaborators",
            "youtube-music",
            "publishing",
        }
        assert topics <= help_links.ids
        assert {link[1:] for link in help_links.links if link.startswith("#")} == topics
        assert {"/?settings=ai", "/?settings=youtube", "/?view=wojak"} <= set(help_links.links)
        assert "<h1>Help</h1>" in response.text
        assert "Create → Short" in response.text and "Invite a collaborator" in response.text
