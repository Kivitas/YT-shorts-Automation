"""Professional motion graphics from a reviewed script and AutoShorts narration."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from autoshorts.core.exceptions import MediaError
from autoshorts.core.models import ClipCandidate, ClipSelection, Job, JobStatus, VideoMetadata
from autoshorts.core.paths import (
    atomic_write,
    escape_ffmpeg_filter_path,
    get_output_dir,
    get_work_dir,
)
from autoshorts.core.render_spec import RenderRequest
from autoshorts.media.ass_styler import TimedWord, build_ass_script
from autoshorts.media.downloader import probe_video_stream_info, run_command_with_cleanup
from autoshorts.media.encoder_probe import get_ffmpeg_path
from autoshorts.media.kinetic import render_editorial
from autoshorts.media.kokoro_fallback import kokoro_available, synthesize_kokoro
from autoshorts.media.raea_renderer import RaeaBackend
from autoshorts.media.remotion_overlay import (
    overlay_captions,
    render_caption_overlay,
    write_caption_plan,
)
from autoshorts.research_agent.moneyprinter import synthesize_neural_tts

logger = logging.getLogger(__name__)

CaptionRenderer = Literal["ffmpeg", "remotion", "raea", "off"]


class ProfessionalRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(default="", max_length=100)
    script: str = Field(min_length=1, max_length=18000)
    format: Literal["short", "video"] = "short"
    voice: Literal["en-US-AriaNeural", "en-US-ChristopherNeural"] = "en-US-AriaNeural"
    speech: Literal["auto", "local", "online"] = "auto"
    captions: CaptionRenderer = "ffmpeg"


def _split_script(script: str) -> list[str]:
    phrases = []
    for line in re.split(r"\n+|(?<=[.!?])\s+", script):
        words = line.split()
        phrases.extend(" ".join(words[i : i + 23]) for i in range(0, len(words), 23))
    return phrases


def _run_ffmpeg(args: list[str], timeout: float = 180) -> None:
    try:
        run = run_command_with_cleanup(
            [get_ffmpeg_path(), "-nostdin", "-y", "-hide_banner", "-loglevel", "error", *args],
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MediaError("FFmpeg could not finish processing the video or voiceover.") from exc
    if run.returncode:
        raise MediaError(f"FFmpeg processing failed. {(run.stderr or '').strip()[-400:]}")


def _local_narration(req: ProfessionalRequest, work: Path) -> list[dict[str, Any]]:
    if not kokoro_available():
        raise MediaError(
            "Local voiceover is unavailable. Run python scripts/setup_studio.py --only voice."
        )
    words = []
    temporary = work / "phrase.wav"
    elapsed = 0.0
    with wave.open(str(work / "narration.wav"), "wb") as out:
        for index, phrase in enumerate(_split_script(req.script)):
            synthesize_kokoro(phrase, req.voice, temporary)
            with wave.open(str(temporary), "rb") as audio:
                if not index:
                    out.setparams(audio.getparams())
                rate = audio.getframerate()
                frames = audio.readframes(audio.getnframes())
                out.writeframes(frames)
                duration = audio.getnframes() / rate
            tokens = phrase.split()
            step = duration / len(tokens)
            words.extend(
                {"word": token, "start": elapsed + i * step, "end": elapsed + (i + 1) * step}
                for i, token in enumerate(tokens)
            )
            out.writeframes(b"\0" * (round(rate * 0.12) * out.getsampwidth() * out.getnchannels()))
            elapsed += duration + round(rate * 0.12) / rate
    temporary.unlink(missing_ok=True)
    return words


def _narrate(req: ProfessionalRequest, work: Path) -> tuple[list[dict[str, Any]], float, str]:
    if req.speech == "local" or (req.speech == "auto" and kokoro_available()):
        words = _local_narration(req, work)
        engine = "Kokoro"
    else:
        speech, words, _ = synthesize_neural_tts(
            req.script,
            req.voice,
            work / "voice.mp3",
            work / "voice_words.json",
            allow_placeholder=False,
            allow_kokoro=req.speech != "online",
        )
        _run_ffmpeg(["-i", str(speech), "-ac", "1", "-ar", "24000", str(work / "narration.wav")])
        engine = "Connected speech"
    with wave.open(str(work / "narration.wav"), "rb") as narration:
        duration = narration.getnframes() / narration.getframerate()
    if not words:
        raise MediaError("Voiceover produced no caption timings.")
    return words, duration, engine


def _segments(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: list[list[dict[str, Any]]] = []
    page: list[dict[str, Any]] = []
    for word in words:
        if page and (len(page) >= 14 or str(page[-1]["word"]).endswith((".", "!", "?"))):
            groups.append(page)
            page = []
        page.append(word)
    if page:
        groups.append(page)
    return [
        {
            "id": f"s{i}",
            "text": " ".join(word["word"] for word in group),
            "start": group[0]["start"],
            "end": group[-1]["end"],
            "words": [
                {"index": index, "text": word["word"], "start": word["start"], "end": word["end"]}
                for index, word in enumerate(group)
            ],
        }
        for i, group in enumerate(groups)
    ]


def _finish(
    method: CaptionRenderer,
    picture: Path,
    words: list[dict[str, Any]],
    duration: float,
    size: tuple[int, int],
    work: Path,
    config: Any,
) -> tuple[Path, str]:
    if method == "off":
        return picture, "Kinetic"
    width, height = size
    timed = [TimedWord.from_dict(word) for word in words]
    plan = write_caption_plan(
        work / "captions.json",
        timed,
        duration_sec=duration,
        style_preset="minimal",
        top_percent=81 if width > height else 69,
        width=width,
        height=height,
    )
    finished = work / "finished.mp4"
    if method in ("remotion", "raea"):
        try:
            if method == "remotion":
                overlay = render_caption_overlay(
                    plan, work / "captions.webm", timeout_sec=max(180, duration * 12)
                )
                overlay_captions(
                    picture,
                    overlay,
                    finished,
                    ffmpeg_path=get_ffmpeg_path(),
                    timeout_sec=max(180, duration * 8),
                )
            else:
                RaeaBackend(config.raea).render(
                    RenderRequest(
                        job_id=work.name,
                        source_video=picture,
                        output_path=finished,
                        width=width,
                        height=height,
                        layout_mode="full_center_crop",
                        caption_track=plan,
                        branding={"progress_bar_position": "none"},
                    )
                )
            return finished, method.capitalize()
        except (OSError, RuntimeError) as error:
            fallback = f"{method.capitalize()} unavailable: {error}"
    else:
        fallback = None

    ass = work / "captions.ass"
    atomic_write(
        ass,
        build_ass_script(
            timed,
            total_duration_sec=duration,
            style_preset="minimal",
            text_transform="none",
            subtitle_y=1500,
            font_size=43,
            font_name="Arial",
        ),
    )
    _run_ffmpeg(
        [
            "-i",
            str(picture),
            "-vf",
            f"subtitles={escape_ffmpeg_filter_path(ass)}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-c:a",
            "copy",
            "-movflags",
            "+faststart",
            str(finished),
        ],
        timeout=max(180, duration * 6),
    )
    return finished, f"FFmpeg ({fallback[:220]})" if fallback else "FFmpeg"


def create_professional_job(req: ProfessionalRequest) -> Job:
    identifier = "professional_" + uuid4().hex[:12]
    source = f"kinetic://{identifier}"
    title = req.title or _split_script(req.script)[0][:100]
    return Job(
        id=identifier,
        source_url=source,
        clips_only=True,
        layout_mode="full_center_crop",
        status=JobStatus.COMPOSITING,
        is_short=req.format == "short",
        video_metadata=VideoMetadata(
            title=title, channel="AutoShorts", channel_url="", video_url=source, duration=0
        ),
        diagnostics={
            "professional": {
                "stage": "Voiceover",
                "renderer": "Kinetic",
                "draft": req.model_dump(),
            }
        },
    )


def render_professional(job: Job, req: ProfessionalRequest, config: Any, state: Any) -> None:
    work = get_work_dir(job.id)
    work.mkdir(parents=True, exist_ok=True)
    details = job.diagnostics["professional"]
    try:
        words, duration, engine = _narrate(req, work)
        limit = 60 if job.is_short else 1200
        if not 1 <= duration <= limit:
            raise MediaError(
                f"The narration must be between 1 and {limit} seconds for this format."
            )
        atomic_write(work / "aligned_words.json", json.dumps(words, ensure_ascii=False))
        assert job.video_metadata is not None
        job.video_metadata.duration = duration
        title = job.video_metadata.title
        details.update({"stage": "Motion graphics", "voice": engine})
        state.save_job(job)
        size = (1080, 1920) if job.is_short else (1920, 1080)
        picture = render_editorial(
            work,
            title=title,
            duration=duration,
            width=size[0],
            height=size[1],
            segments=_segments(words),
        )
        details["stage"] = "Finishing captions"
        state.save_job(job)
        finished, renderer = _finish(req.captions, picture, words, duration, size, work, config)
        info = probe_video_stream_info(finished)
        if (
            not info.get("has_video")
            or not info.get("has_audio")
            or (info["width"], info["height"]) != size
            or abs(float(info["duration"]) - duration) > 1
        ):
            raise MediaError("The export failed picture, format, or narration validation.")
        output_dir = get_output_dir()
        output = output_dir / f"{job.id}_master.mp4"
        temporary = output_dir / f".{job.id}.mp4"
        try:
            shutil.copyfile(finished, temporary)
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)
        candidate = ClipCandidate(start=0, end=duration, text=req.script, score=1)
        job.candidate_windows = [candidate]
        job.selected_clips = [
            ClipSelection(
                candidate=candidate,
                title=title,
                hook_text=title,
                background_style="none",
                target_duration=min(60, duration),
            )
        ]
        job.raw_video_path = str(picture)
        job.rendered_video_path = str(output)
        details["draft"].pop("script", None)
        details.update({"stage": "Ready for review", "captions": renderer})
        job.transition_to(JobStatus.READY_FOR_REVIEW)
    except Exception as exc:
        details["stage"] = "Failed"
        job.status = JobStatus.FAILED
        job.error_message = (
            str(exc)
            if isinstance(exc, MediaError)
            else "Professional video generation failed. Check Studio logs."
        )
        if not isinstance(exc, MediaError):
            logger.exception("Failed professional video %s", job.id)
    finally:
        state.save_job(job)
