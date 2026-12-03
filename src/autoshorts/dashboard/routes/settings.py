"""Settings, authentication and provider-test routes.

Each route is registered by register_settings(); bodies were moved verbatim from create_app.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, UploadFile

from autoshorts.core.config import Settings
from autoshorts.core.settings_manager import (
    apply_settings_update,
    get_public_settings_payload,
    get_youtube_oauth_status,
    save_youtube_client_secret,
)
from autoshorts.dashboard._shared import (
    logger,
)
from autoshorts.dashboard.schemas import (
    TestProviderRequest,
)


def register_settings(
    app: FastAPI, *, _enrich_public_settings: Any, cfg: Any, pipe: Any, state_mgr: Any
) -> None:
    """Routes for the settings area (moved verbatim from create_app)."""
    # -------------------------------------------------------------------------
    # Authentication & Studio Edge Automation API
    # -------------------------------------------------------------------------

    @app.post("/api/auth/edge-login")
    async def edge_login(background_tasks: BackgroundTasks) -> dict[str, Any]:
        """Explain the Edge sign-in for YouTube Studio without opening a browser window.

        The dashboard never opens a visible browser: the Studio sign-in needs a window only once,
        so it is run from the terminal with `python run.py edge-login` when Studio mode is used.
        """

        if getattr(getattr(cfg, "upload", None), "mode", "api") != "studio":
            return {
                "success": False,
                "message": (
                    "Not needed: uploads use the YouTube API. The Edge sign-in is only for "
                    "Studio upload mode."
                ),
            }
        return {
            "success": False,
            "message": (
                "The Studio sign-in opens a visible Edge window, so it does not run from the "
                "dashboard. Run `python run.py edge-login` in a terminal instead."
            ),
        }

    @app.get("/api/auth/edge-login/status")
    async def get_edge_login_status() -> dict[str, Any]:
        """Return real-time Edge login session status and credential check."""
        from autoshorts.uploader.studio_playwright import (
            PlaywrightStudioUploader,
            get_login_session_state,
        )

        session_state = get_login_session_state()

        # If an interactive login session is actively running, avoid launching a headless check
        if session_state.get("status") == "running":
            login_check = {"signed_in": False, "channel_name": None}
        else:
            uploader = PlaywrightStudioUploader(config=cfg)
            login_check = await asyncio.to_thread(uploader.check_login_status)

        status_val = session_state.get("status", "idle")
        channel = session_state.get("channel_name") or login_check.get("channel_name")
        signed_in = bool(login_check.get("signed_in") or status_val == "signed_in")

        if status_val == "idle" and signed_in:
            status_val = "signed_in"

        return {
            **session_state,
            "status": status_val,
            "channel_name": channel,
            "signed_in": signed_in,
            "session": session_state,
            "login_status": login_check,
        }

    @app.get("/api/auth/edge-status")
    async def get_edge_status_alias() -> dict[str, Any]:
        """Alias for /api/auth/edge-login/status."""
        return await get_edge_login_status()

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        """Return current application settings with masked secrets."""
        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        return _enrich_public_settings(active_cfg, get_public_settings_payload(active_cfg))

    @app.post("/api/settings")
    async def update_settings(payload: dict[str, Any]) -> dict[str, Any]:
        """Apply updates to config.yaml and .env, reloading subsystems in place."""
        nonlocal cfg
        from pydantic import SecretStr

        from autoshorts.core.paths import PROJECT_ROOT
        from autoshorts.core.settings_manager import update_env_file

        sec_in = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else {}
        extra_env: dict[str, str] = {}
        for k_alias, env_k in [
            ("eachlabs_api_key", "EACHLABS_API_KEY"),
            ("EACHLABS_API_KEY", "EACHLABS_API_KEY"),
            ("pexels_api_key", "PEXELS_API_KEY"),
            ("PEXELS_API_KEY", "PEXELS_API_KEY"),
            ("pixabay_api_key", "PIXABAY_API_KEY"),
            ("PIXABAY_API_KEY", "PIXABAY_API_KEY"),
        ]:
            val = sec_in.get(k_alias) if k_alias in sec_in else payload.get(k_alias)
            if val and isinstance(val, str) and "•" not in val and val.strip():
                extra_env[env_k] = val.strip()
                os.environ[env_k] = val.strip()

        if extra_env:
            try:
                update_env_file(PROJECT_ROOT / ".env", extra_env)
            except Exception as env_err:
                logger.warning("Could not update extra keys in .env: %s", env_err, exc_info=True)

        try:
            new_settings = apply_settings_update(payload)
        except Exception as e:
            logger.error("Failed to apply settings update: %s", e, exc_info=True)
            raise HTTPException(status_code=400, detail=f"Failed to update settings: {e}") from e

        if "EACHLABS_API_KEY" in extra_env and hasattr(new_settings, "eachlabs_api_key"):
            new_settings.eachlabs_api_key = SecretStr(extra_env["EACHLABS_API_KEY"])
        if "PEXELS_API_KEY" in extra_env and hasattr(new_settings, "pexels_api_key"):
            new_settings.pexels_api_key = SecretStr(extra_env["PEXELS_API_KEY"])
        if "PIXABAY_API_KEY" in extra_env and hasattr(new_settings, "pixabay_api_key"):
            new_settings.pixabay_api_key = SecretStr(extra_env["PIXABAY_API_KEY"])

        cfg = new_settings
        if pipe:
            pipe.config = new_settings

            # 1. LLM Provider
            try:
                from autoshorts.core.providers import get_provider

                pipe.llm_provider = get_provider(settings=pipe.config)
            except Exception as e:
                logger.warning("Could not re-initialize LLM provider: %s", e, exc_info=True)

            # 2. Uploader
            try:
                mode = getattr(pipe.config.upload, "mode", "api")
                if mode == "studio":
                    from autoshorts.uploader.studio_playwright import PlaywrightStudioUploader

                    pipe.uploader = PlaywrightStudioUploader(config=pipe.config)
                elif mode == "local":
                    from autoshorts.uploader.local_exporter import LocalExportUploader

                    pipe.uploader = LocalExportUploader()
                elif mode in ("api", "youtube"):
                    from autoshorts.uploader.youtube_api import YouTubeApiUploader

                    pipe.uploader = YouTubeApiUploader(
                        config=pipe.config,
                        quota_tracker=getattr(pipe, "quota_tracker", None),
                    )
                if hasattr(pipe, "scheduler") and pipe.scheduler is not None:
                    pipe.scheduler.uploader = pipe.uploader
                    if hasattr(pipe.config, "scheduler"):
                        pipe.scheduler.config = pipe.config.scheduler
            except Exception as e:
                logger.warning("Could not re-initialize uploader: %s", e, exc_info=True)

            # 3. Safety Cleaner
            try:
                from autoshorts.cleanup.safety_cleaner import SafetyCleaner

                pipe.cleaner = SafetyCleaner(
                    config=pipe.config,
                    state_manager=getattr(pipe, "state_manager", state_mgr),
                )
                if hasattr(pipe, "scheduler") and pipe.scheduler is not None:
                    pipe.scheduler.cleaner = pipe.cleaner
            except Exception as e:
                logger.warning("Could not re-initialize safety cleaner: %s", e, exc_info=True)

        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        return {
            "success": True,
            "settings": _enrich_public_settings(
                active_cfg, get_public_settings_payload(active_cfg)
            ),
        }

    @app.post("/api/settings/youtube-client-secret")
    async def upload_youtube_client_secret(
        request: Request,
        file: UploadFile | None = None,
    ) -> dict[str, Any]:
        """Save and validate YouTube Data API v3 OAuth client_secret.json."""
        raw_content: str | bytes = ""
        content_type = request.headers.get("content-type", "")

        if "application/json" in content_type:
            try:
                body = await request.json()
                if isinstance(body, dict):
                    if "client_secret_json" in body:
                        val = body["client_secret_json"]
                        raw_content = json.dumps(val) if isinstance(val, dict) else str(val)
                    else:
                        raw_content = json.dumps(body)
                else:
                    raw_content = str(body)
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {e}") from e
        elif file is not None:
            raw_content = await file.read()
        else:
            try:
                form = await request.form()
                if "file" in form and hasattr(form["file"], "read"):
                    raw_content = await form["file"].read()
                elif "client_secret_json" in form:
                    raw_content = str(form["client_secret_json"])
                else:
                    body_bytes = await request.body()
                    if body_bytes:
                        raw_content = body_bytes
                    else:
                        raise HTTPException(
                            status_code=400, detail="No client secret data provided"
                        )
            except HTTPException:
                raise
            except Exception as e:
                raise HTTPException(status_code=400, detail=f"Failed to parse upload: {e}") from e

        from autoshorts.core.paths import get_data_dir

        dest_path = get_data_dir() / "client_secret.json"
        try:
            meta = save_youtube_client_secret(raw_content, dest_path=dest_path)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except Exception as e:
            logger.error("Failed to save YouTube client secret: %s", e, exc_info=True)
            raise HTTPException(status_code=500, detail=f"Failed to save client secret: {e}") from e

        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        return {
            "success": True,
            "youtube_oauth": get_youtube_oauth_status(active_cfg),
            "client_id_masked": meta.get("client_id_masked", ""),
            "project_id": meta.get("project_id", ""),
        }

    @app.post("/api/settings/youtube-oauth")
    async def start_youtube_oauth() -> dict[str, Any]:
        """Start interactive Google OAuth flow and return the consent URL for the browser."""
        from autoshorts.core.paths import get_data_dir
        from autoshorts.core.settings_manager import (
            ensure_client_secret_file,
            start_youtube_oauth_session,
        )

        c_path = get_data_dir() / "client_secret.json"
        t_path = get_data_dir() / "token.json"
        if not ensure_client_secret_file(c_path):
            raise HTTPException(
                status_code=400,
                detail="Client secret file not found. Upload client_secret.json first.",
            )

        def _recover_oauth_slots() -> None:
            try:
                recovered = (
                    state_mgr.recover_oauth_failed_slots()
                    if hasattr(state_mgr, "recover_oauth_failed_slots")
                    else 0
                )
                if recovered:
                    logger.info(
                        "Re-queued %d OAuth-failed scheduler slot(s) after auth.", recovered
                    )
            except Exception as rec_err:
                logger.debug("Post-OAuth slot recovery skipped: %s", rec_err)

        return await asyncio.to_thread(
            start_youtube_oauth_session,
            client_secret_path=c_path,
            token_path=t_path,
            on_authorized=_recover_oauth_slots,
        )

    @app.get("/api/settings/youtube-oauth/status")
    async def get_youtube_oauth_status_endpoint() -> dict[str, Any]:
        """Return real-time YouTube Data API v3 OAuth configuration status."""
        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        return get_youtube_oauth_status(active_cfg)

    @app.post("/api/settings/test-provider")
    async def test_provider(req: TestProviderRequest) -> dict[str, Any]:
        """Test connectivity and list available models for an LLM provider."""
        from autoshorts.core.providers import get_provider

        active_cfg = pipe.config if isinstance(getattr(pipe, "config", None), Settings) else cfg
        try:
            provider = get_provider(
                name=req.provider,
                api_key=req.api_key,
                settings=active_cfg,
            )
            models = await asyncio.to_thread(provider.list_models)
            return {
                "success": True,
                "provider": provider.name,
                "models": models,
                "privacy_badge": provider.privacy_badge,
            }
        except Exception as e:
            logger.error("Provider test failed for %s: %s", req.provider, e, exc_info=True)
            raise HTTPException(status_code=400, detail=str(e)) from e

    @app.get("/api/settings/credentials-health")
    async def get_credentials_health() -> dict[str, Any]:
        """Audit all configured API keys and OAuth tokens for expiration or revocation."""
        from autoshorts.core.credential_guardian import audit_all_credentials

        reports = audit_all_credentials(pipe.config)
        return {
            "success": True,
            "credentials": {k: v.model_dump() for k, v in reports.items()},
        }
