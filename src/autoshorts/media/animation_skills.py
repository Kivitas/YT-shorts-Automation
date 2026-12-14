"""Local entry points for the vendored Claude animation skills."""

from __future__ import annotations

import argparse
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from autoshorts.core.exceptions import AutoShortsError
from autoshorts.core.paths import PROJECT_ROOT

PACK = PROJECT_ROOT / "third_party" / "claude-animation-skills"
VOICE_ENGINES = {"stick-figure", "zach-d-films"}
ALIASES = {"zach-3d-films": "zach-d-films"}


def _skills() -> dict[str, Path]:
    root = PACK / "skills"
    if not root.is_dir():
        raise AutoShortsError("Run animate from a full AutoShorts repository checkout.")
    return {path.parent.name: path.parent for path in sorted(root.glob("*/SKILL.md"))}


def _skill(command: str) -> tuple[str, Path]:
    name = command.removeprefix("/").removeprefix("animation-skills:")
    skills = _skills()
    if name not in skills:
        raise AutoShortsError(
            f"Unknown animation command {command!r}. Run `autoshorts animate list`."
        )
    resolved = ALIASES.get(name, name)
    return resolved, skills[resolved]


def register_animation_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("animate", help="Render or inspect the bundled animation skills")
    commands = parser.add_subparsers(dest="animation_action", required=True)
    commands.add_parser("list", help="List all animation slash commands")
    info = commands.add_parser("info", help="Show a style's full instructions and spec")
    info.add_argument("style")

    setup = commands.add_parser("setup", help="Install the local animation kit dependencies")
    setup.add_argument("--voice", action="store_true", help="Also install the offline voice models")

    init = commands.add_parser("init", help="Copy an explainer engine into a new editable project")
    init.add_argument("style")
    init.add_argument("project", type=Path)

    render = commands.add_parser("render", help="Render a JSON spec or an edited explainer project")
    render.add_argument("style", help="Slash command such as /graph or /stick-figure")
    render.add_argument(
        "source", type=Path, help="JSON spec for a template or explainer project folder"
    )
    render.add_argument(
        "--snap", metavar="TIMES", help="Comma-separated seconds for preview frames"
    )
    render.add_argument("--voice", help="Voiceover file, or kokoro/elevenlabs for /stick-figure")


def _run(*command: str | Path, cwd: Path, env: dict[str, str] | None = None) -> None:
    try:
        subprocess.run([str(value) for value in command], cwd=cwd, env=env, check=True)
    except FileNotFoundError as exc:
        raise AutoShortsError(f"Required animation tool not found: {exc.filename}") from exc
    except subprocess.CalledProcessError as exc:
        raise AutoShortsError(f"Animation command exited with status {exc.returncode}.") from exc


def _kit_environment() -> dict[str, str]:
    # HyperFrames works on CPU. Keep its optional CUDA download opt-in.
    environment = dict(os.environ)
    environment.setdefault("ONNXRUNTIME_NODE_INSTALL_CUDA", "skip")
    environment.setdefault("HYPERFRAMES_NO_TELEMETRY", "1")
    if "HYPERFRAMES_BROWSER_PATH" not in environment:
        browser = (
            shutil.which("chromium")
            or shutil.which("chromium-browser")
            or shutil.which("google-chrome")
        )
        if browser:
            environment["HYPERFRAMES_BROWSER_PATH"] = browser
    return environment


def _setup(voice: bool) -> None:
    kit = PACK / "kit"
    env = _kit_environment()
    if os.name == "nt":
        arguments = ["-Voice"] if voice else []
        _run("powershell", "-NoProfile", "-File", kit / "setup.ps1", *arguments, cwd=kit, env=env)
    else:
        arguments = ["--voice"] if voice else []
        _run("bash", kit / "setup.sh", *arguments, cwd=kit, env=env)


def _init(name: str, skill: Path, project: Path) -> None:
    if name not in VOICE_ENGINES:
        raise AutoShortsError(
            "This template uses a JSON spec. Run `autoshorts animate info` for its schema."
        )
    template = skill / "engine"
    if name == "stick-figure":
        template /= "template"
    try:
        shutil.copytree(template, project)
    except OSError as exc:
        raise AutoShortsError(f"Could not initialize {project}: {exc}") from exc
    print(project)


