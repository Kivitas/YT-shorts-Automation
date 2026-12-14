---
name: breakdown
description: Makes a 3D exploded-view animation for a reel. A phone floats on a dark studio backdrop, comes apart layer by layer (glass, screen, frame, board and battery, back), and each part gets a thin leader line and a label. Use when the user runs /breakdown or asks for an exploded view, a "what's inside" teardown or a labelled 3D breakdown of a device.
disable-model-invocation: true
---

## /breakdown

Treat the command arguments as the animation brief: $ARGUMENTS

From the AutoShorts repository root, read `third_party/claude-animation-skills/skills/breakdown/SKILL.md`. Use the absolute path to `third_party/claude-animation-skills/skills/breakdown` as `SKILL_DIR`, including where the original instructions refer to the skill base directory. The shared kit is `third_party/claude-animation-skills/kit`. Follow the upstream scene, preview, and render workflow for the supplied brief.

Create custom specs, templates, and explainer projects outside the vendored package. Use AutoShorts Studio’s authorized file import to edit a completed MP4.
