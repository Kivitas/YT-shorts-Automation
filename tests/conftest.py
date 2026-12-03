"""Pytest configuration and global offline safety fixtures."""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from autoshorts.pipeline import ShortsPipeline

os.environ.setdefault("AUTOSHORTS_WOJAK_REMOTE_ASSETS", "0")


@pytest.fixture(autouse=True)
def _isolate_repo_asset_and_output_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Point writable repo folders (assets/, output/) at tmp_path so no test writes into the repo.

    Each importing module binds the helper by name, so every binding is patched, not only
    autoshorts.core.paths.
    """
    assets_dir = tmp_path / "isolated_assets"
    output_dir = tmp_path / "isolated_output"

    def _assets() -> Path:
        assets_dir.mkdir(parents=True, exist_ok=True)
        return assets_dir

    def _output() -> Path:
        output_dir.mkdir(parents=True, exist_ok=True)
        return output_dir

    monkeypatch.setattr("autoshorts.core.paths.get_assets_dir", _assets)
    monkeypatch.setattr("autoshorts.core.paths.get_output_dir", _output)
    monkeypatch.setattr("autoshorts.dashboard.routes.system.get_assets_dir", _assets)
    monkeypatch.setattr("autoshorts.media.background_fetcher.get_assets_dir", _assets)


@pytest.fixture(autouse=True)
def _block_real_google_oauth(monkeypatch: pytest.MonkeyPatch):
    """Never let a test reach Google or open a browser.

    The dev machine's real GOOGLE_OAUTH_* values can leak in through os.environ, which makes the
    OAuth settings endpoints start a real consent flow (blocking forever, or opening a browser
    with a dummy client id and landing on Google's "invalid_client" page).
    """
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_SECRET", raising=False)
    monkeypatch.setattr("webbrowser.open", lambda *a, **k: False)
    monkeypatch.setattr("webbrowser.open_new", lambda *a, **k: False)
    monkeypatch.setattr("webbrowser.open_new_tab", lambda *a, **k: False)

    def _blocked(*_a, **_k):
        raise RuntimeError("Real Google OAuth flows are blocked in tests")

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow

        monkeypatch.setattr(InstalledAppFlow, "run_local_server", _blocked)
    except ImportError:
        pass


@pytest.fixture(autouse=True)
def _mock_pipeline_network_for_tests(monkeypatch: pytest.MonkeyPatch):
    """Ensure pipeline unit tests use an offline mock LLM provider by default instead of live APIs."""
    orig_init = ShortsPipeline.__init__

    def wrapped_init(self, *args, **kwargs):
        if "llm_provider" not in kwargs or kwargs.get("llm_provider") is None:
            mock_llm = MagicMock()
            mock_llm.score_options.return_value = {"A": 0.95, "B": 0.05}
            mock_llm.complete.return_value = "Viral Hook Moment #Shorts"
            mock_llm.generate.return_value = json.dumps(
                {
                    "hook_in_sec": 0.0,
                    "hook_out_sec": 30.0,
                    "recommended_title": "Test Title #Shorts",
                    "recommended_hook": "Shocking Moment",
                    "jump_cuts": [],
                    "zoom_punch_ins": [],
                    "caption_corrections": [],
                    "background_style_recommendation": "minecraft",
                }
            )
            kwargs["llm_provider"] = mock_llm
        orig_init(self, *args, **kwargs)

        if "config" not in kwargs or kwargs.get("config") is None:
            self.config.job_defaults.auto_approve = False

    monkeypatch.setattr(ShortsPipeline, "__init__", wrapped_init)


@pytest.fixture(autouse=True)
def _hide_ffprobe_by_default(monkeypatch):
    """Keep the suite independent of whether ffprobe is installed on this machine.

    Tests that exercise the ffprobe path set their own value; everything else uses the
    ffmpeg -i fallback, which is what the mocked subprocess outputs in those tests expect.
    """
    monkeypatch.setattr("autoshorts.media.compositor.get_ffprobe_path", lambda: None, raising=False)


@pytest.fixture(autouse=True)
def _pin_render_backends_to_ffmpeg_only(monkeypatch: pytest.MonkeyPatch):
    """Keep the suite independent of a locally installed raea or Remotion.

    The AUTO render chain is raea -> remotion -> ffmpeg; on a dev machine with both installed,
    tests that mock the compositor would otherwise reach real renderers (and call the mock
    several times). Tests that need them inject fake backends (``pipe.render_backends``) or
    patch these two names themselves, which overrides this fixture.
    """
    monkeypatch.setattr("autoshorts.media.render_dispatch.load_raea_backend", lambda *a, **k: None)
    monkeypatch.setattr(
        "autoshorts.media.remotion_overlay.is_remotion_ready", lambda *a, **k: False
    )
    monkeypatch.setattr("autoshorts.pipeline.stages_media.is_remotion_ready", lambda *a, **k: False)


@pytest.fixture(autouse=True)
def _offline_safe_connectivity(monkeypatch):
    """Scheduler dispatch probes DNS (1.1.1.1 / 8.8.8.8). Tests must never hit the network,
    so report a healthy connection by default. Tests that simulate an outage patch
    ``probe_connectivity`` themselves, which overrides this default."""
    from autoshorts.core.resilience import ConnectivityStatus

    def _online(timeout: float = 2.5) -> ConnectivityStatus:
        return ConnectivityStatus(
            internet_online=True,
            youtube_reachable=True,
            sponsorblock_reachable=True,
            status_mode="online",
            message="test: connectivity stubbed",
        )

    monkeypatch.setattr("autoshorts.scheduler.spread_scheduler.probe_connectivity", _online)


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


@pytest.fixture(autouse=True)
def _block_external_network(monkeypatch):
    """Fail any test that opens a non-loopback TCP connection.

    Tests must mock network clients (httpx.MockTransport, patched subprocess calls). A real
    connection would make results depend on the machine, so it is an error instead of a
    silent pass or hang."""
    real_connect = socket.socket.connect

    def _guarded_connect(self, address):
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in _LOOPBACK_HOSTS and not str(host).startswith("/"):
            raise RuntimeError(f"test attempted an external network connection to {host!r}")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)
