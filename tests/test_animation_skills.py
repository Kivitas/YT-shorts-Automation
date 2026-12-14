from pathlib import Path
from unittest.mock import Mock

import pytest

from autoshorts.cli import main
from autoshorts.core.config import Settings
from autoshorts.core.models import Job, JobStatus, VideoMetadata
from autoshorts.core.paths import PROJECT_ROOT
from autoshorts.core.state_manager import StateManager
from autoshorts.media import animation_skills
from autoshorts.pipeline.stages_ingest import IngestMixin


def test_all_upstream_commands_have_project_slash_skills(capsys):
    assert main(["animate", "list"]) == 0
    commands = set(capsys.readouterr().out.splitlines())
    assert len(commands) == 16
    for command in commands:
        name = command.removeprefix("/")
        shortcut = PROJECT_ROOT / ".claude" / "skills" / name / "SKILL.md"
        assert f"name: {name}\n" in shortcut.read_text(encoding="utf-8")
        assert (animation_skills.PACK / "skills" / name / "SKILL.md").is_file()
    assert {"/stick-figure", "/zach-3d-films", "/zach-d-films", "/graph"} <= commands


def test_graph_preview_uses_vendored_builder_and_literal_paths(tmp_path, monkeypatch):
    spec = tmp_path / "sales + forecast.json"
    spec.write_text('{"values": [2, 8]}', encoding="utf-8")
    run = Mock()
    monkeypatch.setattr(animation_skills, "_run", run)

    assert main(["animate", "render", "/animation-skills:graph", str(spec), "--snap", "0.5,2"]) == 0
    arguments = run.call_args.args
    assert arguments[1] == animation_skills.PACK / "skills" / "graph" / "build.py"
    assert arguments[2:] == (spec, "--snap", "0.5,2.0")
    assert run.call_args.kwargs["cwd"] == tmp_path


@pytest.mark.parametrize(
    "command,filename", [("/zach-3d-films", "render.mjs"), ("/stick-figure", "script.json")]
)
def test_init_copies_explainer_sources_and_refuses_to_replace_project(
    tmp_path: Path, command, filename
):
    project = tmp_path / "example"
    assert main(["animate", "init", command, str(project)]) == 0
    assert (project / filename).is_file()
    (project / filename).write_text("My changes", encoding="utf-8")
    assert main(["animate", "init", command, str(project)]) == 1
    assert (project / filename).read_text(encoding="utf-8") == "My changes"


def test_unknown_slash_command_never_runs_a_process(monkeypatch, tmp_path):
    run = Mock()
    monkeypatch.setattr(animation_skills, "_run", run)
    assert main(["animate", "render", "/../unexpected", str(tmp_path)]) == 1
    run.assert_not_called()


def test_silent_animation_selection_keeps_approved_range(tmp_path):
    pipeline = IngestMixin()
    pipeline.config = Settings()
    pipeline.state_manager = StateManager(db_path=tmp_path / "state.db")
    job = Job(
        source_url="animation.mp4",
        origin_kind="local_file",
        status=JobStatus.METADATA_FETCHED,
        source_start_seconds=0.5,
        source_end_seconds=3.8,
        video_metadata=VideoMetadata(
            title="Animated graph",
            video_id="graph",
            video_url="animation.mp4",
            duration=4,
            channel="Local Source",
            channel_url="",
        ),
    )

    pipeline._select_silent_local_clip(job)

    restored = pipeline.state_manager.get_job(job.id)
    assert restored is not None and restored.status == JobStatus.SEMIF_EVALUATED
    [selection] = restored.selected_clips
    assert (selection.candidate.start, selection.candidate.end) == (0.5, 3.8)
    assert selection.candidate.text == "" and selection.title == "Animated graph"
    assert restored.edl and restored.edl.hook_out_sec == pytest.approx(3.3)
