"""Offline Kokoro narration with a compatibility path for existing CLI installs."""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
import uuid
import wave
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path

from autoshorts.core.paths import get_data_dir, get_work_dir

logger = logging.getLogger(__name__)

MODEL_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")
_TIMEOUT_SEC = 300

_VOICE_MAP = {
    "en-us-christopherneural": "am_michael",
    "en-us-guyneural": "am_adam",
    "en-us-arianeural": "af_sarah",
}
_DEFAULT_VOICE = "af_sarah"


def _model_dir() -> Path:
    return get_data_dir() / "models" / "kokoro"


def _model_files() -> tuple[Path, Path]:
    directory = _model_dir()
    latest = directory / "english-v1.1"
    model, voices = latest / "kokoro-v1.0.int8.onnx", latest / MODEL_FILES[1]
    if model.is_file() and voices.is_file():
        return model, voices
    quantized = directory / "kokoro-v1.0.int8.onnx"
    return (
        quantized if quantized.is_file() else directory / MODEL_FILES[0],
        directory / MODEL_FILES[1],
    )


def _find_binary() -> str | None:
    found = shutil.which("kokoro-tts")
    if found:
        return found
    for name in ("kokoro-tts", "kokoro-tts.exe"):
        candidate = Path.home() / ".local" / "bin" / name
        if candidate.is_file():
            return str(candidate)
    return None


def map_voice(edge_voice: str) -> str:
    """Map an Edge voice name to a Kokoro voice id (Kokoro ids pass through)."""
    key = (edge_voice or "").strip()
    if key.lower() in _VOICE_MAP:
        return _VOICE_MAP[key.lower()]
    if "_" in key and "-" not in key:
        return key
    return _DEFAULT_VOICE


def kokoro_available() -> bool:
    """Check for an installed speech runtime and both model files."""
    if find_spec("kokoro_onnx") is not None:
        return all(path.is_file() for path in _model_files())
    return _find_binary() is not None and all(
        (_model_dir() / name).is_file() for name in MODEL_FILES
    )


KOKORO_SPEED = 1.1


@lru_cache(maxsize=1)
def _load_onnx(model: Path, voices: Path):
    from kokoro_onnx import Kokoro

    return Kokoro(str(model), str(voices))


def _synthesize_onnx(text: str, voice: str, output: Path, speed: float) -> Path:
    import numpy as np

    model, voices = _model_files()
    engine = _load_onnx(model, voices)
    samples, sample_rate = engine.create(text, voice=map_voice(voice), speed=speed)
    if not samples.size:
        raise RuntimeError("Kokoro produced no speech samples")
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    with tempfile.TemporaryDirectory(prefix=".voice-", dir=output.parent) as directory:
        temporary = Path(directory) / "voice.wav"
        with wave.open(str(temporary), "wb") as wav:
            wav.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
            wav.writeframes(pcm.tobytes())
        temporary.replace(output)
    return output


def synthesize_kokoro(text: str, voice: str, output_wav: Path, speed: float = KOKORO_SPEED) -> Path:
    """Synthesize speech locally using ONNX or an existing Kokoro CLI installation."""
    output_wav = Path(output_wav)
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    if find_spec("kokoro_onnx") is not None:
        return _synthesize_onnx(text, voice, output_wav, speed)
    binary = _find_binary()
    if binary is None:
        raise RuntimeError("kokoro-tts binary not found")
    work = get_work_dir()
    work.mkdir(parents=True, exist_ok=True)
    txt = work / f"kokoro_{uuid.uuid4().hex[:8]}.txt"
    txt.write_text(text, encoding="utf-8")
    cmd = [
        binary,
        str(txt),
        str(output_wav.resolve()),
        "--voice",
        map_voice(voice),
        "--speed",
        str(speed),
        "--format",
        "wav",
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(_model_dir()),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_TIMEOUT_SEC,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"kokoro-tts timed out after {_TIMEOUT_SEC}s") from e
    finally:
        txt.unlink(missing_ok=True)
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-500:]
        raise RuntimeError(f"kokoro-tts failed (exit {proc.returncode}): {tail}")
    if not output_wav.is_file() or output_wav.stat().st_size == 0:
        raise RuntimeError("kokoro-tts produced no output file")
    return output_wav
