# Animation skills

AutoShorts bundles all 16 commands and their original renderer sources, templates, examples, and assets. The vendored copy is pinned to commit `e225238a715e5533c0c8f1579eb159a2b849760a` and retains the original MIT and font licenses. [Upstream project](https://github.com/artemnovitckii/claude-animation-skills)

## Use slash commands in Claude Code

Open Claude Code from the AutoShorts checkout. Type a project slash command followed by the idea, script, or data. Claude Code uses the skill instructions to author the spec or shots, then runs the matching renderer locally. For example, `/graph animate monthly sales using 5, 9, 8, 14 and 20` uses those exact values. Restart Claude Code if it was open before the project skills were installed.

| Format | Commands |
| --- | --- |
| Templates and scenes | `/anthropic`, `/breakdown`, `/dan-koe`, `/graph`, `/kurzgesagt`, `/low-poly`, `/map-route`, `/minecraft`, `/minimalistic-graphics`, `/ps2`, `/roblox`, `/sims`, `/vox` |
| Scripted explainers | `/stick-figure`, `/zach-d-films`, `/zach-3d-films` (alias of `/zach-d-films`) |

There is also a local Claude Code plugin with namespaced commands such as `/animation-skills:graph`. Start it with `claude --plugin-dir ./third_party/claude-animation-skills` if you prefer the namespaced commands.

## Turn a story into a video in Shorts Studio

Open **Source → Make a Short from a story**. Enter a story and choose how many scenes to render. Add a slash command at the start to pick a style, or let your configured model choose a template. AutoShorts turns the story into scene specs, renders each scene with the selected command, and joins the results. Preview the video or use it as the source for a standalone Short. In campaign mode, save the rendered video and attach it to the approved campaign source.

The API uses the 13 bundled template commands. Scripted explainers such as `/stick-figure` use the Claude Code workflow below to build custom shots and voiceover.

`GET /api/animations/commands` lists the API styles. `POST /api/animations/story` starts a job using the configured AutoShorts model. Poll `GET /api/animations/{id}` for `queued`, `planning`, `rendering`, `ready`, or `failed`. A ready result includes a `video_url` for preview and a `media.id` that can be used as `media_id` at `/api/jobs/submit`.

```json
{
  "story": "/low-poly A dog waits at a station, sees its owner, and runs home.",
  "scenes": 3
}
```

## Render from AutoShorts

Use a checkout with FFmpeg, ffprobe, Node.js and Python available. The setup command uses the upstream kit installer. Voice setup is optional and downloads the offline speech models. See the upstream platform notes for voice and browser setup on Windows. The Python CLI accepts the same slash names for rendering prepared inputs.

```bash
python run.py animate list
python run.py animate setup
python run.py animate info /graph
python run.py animate render /graph sales.graph.json --snap 1,3
python run.py animate render /graph sales.graph.json
```

A quick builder renders the MP4 and a contact sheet next to the spec by default. The `info` command prints the style’s JSON schema, example, and editing instructions. Keep each custom template alongside its own spec and set the spec’s `template` option to use it.

For the explainer engines, initialize an editable project, revise its script and shots using the matching `info` instructions, then render. The Zach engine can use `audio/vo.wav` or an explicit `--voice` file. The stick-figure engine also supports `--voice kokoro` and `--voice elevenlabs`.

```bash
python run.py animate setup --voice
python run.py animate init /stick-figure work/my-explainer
python run.py animate render /stick-figure work/my-explainer
python run.py animate init /zach-3d-films work/my-3d-explainer
python run.py animate render /zach-3d-films work/my-3d-explainer --snap 1,4
```

## Edit in Shorts Studio

To work on a finished animation, open **Source → Import an authorized video file** in Shorts Studio and attach the MP4. A silent animation becomes one candidate in its approved range without speech analysis and keeps any text already rendered into the source. Use the existing review tools for trim and framing. For a campaign, attach the file to its approved source.


## Studio CLI

Start the local dashboard with `python run.py dashboard`. Configure the model in **Settings → AI Providers & Keys**, then run the following in a second terminal. The CLI uses the same provider, render queue, upload limits, and handoff rules as the dashboard.

```bash
python run.py studio commands
python run.py studio chat "Write a 30-second script about tidal pools." --history session.json
python run.py studio animate "/low-poly A tide pool fills as the water returns." --scenes 2 --wait
python run.py studio use-animation ANIMATION_ID
python run.py studio narrate - --title "Life in a Tide Pool" < narration.txt
python run.py studio professional - --format video --speech local --captions remotion < narration.txt
python run.py studio clip "https://www.youtube.com/watch?v=VIDEO_ID" --count 2
python run.py studio job JOB_ID
python run.py studio edit JOB_ID - < review-options.json
python run.py studio rerender JOB_ID
python run.py studio queue --scope shorts
python run.py studio push --scope shorts --count 3 --wait
python run.py studio push --scope shorts --all --wait
python run.py studio handoff JOB_ID
```

Chat history is optional and stored in the file you choose. The narration command uses your script as the voiceover and requires the dashboard's TTS and rendering dependencies. For asynchronous work, use `animation-status` or `batch-status` with the returned ID. The API returns status as JSON. A terminal command with `--wait` exits with a nonzero code when the requested render or dispatch stops. Upload commands dispatch eligible jobs immediately. Complete native sound selection in the YouTube Shorts editor and send creator invites in YouTube Studio.

Use `--campaign CAMPAIGN_ID --source SOURCE_ID` to clip a saved campaign source. The edit command accepts the same JSON fields as the dashboard review API, including `publish_hashtags`, `collaborators`, `audio_cleanup`, and `native_sound_mode`.
