"""Longform, Wojak and meme video generation routes.

Each route is registered by register_longform(); bodies were moved verbatim from create_app.
"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import FileResponse

from autoshorts.dashboard._shared import (
    logger,
)
from autoshorts.dashboard.schemas import (
    LongformRequest,
    MemeRequest,
    WojakGenerateRequest,
    WojakImproveRequest,
    WojakResearchRequest,
)


def register_longform(app: FastAPI, *, cfg: Any, state_mgr: Any) -> None:
    """Routes for the longform area (moved verbatim from create_app)."""

    @app.get("/api/longform/genres")
    def list_longform_genres() -> dict[str, Any]:
        """Return available longform genres and sample topic ideas."""
        genres = [
            {
                "id": "parody",
                "label": "🎭 Parody & Moving Character Skit",
                "description": "Satirical stick-figure sketches, character banter, and workplace drama.",
                "sample_topics": [
                    "Tech Startup Pitch Gone Wrong",
                    "If AI Ran The Government",
                    "The Corporate Meeting That Could Have Been An Email",
                ],
            },
            {
                "id": "history",
                "label": "🏛️ History & Geopolitics Explainer",
                "description": "Deep-dives into historical conflicts, empires, and geopolitical turning points.",
                "sample_topics": [
                    "Rome vs Mongols",
                    "How The Silk Road Shaped Modern Trade",
                    "The Fall of Constantinople Explained",
                ],
            },
            {
                "id": "science",
                "label": "🔬 Science & STEM (Chem, Physics, Bio, Astrophysics)",
                "description": "Astrophysics wonders, physics paradoxes, and cutting-edge biology.",
                "sample_topics": [
                    "How Black Holes Bend Time",
                    "CRISPR and The Future of Gene Editing",
                    "Why Quantum Mechanics Defies Common Sense",
                ],
            },
            {
                "id": "comparison",
                "label": "⚔️ VS Comparison & S-F Tier List",
                "description": "Head-to-head match-ups, strategic versus battles, and structured tier lists.",
                "sample_topics": [
                    "Spartans vs Samurai: Battle Analysis",
                    "Electric vs Hydrogen: The Future of Transport",
                    "Productivity Systems Tier List",
                ],
            },
            {
                "id": "finance",
                "label": "📈 Finance, Investing & Wealth Charts",
                "description": "Actionable wealth principles, index investing, and exponential compounding.",
                "sample_topics": [
                    "The $100/Day Compounding Rule",
                    "Index Funds vs Stock Picking",
                    "How Inflation Actually Destroys Cash",
                ],
            },
            {
                "id": "self_improvement",
                "label": "🧠 Self-Improvement, Motivation & Habits",
                "description": "Habit loops, mental discipline, focus architectures, and peak performance.",
                "sample_topics": [
                    "The 2-Minute Rule to Stop Procrastination",
                    "Dopamine Detox: Resetting Focus",
                    "Deep Work: How to Focus for 4 Hours Daily",
                ],
            },
        ]
        return {
            "genres": genres,
            "genre_keys": [g["id"] for g in genres],
            "sample_topics": {g["id"]: g["sample_topics"] for g in genres},
        }

    @app.post("/api/longform")
    def create_longform(req: LongformRequest) -> dict[str, Any]:
        """Render a long-form stick-figure video (runs in a worker thread: plain def)."""
        from autoshorts.longform.render import render_longform

        target_topic = req.topic
        src_url = getattr(req, "source_url", None)
        if not src_url and ("youtube.com" in req.topic or "youtu.be" in req.topic):
            src_url = req.topic

        if src_url:
            try:
                from autoshorts.metadata.extractor import MetadataExtractor
                from autoshorts.transcript.fetcher import TranscriptFetcher

                extractor = MetadataExtractor()
                meta = extractor.extract(src_url)
                title = meta.title if meta and meta.title else "YouTube Video"

                fetcher = TranscriptFetcher(config=cfg)
                transcript_res = fetcher.fetch(src_url)
                summary_text = ""
                if transcript_res and transcript_res.segments:
                    summary_text = " ".join(s.text for s in transcript_res.segments[:60])
                if summary_text:
                    target_topic = f"{title}: {summary_text[:350]}"
                else:
                    target_topic = title
            except Exception as ex:
                logger.warning(
                    "Could not extract YouTube transcript for longform: %s", ex, exc_info=True
                )
                if not target_topic or "http" in target_topic:
                    target_topic = "Deep Dive Analysis"

        sig = inspect.signature(render_longform)
        kwargs: dict[str, Any] = {}
        if "config" in sig.parameters:
            kwargs["config"] = cfg
        if "genre" in sig.parameters:
            kwargs["genre"] = req.genre
        if "visual_style" in sig.parameters:
            kwargs["visual_style"] = req.visual_style
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
        if has_var_kw:
            kwargs.setdefault("genre", req.genre)
            kwargs.setdefault("visual_style", req.visual_style)

        try:
            if not kwargs and len(sig.parameters) >= 4:
                result = render_longform(target_topic, req.minutes, req.provider, cfg)
            else:
                result = render_longform(target_topic, req.minutes, req.provider, **kwargs)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        except RuntimeError as e:
            raise HTTPException(status_code=503, detail=str(e)) from e

        youtube_url = None
        if req.publish:
            from autoshorts.longform.publish import publish_longform

            try:
                youtube_url = publish_longform(result, config=cfg, state_manager=state_mgr)
            except RuntimeError as e:
                err_msg = str(e).lower()
                if "cap" in err_msg or "quota" in err_msg or "limit" in err_msg:
                    raise HTTPException(status_code=429, detail=str(e)) from e
                raise HTTPException(status_code=503, detail=str(e)) from e

        return {
            "success": True,
            "title": result.title,
            "video_path": str(result.video_path),
            "thumbnail_path": str(result.thumbnail_path),
            "duration": result.duration,
            "hashtags": list(result.hashtags),
            "description": result.description,
            "youtube_url": youtube_url,
        }

    @app.get("/api/longform/quota")
    def longform_quota() -> dict[str, Any]:
        """Long-form uploads used and left today (cap 4 per Pacific-Time day)."""
        from autoshorts.longform.publish import (
            LONGFORM_DAILY_CAP,
            longform_remaining_today,
            longform_uploads_today,
        )

        return {
            "cap": LONGFORM_DAILY_CAP,
            "used_today": longform_uploads_today(),
            "remaining_today": longform_remaining_today(),
        }

    @app.get("/api/longform")
    def list_longform() -> dict[str, Any]:
        """List rendered long-form MP4 files, newest first."""
        from autoshorts.core.paths import get_output_dir

        folder = get_output_dir() / "longform"
        if not folder.is_dir():
            return {"files": []}

        entries = []
        for path in folder.glob("*.mp4"):
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append((stat.st_mtime, path.name, stat.st_size))
        entries.sort(key=lambda item: item[0], reverse=True)

        files = [
            {
                "name": name,
                "size_bytes": size,
                "modified": datetime.fromtimestamp(mtime, tz=UTC).isoformat(),
            }
            for mtime, name, size in entries[:50]
        ]
        return {"files": files}

    # =========================================================================
    # MEME & TYPES OF... GENERATION STUDIO API
    # =========================================================================

    @app.get("/api/meme/categories")
    def list_meme_categories() -> dict[str, Any]:
        """Return available meme categories and sample topic ideas."""
        from autoshorts.meme.topics import (
            COUNTRY_MEME_TOPICS,
            HASHTAG_LIBRARY,
            TYPES_OF_TOPICS,
            VALID_CATEGORIES,
        )

        return {
            "categories": list(VALID_CATEGORIES),
            "country_topics": list(COUNTRY_MEME_TOPICS),
            "types_of_topics": list(TYPES_OF_TOPICS),
            "hashtag_library_count": len(HASHTAG_LIBRARY),
        }

    @app.get("/api/meme/idea")
    def get_meme_topic_idea(category: str | None = None, mode: str | None = None) -> dict[str, Any]:
        """Procedurally invent a creative meme topic and category."""
        from autoshorts.meme.topics import generate_topic_idea

        topic, cat = generate_topic_idea(category=category, mode=mode)
        return {
            "topic": topic,
            "category": cat,
        }

    @app.get("/api/meme/quota")
    def meme_quota() -> dict[str, Any]:
        """Meme uploads used and left today."""
        from autoshorts.meme.publish import (
            MEME_DAILY_CAP,
            meme_remaining_today,
            meme_uploads_today,
        )

        return {
            "cap": MEME_DAILY_CAP,
            "used_today": meme_uploads_today(),
            "remaining_today": meme_remaining_today(),
        }

    @app.get("/api/meme")
    def list_meme_videos() -> dict[str, Any]:
        """List rendered meme MP4 files, newest first."""
        from autoshorts.core.paths import get_output_dir

        folder = get_output_dir() / "meme"
        if not folder.is_dir():
            return {"files": []}

        entries = []
        for path in folder.glob("*.mp4"):
            try:
                stat = path.stat()
            except OSError:
                continue
            entries.append((stat.st_mtime, path.name, stat.st_size))
        entries.sort(key=lambda item: item[0], reverse=True)

        files = [
            {
                "name": name,
                "size_bytes": size,
                "modified": datetime.fromtimestamp(mtime, tz=UTC).isoformat(),
            }
            for mtime, name, size in entries[:50]
        ]
        return {"files": files}

    @app.post("/api/meme")
    def create_meme_video(req: MemeRequest) -> dict[str, Any]:
        """Render a Country Meme or Types Of... anime comedy video."""
        from autoshorts.meme import MemeConfig, generate_topic_idea, render_meme

        topic = (req.topic or "").strip()
        category = req.category or "countries"
        if not topic:
            topic, category = generate_topic_idea(category=category, mode=req.mode)

        meme_cfg = MemeConfig(
            mode=req.mode,
            topic=topic,
            category=category,
            segment_count=req.segment_count,
            aspect_ratio=req.aspect_ratio,
            visual_style=req.visual_style,
            voice=req.voice,
            publish=req.publish,
        )

        try:
            result = render_meme(
                config=meme_cfg,
                app_settings=cfg,
                state_manager=state_mgr,
            )
        except (ValueError, RuntimeError) as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        return {
            "title": result.title,
            "topic": result.script.topic,
            "mode": result.script.mode,
            "category": result.script.category,
            "video_path": str(result.video_path),
            "thumbnail_path": str(result.thumbnail_path),
            "duration": result.duration,
            "aspect_ratio": result.aspect_ratio,
            "hashtags": list(result.hashtags),
            "description": result.description,
            "qc_passed": result.qc_passed,
            "youtube_url": result.youtube_url,
        }

    # =========================================================================
    # Wojak Meme Studio Endpoints (Researcher, Improver, Character Preview, Generator)
    # =========================================================================

    @app.get("/api/wojak/topics")
    def list_wojak_topics() -> dict[str, Any]:
        """Return available Wojak Explainer archetypes, country topics, and canonical options."""
        from autoshorts.longform.wojak_archetypes import ARCHETYPE_TOPICS
        from autoshorts.longform.wojak_generator import (
            AGES,
            BUILDS,
            CLOTHINGS,
            EXPRESSIONS,
            GENDERS,
            HEIGHTS,
            PROPS,
            RACES,
        )

        archetype_list = [
            {
                "id": k,
                "title": v["title"],
                "setting": v["setting"],
                "segment_count": len(v["segments"]),
            }
            for k, v in ARCHETYPE_TOPICS.items()
        ]
        country_list = [
            {"id": "hospital", "title": "Every Country's Hospital Bill", "setting": "hospital"},
            {
                "id": "transport",
                "title": "Every Country's Public Transport",
                "setting": "transport",
            },
            {"id": "school", "title": "Every Country's High School Lunch", "setting": "school"},
        ]
        return {
            "archetypes": archetype_list,
            "country_topics": country_list,
            "canonical_options": {
                "genders": list(GENDERS),
                "races": list(RACES),
                "heights": list(HEIGHTS),
                "builds": list(BUILDS),
                "ages": list(AGES),
                "expressions": list(EXPRESSIONS),
                "props": list(PROPS),
                "clothings": list(CLOTHINGS),
            },
        }

    @app.post("/api/wojak/research")
    def research_wojak_ideas_endpoint(req: WojakResearchRequest) -> dict[str, Any]:
        """Research viral Wojak video ideas and generate structured briefs."""
        from autoshorts.longform.wojak_researcher import research_viral_wojak_ideas

        briefs = research_viral_wojak_ideas(
            query=req.query,
            category=req.category,
            aspect_ratio=req.aspect_ratio,
            segment_count=req.segment_count,
        )
        return {
            "briefs": [
                {
                    "title": b.title,
                    "category": b.category,
                    "format": b.format,
                    "hook": b.hook,
                    "target_duration_sec": b.target_duration_sec,
                    "recommended_bgm_mood": b.recommended_bgm_mood,
                    "scenes": [
                        {
                            "heading": s.heading,
                            "country": s.heading,
                            "caption": s.punchline,
                            "punchline": s.punchline,
                            "emotion": s.emotion,
                            "prop": s.prop,
                            "setting": s.setting,
                            "gender": s.gender,
                            "race": s.race,
                            "height": s.height,
                            "clothing": s.clothing,
                            "character_side": s.character_side,
                        }
                        for s in b.scenes
                    ],
                }
                for b in briefs
            ]
        }

    @app.post("/api/wojak/improve")
    def improve_wojak_endpoint(req: WojakImproveRequest) -> dict[str, Any]:
        """Audit and improve Wojak scenes for comedic timing, diversity, and staging."""
        from autoshorts.longform.wojak_improver import improve_wojak_script

        report = improve_wojak_script(req.scenes, topic=req.topic)
        return {
            "topic": report.topic,
            "original_scene_count": report.original_scene_count,
            "improved_scenes": report.improved_scenes,
            "improvements_made": report.improvements_made,
            "diversity_score": report.diversity_score,
            "readability_score": report.readability_score,
        }

    @app.get("/api/wojak/character/preview")
    def preview_wojak_character(
        country: str = "USA",
        setting: str = "hospital",
        scenario: str = "waiting",
        expression: str = "crying",
        gender: str = "male",
        race: str = "fair",
        height: str = "average",
        prop: str = "usa_bill",
        clothing: str = "hospital_gown",
    ) -> Response:
        """Render and return transparent PNG of a procedural/authentic Wojak character."""
        import io

        from autoshorts.longform.wojak_generator import draw_wojak, spec_from_country_and_context

        spec = spec_from_country_and_context(
            country=country,
            setting=setting,
            scenario=scenario,
            expression=expression,
            gender=gender,
            race=race,
            height=height,
            prop=prop,
            clothing=clothing,
        )
        img = draw_wojak(spec)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png")

    @app.post("/api/wojak/generate")
    def generate_wojak_video_endpoint(req: WojakGenerateRequest) -> dict[str, Any]:
        """Generate high-CTR Wojak video in 16:9 Landscape or 9:16 Shorts format."""
        from uuid import uuid4

        from autoshorts.core.paths import get_output_dir, get_work_dir
        from autoshorts.longform.wojak_pipeline import (
            WojakPipelineConfig,
            WojakScene,
            run_wojak_pipeline,
        )
        from autoshorts.longform.wojak_shorts import render_wojak_shorts_video

        topic = (req.topic or "hospital").strip()
        aspect = req.aspect_ratio or "16:9"
        run_id = uuid4().hex[:8]

        if aspect == "9:16":
            out_dir = get_output_dir()
            res = render_wojak_shorts_video(
                topic=topic,
                segment_count=req.segment_count,
                output_dir=out_dir,
            )
            return {
                "title": f"Types of {topic.title()} (Shorts)",
                "topic": topic,
                "aspect_ratio": "9:16",
                "video_path": str(res.video_path),
                "thumbnail_path": str(res.thumbnail_path) if res.thumbnail_path else None,
                "duration_sec": res.duration,
                "segment_count": res.segment_count,
                "render_time_sec": res.render_time,
                "effective_fps": res.effective_fps,
                "video_url": f"/api/wojak/stream/{res.video_path.name}",
            }
        else:
            # 16:9 Longform
            work_dir = get_work_dir() / f"wojak_{run_id}"
            scenes: list[WojakScene] = []
            if req.scenes:
                for idx, sc in enumerate(req.scenes[: req.segment_count]):
                    scenes.append(
                        WojakScene(
                            country=sc.get("heading") or sc.get("country") or f"Scene {idx + 1}",
                            caption=sc.get("caption") or sc.get("punchline") or "",
                            emotion=sc.get("emotion", "shocked"),
                            prop=sc.get("prop", "bill"),
                            character_side=sc.get(
                                "character_side", "left" if idx % 2 == 0 else "right"
                            ),
                            setting=sc.get("setting", "hospital"),
                            gender=sc.get("gender"),
                            race=sc.get("race"),
                            height=sc.get("height"),
                            clothing=sc.get("clothing"),
                        )
                    )
            config = WojakPipelineConfig(
                topic=topic,
                scenes=scenes,
                output_dir=work_dir,
                generate_thumbnail=req.generate_thumbnail,
            )
            result = run_wojak_pipeline(config)
            return {
                "title": result.title,
                "topic": result.topic,
                "aspect_ratio": "16:9",
                "video_path": str(result.video_path),
                "thumbnail_path": str(result.thumbnail_path) if result.thumbnail_path else None,
                "duration_sec": result.duration_sec,
                "scene_count": result.scene_count,
                "render_time_sec": result.render_time_sec,
                "effective_fps": result.streaming_fps,
                "video_url": f"/api/wojak/stream/{result.video_path.name}?dir={work_dir.name}",
            }

    @app.get("/api/wojak/stream/{filename}")
    async def stream_wojak_video(filename: str, dir: str | None = None) -> FileResponse:
        """Stream a rendered Wojak video file."""
        from autoshorts.core.paths import get_output_dir, get_work_dir

        if Path(filename).name != filename or Path(filename).suffix.lower() != ".mp4":
            raise HTTPException(status_code=404, detail="Rendered video not found.")

        work_root = get_work_dir().resolve()
        if dir is not None:
            if not dir or dir == ".." or Path(dir).name != dir:
                raise HTTPException(status_code=404, detail="Rendered video not found.")
            folders = [work_root / dir]
        else:
            folders = [get_output_dir().resolve(), *sorted(work_root.iterdir())]

        for folder in folders:
            path = folder / filename
            if folder.is_symlink() or path.is_symlink():
                continue
            if path.is_file():
                return FileResponse(path, media_type="video/mp4")
        raise HTTPException(status_code=404, detail="Rendered video not found.")
