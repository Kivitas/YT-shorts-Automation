from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from autoshorts.core.config import Settings
from autoshorts.core.models import JobStatus
from autoshorts.core.state_manager import StateManager
from autoshorts.dashboard.routes import studio_assist
from autoshorts.media.professional import ProfessionalRequest, create_professional_job
from autoshorts.pipeline import stages_upload


def test_professional_job_enters_studio_queue_without_gameplay(tmp_path, monkeypatch):
    state = StateManager(db_path=tmp_path / "jobs.db")
    cfg = Settings()
    app = FastAPI()
    monkeypatch.setattr(studio_assist, "kinetic_ready", lambda: True)
    monkeypatch.setattr(studio_assist, "kokoro_available", lambda: True)
    monkeypatch.setattr(studio_assist, "get_work_dir", lambda: tmp_path)
    seen = []

    def render(job, request, config, store):
        assert store.get_job(job.id).status == JobStatus.COMPOSITING
        seen.append(request.script)
        job.transition_to(JobStatus.READY_FOR_REVIEW)
        store.save_job(job)

    monkeypatch.setattr(studio_assist, "render_professional", render)
    studio_assist.register_studio_assist(
        app, cfg=cfg, pipe=SimpleNamespace(config=cfg), state_mgr=state
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/studio/professional",
            json={
                "script": "Clear drawings make complex ideas easier to follow.",
                "format": "video",
                "speech": "local",
                "captions": "remotion",
            },
        )
    assert response.status_code == 202
    job = state.get_job(response.json()["job_id"])
    assert job.status == JobStatus.READY_FOR_REVIEW
    assert job.clips_only and not job.is_short
    assert job.diagnostics["professional"]["draft"]["captions"] == "remotion"
    assert seen == ["Clear drawings make complex ideas easier to follow."]


def test_landscape_professional_delivery_uses_youtube_profile(tmp_path, monkeypatch):
    job = create_professional_job(ProfessionalRequest(script="An editorial video.", format="video"))
    job.rendered_video_path = str(tmp_path / "output.mp4")
    seen = []

    def check(path, platform="shorts"):
        seen.append((path, platform))
        return {"ok": True, "raw": {}, "issues": []}

    monkeypatch.setattr(stages_upload, "check_delivery", check)
    stages_upload.UploadMixin._delivery_gate(None, job)
    assert seen == [(Path(job.rendered_video_path), "youtube")]
