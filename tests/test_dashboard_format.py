"""Route registration checks for the format and stories endpoints."""

from autoshorts.dashboard import app as app_mod


def test_story_request_model_defaults():
    from autoshorts.dashboard.schemas import StoryJobRequest

    req = StoryJobRequest()
    assert req.mood is None and req.topic is None and req.provider is None


def test_routes_declared_in_source():
    from pathlib import Path

    # Routes live in app.py and the per-area modules under dashboard/routes/.
    dashboard_dir = Path(app_mod.__file__).parent
    src = "\n".join(p.read_text(encoding="utf-8") for p in sorted(dashboard_dir.rglob("*.py")))
    assert '"/api/stories"' in src
    assert '"/api/jobs/{job_id}/format"' in src
