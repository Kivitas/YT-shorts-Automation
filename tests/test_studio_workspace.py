from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from autoshorts.cli import build_parser
from autoshorts.core.config import Settings
from autoshorts.core.models import Job, JobStatus, UploadResult
from autoshorts.dashboard.routes.batch_publish import register_batch_publish
from autoshorts.dashboard.routes.studio_assist import register_studio_assist
from autoshorts.dashboard.studio_cli import _execute
from autoshorts.research_agent import moneyprinter
from autoshorts.research_agent.models import FacelessShortRequest
from autoshorts.scheduler.scheduler import SpreadScheduler
from autoshorts.uploader.handoff import YouTubeUploadUnavailable
from autoshorts.uploader.local_exporter import LocalExportUploader
from autoshorts.uploader.youtube_api import YouTubeApiUploader


def test_bulk_dispatch_scopes_count_and_handoff(tmp_path):
    rendered = tmp_path / "video.mp4"
    rendered.touch()

    def make_job(identifier, **kwargs):
        return Job(
            id=identifier,
            source_url="https://youtu.be/dQw4w9WgXcQ",
            status=JobStatus.READY_FOR_REVIEW,
            rendered_video_path=str(rendered),
            **kwargs,
        )

    scheduled = make_job("scheduled")
    scheduled.status = JobStatus.SCHEDULED
    narrated = make_job("narrated")
    held = make_job("held", native_sound_mode="manual")
    local = make_job("local", upload_mode="local")
    video = make_job("video", is_short=False)
    jobs = {job.id: job for job in [scheduled, narrated, held, local, video]}
    state = Mock()
    state.get_job.side_effect = jobs.get
    state.get_pending_scheduled_slots.return_value = [{"job_id": "scheduled"}]
    state.list_jobs.return_value = [video, narrated, local, held]
    pipe = Mock()
    cfg = pipe.config = SimpleNamespace(upload=SimpleNamespace(mode="api"))
    pipe.scheduler.upload_now.return_value = UploadResult(
        video_id="dQw4w9WgXcQ", url="https://youtu.be/dQw4w9WgXcQ"
    )
    app = FastAPI()
    register_batch_publish(
        app, cfg=cfg, pipe=pipe, state_mgr=state, resolve_work_dir=lambda name: tmp_path / name
    )

    with TestClient(app) as client:
        path = "/api/scheduler/upload-batch"
        assert client.get(path, params={"scope": "shorts"}).json() == {
            "eligible": 2,
            "held": 2,
            "scope": "shorts",
        }
        batch = client.post(path, json={"scope": "shorts", "count": 1}).json()
        status = client.get(f"{path}/{batch['id']}").json()
        assert status["status"] == "completed"
        assert [item["job_id"] for item in status["results"]] == ["scheduled"]
        pipe.scheduler.upload_now.assert_called_once_with("scheduled", require_youtube=True)
        pipe._run_schedule_upload.assert_not_called()

        pipe.scheduler.check_daily_cap.return_value = False
        batch = client.post(path, json={"scope": "videos", "count": None}).json()
        status = client.get(f"{path}/{batch['id']}").json()
        assert status["status"] == "stopped"
        assert "limit" in status["error"]
        pipe.scheduler.upload_now.assert_called_once()
        pipe._run_schedule_upload.assert_not_called()

        pipe.scheduler.check_daily_cap.return_value = True
        batch = client.post(path, json={"scope": "videos", "count": None}).json()
        status = client.get(f"{path}/{batch['id']}").json()
        assert [item["job_id"] for item in status["results"]] == ["video"]
        pipe._run_schedule_upload.assert_called_once_with(video)
        pipe.scheduler.upload_now.assert_called_with("video", require_youtube=True)

        pipe.scheduler.uploader = LocalExportUploader()
        assert client.get(path, params={"scope": "videos"}).json() == {
            "eligible": 0,
            "held": 1,
            "scope": "videos",
        }


