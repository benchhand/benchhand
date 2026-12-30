# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`task test-shards-complete` (tools/ci/shard_coverage.py): it fails when the split leaves a test out of every shard
or deals it into two, and it splits the way the `test-shard` tasks do."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from taskfile_support import commands

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "ci" / "shard_coverage.py"

# A split that goes wrong, as a conftest of the scratch project: it changes the groups pytest-split's algorithm returns.
BROKEN = """
from pytest_split.algorithms import LeastDurationAlgorithm

split = LeastDurationAlgorithm.__call__


def broken(self, splits, items, durations):
    groups = split(self, splits, items, durations)
    {change}
    return groups


LeastDurationAlgorithm.__call__ = broken
"""
DROPPED = "for group in groups: group.selected[:] = [i for i in group.selected if i.name != 'test_c']"
TWICE = "groups[0].selected.extend(i for i in groups[1].selected if i.name == 'test_b')"


def scratch_project(tmp_path: Path, conftest: str = "") -> Path:
    """Four tests in the default run and one that `addopts` leaves out, with recorded durations."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\naddopts = \"-q -m 'not wheel'\"\nmarkers = ['wheel']\ntestpaths = ['tests']\n",
        encoding="utf-8",
    )
    tests = "".join(f"def test_{name}():\n    pass\n\n\n" for name in "abcd")
    tests += "@pytest.mark.wheel\ndef test_wheel():\n    pass\n"
    (tmp_path / "tests" / "test_scratch.py").write_text(f"import pytest\n\n\n{tests}", encoding="utf-8")
    durations = {
        f"tests/test_scratch.py::test_{name}": seconds
        for name, seconds in zip("abcd", (4, 3, 2, 1), strict=True)
    }
    (tmp_path / "tests" / ".test_durations").write_text(json.dumps(durations), encoding="utf-8")
    if conftest:
        (tmp_path / "conftest.py").write_text(conftest, encoding="utf-8")
    return tmp_path


def run_check(project: Path, splits: str = "2") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--randomly-seed=0", splits],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
    )


def shard_of_a_run(project: Path, group: int) -> list[str]:
    """The tests shard `group` of 2 runs, collected with the flags of the `test-shard` tasks."""
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "--randomly-seed=0",
            "--splits",
            "2",
            "--group",
            str(group),
        ]
        + ["--splitting-algorithm", "least_duration", "--durations-path", "tests/.test_durations"],
        cwd=project,
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in completed.stdout.splitlines() if "::" in line]


def test_the_check_reports_the_shards_the_shard_tasks_run(tmp_path: Path) -> None:
    project = scratch_project(tmp_path)
    durations = json.loads((project / "tests" / ".test_durations").read_text(encoding="utf-8"))
    shards = [shard_of_a_run(project, group) for group in (1, 2)]

    completed = run_check(project)

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert completed.stdout.splitlines() == [
        *(
            f"shard {group}/2: {len(shard)} tests, {sum(durations[test] for test in shard):.1f} recorded s"
            for group, shard in enumerate(shards, start=1)
        ),
        "shards: 2 shards run the 4 tests of the full run, each once",
    ]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (DROPPED, "in no shard: tests/test_scratch.py::test_c"),
        (TWICE, "in more than one shard: tests/test_scratch.py::test_b"),
    ],
)
def test_the_check_fails_when_a_test_is_in_no_shard_or_in_two(
    tmp_path: Path, change: str, reason: str
) -> None:
    completed = run_check(scratch_project(tmp_path, BROKEN.format(change=change)))

    assert completed.returncode == 1, completed.stdout + completed.stderr
    assert reason in completed.stderr


def test_the_check_fails_when_the_tests_cannot_be_collected(tmp_path: Path) -> None:
    project = scratch_project(tmp_path)
    (project / "tests" / "test_broken.py").write_text(
        "import a_module_that_does_not_exist\n", encoding="utf-8"
    )

    completed = run_check(project)

    assert completed.returncode == 1
    assert "a_module_that_does_not_exist" in completed.stderr


def test_the_check_fails_when_no_test_is_collected(tmp_path: Path) -> None:
    project = scratch_project(tmp_path)
    (project / "tests" / "test_scratch.py").unlink()

    assert run_check(project).returncode == 1


def test_the_task_runs_the_check_that_splits_as_the_shard_tasks_do() -> None:
    (script,) = commands("test-shards-complete")
    assert 'uv run python tools/ci/shard_coverage.py --randomly-seed=0 "$1"' in script
    source = SCRIPT.read_text(encoding="utf-8")
    assert 'ALGORITHM = "least_duration"' in source
    assert 'DURATIONS_PATH = "tests/.test_durations"' in source
    for task in ("test-shard", "test-shard-no-cov", "test-shard-pr"):
        (command,) = commands(task)
        assert "--splitting-algorithm least_duration --durations-path tests/.test_durations" in command, task
        assert "--randomly-seed=0" in command, task
