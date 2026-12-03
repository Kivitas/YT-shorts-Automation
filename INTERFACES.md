# AutoShorts Architecture & Contract Interfaces (`INTERFACES.md`)

This document specifies the contracts, protocols, shared models, and engineering ownership boundaries for **AutoShorts v1.4 (Full System Overhaul & Animated Faceless Studio)**. Parallel implementation engineers must build strictly against these interfaces and abide by their module ownership assignments to prevent merge conflicts.

---

## 1. Core Principles & System Invariants

1. **Zero Hardcoded Models (`model: null`)**:
   - `config.yaml` specifies `model: null` by default.
   - Every provider must resolve models dynamically at runtime (querying local `.gguf` files in `data/models/` or provider `list_models` endpoints).
2. **Hardware Constraints (CPU + Intel UHD Graphics)**:
   - Zero CUDA assumption. `faster-whisper` runs `compute_type="int8"` on CPU.
   - `llama-cpp-python` runs CPU inference with bounded threads (`n_threads=4`).
   - Video compositing probes for `h264_qsv` (Intel QuickSync) and falls back to `libx264 -preset veryfast`.
   - Concurrency is bounded: parallel jobs default to `AUTOSHORTS_CONCURRENCY=3` (render semaphore in `pipeline.py` and `ParallelJobExecutor`), overridable via the environment variable.
3. **Strict Tooling Exclusivity**:
   - Downloading: **Strictly `yt-dlp`** using `--download-sections`. No external or untrusted downloaders, no HTTP stream scraping. Multi-client resilient fallback (`default` &rarr; `android` &rarr; `web`).
   - Editing/Compositing: **Strictly `ffmpeg` and `ffprobe` subprocesses**. `MoviePy` is strictly prohibited.
   - Browser Automation: **Strictly Playwright** for YouTube Studio upload fallback and verification DOM polling. Never use Playwright for downloading video streams.
4. **YouTube Quota & Pacing Realities**:
   - Granular quota buckets: `videos.insert` has its own dedicated 100 calls/day upload bucket. General endpoints share 10,000 units/day (`videos.list` = 1 unit).
   - 50 Shorts/day is feasible on default allocations without an extension audit (reserves 50 upload calls for retries).
   - Quotas reset daily at **midnight Pacific Time (`00:00:00 PT`, America/Los_Angeles)**.
   - Enforce max 7 uploads per rolling 60-minute window and uniform random jittered gaps (5–25 min).
5. **Path Safety & Transactional Cleanup**:
   - Purges strictly target files inside `work/` or `output/` via `send2trash` (Recycle Bin).
   - Protected paths (`assets/`, `data/`, `config/`, `src/`, `inbox/`, root) raise `PathSecurityError`.
   - Purges occur only after verified upload status.
6. **Strict Zero-Phantom Data Policy**:
   - Every analytics metric, research finding, and telemetry signal strictly stems from real configured API credentials (`YOUTUBE_API_KEY`, OAuth `token.json`, `yt-dlp`, Playwright Studio scraper).
   - No mock, synthetic, or placeholder numbers are ever surfaced in production UI or stored in state.
7. **Smart Video Identification & Resilient Clipping Invariants**:
   - YouTube "Most Replayed" heatmap peak curves (`0.0–1.0`), SponsorBlock ad/intro/outro segments, and video chapters must be extracted prior to window slicing.
   - SponsorBlock segments are excluded from candidate generation when `skip_sponsors: true`.
   - Candidate clip boundaries snap to chapter intervals when available.
8. **Precision Dead-Air Trimming & Dynamic Crop Framing**:
   - Silence gaps between transcribed words exceeding `0.45s` are converted to tight `JumpCut` ranges when `auto_trim_silence: true`.
   - Speaker reframing in 9:16 vertical canvas supports `crop_focus`: `center`, `left`, `right`, and `dynamic_pan`.
9. **Automated Hook Thumbnails & 3-Way A/B Viral Titles**:
   - The highest-retention hook frame (`thumbnail.jpg`) is extracted via FFmpeg and uploaded via YouTube API `thumbnails().set`.
   - 3-way viral title variants (*Curiosity*, *Contrarian*, *Stat/Number Shock*) are generated for every clip.
