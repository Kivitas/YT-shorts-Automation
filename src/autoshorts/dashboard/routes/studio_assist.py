"""Conversation with the same configured model used for video planning."""

from __future__ import annotations

import json
from threading import Lock
from typing import Any, Literal

from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from autoshorts.core.config import Settings
from autoshorts.core.exceptions import AutoShortsError
from autoshorts.core.job_lock import job_lock
from autoshorts.core.paths import get_work_dir
from autoshorts.core.providers import get_provider
from autoshorts.media.animation_story import story_commands
from autoshorts.media.kinetic import kinetic_ready
from autoshorts.media.kokoro_fallback import kokoro_available
from autoshorts.media.professional import (
    ProfessionalRequest,
    create_professional_job,
    render_professional,
)


class ChatMessage(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=6000)


class StudioChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)


def register_studio_assist(
    app: FastAPI, *, cfg: Settings, pipe: Any, state_mgr: Any = None
) -> None:
    @app.post("/api/studio/chat")
    def chat(request: StudioChatRequest) -> dict[str, str]:
        if request.messages[-1].role != "user":
            raise HTTPException(422, "End the conversation with a user message.")
        if sum(len(turn.content) for turn in request.messages) > 24000:
            raise HTTPException(
                422, "The conversation is too long. Start a new one with a short summary."
            )
        commands = ", ".join(story_commands())
        conversation = json.dumps(
            [turn.model_dump() for turn in request.messages], ensure_ascii=False
        )
        prompt = (
            "You help plan AutoShorts videos. Work with the user's plan or script and preserve their facts. "
            "For narration, provide the words to speak when asked. For an animation brief, describe visible "
            "actions in up to three ordered scenes and optionally begin the brief with a supported slash command. "
            f"Supported animation template commands: {commands}. "
            "The user reviews your reply before generating. You cannot render, upload, or take actions in this chat. "
            f"\nConversation (JSON):\n{conversation}"
        )
        try:
            provider = getattr(pipe, "llm_provider", None) or get_provider(settings=cfg)
            reply = provider.complete(prompt, max_tokens=1400, temperature=0.5).strip()
        except AutoShortsError as exc:
            raise HTTPException(
                503, "The model provider is unavailable. Check AI Providers & Keys."
            ) from exc
        if not reply:
            raise HTTPException(502, "The model returned an empty reply.")
        return {"reply": reply[:6000], "provider": provider.name}

    if state_mgr is None:
        return
    active = Lock()

    @app.get("/api/studio/professional")
    def professional_status() -> dict[str, bool]:
        return {
            "kinetic": kinetic_ready(),
            "local_voice": kokoro_available(),
            "busy": active.locked(),
        }

    @app.post("/api/studio/professional", status_code=202)
    def submit_professional(req: ProfessionalRequest, tasks: BackgroundTasks) -> dict[str, str]:
        if not kinetic_ready():
            raise HTTPException(
                503, "Kinetic is unavailable. Run the Studio setup or restart the launcher."
            )
        if req.speech == "local" and not kokoro_available():
            raise HTTPException(
                503, "Local voiceover is unavailable. Install the Kokoro voice assets."
            )
        if not active.acquire(blocking=False):
            raise HTTPException(409, "Studio is already rendering a professional video.")
        try:
            job = create_professional_job(req)
            state_mgr.save_job(job)
        except BaseException:
            active.release()
            raise

        def process() -> None:
            try:
                with job_lock(get_work_dir() / job.id, job.id):
                    render_professional(job, req, getattr(pipe, "config", cfg), state_mgr)
            finally:
                active.release()

        tasks.add_task(process)
        return {"job_id": job.id, "status": job.status.value}
