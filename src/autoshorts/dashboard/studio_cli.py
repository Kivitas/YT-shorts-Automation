"""Scriptable client for the local Studio planning, generation, and queue APIs."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

from autoshorts.core.exceptions import AutoShortsError
from autoshorts.core.paths import atomic_write


def register_studio_parser(subparsers: argparse._SubParsersAction) -> None:
    studio = subparsers.add_parser(
        "studio", help="Use Studio through its local API with JSON output"
    )
    studio.add_argument("--url", default="http://localhost:8765", help="Local dashboard origin")
    actions = studio.add_subparsers(dest="studio_action", required=True)
    chat = actions.add_parser("chat", help="Send a planning message to the configured model")
    chat.add_argument("text", help="Message, or - to read stdin")
    chat.add_argument("--history", type=Path, help="Read and append a JSON conversation file")
    animation = actions.add_parser("animate", help="Render a story or slash command brief")
    animation.add_argument("text", help="Story, or - to read stdin")
    animation.add_argument("--scenes", type=int, choices=(1, 2, 3), default=3)
    animation.add_argument("--wait", action="store_true")
    narration = actions.add_parser("narrate", help="Render the supplied script as a narrated Short")
    narration.add_argument("text", help="Script, or - to read stdin")
    narration.add_argument("--title")
    narration.add_argument("--voice")
    professional = actions.add_parser("professional", help="Create a narrated Kinetic video")
    professional.add_argument("text", help="Reviewed script, or - to read stdin")
    professional.add_argument("--title", default="")
    professional.add_argument("--format", choices=("short", "video"), default="short")
    professional.add_argument("--speech", choices=("auto", "local", "online"), default="auto")
    professional.add_argument(
        "--captions", choices=("ffmpeg", "remotion", "raea", "off"), default="ffmpeg"
    )
    clip = actions.add_parser(
        "clip", help="Create Shorts from a source URL or an approved campaign source"
    )
    clip.add_argument("url", nargs="?")
    clip.add_argument("--campaign")
    clip.add_argument("--source")
    clip.add_argument("--count", type=int, choices=range(1, 6))
    review = actions.add_parser("edit", help="Apply review options from JSON or stdin")
    review.add_argument("id")
    review.add_argument("options", help="A JSON object, or - to read stdin")
    for name, help_text in (
        ("animation-status", "Get story render status"),
        ("use-animation", "Submit a ready animation to Shorts Studio for review"),
        ("batch-status", "Get bulk dispatch results"),
        ("handoff", "Inspect the required manual publishing actions for a clip"),
        ("job", "Inspect an individual render job and its stages"),
        ("rerender", "Render a job again after editing"),
    ):
        actions.add_parser(name, help=help_text).add_argument("id")
    actions.add_parser("commands", help="List story animation slash commands")
    queue = actions.add_parser("queue", help="Count eligible and held uploads")
    queue.add_argument("--scope", choices=("all", "shorts", "videos"), default="all")
    push = actions.add_parser("push", help="Dispatch eligible YouTube uploads now")
    push.add_argument("--scope", choices=("all", "shorts", "videos"), default="all")
    quantity = push.add_mutually_exclusive_group(required=True)
    quantity.add_argument("--count", type=int)
    quantity.add_argument("--all", action="store_true")
    push.add_argument("--wait", action="store_true")


def _text(value: str) -> str:
    return sys.stdin.read(18001).strip() if value == "-" else value


def _request(client: httpx.Client, method: str, path: str, **kwargs):
    try:
        response = client.request(method, path, **kwargs)
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise AutoShortsError(
            "Could not reach the local Studio API. Start the dashboard and check --url."
        ) from exc
    if not response.is_success or isinstance(data, dict) and data.get("success") is False:
        detail = (data.get("detail") or data.get("message")) if isinstance(data, dict) else None
        detail = detail or f"HTTP {response.status_code}"
        raise AutoShortsError(detail if isinstance(detail, str) else json.dumps(detail))
    return data


def _wait(client: httpx.Client, path: str, data: dict) -> dict:
    end = time.monotonic() + 1800
    while data.get("status") in {"queued", "running", "planning", "rendering"}:
        if time.monotonic() >= end:
            raise AutoShortsError(f"Studio is still working. Check status for {data['id']}.")
        time.sleep(1.5)
        data = _request(client, "GET", path)
    return data


def _execute(args: argparse.Namespace, client: httpx.Client) -> dict:
    action = args.studio_action
    if action == "chat":
        try:
            history = (
                json.loads(args.history.read_text(encoding="utf-8"))
                if args.history and args.history.is_file()
                else []
            )
        except (OSError, ValueError) as exc:
            raise AutoShortsError("Could not read the conversation history JSON.") from exc
        if not isinstance(history, list):
            raise AutoShortsError("Expected a JSON list in --history.")
        turn = {"role": "user", "content": _text(args.text)}
        messages = [*history[-19:], turn]
        if all(
            isinstance(item, dict) and isinstance(item.get("content"), str) for item in messages
        ):
            while len(messages) > 1 and sum(len(item["content"]) for item in messages) > 24000:
                messages.pop(0)
        result = _request(client, "POST", "/api/studio/chat", json={"messages": messages})
        if args.history:
            messages.append({"role": "assistant", "content": result["reply"]})
            atomic_write(args.history, json.dumps(messages, ensure_ascii=False, indent=2))
        return result
    if action == "animate":
        data = _request(
            client,
            "POST",
            "/api/animations/story",
            json={"story": _text(args.text), "scenes": args.scenes},
        )
        return _wait(client, f"/api/animations/{data['id']}", data) if args.wait else data
    if action == "narrate":
        payload = {
            "script_body": _text(args.text),
            "layout_mode": "full_center_crop",
            "background_category": "none",
            "style_preset": "minimal",
        }
        payload.update(
            {
                key: value
                for key, value in {"title": args.title, "voice": args.voice}.items()
                if value
            }
        )
        if not payload["script_body"].strip():
            raise AutoShortsError("Enter a narration script.")
        return _request(client, "POST", "/api/faceless/create", json=payload)
    if action == "professional":
        return _request(
            client,
            "POST",
            "/api/studio/professional",
            json={
                "script": _text(args.text),
                "title": args.title,
                "format": args.format,
                "speech": args.speech,
                "captions": args.captions,
            },
        )
    if action == "clip":
        if not args.url and not (args.campaign and args.source):
            raise AutoShortsError("Provide a source URL or both --campaign and --source.")
        return _request(
            client,
            "POST",
            "/api/jobs/submit",
            json={
                "links": args.url or "",
                "campaign_id": args.campaign,
                "campaign_source_id": args.source,
                "clips_per_video": args.count,
                "clips_only": True,
            },
        )
    if action == "commands":
        return _request(client, "GET", "/api/animations/commands")
    if action == "queue":
        return _request(client, "GET", "/api/scheduler/upload-batch", params={"scope": args.scope})
    if action == "push":
        data = _request(
            client,
            "POST",
            "/api/scheduler/upload-batch",
            json={"scope": args.scope, "count": args.count},
        )
        return (
            _wait(client, f"/api/scheduler/upload-batch/{data['id']}", data) if args.wait else data
        )

    job_id = quote(args.id, safe="")
    if action == "batch-status":
        return _request(client, "GET", f"/api/scheduler/upload-batch/{job_id}")
    if action == "handoff":
        return _request(client, "GET", f"/api/jobs/{job_id}/publish-handoff")
    if action == "job":
        return _request(client, "GET", f"/api/jobs/{job_id}")
    if action == "edit":
        try:
            options = json.loads(_text(args.options))
        except ValueError as exc:
            raise AutoShortsError("Enter valid JSON review options.") from exc
        if not isinstance(options, dict):
            raise AutoShortsError("Review options must be a JSON object.")
        return _request(client, "PATCH", f"/api/jobs/{job_id}", json=options)
    if action == "rerender":
        return _request(client, "POST", f"/api/jobs/{job_id}/rerender")
    data = _request(client, "GET", f"/api/animations/{job_id}")
    if action == "use-animation":
        if data.get("status") != "ready":
            raise AutoShortsError("The animation is not ready for review.")
        return _request(
            client,
            "POST",
            "/api/jobs/submit",
            json={
                "media_id": data["media"]["id"],
                "clips_only": True,
                "auto_upload": False,
                "immediate_upload": False,
            },
        )
    return data


def run_studio_command(args: argparse.Namespace) -> int:
    target = urlsplit(args.url)
    if (
        target.scheme not in {"http", "https"}
        or target.hostname not in {"localhost", "127.0.0.1", "::1"}
        or target.username is not None
        or target.path not in {"", "/"}
        or target.query
        or target.fragment
    ):
        raise AutoShortsError("Use a local dashboard origin such as http://localhost:8765.")
    with httpx.Client(base_url=args.url, timeout=300.0, trust_env=False) as client:
        result = _execute(args, client)
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result.get("status") in {"failed", "stopped"} else 0
