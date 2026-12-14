---
name: vox
description: Makes a Vox style paper-collage explainer shot for a reel. A real desk with a folded paper map, halftone black-and-white cut-outs with white scissor edges and soft shadows, flat yellow, red yarn, bold label strips and a serif headline that gets a highlighter swipe, all moved in stop motion. The built-in scene is "Why planes avoid Tibet", where the plateau pops up like a pop-up book and throws the plane off its route. Use when the user runs /vox or asks for a Vox-style animation, a paper collage or cut-out explainer, a map explainer with a red route, or a "why does X" editorial shot.
disable-model-invocation: true
---

## /vox

Treat the command arguments as the animation brief: $ARGUMENTS

From the AutoShorts repository root, read `third_party/claude-animation-skills/skills/vox/SKILL.md`. Use the absolute path to `third_party/claude-animation-skills/skills/vox` as `SKILL_DIR`, including where the original instructions refer to the skill base directory. The shared kit is `third_party/claude-animation-skills/kit`. Follow the upstream scene, preview, and render workflow for the supplied brief.

Create custom specs, templates, and explainer projects outside the vendored package. Use AutoShorts Studio’s authorized file import to edit a completed MP4.
