# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The eval smoke's run (spec 017, The CI and nightly split): the installed-build guard is on, the selection is the
``eval_smoke`` marker run serially, a folder with no wheel is refused, and a skip fails the smoke and the release
gate's acceptance alike."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from release_eval.install import InstallRefusedError
from release_eval.smoke import run_smoke, smoke_argv
from release_gate.gate import TRUSTED_COMMANDS


def test_the_smoke_runs_the_eval_smoke_marker_serially_on_the_installed_interpreter(tmp_path: Path) -> None:
    python = tmp_path / "venv" / "bin" / "python"

    argv = smoke_argv(python, tmp_path / "junit.xml")

    assert argv[:3] == [python, "-m", "pytest"]
    assert argv[-2:] == ["-m", "eval_smoke"]
    assert {"no:xdist", "no:randomly"} <= set(argv)


def test_a_folder_with_no_wheel_is_refused(tmp_path: Path) -> None:
    (tmp_path / "SHA256SUMS").write_text("")

    with pytest.raises(InstallRefusedError):
        run_smoke(tmp_path)


PYTEST_ENV = Path(__file__).resolve().parents[2] / "pytest_env"
SELECTION = """
import pytest

pytestmark = pytest.mark.eval_smoke

def test_a_simple_case():
    pass

{extra}
"""
SKIPPED_REPLAY = """
def test_the_corpus_replay():
    pytest.skip("no corpus")
"""


def acceptance_argvs() -> list[Any]:
    """The smoke's pytest run and the release gate's trusted command, each on this interpreter: the gate's
    ``uv run --locked`` prefix gives way to ``python -m``."""
    smoke = smoke_argv(Path(sys.executable), Path("junit.xml"))
    trusted = list(TRUSTED_COMMANDS["acceptance-eval-smoke"])
    return [
        pytest.param([str(part) for part in smoke], id="task eval-smoke"),
        pytest.param([sys.executable, "-m", *trusted[3:]], id="the release gate"),
    ]


def run_selection(folder: Path, argv: list[str], extra: str) -> int:
    (folder / "pytest.ini").write_text(
        "[pytest]\naddopts = -p benchhand_pytest_env\nmarkers =\n    eval_smoke: the smoke\n"
    )
    (folder / "test_selection.py").write_text(SELECTION.format(extra=extra))
    environment = {**os.environ, "PYTHONPATH": str(PYTEST_ENV)}
    environment.pop("BENCHHAND_EVAL_INSTALLED", None)
    done = subprocess.run(argv, cwd=folder, env=environment, check=False, capture_output=True)  # noqa: S603
    return done.returncode


@pytest.mark.parametrize("argv", acceptance_argvs())
def test_a_selection_with_a_skipped_case_fails_both_acceptance_entry_points(
    tmp_path: Path, argv: list[str]
) -> None:
    assert run_selection(tmp_path, argv, SKIPPED_REPLAY) != 0


@pytest.mark.parametrize("argv", acceptance_argvs())
def test_a_selection_that_passes_whole_passes_both_acceptance_entry_points(
    tmp_path: Path, argv: list[str]
) -> None:
    assert run_selection(tmp_path, argv, "") == 0
