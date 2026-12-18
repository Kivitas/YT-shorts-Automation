"""Run dashboard queue and editor behavior checks in Node."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest


def test_dashboard_job_interactions() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    script = Path(__file__).with_name("dashboard_job_interactions.cjs")
    result = subprocess.run(
        [node, "--test", str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
