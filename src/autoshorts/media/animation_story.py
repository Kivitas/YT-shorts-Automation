"""Translate story briefs into declarative scenes for the bundled animation templates."""

from __future__ import annotations

import ast
import json
import math
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from autoshorts.core.contracts import LLMProvider
from autoshorts.core.exceptions import AutoShortsError
from autoshorts.media.animation_skills import _kit_environment, _skill, _skills
from autoshorts.media.downloader import run_command_with_cleanup
from autoshorts.media.encoder_probe import get_ffmpeg_path


def story_commands() -> list[str]:
    return [f"/{name}" for name, folder in _skills().items() if (folder / "build.py").is_file()]


def choose_story_command(provider: LLMProvider, story: str) -> str:
    commands = story_commands()
    choices = ", ".join(commands)
    selected = (
        provider.complete(
            f"Choose one animation slash command from {choices}. Reply with only that command. "
            "Use /graph only for a supplied numeric series, /map-route for a supplied route, and "
            "/low-poly for visual character stories when no more specific style fits. "
            f"Story brief: {json.dumps(story, ensure_ascii=False)}",
            max_tokens=40,
            temperature=0,
        )
        .strip()
        .strip('`"')
    )
    return selected if selected in commands else "/low-poly"


def parse_story_request(story: str, command: str | None) -> tuple[str, str, Path]:
    story = story.strip()
    if story.startswith("/"):
        parts = story.split(maxsplit=1)
        inline = parts[0]
        if command and _skill(command)[0] != _skill(inline)[0]:
            raise AutoShortsError(
                "The story uses a different slash command from the selected style."
            )
        command = inline
        story = parts[1] if len(parts) == 2 else ""
    if not story:
        raise AutoShortsError("Enter a story or animation brief after the slash command.")
    name, folder = _skill(command or "/low-poly")
    if not (folder / "build.py").is_file():
        raise AutoShortsError(
            "That command writes a custom explainer project. Use its Claude Code workflow or select a story API template."
        )
    return name, story, folder


def _spec_keys(folder: Path) -> set[str]:
    # Read the pinned builder's declared fields without loading or running Python from it.
    tree = ast.parse((folder / "build.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Dict)
            and any(
                isinstance(target, ast.Name) and target.id == "DEFAULTS" for target in node.targets
            )
        ):
            return {
                key.value
                for key in node.value.keys
                if isinstance(key, ast.Constant)
                and isinstance(key.value, str)
                and key.value not in {"world", "template", "out", "hold"}
            }
    raise AutoShortsError("The animation template does not declare its supported fields.")


def _scalar_or_list(value: Any, depth: int = 0) -> bool:
    if value is None or isinstance(value, bool):
        return True
    if isinstance(value, str):
        return len(value) <= 180 and not any(char in value for char in "<>\x00")
    if isinstance(value, (int, float)):
        return abs(value) <= 1_000_000_000 and math.isfinite(value)
    if isinstance(value, list) and depth < 2 and len(value) <= 40:
        return all(_scalar_or_list(item, depth + 1) for item in value)
    return False


def _parse_plan(reply: str, keys: set[str], scenes: int) -> tuple[str, list[dict[str, Any]]]:
    reply = reply.strip()
    if reply.startswith("```") and reply.endswith("```") and "\n" in reply:
        reply = reply.split("\n", 1)[1][:-3].strip()
    try:
        plan = json.loads(reply)
    except (ValueError, RecursionError) as exc:
        raise AutoShortsError("Return a valid JSON object.") from exc
    if not isinstance(plan, dict) or set(plan) != {"title", "scenes"}:
        raise AutoShortsError("Include exactly a title and scenes in the JSON object.")
    title, specs = plan["title"], plan["scenes"]
    if not isinstance(title, str) or not title.strip() or not _scalar_or_list(title):
        raise AutoShortsError("Use a short plain-text title.")
    if not isinstance(specs, list) or len(specs) != scenes:
        raise AutoShortsError(f"Return exactly {scenes} scene specs.")
    for spec in specs:
        if not isinstance(spec, dict) or not spec or set(spec) - keys:
            raise AutoShortsError("Use only the allowed template fields for each scene.")
        if not all(_scalar_or_list(value) for value in spec.values()):
            raise AutoShortsError(
                "Use only short plain text, bounded numbers, and lists for scene values."
            )
    return title.strip(), specs


def plan_animation_story(
    provider: LLMProvider,
    name: str,
    story: str,
    folder: Path,
    scenes: int,
) -> tuple[str, list[dict[str, Any]]]:
    keys = _spec_keys(folder)
    instructions = (folder / "SKILL.md").read_text(encoding="utf-8")
    prompt = (
        f"Adapt the user's story into exactly {scenes} consecutive beats for the /{name} animation template. "
        "Use the template's visual vocabulary and preserve characters, facts, and story order. "
        "Use concise readable text and make each beat distinct. Do not invent statistics or real routes. "
        "Return only a JSON object with title (a short string) and scenes (an array of template spec objects). "
        f"The only allowed scene fields are {', '.join(sorted(keys))}. Do not return code, paths, or URLs.\n\n"
        f"Template reference:\n{instructions}\n\nStory brief as text:\n{json.dumps(story, ensure_ascii=False)}"
    )
    for attempt in range(2):
        reply = provider.complete(prompt, max_tokens=3000, temperature=0.3)
        try:
            return _parse_plan(reply, keys, scenes)
        except AutoShortsError as exc:
            if attempt:
                raise AutoShortsError(
                    f"The model could not make a usable animation spec. {exc}"
                ) from exc
            prompt = f"{prompt}\n\nThe previous response was invalid. {exc}"
    raise AssertionError("The planning loop always returns or raises")


def _run_render(args: list[str], cwd: Path, timeout: int) -> None:
    try:
        proc = run_command_with_cleanup(args, cwd=cwd, timeout=timeout, env=_kit_environment())
    except subprocess.TimeoutExpired as exc:
        raise AutoShortsError("An animation render timed out.") from exc
    if proc.returncode:
        details = (proc.stderr or proc.stdout or "").strip().splitlines()
        detail = next((line for line in details if "setup.sh" in line), "")
        detail = detail or next((line for line in reversed(details) if line.strip()), "")
        raise AutoShortsError(f"The animation renderer failed. {detail[:320]}")


def render_animation_story(folder: Path, specs: list[dict[str, Any]], output: Path) -> None:
    """Run the selected upstream builder for each beat and assemble its exact output."""
    with TemporaryDirectory(prefix="story-", dir=output.parent) as directory:
        work = Path(directory)
        files = []
        for index, spec in enumerate(specs, 1):
            stem = f"scene-{index:02}"
            source = work / f"{stem}.json"
            source.write_text(
                json.dumps(spec, ensure_ascii=False, allow_nan=False), encoding="utf-8"
            )
            _run_render([sys.executable, str(folder / "build.py"), str(source)], work, 360)
            video = source.with_suffix(".mp4")
            if not video.is_file() or not video.stat().st_size:
                raise AutoShortsError(f"The renderer did not produce video for scene {index}.")
            files.append(video)
        if len(files) == 1:
            files[0].replace(output)
            return
        playlist = work / "story.ffconcat"
        playlist.write_text("".join(f"file {video.name}\n" for video in files), encoding="utf-8")
        combined = work / "combined.mp4"
        _run_render(
            [
                get_ffmpeg_path(),
                "-v",
                "error",
                "-f",
                "concat",
                "-safe",
                "1",
                "-i",
                str(playlist),
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                str(combined),
            ],
            work,
            60,
        )
        combined.replace(output)
