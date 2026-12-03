"""Per-section narration audio for long-form videos with consistent character cast voices."""

from __future__ import annotations

import asyncio
import logging
import wave
from pathlib import Path
from typing import Any

from autoshorts.longform.types import LongformScript, Section, SectionAudio

logger = logging.getLogger(__name__)

NARRATOR_VOICE = "en-US-ChristopherNeural"
# Slightly brisker delivery for long-form narration; voices stay unchanged.
LONGFORM_EDGE_RATE = "+10%"
# Silence between sections so each narration beat breathes (added to the timeline, see below).
SECTION_GAP_SECONDS = 0.35
SECONDARY_VOICE = "en-US-AriaNeural"
VOICES = (NARRATOR_VOICE, SECONDARY_VOICE)

SPEAKER_VOICES: dict[str, str] = {
    "narrator": NARRATOR_VOICE,
    "host": NARRATOR_VOICE,
    "main": NARRATOR_VOICE,
    "character_a": NARRATOR_VOICE,
    "skeptic": SECONDARY_VOICE,
    "cohost": SECONDARY_VOICE,
    "guest": SECONDARY_VOICE,
    "character_b": SECONDARY_VOICE,
    "friend": "en-US-GuyNeural",
}


def voice_for_section(section: Section, default_voice: str | None = None) -> str:
    """Resolve the consistent character cast voice for a script section."""
    if default_voice:
        return default_voice
    speaker = (getattr(section, "speaker", "narrator") or "narrator").strip().lower()
    return SPEAKER_VOICES.get(speaker, NARRATOR_VOICE)


def _edge(
    text: str,
    voice: str,
    audio: Path,
    words_path: Path,
    rate: str = "+0%",
) -> tuple[list[dict[str, Any]], float]:
    from autoshorts.research_agent import moneyprinter

    _path, words, duration = asyncio.run(
        moneyprinter._async_synthesize_edge_tts(text, voice, audio, words_path, rate=rate)
    )
    if not audio.exists() or audio.stat().st_size == 0:
        raise RuntimeError("Edge TTS produced no audio")
    return list(words), float(duration)


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def _kokoro(text: str, voice: str, wav_path: Path) -> tuple[list[dict[str, Any]], float]:
    from autoshorts.media.compositor import FasterWhisperTranscriber
    from autoshorts.media.kokoro_fallback import synthesize_kokoro

    out = Path(synthesize_kokoro(text, voice, wav_path))
    words = list(FasterWhisperTranscriber().align_words(out))
    try:
        duration = _wav_duration(out)
    except Exception:
        duration = float(words[-1]["end"]) if words else 0.0
    return words, duration


def synthesize_sections(
    script: LongformScript, work_dir: Path, voice: str | None = None
) -> list[SectionAudio]:
    """Synthesize every section using consistent character cast voices."""
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    results: list[SectionAudio] = []
    for i, section in enumerate(script.sections):
        v = voice_for_section(section, default_voice=voice)
        text = section.narration
        mp3 = work_dir / f"section_{i:02d}.mp3"
        words_json = work_dir / f"section_{i:02d}_words.json"
        try:
            words, duration = _edge(text, v, mp3, words_json, rate=LONGFORM_EDGE_RATE)
            path = mp3
        except Exception as edge_err:
            logger.warning(
                "Edge TTS failed for section %d (%s); trying Kokoro.", i, edge_err, exc_info=True
            )
            wav = work_dir / f"section_{i:02d}.wav"
            try:
                words, duration = _kokoro(text, v, wav)
                path = wav
            except Exception as kokoro_err:
                raise RuntimeError(
                    f"No TTS available for section {i}: Edge TTS failed ({edge_err}); "
                    f"Kokoro failed ({kokoro_err}). Check your network connection or install kokoro."
                ) from kokoro_err
        if duration <= 0 and words:
            duration = float(words[-1].get("end", 0.0))
        # Every section but the last is followed by a narration gap; the timeline must include it.
        if i < len(script.sections) - 1:
            duration += SECTION_GAP_SECONDS
        results.append(
            SectionAudio(section=section, audio_path=path, words=words, duration=duration)
        )
    return results


def total_duration(sections: list[SectionAudio]) -> float:
    return float(sum(s.duration for s in sections))
