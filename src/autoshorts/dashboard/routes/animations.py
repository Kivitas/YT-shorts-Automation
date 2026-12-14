"""Local story-to-animation jobs for Shorts Studio."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from autoshorts.core.campaigns import CampaignStore
from autoshorts.core.config import Settings
from autoshorts.core.exceptions import AutoShortsError, ConfigError, ProviderError
from autoshorts.core.paths import atomic_write, get_work_dir
from autoshorts.core.providers import get_provider
from autoshorts.dashboard._shared import logger
from autoshorts.media.animation_story import (
    choose_story_command,
    parse_story_request,
    plan_animation_story,
    render_animation_story,
    story_commands,
)


class StoryAnimationRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    story: str = Field(min_length=1, max_length=6000)
    command: str | None = Field(default=None, max_length=60)
    scenes: int = Field(default=3, ge=1, le=3)


def register_animations(
    app: FastAPI, *, cfg: Settings, pipe: Any, campaigns: CampaignStore
) -> None:
    guard = threading.Lock()
    active: str | None = None

    def job_folder(job_id: str) -> Path:
        return get_work_dir() / "story-animations" / job_id

    def get_job(job_id: UUID) -> dict[str, Any]:
        path = job_folder(job_id.hex) / "status.json"
        if not path.is_file():
            raise HTTPException(404, "Animation job not found.")
        with guard:
            state = json.loads(path.read_text(encoding="utf-8"))
            if active != job_id.hex and state["status"] in {"queued", "planning", "rendering"}:
                state.update(
                    status="failed",
                    error="The previous render was interrupted. Start a new render.",
                )
        return state

    def update(folder: Path, state: dict[str, Any], status: str, **fields: Any) -> None:
        state.update(status=status, **fields)
        atomic_write(folder / "status.json", json.dumps(state, ensure_ascii=False))

    def generate(state: dict[str, Any], name: str, story: str, skill: Path) -> None:
        nonlocal active
        folder = job_folder(state["id"])
        output = folder / "animation.mp4"
        try:
            update(folder, state, "planning")
            provider = getattr(pipe, "llm_provider", None) or get_provider(settings=cfg)
            if state["command"] is None:
                name, _, skill = parse_story_request(story, choose_story_command(provider, story))
                update(folder, state, "planning", command=f"/{name}")
            title, specs = plan_animation_story(provider, name, story, skill, state["scenes"])
            update(folder, state, "rendering", title=title)
            render_animation_story(skill, specs, output)
            with output.open("rb") as video:
                media = campaigns.import_media(video, f"{title}.mp4")
            update(
                folder,
                state,
                "ready",
                media=media.model_dump(),
                video_url=f"/api/animations/{state['id']}/video",
            )
        except (ConfigError, ProviderError):
            update(
                folder,
                state,
                "failed",
                error="The configured model provider is unavailable. Check the provider settings and retry.",
            )
        except (AutoShortsError, ValueError) as exc:
            update(folder, state, "failed", error=str(exc))
        except Exception:
            logger.exception("Story animation job %s failed", state["id"])
            update(
                folder,
                state,
                "failed",
                error="The animation could not be completed. Check the server log for details.",
            )
        finally:
            try:
                output.unlink(missing_ok=True)
            finally:
                with guard:
                    active = None

    @app.get("/api/animations/commands")
    def list_animation_commands() -> dict[str, list[str]]:
        return {"commands": story_commands()}

    @app.post("/api/animations/story", status_code=202)
    def submit_story(request: StoryAnimationRequest, tasks: BackgroundTasks) -> dict[str, Any]:
        nonlocal active
        try:
            name, story, skill = parse_story_request(request.story, request.command)
        except AutoShortsError as exc:
            raise HTTPException(422, str(exc)) from exc
        job_id = uuid4().hex
        folder = job_folder(job_id)
        confirmed_command = request.command or request.story.startswith("/")
        state = {
            "id": job_id,
            "command": f"/{name}" if confirmed_command else None,
            "scenes": request.scenes,
        }
        with guard:
            if active is not None:
                raise HTTPException(409, "An animation is already rendering.")
            update(folder, state, "queued")
            active = job_id
        tasks.add_task(generate, state.copy(), name, story, skill)
        return state

    @app.get("/api/animations/{job_id}")
    def animation_status(job_id: UUID) -> dict[str, Any]:
        return get_job(job_id)

    @app.get("/api/animations/{job_id}/video")
    def animation_video(job_id: UUID) -> FileResponse:
        state = get_job(job_id)
        if state["status"] != "ready":
            raise HTTPException(409, "The animation is not ready yet.")
        try:
            path = campaigns.resolve_media(state["media"]["id"])
        except ValueError as exc:
            raise HTTPException(404, "The animation video is unavailable.") from exc
        return FileResponse(path, media_type="video/mp4")