10. **Master Brain Orchestrator & Specialist Swarm DAG (`src/autoshorts/brain/`)**:
    - Coordinates a 3-stage multi-agent DAG:
      - **Phase 1 (Context & Ingestion)**: `InfoResearcherAgent` identifies high-retention topics, niche taxonomy, and key value propositions.
      - **Phase 2 (Quality Gate)**: `HookCriticAgent` evaluates opening hooks under a calibrated 3-tier quality gate (Mode B: Score $\ge 80$ Approved, $70\text{--}79$ Fast Patch, $<70$ Reject/Argmax fallback; Mode A: Narrative tension and window boundary adjustment without modifying original spoken words).
      - **Phase 3 (Bounded Parallel Swarm)**: `asyncio.Semaphore(2)` executes `MusicScoutAgent` (WPS-to-BPM matching), `ViralSeoAgent` (3-layer hashtag pyramid), and `RetentionEditorAgent` (adaptive silence excision and optical speaker zoom).
    - **Mode A (Video Link Repurposing)** vs. **Mode B (Generative Faceless AI)**: Distinct operational workflows for clipping existing media vs. creating original scripts.
    - **Zero-Phantom-Data Preflight Verification**: Validates LLM and platform credentials before synthesis begins. Raises `PreflightCredentialError` triggering a structured HTTP 422 contract.
11. **Google Research TimesFM Time-Series Forecasting (`src/autoshorts/analytics/forecasting.py`)**:
    - **3-Tier Fallback Architecture**: Automatically cascades from Tier 1 (TimesFM foundation model) $\to$ Tier 2 (NumPy/SciPy curve fitting) $\to$ Tier 3 (Pure Python 3.11+ stdlib `math`/`statistics` with zero external dependencies).
    - **Preemptive Retention Cliff Detection**: Applies a 5-point moving average low-pass filter to the audience retention curve $R(t)$. Flags cliffs when $\nabla R(t) \le -0.035$/s, enforcing a $\ge 4.5$s refractory cooldown between cuts and a hard cap of $\le 4$ pattern interrupts per 60s Short.
    - **48-Hour Trajectory Projection**: Forecasts hourly view trajectories from early velocity metrics and predicts viral breakout candidates.
12. **Laya Rhythm, Meter & Decision Engine (`src/autoshorts/media/rhythm_engine.py` & `src/autoshorts/decider/laya_router.py`)**:
    - **Musical Beat Snapping**: Snaps visual zoom punch-in timestamps to nearest musical beats within $\le 100$ms.
    - **Word-Guarded Jump Cut Clamping**: Clamps cuts $\ge 50$ms away from transcribed speech boundaries ($t_{\text{cut\_start}} \ge t_{\text{word}}[i].\text{end} + 0.05$s, $t_{\text{cut\_end}} \le t_{\text{word}}[i+1].\text{start} - 0.05$s). Spoken words are NEVER truncated under any circumstances.
    - **Ambient Confidence Floor ($C \ge 0.35$)**: Bypasses musical beat snapping when audio lacks sharp transient grid definition, cleanly aligning cuts to vocal speech cadence.
    - **Rhythmic Sidechain Ducking**: Releases background music on exact musical eighth notes ($T_{\text{release}} = 60000 / (\text{BPM} \times 2)$ ms, or $30 / \text{BPM}$ seconds).
    - **Sub-40ms System 1 Hook Triage**: Evaluates hook power words, curiosity tension, and weak passive phrases in $<40$ms with 3-tier verdict routing (`approved`, `patch_needed`, `rejected`).
13. **Compositor & Audio Ducking Hardening (`src/autoshorts/media/compositor.py`)**:
    - Explicit `bgm_path` and `bgm_volume` parameters dynamically activate sidechain ducking across all video presets, overriding preset defaults when background music is supplied.
    - Synchronized split-screen jump cuts use `vstack=inputs=2:shortest=1` to guarantee audio and video alignment across multi-cut timelines.
    - Dynamic visual momentum filter injects subtle whip-pan sweeps during rapid cuts, while two-pass EBU R128 loudness mastering is deduplicated via `skip_in_graph_loudnorm`.
