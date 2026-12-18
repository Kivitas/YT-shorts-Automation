# raea renderer

`raea/short.tsx` is the 9:16 short composition rendered by
[raea](https://github.com/shinyobjectz/raea) (Rust + Bevy, FSL-1.1 license). It is the
primary renderer; the pipeline falls back to Remotion, then FFmpeg, when raea is missing or fails.

## Install the pinned renderer

Run this from the AutoShorts checkout.

```sh
python scripts/install_render_tools.py raea
```

The installer downloads the Raea 0.2.0 release for Windows x86-64, Linux x86-64, or Apple
Silicon macOS, verifies its SHA-256 digest, and installs it into `data/render-tools/raea`.
On Linux, the release requires glibc 2.39 or newer, ALSA, fontconfig, and a Vulkan driver such as
Mesa's software Vulkan driver. Keep the release's `bin` and `share` folders together when
installing manually. [Raea 0.2.0 release](https://github.com/shinyobjectz/raea/releases/tag/v0.2.0)

The same script can install the pinned full FFmpeg 9.1 build with ffprobe on Linux and Windows
(x86-64 and ARM64). On macOS, install FFmpeg through Homebrew and set `IMAGEIO_FFMPEG_EXE` to
choose its executable explicitly. [Pinned FFmpeg build](https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/tag/autobuild-2026-12-17-12-44)

## How the backend finds Raea

AutoShorts checks `raea.binary` in `config.yaml`, then `AUTOSHORTS_RAEA_BIN`, the project install,
`PATH`, and `~/.raea/bin`. Availability checks only look for the executable. Raea 0.2.0 reports
its version after a successful render. Set `raea.enabled: false` to skip this renderer.

## Facts verified against the real binary

- Raea 0.2.0 accepts B-frames. To keep trims and frame timing consistent and support older Raea
  releases, the backend first builds a common intermediate for the source, the camera file and the
  background in the job work dir: `libx264 -bf 0 -g 30 -pix_fmt yuv420p`, AAC audio (source only),
  constant fps, long edge capped at 2560, trimmed to the EDL window (`start_sec`/`duration_sec`),
  cached per (path, mtime, size, window). Originals are never modified; the work dir is deleted.
  Segment times in the props are relative to the trimmed mezzanine.
- A cold start with software Vulkan can take over a minute. The render timeout is
  `max(180, clip_sec * timeout_sec_per_clip_sec + 90)` seconds.
- `<Video>` honours `objectFit`, `objectPosition`, `filter: blur()`, `transform: scaleX(-1)`,
  and `overflow: hidden` / `borderRadius` clipping on a parent. Without an explicit `objectFit` it
  stretched, so `short.tsx` sizes the video exactly (cover/contain/crop-rect math in Python,
  `objectFit: fill`) inside a clipping panel. `staticFile("x.mp4")` resolves in `media/` beside
  the composition.
- The props constant must not be declared twice: the job file prepends
  `const __SHORTS_PROPS__ = ...`, so `short.tsx` must not `declare` it (bundler error).
- stderr always carries harmless noise (missing `bin/assets`, WebAssetPlugin). Only the exit code
  plus output validation decide failure; on failure the `REFUSED`/error lines are put in the
  `RenderFailedError` message.
- `-o out.mp4` produces exactly `out.mp4`. The Windows build writes **Opus** audio and
  Constrained Baseline video in the mp4; the backend remuxes audio to AAC (video stream copied).
- Source audio level is preserved (mean volume identical to the source, mono becomes stereo).
- Captions stay baked into the props (our presets/pages); raea's `--words words.json` /
  `useWords()` is not used (its schema is for `raea cut` transcripts).
- `raea check` on a synthetic render reported one P1: loudness (-29 LUFS on a quiet test tone;
  real speech is normally much louder). `raea.run_check: true` records findings in
  `request.extras["raea_check"]` (informational only).

## How a job is rendered

1. `build_props(request, trim_window=True)` computes layout geometry, captions, hook, progress
   bar, chyron and watermark as JSON.
2. Mezzanines are built and hard-linked into `<workdir>/media/`; the props are written as
   `const __SHORTS_PROPS__ = {...};` on top of a copy of `short.tsx`.
3. `raea render job.tsx -o out.tmp.mp4 --composition short --w 1080 --h 1920 --fps N`
   runs with `RAEA_OFFLINE=1`; audio is remuxed to AAC, output is checked with ffprobe and
   atomically moved into place. No partial output is ever left behind.

Layouts: `split_50_50`, `split_70_30`, `full_blur_bg`, `full_center_crop`, `pip_gameplay`,
`cam_gameplay` (camera on top `top_ratio`, gameplay below). All six were rendered with the real
binary and inspected frame by frame.

## Preview a frame

```
raea render raea/short.tsx --frame 30 -o preview.png     # placeholder props
```

To preview a real job, call `write_job_composition(build_props(request), Path("job.tsx"))`
and render that file (stage a `media/` folder next to it).

## Tests

`tests/test_raea_renderer.py` fakes the binary. `tests/test_raea_integration.py` runs the real
raea (skipped when it is not installed) with a B-frame source, a ProRes `.mov` camera crop, and
an invalid composition to verify error reporting and cleanup.
