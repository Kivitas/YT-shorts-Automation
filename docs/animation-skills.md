# Animation skills

AutoShorts bundles all 16 commands and their original renderer sources, templates, examples, and assets. The vendored copy is pinned to commit `e225238a715e5533c0c8f1579eb159a2b849760a` and retains the original MIT and font licenses. [Upstream project](https://github.com/artemnovitckii/claude-animation-skills)

## Use slash commands in Claude Code

Open Claude Code from the AutoShorts checkout. Type a project slash command followed by the idea, script, or data. Claude Code uses the skill instructions to author the spec or shots, then runs the matching renderer locally. For example, `/graph animate monthly sales using 5, 9, 8, 14 and 20` uses those exact values. Restart Claude Code if it was open before the project skills were installed.

| Format | Commands |
| --- | --- |
| Templates and scenes | `/anthropic`, `/breakdown`, `/dan-koe`, `/graph`, `/kurzgesagt`, `/low-poly`, `/map-route`, `/minecraft`, `/minimalistic-graphics`, `/ps2`, `/roblox`, `/sims`, `/vox` |
| Scripted explainers | `/stick-figure`, `/zach-d-films`, `/zach-3d-films` (alias of `/zach-d-films`) |

There is also a local Claude Code plugin with namespaced commands such as `/animation-skills:graph`. Start it with `claude --plugin-dir ./third_party/claude-animation-skills` if you prefer the namespaced commands.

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
