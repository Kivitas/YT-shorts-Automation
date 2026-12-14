---
name: ps2
description: Makes a PlayStation-2-era game scene for a reel, like an open-world game from 2001 to 2005 on an old TV. Soft low-resolution 3D, low-poly people and cars with painted textures, neon on wet streets, thick night fog, interlace lines and a game HUD (radar, wanted stars, a button prompt, a big gold title). The built-in scene is a police chase - a grandma in a beige sedan drifts round a corner, two police cars miss it and plough into a fruit stall, MISSION PASSED. Use when the user runs /ps2 or asks for a PS2-style, early-2000s game, sixth-generation console, "wanted level" or "mission passed" animation.
disable-model-invocation: true
---

## /ps2

Treat the command arguments as the animation brief: $ARGUMENTS

From the AutoShorts repository root, read `third_party/claude-animation-skills/skills/ps2/SKILL.md`. Use the absolute path to `third_party/claude-animation-skills/skills/ps2` as `SKILL_DIR`, including where the original instructions refer to the skill base directory. The shared kit is `third_party/claude-animation-skills/kit`. Follow the upstream scene, preview, and render workflow for the supplied brief.

Create custom specs, templates, and explainer projects outside the vendored package. Use AutoShorts Studio’s authorized file import to edit a completed MP4.
