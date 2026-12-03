"""Helpers for tests that inspect the dashboard client scripts (static/js/*.js, loaded in order)."""

from __future__ import annotations

from pathlib import Path

JS_DIR = Path(__file__).resolve().parents[1] / "src" / "autoshorts" / "dashboard" / "static" / "js"


def app_js_files() -> list[Path]:
    return sorted(JS_DIR.glob("*.js"))


def read_app_js() -> str:
    """All client scripts concatenated in load order (equivalent to the old single app.js)."""
    return "".join(p.read_text(encoding="utf-8") for p in app_js_files())
