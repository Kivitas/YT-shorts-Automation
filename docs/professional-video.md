# Professional video in AutoShorts

Open **Studio → Source → Plan and create a professional video**. Draft a script with your configured model or paste a reviewed script. Enter a title, choose **Vertical Short** or **Landscape video**, then select a voice and caption renderer. Choose **Generate professional video**. The finished job appears in the Studio queue. Choose **Review video** to preview its sound and picture, **Edit script** to make a revised render, or **Publish** to export it or choose a YouTube upload target.

Kinetic draws animated typography and visual transitions from the narration timeline. The professional workflow uses no gameplay or stock background clips. Vertical Shorts support 1–60 seconds of speech. Landscape videos support up to 20 minutes, subject to your script and rendering hardware.

## Voice and captions

- **Automatic voiceover** uses local Kokoro when its assets are installed and uses the project's connected speech providers otherwise. **Kokoro · offline** keeps speech generation on the machine. Kokoro caption timing is estimated within each measured narration phrase. The professional flow surfaces speech errors instead of exporting placeholder tones.
- **FFmpeg captions** burn in subtitles and package the MP4. **Remotion** renders a transparent caption track that FFmpeg composites over the Kinetic picture. **Raea** uses its caption renderer on the finished Kinetic scene. If Remotion or Raea fail, Studio uses FFmpeg captions and records the fallback on the job. **Off** exports the narrated Kinetic render without captions.

## Install and rebuild

Use Python 3.11 or newer, uv, Node.js 22 or newer, and FFmpeg with ffprobe. Run `./install.sh` on Linux or macOS, or `install.bat` on Windows. The launchers install the pinned Kinetic checkout and Kokoro voice assets. Downloads and renders live in ignored project folders. Kinetic reuses a compatible Chromium browser if present or installs its own headless Chromium. The launcher also offers the pinned Raea build during explicit installation. Raea needs a compatible GPU or Vulkan driver.

```sh
uv sync --locked
python scripts/setup_studio.py
npm --prefix remotion ci
npm --prefix remotion run build:assets
```

Use `python scripts/setup_studio.py --only kinetic` or `--only voice` to repair one component. The installer checks the hashes of Kinetic 2.1.5 at commit `092f05a` and the English Kokoro assets from the model-files v1.1 release. [Kinetic upstream](https://github.com/kineticvideo/kinetic-skill/tree/092f05a4da8336ca93eabeaa904fb0b646050514) · [Kokoro ONNX models](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.1) · [Edge TTS](https://github.com/rany2/edge-tts/releases/tag/7.4.2)

## Studio CLI

With the dashboard running, submit the script and use the returned job ID to check progress or open Review.

```sh
python run.py studio professional - --title "A clearer signal" --format video --speech local --captions remotion < narration.txt
python run.py studio job JOB_ID
```
