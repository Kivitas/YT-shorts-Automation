---
name: sims
description: Makes a 2004 life-sim game scene for a reel, in the style of The Sims. A house with the walls cut away seen from above, striped wallpaper, a slightly stiff game person with painted clothes and a floating crystal over the head, glossy blue need bars and a pop-up game message. The built-in scene is a Sim making toast, the toaster erupts, the crystal flips from green to red and the needs crash. Rendered with three.js, every texture drawn in code. Use when the user runs /sims or asks for a Sims-style, life-sim or 2000s PC game animation, or "my life as a Sims game".
disable-model-invocation: true
---

## /sims

Treat the command arguments as the animation brief: $ARGUMENTS

From the AutoShorts repository root, read `third_party/claude-animation-skills/skills/sims/SKILL.md`. Use the absolute path to `third_party/claude-animation-skills/skills/sims` as `SKILL_DIR`, including where the original instructions refer to the skill base directory. The shared kit is `third_party/claude-animation-skills/kit`. Follow the upstream scene, preview, and render workflow for the supplied brief.

Create custom specs, templates, and explainer projects outside the vendored package. Use AutoShorts Studio’s authorized file import to edit a completed MP4.
