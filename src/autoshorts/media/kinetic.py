"""Run the pinned Kinetic Canvas renderer with AutoShorts media tools."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from autoshorts.core.exceptions import MediaError
from autoshorts.core.paths import PROJECT_ROOT, RENDER_TOOLS_DIR
from autoshorts.media.downloader import run_command_with_cleanup
from autoshorts.media.encoder_probe import get_ffmpeg_path, get_ffprobe_path

KINETIC_DIR = RENDER_TOOLS_DIR / "kinetic"
BRIDGE = PROJECT_ROOT / "kinetic" / "render.mts"
DESIGN = PROJECT_ROOT / "kinetic" / "editorial.js"


def browser_executable() -> str | None:
    for name in (
        os.environ.get("AUTOSHORTS_KINETIC_BROWSER"),
        os.environ.get("AUTOSHORTS_REMOTION_BROWSER"),
        "chromium",
        "chromium-browser",
        "google-chrome",
        "msedge",
    ):
        if name and (executable := shutil.which(name)):
            return executable
    return None


def kinetic_ready() -> bool:
    return bool(
        shutil.which("node")
        and (KINETIC_DIR / "node_modules/tsx/dist/cli.mjs").is_file()
        and (KINETIC_DIR / "engine/src/video/render.ts").is_file()
        and (
            browser_executable() or any((KINETIC_DIR / "browser").glob("chromium_headless_shell-*"))
        )
    )


def render_editorial(
    work: Path,
    *,
    title: str,
    duration: float,
    width: int,
    height: int,
    segments: list[dict[str, Any]],
) -> Path:
    """Render trusted motion graphics against project narration and its phrase timeline."""
    if not kinetic_ready():
        raise MediaError("Kinetic is unavailable. Run python scripts/setup_studio.py.")
    work = work.resolve()
    manifest = work / "editorial.json"
    manifest.write_text(
        json.dumps(
            {
                "title": title,
                "width": width,
                "height": height,
                "duration": duration,
                "segments": segments,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "KINETIC_DATA_DIR": str(work),
        "KINETIC_RENDER_WORKERS": "2",
        "FFMPEG_PATH": get_ffmpeg_path(),
        "FFPROBE_PATH": get_ffprobe_path() or "ffprobe",
        "PLAYWRIGHT_BROWSERS_PATH": str(KINETIC_DIR / "browser"),
    }
    if browser := browser_executable():
        env["AUTOSHORTS_KINETIC_BROWSER"] = browser
    output = work / "kinetic.mp4"
    try:
        proc = run_command_with_cleanup(
            [
                shutil.which("node") or "node",
                str(KINETIC_DIR / "node_modules/tsx/dist/cli.mjs"),
                "--tsconfig",
                str(KINETIC_DIR / "engine/tsconfig.json"),
                str(BRIDGE),
                str(KINETIC_DIR),
                str(manifest),
                str(DESIGN),
            ],
            timeout=max(180, duration * 15),
            cwd=str(work),
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MediaError("Kinetic could not finish the motion graphics render.") from exc
    if proc.returncode or not output.is_file() or output.stat().st_size == 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise MediaError(f"Kinetic rendering failed. {' '.join(detail[:2])[:350]}")
    return output