def _snap_args(raw: str | None) -> list[str]:
    if raw is None:
        return []
    try:
        times = [float(item) for item in raw.split(",")]
    except ValueError as exc:
        raise AutoShortsError("Preview times must be comma-separated numbers.") from exc
    if not all(math.isfinite(value) and value >= 0 for value in times):
        raise AutoShortsError("Preview times must be finite and nonnegative.")
    return ["--snap", ",".join(str(value) for value in times)]


def _render_stick(skill: Path, project: Path, snaps: list[str], voice: str | None) -> None:
    engine = skill / "engine"
    if snaps:
        env = {**os.environ, "NODE_PATH": str(PACK / "kit" / "node_modules")}
        _run("node", engine / "tools" / "render.js", "stills", snaps[1], cwd=project, env=env)
        return
    voice_args = (
        [voice if voice in {"kokoro", "elevenlabs"} else str(Path(voice).resolve())]
        if voice
        else []
    )
    _run("bash", engine / "make.sh", project, *voice_args, cwd=project)


def _render_zach(project: Path, snaps: list[str], voice: str | None) -> None:
    renderer = project / "render.mjs"
    modules = project / "node_modules"
    if not renderer.is_file():
        raise AutoShortsError(
            "This folder is missing render.mjs. Initialize a /zach-d-films project first."
        )
    if not modules.is_dir():
        shared = PACK / "kit" / "node_modules"
        if not (shared / "playwright").is_dir():
            raise AutoShortsError(
                "Set up animation dependencies with `autoshorts animate setup` first."
            )
        try:
            modules.symlink_to(shared, target_is_directory=True)
        except OSError as exc:
            raise AutoShortsError(
                f"Link the kit's node_modules into {project} using the instructions in the skill."
            ) from exc
    if snaps:
        _run("node", renderer, "stills", snaps[1], project / "stills", cwd=project)
        return
    voice_path = Path(voice).resolve() if voice else project / "audio" / "vo.wav"
    if voice and not voice_path.is_file():
        raise AutoShortsError(f"Voiceover file not found: {voice_path}")
    output = project / f"{project.name}.mp4"
    with TemporaryDirectory(prefix=".animation-", dir=project) as directory:
        picture = Path(directory) / "picture.mp4"
        finished = Path(directory) / "finished.mp4"
        _run("node", renderer, "video", picture, "30", cwd=project)
        sound = (
            [
                "-i",
                voice_path,
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-af",
                "apad,loudnorm=I=-14:TP=-1.5",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-shortest",
            ]
            if voice_path.is_file()
            else []
        )
        _run(
            "ffmpeg",
            "-v",
            "error",
            "-i",
            picture,
            *sound,
            "-vf",
            "scale=1080:1920:flags=lanczos",
            "-c:v",
            "libx264",
            "-crf",
            "17",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            finished,
            cwd=project,
        )
        finished.replace(output)
    print(output)


def _render(name: str, skill: Path, source: Path, snap: str | None, voice: str | None) -> None:
    snaps = _snap_args(snap)
    if name in VOICE_ENGINES:
        if not source.is_dir():
            raise AutoShortsError("Select an initialized animation project folder.")
        if name == "stick-figure":
            _render_stick(skill, source, snaps, voice)
        else:
            _render_zach(source, snaps, voice)
    else:
        if voice:
            raise AutoShortsError(
                "Template renders use their JSON spec. Add audio after the render."
            )
        if not source.is_file():
            raise AutoShortsError(f"Animation spec not found: {source}")
        _run(
            sys.executable,
            skill / "build.py",
            source,
            *snaps,
            cwd=source.parent,
            env=_kit_environment(),
        )


def run_animation_command(args: argparse.Namespace) -> int:
    action = args.animation_action
    if action == "list":
        for name in _skills():
            print(f"/{name}")
    elif action == "setup":
        _skills()
        _setup(args.voice)
    else:
        name, skill = _skill(args.style)
        if action == "info":
            print((skill / "SKILL.md").read_text(encoding="utf-8"))
        elif action == "init":
            _init(name, skill, args.project.resolve())
        else:
            _render(name, skill, args.source.resolve(), args.snap, args.voice)
    return 0
