---
name: anthropic
description: Makes a quiet, film-like "locked horizon" animation for a reel, in the style of Anthropic's launch films. One curved horizon stays on exactly the same pixels while whole worlds hard-cut around it and a tiny traveller keeps walking at the same speed, then a white serif title settles on the curve. The built-in scene is "Every horizon humans have crossed": savanna, night steppe, sea, desert, polar ice, Earth from orbit, the Moon, Mars, "Keep going". Every world is a procedural shader that looks like a photograph, with no images or footage. Use when the user runs /anthropic or asks for an Anthropic-style launch film, a horizon match-cut, or calm cinematic worlds cutting around one line.
disable-model-invocation: true
---

## /anthropic

Treat the command arguments as the animation brief: $ARGUMENTS

From the AutoShorts repository root, read `third_party/claude-animation-skills/skills/anthropic/SKILL.md`. Use the absolute path to `third_party/claude-animation-skills/skills/anthropic` as `SKILL_DIR`, including where the original instructions refer to the skill base directory. The shared kit is `third_party/claude-animation-skills/kit`. Follow the upstream scene, preview, and render workflow for the supplied brief.

Create custom specs, templates, and explainer projects outside the vendored package. Use AutoShorts Studio’s authorized file import to edit a completed MP4.
