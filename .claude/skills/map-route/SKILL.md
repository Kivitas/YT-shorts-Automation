---
name: map-route
description: Makes a 3D map animation for a reel. A clean white city with parks and a river, a coloured route that draws itself from start to destination while the camera follows, a red pin that drops with a bounce, an ETA card that counts down and a destination card. Use when the user runs /map-route or asks for an animated route, a "from A to B" map, a journey or a commute animation.
disable-model-invocation: true
---

## /map-route

Treat the command arguments as the animation brief: $ARGUMENTS

From the AutoShorts repository root, read `third_party/claude-animation-skills/skills/map-route/SKILL.md`. Use the absolute path to `third_party/claude-animation-skills/skills/map-route` as `SKILL_DIR`, including where the original instructions refer to the skill base directory. The shared kit is `third_party/claude-animation-skills/kit`. Follow the upstream scene, preview, and render workflow for the supplied brief.

Create custom specs, templates, and explainer projects outside the vendored package. Use AutoShorts Studio’s authorized file import to edit a completed MP4.
