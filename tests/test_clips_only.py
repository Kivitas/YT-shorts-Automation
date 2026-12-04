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


def test_cli_clips_only_flag_sets_config() -> None:
    from autoshorts.cli import build_parser

    args = build_parser().parse_args(["run", "--links", "https://youtu.be/x", "--clips-only"])
    assert args.clips_only is True