14. **15 Vendored FFmpeg Tools & Delivery Quality Control (`autoshorts.media.ffmpeg_tools`)**:
    - Complete suite of 15 standalone tools: `check`, `loudness`, `silence`, `caption`, `probe`, `metadata`, `report`, `broll`, `speedramp`, `cropdetect`, `scenes`, `look`, `graphics`, `stabilize`, and `cut`.
    - Child process PATH prefixing (`_child_env`) ensures that vendored scripts automatically find the app's resolved FFmpeg/FFprobe binaries without mutating parent environment.
    - Delivery verification (`check_delivery`) runs non-raising automated checks against platform specifications (Shorts, TikTok, Reels, YouTube).
15. **Kinetic ASS Typography & Remotion GPU Composition**:
    - Kinetic subtitle styling uses 3-phase spring overshoot bounce tags (`build_spring_bounce_tags`): 125% pop overshoot (0–70ms), 96% spring rebound (70–130ms), and 100% settle (130–180ms).
    - `ActiveBox` style (`BorderStyle=3`) provides high-contrast rounded background pill highlights for active words.
    - Word timestamp remapping (`remap_words_for_jump_cuts`) quantizes timings to discrete frame boundaries (`fps`) across dead-air excisions.
    - Remotion overlays provide GPU-accelerated React/CSS kinetic animations composited directly onto the master render.
16. **Visual B-Roll Fetcher & High-CTR Thumbnail Maker (`autoshorts.media`)**:
    - `VisualFetcher` handles vertical (9:16) stock video clips and photos with Pexels API discovery, SHA-256 deduplicated disk caching (`output/broll_cache/`), and automatic synthetic fallback assets.
    - `ThumbnailMaker` extracts optimal video keyframes and produces high-retention 1080×1920 or 1920×1080 thumbnails with multi-line typography, safe-zone bounding (YouTube Shorts mobile UI safe), and category pill badges.
17. **Complete EachLabs GenMedia Suite (`autoshorts.research_agent.eachlabs_client`)**:
    - Full implementation and error handling for all 5 generative media functions: `generate_music`, `generate_sound_effects`, `generate_tts`, `generate_song`, and `edit_video`.
    - Strictly bound to allowed hosts (`.eachlabs.ai`, `.eachlabs.run`) and integrates with `music_scout.py` and Faceless AI Studio.
18. **Atomic Scheduler & Thread-Safe Browser Session Execution**:
    - Atomic SQL slot claiming (`claim_scheduled_slot`) ensures exactly-once upload dispatch during concurrent multi-worker scheduling.
    - Post-upload cleanup is strictly gated on `result.verified=True`; unconfirmed Studio DOM uploads preserve intermediate files for inspection.
    - Re-entrant mutex (`_PROFILE_LOCK`) isolates the persistent Microsoft Edge user data directory across concurrent Playwright threads.
19. **Full-Length Longform Video & Animated Faceless Studio Overhaul (`src/autoshorts/longform/`)**:
    - Generates up to 20-minute (1200.0s) full-length horizontal (1920×1080, 30 fps) videos across any custom topic and 6 specialized genres:
      - **Parody & Moving Character Skits**: Articulated 2D characters with real-time Viseme Lip-Sync (5 mouth shapes: `REST`, `AI`, `O`, `E`, `MBP`), natural eye blinks, breathing bob, expressive brow rigs, and 2-character dialogue stages.
      - **History & Geopolitics Explainers**: Dynamic territory expansion maps, progressive troop/trade route polyline arrows, scrolling parchment timelines, and archival event plaques.
      - **Science & STEM Visualizers**: Chemistry Bohr atoms & molecular bonds; Physics force vectors & wave interference; Biology rotating 3D DNA double-helix; Astrophysics spacetime gravity grids & black hole accretion disks.
      - **VS Comparison & S–F Tier-List Battles**: Side-by-side animated racing stat bars (0–100%) and rubber-stamp S–F tier ratings.
      - **Finance & Wealth Visuals**: Animated exponential compounding curves, asset vs. inflation comparison lines, and live dollar tickers on dark obsidian grids.
      - **Self-Improvement & Motivation**: Dan Koe / Hormozi style 4-node Habit & Dopamine feedback loops with active node pulsation, and Value Equation visual breakdowns.

