---
name: roblox
description: Makes a Roblox-style 3D animation for a reel, with blocky game people. Soft rounded plastic, simple drawn faces, bright clean rooms and one-word white captions. The built-in scene is "The floor is lava, at school" - the classroom floor cracks, a kid in a blue hoodie hops desk to desk, makes the big jump to the teacher's desk, and a classmate misses and pops into six blocks. Comes with a kit of characters, faces, poses and props for new scenes. Use when the user runs /roblox or asks for a Roblox-style, blocky character or game-world story animation.
disable-model-invocation: true
---

## /roblox

Treat the command arguments as the animation brief: $ARGUMENTS

From the AutoShorts repository root, read `third_party/claude-animation-skills/skills/roblox/SKILL.md`. Use the absolute path to `third_party/claude-animation-skills/skills/roblox` as `SKILL_DIR`, including where the original instructions refer to the skill base directory. The shared kit is `third_party/claude-animation-skills/kit`. Follow the upstream scene, preview, and render workflow for the supplied brief.

Create custom specs, templates, and explainer projects outside the vendored package. Use AutoShorts Studio’s authorized file import to edit a completed MP4.
