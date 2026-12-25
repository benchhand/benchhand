# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The eval smoke's run (spec 017, The CI and nightly split): the installed-build guard is on, the selection is the
``eval_smoke`` marker run serially, and a folder with no wheel is refused."""

from __future__ import annotations

from pathlib import Path

import pytest
from release_eval.install import InstallRefusedError
from release_eval.smoke import run_smoke, smoke_argv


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
