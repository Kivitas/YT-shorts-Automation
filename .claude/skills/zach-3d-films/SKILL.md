---
name: zach-3d-films
description: Makes a 3D cartoon "what if" explainer short (9:16) entirely in code with three.js, in the style of Zack D. Films-type videos. The same skill as /zach-d-films under the name used in the reel. Procedural cartoon people, props and effects, slow-motion impacts, a red force ripple and 1 to 3 word captions timed to the voiceover. Use when the user runs /zach-3d-films or asks for a 3D cartoon explainer or a "could X stop Y" short.
disable-model-invocation: true
---

## /zach-3d-films

Treat the command arguments as the animation brief: $ARGUMENTS

From the AutoShorts repository root, read `third_party/claude-animation-skills/skills/zach-3d-films/SKILL.md`. Use the absolute path to `third_party/claude-animation-skills/skills/zach-3d-films` as `SKILL_DIR`, including where the original instructions refer to the skill base directory. The shared kit is `third_party/claude-animation-skills/kit`. Follow the upstream scene, preview, and render workflow for the supplied brief.

Create custom specs, templates, and explainer projects outside the vendored package. Use AutoShorts Studio’s authorized file import to edit a completed MP4.
