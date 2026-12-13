"""Dashboard API for local campaigns and authorized source uploads."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import FastAPI, Form, HTTPException, UploadFile
from pydantic import ValidationError

from autoshorts.core.campaigns import (
    Campaign,
    CampaignDraft,
    CampaignMedia,
    CampaignMediaTooLarge,
    CampaignStore,
    CampaignValidationError,
)


def register_campaigns(app: FastAPI, *, campaigns: CampaignStore) -> None:
    @app.get("/api/campaigns")
    def list_campaigns(include_archived: bool = False) -> dict[str, list[Campaign]]:
        return {"campaigns": campaigns.list(include_archived=include_archived)}

    @app.post("/api/campaigns", status_code=201)
    def create_campaign(request: CampaignDraft) -> Campaign:
        try:
            return campaigns.create(request)
        except CampaignValidationError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/campaigns/media", status_code=201)
    def upload_campaign_media(
        file: UploadFile, authorized: Annotated[bool, Form()]
    ) -> CampaignMedia:
        if not authorized:
            raise HTTPException(422, "Confirm you have permission to use this source video")
        try:
            return campaigns.import_media(file.file, file.filename or "video.mp4")
        except CampaignMediaTooLarge as exc:
            raise HTTPException(413, str(exc)) from exc
        except CampaignValidationError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/campaigns/{campaign_id}")
    def get_campaign(campaign_id: str) -> Campaign:
        return _require_campaign(campaigns.get(campaign_id))

    @app.patch("/api/campaigns/{campaign_id}")
    def update_campaign(campaign_id: str, patch: dict[str, Any]) -> Campaign:
        try:
            return _require_campaign(campaigns.update(campaign_id, patch))
        except CampaignValidationError as exc:
            raise HTTPException(422, str(exc)) from exc
        except ValidationError as exc:
            raise HTTPException(
                422, exc.errors(include_context=False, include_input=False, include_url=False)
            ) from exc

    @app.post("/api/campaigns/{campaign_id}/archive")
    def archive_campaign(campaign_id: str) -> Campaign:
        return _require_campaign(campaigns.archive(campaign_id))


def _require_campaign(campaign: Campaign | None) -> Campaign:
    if campaign is None:
        raise HTTPException(404, "Campaign not found")
    return campaign
