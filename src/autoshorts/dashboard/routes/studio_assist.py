"""Conversation with the same configured model used for video planning."""

from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from autoshorts.core.config import Settings
from autoshorts.core.exceptions import AutoShortsError
from autoshorts.core.providers import get_provider
from autoshorts.media.animation_story import story_commands


class ChatMessage(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=6000)


class StudioChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)


def register_studio_assist(app: FastAPI, *, cfg: Settings, pipe: Any) -> None:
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