---

## 2. Shared Protocol Interfaces (`autoshorts.core.contracts`)

All domain interfaces are defined as `@runtime_checkable` `typing.Protocol` classes in `autoshorts.core.contracts`.

```python
from typing import Protocol, runtime_checkable, Sequence, Mapping, Any
from pathlib import Path
from autoshorts.core.models import (
    ClipCandidate,
    ClipSelection,
    EditDecisionList,
    VideoMetadata,
    UploadResult,
)


@runtime_checkable
class LLMProvider(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def supports_logprobs(self) -> bool: ...
    def list_models(self) -> list[str]: ...
    def complete(self, prompt: str, **kwargs: Any) -> str: ...
    def score_options(
        self, prompt: str, options: Sequence[str] | Mapping[str, str], **kwargs: Any
    ) -> dict[str, float]: ...


@runtime_checkable
class Decider(Protocol):
    def score_candidates(
        self,
        candidates: Sequence[ClipCandidate],
        instructions: str | None = None,
        heatmap_points: Sequence[dict[str, float]] | None = None,
    ) -> list[ClipCandidate]: ...
    def select_clips(
        self, candidates: Sequence[ClipCandidate], count: int = 1
    ) -> list[ClipSelection]: ...
    def decide_action(self, action_key: str, context: Mapping[str, Any]) -> str: ...


@runtime_checkable
class Downloader(Protocol):
    def fetch_metadata(self, url: str) -> VideoMetadata: ...
    def fetch_heatmap(self, url: str) -> list[dict[str, float]]: ...
    def fetch_sponsor_segments(self, video_id: str) -> list[dict[str, Any]]: ...
    def download_section(
        self, url: str, start_sec: float, end_sec: float, output_path: Path
    ) -> Path: ...
    def download_audio_only(self, url: str, output_path: Path) -> Path: ...


@runtime_checkable
class Transcriber(Protocol):
    def transcribe(self, audio_path: Path) -> list[dict[str, Any]]: ...
    def align_words(self, audio_path: Path, text: str | None = None) -> list[dict[str, Any]]: ...


@runtime_checkable
class EditPlanner(Protocol):
    def generate_edl(
        self,
        video_clip_path: Path,
        transcript_text: str | None = None,
        instructions: str | None = None,
    ) -> EditDecisionList: ...
    def detect_dead_air_cuts(
        self, transcript_words: Sequence[dict[str, Any]], threshold_sec: float = 0.45
    ) -> list[dict[str, float]]: ...


@runtime_checkable
class Compositor(Protocol):
    def compose(
        self,
        job_id: str,
        source_clip: Path,
        edl: EditDecisionList | None,
        background_path: Path,
        subtitles_path: Path,
        output_path: Path,
        crop_focus: str = "center",
        **kwargs: Any,
    ) -> Path: ...
    def generate_preview(self, source_clip: Path, output_path: Path, **kwargs: Any) -> Path: ...
    def extract_hook_thumbnail(
        self, video_clip_path: Path, timestamp_sec: float, output_path: Path
    ) -> Path: ...


@runtime_checkable
class Uploader(Protocol):
    def upload(
        self,
        path: Path,
        title: str,
        description: str,
        tags: list[str],
        privacy: str = "unlisted",
        thumbnail_path: Path | None = None,
    ) -> UploadResult: ...
    def upload_thumbnail(self, video_id: str, thumbnail_path: Path) -> bool: ...
    def generate_title_variants(self, base_title: str, hook_text: str) -> dict[str, str]: ...
    def verify(self, video_id: str) -> bool: ...


@runtime_checkable
class AnalyticsEngine(Protocol):
    def calculate_outlier_multiplier(self, views: int, channel_median_views: float) -> float: ...
    def get_best_publish_times(self) -> dict[str, Any]: ...
    def auto_tune_from_winners(self) -> dict[str, Any]: ...
    def export_telemetry(self, format: str = "json") -> str: ...


@runtime_checkable
class Cleaner(Protocol):
    def cleanup_job(self, job_id: str, force: bool = False) -> list[Path]: ...
    def assert_safe_to_delete(self, path: Path | str) -> None: ...


@runtime_checkable
class BrainOrchestrator(Protocol):
    async def orchestrate(
        self,
        mode: str = "mode_b",
        topic: str | None = None,
        niche: str = "general",
        video_url: str | None = None,
        transcript_slice: str | None = None,
        candidate_windows: list[tuple[float, float]] | None = None,
        candidate_transcripts: list[str] | None = None,
        custom_instructions: str | None = None,
        skip_preflight: bool = False,
    ) -> Any: ...
    def preflight_check(self, mode: str = "mode_b") -> None: ...
    def get_plan(self, plan_id: str) -> Any | None: ...


@runtime_checkable
class HookCritic(Protocol):
    async def evaluate_mode_b(
        self, hook_text: str, attempt: int = 1, prior_reviews: list[Any] | None = None
    ) -> Any: ...
    async def evaluate_mode_a(
        self, transcript_slice: str, start_sec: float, end_sec: float, candidate_index: int = 0
    ) -> Any: ...


@runtime_checkable
class ViralSeo(Protocol):
    async def generate_seo(
        self,
        hook: str,
        topic: str = "",
        niche: str = "general",
        key_insights: list[str] | None = None,
    ) -> Any: ...


@runtime_checkable
class MusicScout(Protocol):
    async def scout(
        self,
        script_or_transcript: str,
        duration_seconds: float | None = None,
        niche: str = "general",
    ) -> Any: ...


@runtime_checkable
class RetentionEditor(Protocol):
    async def plan(
        self,
        words_per_second: float = 2.5,
        speaker_layout_hint: str | None = None,
        transcript: str | None = None,
    ) -> Any: ...


@runtime_checkable
class TimeSeriesForecaster(Protocol):
    def detect_retention_cliffs(
        self,
        retention_data: Sequence[Any],
        timestamps: Sequence[float] | None = None,
        duration: float = 60.0,
    ) -> list[Any]: ...
    def forecast_trajectory(self, telemetry: Any, elapsed_hours: float | None = None) -> Any: ...


@runtime_checkable
class RhythmEngine(Protocol):
    def analyze_rhythm(
        self, audio_input: Any = None, sample_rate: int = 22050, duration: float = 60.0
    ) -> Any: ...
    def snap_zoom_punch_ins(
        self,
        zoom_punch_ins: Sequence[Any],
        beats: Sequence[float] | None = None,
        confidence: float | None = None,
    ) -> list[Any]: ...
    def snap_jump_cuts(
        self,
        jump_cuts: Sequence[Any],
        words: Sequence[Any],
        beats: Sequence[float] | None = None,
        confidence: float | None = None,
    ) -> list[Any]: ...


@runtime_checkable
class LayaHookRouter(Protocol):
    def score_hook(self, hook_text: str) -> Any: ...


@runtime_checkable
class FfmpegToolsSuite(Protocol):
    def check_delivery(
        self, video_path: Path | str, platform: str = "shorts"
    ) -> dict[str, Any]: ...
    def detect_black_bars(
        self, video_path: Path | str, seconds: float = 10.0, samples: int = 5
    ) -> dict[str, Any]: ...
    def detect_scenes_and_highlights(
        self, video_path: Path | str, highlights: int = 5, target_duration: float | None = None
    ) -> dict[str, Any]: ...
    def detect_speech_silences(
        self, video_path: Path | str, threshold_db: float = -38.0
    ) -> dict[str, Any]: ...
    def apply_speed_ramp(
        self, video_path: Path | str, output_path: Path | str, segments: list[Any]
    ) -> Path: ...
    def insert_broll_cutaways(
        self,
        main_video: Path | str,
        output_path: Path | str,
        insertions: list[dict[str, Any]],
        audio: str = "a",
    ) -> Path: ...
    def render_safe_zone_preview(
        self, video_path: Path | str, output_path: Path | str, platform: str = "shorts"
    ) -> Path: ...


@runtime_checkable
class VisualAssetFetcher(Protocol):
    def fetch_broll_clips(
        self,
        queries: list[str] | str,
        target_duration: float = 3.0,
        max_results: int = 3,
        orientation: str = "portrait",
    ) -> list[Any]: ...
    def fetch_stock_photos(
        self, queries: list[str] | str, max_results: int = 3, orientation: str = "portrait"
    ) -> list[Any]: ...


@runtime_checkable
class ThumbnailGenerator(Protocol):
    def create_thumbnail(
        self,
        video_path: Path | str,
        title: str,
        output_path: Path | str,
        timestamp_sec: float | None = None,
        badge_text: str | None = None,
    ) -> Path: ...


@runtime_checkable
class GenMediaClient(Protocol):
    def generate_music(self, prompt: str, duration_seconds: int = 30, **kwargs: Any) -> str: ...
    def generate_sound_effects(
        self, prompt: str, duration_seconds: int = 3, **kwargs: Any
    ) -> Any: ...
    def generate_tts(
        self, text: str, voice: str = "Rachel", language: str = "en", **kwargs: Any
    ) -> Any: ...
    def generate_song(
        self, prompt: str, lyrics: str | None = None, duration_seconds: int = 30, **kwargs: Any
    ) -> Any: ...
    def edit_video(self, video_url: str, prompt: str, **kwargs: Any) -> Any: ...


@runtime_checkable
class LongformRenderer(Protocol):
    def generate_longform_video(
        self,
        topic: str,
        target_duration_sec: float = 180.0,
        genre: str = "auto",
        provider: str = "api",
        publish: bool = False,
    ) -> Any: ...
```