def test_batch_holds_an_api_override_without_a_saved_login(tmp_path, monkeypatch):
    from autoshorts.uploader import youtube_api

    monkeypatch.setattr(youtube_api, "get_data_dir", lambda: tmp_path)
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"sample")
    job = Job(
        id="api-override",
        source_url="https://youtu.be/dQw4w9WgXcQ",
        status=JobStatus.READY_FOR_REVIEW,
        rendered_video_path=str(video),
        upload_mode="api",
    )
    state = Mock()
    state.get_pending_scheduled_slots.return_value = []
    state.list_jobs.return_value = [job]
    pipe = Mock()
    pipe.config = Settings(upload={"mode": "local"})
    pipe.scheduler.uploader = LocalExportUploader()
    app = FastAPI()
    register_batch_publish(
        app,
        cfg=pipe.config,
        pipe=pipe,
        state_mgr=state,
        resolve_work_dir=lambda name: tmp_path / name,
    )

    with TestClient(app) as client:
        url = "/api/scheduler/upload-batch"
        assert client.get(url).json() == {"eligible": 0, "held": 1, "scope": "all"}
        assert client.post(url, json={}).status_code == 409
        monkeypatch.setattr(YouTubeApiUploader, "has_local_authorization", lambda self: True)
        assert client.get(url).json() == {"eligible": 1, "held": 0, "scope": "all"}

    pipe.scheduler.upload_now.assert_not_called()


def test_youtube_only_dispatch_checks_the_target_before_claiming(tmp_path, monkeypatch):
    from autoshorts.uploader import handoff

    monkeypatch.setattr(handoff, "get_work_dir", lambda: tmp_path)
    job = Job(id="target-changed", source_url="https://youtu.be/dQw4w9WgXcQ")
    state = Mock()
    state.get_job.return_value = job
    scheduler = SpreadScheduler(
        state_manager=state,
        quota_tracker=Mock(),
        config=Settings(upload={"mode": "api"}),
        uploader=LocalExportUploader(),
    )

    with pytest.raises(YouTubeUploadUnavailable, match="Connect a YouTube uploader"):
        scheduler._dispatch_slot({"job_id": job.id}, require_youtube=True)

    state.claim_scheduled_slot.assert_not_called()
    state.update_job_status.assert_not_called()


def test_chat_only_calls_the_configured_provider():
    provider = Mock()
    provider.name = "local"
    provider.complete.return_value = "/low-poly Two scenes"
    app = FastAPI()
    register_studio_assist(app, cfg=Mock(), pipe=SimpleNamespace(llm_provider=provider))
    with TestClient(app) as client:
        result = client.post(
            "/api/studio/chat",
            json={"messages": [{"role": "user", "content": "A story about tides."}]},
        )
        assert result.json() == {"reply": "/low-poly Two scenes", "provider": "local"}
        assert "A story about tides." in provider.complete.call_args.args[0]
        assert (
            client.post(
                "/api/studio/chat", json={"messages": [{"role": "assistant", "content": "End"}]}
            ).status_code
            == 422
        )
        provider.complete.assert_called_once()


def test_supplied_script_bypasses_script_generation(tmp_path, monkeypatch):
    class ReachedTTS(Exception):
        pass

    generate = Mock()
    synthesize = Mock(side_effect=ReachedTTS)
    monkeypatch.setattr(moneyprinter, "get_work_dir", lambda: tmp_path)
    monkeypatch.setattr(moneyprinter, "generate_faceless_script", generate)
    monkeypatch.setattr(moneyprinter, "synthesize_neural_tts", synthesize)
    request = FacelessShortRequest(
        script_body="First line.\nSecond line.", background_category="none"
    )
    with pytest.raises(ReachedTTS):
        moneyprinter.create_faceless_short_job(request, Mock(), Mock())
    generate.assert_not_called()
    assert synthesize.call_args.kwargs["text"] == "First line.\nSecond line."


def test_cli_push_all_uses_the_same_batch_endpoint():
    def respond(request):
        assert request.url.path == "/api/scheduler/upload-batch"
        assert request.method == "POST"
        assert request.read() == b'{"scope":"shorts","count":null}'
        return httpx.Response(202, json={"id": "batch", "status": "queued"})

    args = build_parser().parse_args(["studio", "push", "--scope", "shorts", "--all"])
    with httpx.Client(
        base_url="http://localhost", transport=httpx.MockTransport(respond)
    ) as client:
        assert _execute(args, client)["id"] == "batch"
