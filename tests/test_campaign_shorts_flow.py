"""Integration checks for campaign submission, per-clip review, and upload holds."""

from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from autoshorts.core.config import Settings
from autoshorts.core.models import ClipCandidate, ClipSelection, Job, JobStatus
from autoshorts.core.state_manager import StateManager
from autoshorts.dashboard.app import create_app
from autoshorts.pipeline import ShortsPipeline


def test_campaign_submission_and_review_hold(tmp_path, monkeypatch):
    store = StateManager(db_path=tmp_path / "state.db")
    cfg = Settings()
    pipe = ShortsPipeline(config=cfg, state_manager=store, uploader=MagicMock())
    monkeypatch.setattr(
        "autoshorts.core.parallel_runner.ParallelJobExecutor.submit_job", MagicMock()
    )
    monkeypatch.setattr("autoshorts.core.paths.get_work_dir", lambda: tmp_path / "work")
    client = TestClient(
        create_app(pipe, store, cfg, run_scheduler_worker=False), base_url="http://localhost"
    )
    campaign = client.post(
        "/api/campaigns",
        json={
            "name": "Creator campaign",
            "provider": "vyro",
            "external_reference": "https://vyro.com/private-reference",
            "required_mentions": ["@BrandChannel"],
            "disclosure": "hashtag",
            "collaborators": [{"display_name": "Editor", "youtube_handle": "@EditorChannel"}],
            "sources": [
                {
                    "url": "https://youtu.be/dQw4w9WgXcQ",
                    "title": "Approved interview",
                    "allowed_start": 10,
                    "allowed_end": 120,
                }
            ],
        },
    ).json()
    options = {
        "campaign_id": campaign["id"],
        "campaign_source_id": campaign["sources"][0]["id"],
        "native_sound_mode": "recommend",
        "native_collaboration": True,
        "publish_hashtags": ["Interview", "#Interview"],
        "upload_mode": "api",
        "auto_upload": True,
        "clips_per_video": 2,
    }
    invalid = client.post("/api/jobs/submit", json={**options, "source_start_seconds": 0})
    assert invalid.status_code == 422
    assert not store.list_jobs()

    submitted = client.post("/api/jobs/submit", json=options)
    assert submitted.status_code == 200, submitted.text
    payload = submitted.json()["jobs"][0]
    job = store.get_job(payload["id"])
    assert job is not None and job.campaign is not None
    assert job.clips_only and job.native_collaboration
    assert job.campaign.required_mentions == ["@BrandChannel"]
    assert job.collaborators[0].youtube_handle == "@EditorChannel"
    assert job.source_start_seconds == 10 and job.source_end_seconds == 120
    assert job.publish_hashtags == ["#Interview"]
    assert job.auto_upload_requested and job.upload_mode == "api"
    assert "private-reference" not in submitted.text

    job.status = JobStatus.READY_FOR_REVIEW
    job.rendered_video_path = str(tmp_path / "render.mp4")
    store.save_job(job)
    for action in ("upload-now", "schedule"):
        result = client.post(f"/api/jobs/{job.id}/{action}")
        assert result.status_code == 409 and "Shorts sound" in result.json()["detail"]

    updated = client.patch(
        f"/api/jobs/{job.id}",
        json={"clips_only": False, "native_sound_mode": "off", "native_collaboration": False},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["job"]["diagnostics"]["studio_review"]["rerender_required"]
    assert client.post(f"/api/jobs/{job.id}/upload-now").status_code == 409
    pipe.uploader.upload.assert_not_called()


def test_multiple_selected_moments_persist_as_independent_clips(tmp_path, monkeypatch):
    store = StateManager(db_path=tmp_path / "state.db")
    pipe = ShortsPipeline(config=Settings(), state_manager=store, uploader=MagicMock())
    work = tmp_path / "work"
    monkeypatch.setattr("autoshorts.pipeline.get_work_dir", lambda: work)
    parent = Job(
        source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        clips_per_video=2,
        clips_only=True,
        native_sound_mode="manual",
        selected_clips=[
            ClipSelection(candidate=ClipCandidate(start=0, end=20, text="First"), clip_index=0),
            ClipSelection(candidate=ClipCandidate(start=30, end=50, text="Second"), clip_index=1),
        ],
    )
    store.save_job(parent)
    transcript = work / parent.id / "transcript.json"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("[]", encoding="utf-8")

    [child_id] = pipe._ensure_additional_clips(parent)
    assert pipe._ensure_additional_clips(parent) == [child_id]
    child = store.get_job(child_id)
    assert child is not None
    assert child.parent_job_id == parent.id and child.status == JobStatus.SEMIF_EVALUATED
    assert child.native_sound_mode == "manual" and child.clips_only
    assert child.selected_clips[0].candidate.start == 30
    assert child.selected_clips[0].clip_index == 0
    assert (work / child.id / Path(transcript.name)).read_text(encoding="utf-8") == "[]"

    child.status = JobStatus.COMPLETED
    store.save_job(child)
    assert pipe._ensure_additional_clips(parent) == []
    assert len(store.list_jobs()) == 2
