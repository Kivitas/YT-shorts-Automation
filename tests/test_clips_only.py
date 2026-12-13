"""Clips-only mode: render the source clip with no Minecraft/Subway-Surfers gameplay panel."""

from __future__ import annotations

from autoshorts.core.config import VisualBrandingConfig
from autoshorts.decider.style import NO_GAMEPLAY_LAYOUTS, choose_style


def test_default_config_still_uses_split_layout() -> None:
    assert VisualBrandingConfig().clips_only is False
    assert choose_style({"source_kind": "talking_head"}).layout_mode == "split_50_50"


def test_clips_only_overrides_talking_head_split() -> None:
    choice = choose_style({"source_kind": "talking_head", "clips_only": True})
    assert choice.layout_mode == "full_center_crop"
    assert "clips-only" in choice.reasons["layout_mode"]


def test_clips_only_honours_blur_layout_and_configured_no_gameplay_layout() -> None:
    assert (
        choose_style({"clips_only": True, "clips_only_layout": "full_blur_bg"}).layout_mode
        == "full_blur_bg"
    )
    assert (
        choose_style({"clips_only": True, "config_layout_mode": "full_blur_bg"}).layout_mode
        == "full_blur_bg"
    )
    # An invalid clips_only_layout never yields a gameplay layout.
    bad = choose_style({"clips_only": True, "clips_only_layout": "split_50_50"})
    assert bad.layout_mode in NO_GAMEPLAY_LAYOUTS


def test_clips_only_rejects_unsafe_job_layout_and_recipe() -> None:
    choice = choose_style(
        {
            "clips_only": True,
            "job_layout_mode": "cam_gameplay",
            "config_layout_mode": "split_50_50",
            "clips_only_layout": "full_blur_bg",
            "background_category": "minecraft",
            "recipe": {"layout_mode": "split_70_30"},
        }
    )
    assert choice.layout_mode == "full_blur_bg"
    assert choice.background_category == "none"
    assert (
        choose_style(
            {
                "clips_only": True,
                "job_layout_mode": "full_center_crop",
                "config_layout_mode": "full_blur_bg",
            }
        ).layout_mode
        == "full_center_crop"
    )


def test_cli_clips_only_flag_sets_config() -> None:
    from autoshorts.cli import build_parser

    args = build_parser().parse_args(["run", "--links", "https://youtu.be/x", "--clips-only"])
    assert args.clips_only is True


def test_jump_cut_audio_filter_declicks_each_seam() -> None:
    from autoshorts.core.models import JumpCut
    from autoshorts.media.dopamine_effects import build_jumpcut_select_filter

    cuts = [
        JumpCut(cut_start=2.0, cut_end=2.5, reason="dead air pause"),
        JumpCut(cut_start=5.0, cut_end=5.4, reason="dead air pause"),
    ]
    graph, _, a_out = build_jumpcut_select_filter(cuts)
    assert "aeval='val(ch)*min(" in graph
    assert "abs(t-2.000)" in graph and "abs(t-4.500)" in graph  # post-cut seam times
    assert graph.endswith(f"[{a_out}]")
    assert build_jumpcut_select_filter([]) == ("", "v_in", "a_in")


def test_declick_filter_runs_in_real_ffmpeg_and_silences_the_seam(tmp_path) -> None:
    import shutil
    import struct
    import subprocess

    import pytest

    from autoshorts.core.models import JumpCut
    from autoshorts.media.dopamine_effects import build_jumpcut_select_filter

    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    graph, _, _ = build_jumpcut_select_filter(
        [JumpCut(cut_start=2.0, cut_end=2.5, reason="dead air pause")], v_in="v", a_in="a"
    )
    audio_graph = graph.split("; ", 1)[1]
    out = tmp_path / "o.raw"
    subprocess.run(
        [
            "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
            "sine=frequency=440:duration=5:sample_rate=48000",
            "-filter_complex", audio_graph.replace("[a]", "[0:a]", 1),
            "-map", "[a_cut]", "-ar", "48000", "-ac", "1", "-f", "s16le", str(out),
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    data = out.read_bytes()
    samples = struct.unpack(f"<{len(data) // 2}h", data)
    seam = int(2.0 * 48000)
    assert max(abs(x) for x in samples[seam - 2 : seam + 3]) < 200
    assert max(abs(x) for x in samples[seam - 4800 : seam - 4700]) > 3000
