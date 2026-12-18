# AutoShorts overhaul plan

The overhaul covers the path from installation through editing, rendering, review, and publishing. It builds on the existing dashboard, CLI, and persisted job formats.

| Workstream | Improvement | Acceptance check |
| --- | --- | --- |
| Install and start | Keep PyTorch in the forecasting extra and provide a short launch guide. | Sync the default dependency set from the lockfile, then start Studio locally. |
| Render and review | Stage render attempts, keep existing deliverables on failed attempts, and support standard HTTP byte ranges in video previews. | Exercise renderer fallback, interruption, and seek requests in tests. Verify that preview can use the master if its cached copy is missing. |
| Studio editing | Keep queue refreshes, clip selection, and caption edits tied to the job the operator is viewing. | Cover overlapping requests, rejected selections, and the caption request payload. |
| Settings and authorization | Validate changes before saving them and tie the OAuth callback to its active session. | Exercise invalid settings, persistence failures, and OAuth callbacks with a fake provider. |
| Publishing | Resolve each job's selected target and check its local prerequisites before claiming an upload. | Verify that an unavailable target holds the clip and that an eligible batch respects its scope, count, and upload caps. |

## Verification commands

```sh
uv sync --locked
uv run ruff check src tests
uv run ruff format --check src tests
uv run pytest -q
npm --prefix remotion ci
npm --prefix remotion run typecheck
```

Install FFmpeg and ffprobe for tests that render media. The automated suite uses local fixtures and mocked YouTube authentication and publishing. A live channel check requires a configured account and an explicit test upload.