---

## 3. Shared State & Lifecycle Models (`autoshorts.core.models` & `autoshorts.brain.schemas`)

- `JobStatus`: State machine enum:
  `QUEUED` $\to$ `METADATA_FETCHED` $\to$ `TRANSCRIBED` $\to$ `WINDOWS_SLICED` $\to$ `SEMIF_EVALUATED` $\to$ `DOWNLOADING_SECTION` $\to$ `SUBTITLES_GENERATED` $\to$ `COMPOSITING` $\to$ `READY_FOR_REVIEW` $\to$ `SCHEDULED` $\to$ `UPLOADING` $\to$ `VERIFYING` $\to$ `COMPLETED` $\to$ `CLEANED` (or `FAILED`).
- `Job`: Master entity tracking inputs, metadata, candidate windows, selected clips, EDL, rendered paths, crop focus, title variants, and schedule status.
- `ClipCandidate`: Sliced window (`start`, `end`, `text`, `score`, `heatmap_score`, `curiosity_score`, `chapter_title`, `is_sponsor_free`).
- `ClipSelection`: Chosen clip (`candidate`, `target_duration`, `background_style`, `hook_text`, `title`, `title_variants`, `crop_focus`).
- `EditDecisionList`: Multimodal EDL schema (`hook_in_sec`, `hook_out_sec`, `jump_cuts`, `zoom_punch_ins`, `crop_focus`, `caption_corrections`, `recommended_thumbnail_timestamp`, `recommended_title`, `recommended_hook`, `background_style_recommendation`).
- `VideoMetadata`: Non-download metadata (`title`, `channel`, `channel_url`, `video_url`, `duration`, `video_id`, `chapters`, `heatmap`, `sponsor_segments`).
- `UploadResult`: Upload outcome (`video_id`, `url`, `status`, `verified`, `uploaded_at`, `quota_spent`, `privacy_status`, `thumbnail_uploaded`).
- `TitleVariants`: 3-way viral title set (`curiosity`, `contrarian`, `stat_shock`).
- `AnalyticsVideo`: Telemetry record (`video_id`, `title`, `views`, `likes`, `comments`, `apv`, `svs`, `outlier_multiplier`, `is_outlier`, `publish_hour`, `publish_day`).
- `ViralMasterPlan`: Master multi-agent production plan (`plan_id`, `mode`, `niche`, `topic`, `source_url`, `research`, `hook_review`, `audio_plan`, `retention_plan`, `seo_metadata`, `edl`, `status`, `error_message`).
- `SEOMetadata`: Packaged viral metadata (`titles` [3 A/B variants <100 chars], `primary_title`, `hashtag_pyramid` [3-5 #-tags], `clean_tags` [<=500 chars search keywords], `category_id`).
- `AudioPlan`: Audio production blueprint (`bgm_track_id`, `bgm_title`, `bgm_path`, `tempo_bpm`, `target_bpm`, `words_per_second`, `mood`, `volume`, `ducking_release_ms`, `confidence`).
- `RetentionPlan`: Viewer retention parameters (`adaptive_silence_thresh_db`, `speaker_zoom_center`, `pattern_interrupt_enabled`, `max_interrupts`, `min_cooldown_seconds`, `cliff_slope_threshold`, `jump_cuts_enabled`).
- `ResearchIntel`: Niche research intel (`topic`, `niche`, `category_id`, `key_insights`, `tone_mood`, `target_audience`).
- `ViralReview`: Hook evaluation result (`hook_text`, `score`, `verdict`, `critique`, `patched_hook`, `attempt`, `mode`, `is_fallback`).
- `MasterBrainState`: Swarm execution state (`plan_id`, `mode`, `phase`, `master_plan`, `is_credential_verified`).
- `PreflightCredentialError`: Structured preflight exception (`service`, `message`, `missing_key_name`, `details`).
- `RetentionCliff`: Detected audience drop inflection (`timestamp`, `slope`, `smoothed_retention`, `action`, `details`).
- `ForecastResult`: 48h view trajectory (`predicted_views_48h`, `is_viral_breakout`, `hourly_forecast` [48 projections], `confidence_score`, `tier_used`, `metrics`).
- `RhythmGrid`: Audio transient analysis (`bpm`, `beats`, `confidence`, `ducking_release_ms`, `ducking_release_sec`, `is_ambient`, `details`).
- `HookScoreResult`: System 1 heuristic hook triage (`hook`, `score`, `verdict`, `latency_ms`, `reasons`, `patch_suggestion`, `breakdown`).
- `VisualAsset`: Descriptors for downloaded stock B-roll video clips or stock images (`path`, `url`, `duration`, `width`, `height`, `aspect`, `source`, `keyword`, `media_type`).
- `ThumbnailConfig`: Visual configuration for automated high-CTR thumbnail generation (`width`, `height`, `style`, `badge_text`, `primary_color`, `accent_color`, `emphasis_color`, `font_size`).
- `EachLabsAsset`: Descriptors for AI-synthesized audio, song, or video transformation assets (`url`, `media_type`, `prompt`, `metadata`).
- `Section`: Script segment for long-form video composition (`heading`, `narration`, `visual_mode`, `speaker`, `sub_domain`, `comparison_data`, `hook_callout`).
- `LongformScript`: Master script structure for multi-minute videos (`topic`, `title`, `hook`, `sections`, `provider`, `hashtags`, `genre`).
- `SectionAudio`: Spoken narration audio and word timing alignment per section (`section`, `audio_path`, `words`, `duration`).
- `LongformResult`: Master bundle produced by the long-form engine (`topic`, `title`, `video_path`, `thumbnail_path`, `duration`, `description`, `hashtags`, `provider`).

---

## 4. Module Ownership & Team Assignments (v1.4 Architecture)

To allow independent, conflict-free parallel engineering, each engineer owns an exclusive set of files and tests. Do NOT edit files assigned to other engineers without coordination.

| Engineer / Track | Assigned Functional Area | Owned Implementation Files | Owned Test Files |
|---|---|---|---|
| **Track 1 & 2** | **Media Pipeline, Vendored FFmpeg Tools, Kinetic Typography & Visual B-Roll** | `src/autoshorts/media/ffmpeg_tools.py`<br>`src/autoshorts/media/compositor.py`<br>`src/autoshorts/media/dopamine_effects.py`<br>`src/autoshorts/media/ass_styler.py`<br>`src/autoshorts/media/visual_fetcher.py`<br>`src/autoshorts/media/thumbnail_maker.py`<br>`remotion/src/CaptionOverlay.tsx` | `tests/test_ffmpeg_tools.py`<br>`tests/test_media_compositor.py`<br>`tests/test_pipeline_hardening.py` |
| **Track 3** | **Brain Swarm, EachLabs GenMedia Suite & Story Shorts** | `src/autoshorts/research_agent/eachlabs_client.py`<br>`src/autoshorts/research_agent/story_shorts.py`<br>`src/autoshorts/brain/specialists/music_scout.py`<br>`src/autoshorts/brain/orchestrator.py` | `tests/test_eachlabs_client.py`<br>`tests/test_brain_orchestrator.py` |
| **Track 4** | **Uploading, OAuth, Atomic Scheduler & Playwright Mutex** | `src/autoshorts/uploader/youtube_api.py`<br>`src/autoshorts/uploader/studio_playwright.py`<br>`src/autoshorts/scheduler/scheduler.py`<br>`src/autoshorts/core/state_manager.py` | `tests/test_uploader.py`<br>`tests/test_pipeline.py` |
| **Track 5** | **Full-Length Longform Video & Animated Studio Engine** | `src/autoshorts/longform/types.py`<br>`src/autoshorts/longform/drawer.py`<br>`src/autoshorts/longform/engines.py`<br>`src/autoshorts/longform/script.py`<br>`src/autoshorts/longform/tts.py`<br>`src/autoshorts/longform/render.py`<br>`src/autoshorts/longform/publish.py` | `tests/test_longform.py`<br>`tests/test_longform_script.py`<br>`tests/test_longform_tts.py`<br>`tests/test_longform_publish.py` |
| **Track 6** | **Glass UI 2.0, Longform Studio, Config & Launchers** | `src/autoshorts/dashboard/templates/index.html`<br>`src/autoshorts/dashboard/static/js/*.js`<br>`src/autoshorts/dashboard/static/style.css`<br>`src/autoshorts/dashboard/app.py`<br>`start.bat`<br>`start.sh` | `tests/test_dashboard_cli.py`<br>*1,163 passed CI tests* |

---

## 5. Development Guidelines for Engineers

1. **Importing Shared Components**:
   Always import shared contracts, models, state manager, paths, and config from `autoshorts.core`:
   ```python
   from autoshorts.core import (
       Settings,
       load_config,
       StateManager,
       Job,
       JobStatus,
       ClipCandidate,
       EditDecisionList,
       LLMProvider,
       escape_ffmpeg_filter_path,
       atomic_write,
       assert_safe_to_delete,
   )
   ```
2. **Secrets Protection**:
   Never write raw API keys to log output. Use `from autoshorts.core.logging_setup import redact` or configure the logger via `setup_logging()`.
3. **Database Interactions**:
   Use the `StateManager` instance methods (`save_job`, `update_job_status`, `record_quota_spend`, `enqueue_for_upload`) rather than executing raw SQL queries in feature modules.
4. **Timezones**:
   Always use `get_current_pt_date()` or `get_pt_timezone()` for quota-related calculations. YouTube resets at midnight Pacific Time.
5. **Zero-Phantom Data Integrity**:
   Under no circumstances should placeholder or random numbers be inserted into analytics models or exported telemetry. If data is unavailable from an API or scraper, return `0` or `null` explicitly with appropriate error flags.
6. **Graceful Degradation & Fallback Invariants**:
   - Time-series forecasting must cleanly fall back through TimesFM $\to$ NumPy/SciPy $\to$ Pure Python without crashing or throwing unhandled import errors.
   - Rhythm analysis must fall back to vocal cadence alignment whenever beat detection confidence falls below $C < 0.35$.
   - Speech boundaries must be mathematically guarded ($\ge 50$ms buffer) during all cut snapping operations.
