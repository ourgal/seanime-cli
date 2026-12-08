"""Tests for the cProfile + pstats profiling scenario script."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROFILE_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "profile_workload.py"


def test_profile_script_runs_cleanly() -> None:
    """The profiling script must exit 0 and print workload stats."""
    result = subprocess.run(
        [sys.executable, str(PROFILE_SCRIPT), "--duration", "0.1"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert "Discovery" in result.stdout
    assert "Parsing" in result.stdout
    assert "Filtering" in result.stdout
    assert "Candidates" in result.stdout


def test_profile_prints_cumulative_stats() -> None:
    """The workload must emit a pstats table sorted by cumulative time."""
    result = subprocess.run(
        [sys.executable, str(PROFILE_SCRIPT), "--duration", "0.1"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, f"stderr: {result.stderr}"
    assert "function calls" in result.stdout
    assert "Ordered by: cumulative time" in result.stdout
    assert "cumtime" in result.stdout


def test_profile_workload_exercises_hot_paths() -> None:
    """The workload must produce non-zero results (hot paths actually run)."""
    result = subprocess.run(
        [sys.executable, str(PROFILE_SCRIPT), "--duration", "0.5"],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0
    # Each section should find something
    assert "Discovery : 0 items" not in result.stdout
    assert "Parsing   : 0 episodes parsed" not in result.stdout
    assert "Filtering : 0 releases accepted" not in result.stdout
    assert "Candidates: 0 episodes covered" not in result.stdout