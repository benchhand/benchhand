# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``task eval-smoke``: the candidate's smoke acceptance on the wheels about to be published (spec 017, plan, The CI
and nightly split).

It installs the host wheels of ``BENCHHAND_RC_DIST`` into a fresh Python 3.12 environment with the locked test
dependencies, as a round does, and runs ``pytest -m eval_smoke`` from the checkout on that environment's interpreter:
the simple suite and the corpus replay. ``BENCHHAND_EVAL_INSTALLED=1`` turns the installed-build guard on, so a
benchhand module that loads from the checkout fails the run (FR-002). The run holds no secret but what the workflow
gives its job, and its only output is the pytest log and the JUnit file it writes beside the wheels."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from release_eval.install import (
    CHECKOUT,
    PROVIDER_ONLY,
    Command,
    InstallRefusedError,
    create_environment,
    run_command,
)
from release_eval.runner import child_environment

SMOKE_MARKER = "eval_smoke"
SMOKE_SECONDS = 1800.0


def smoke_argv(python: Path, junit: Path) -> list[str | Path]:
    """The pytest run: serial and in file order, so the corpus replay runs before any generation, and with
    ``--refuse-skips``, the release gate's own acceptance check, so a skipped case fails the smoke."""
    return [python, "-m", "pytest", "-p", "no:xdist", "-p", "no:randomly", "-p", "no:cacheprovider"] + [
        "--timeout=0",
        "--refuse-skips",
        f"--junitxml={junit}",
        "-m",
        SMOKE_MARKER,
    ]


def run_smoke(dist: Path, command: Command = run_command) -> int:
    """0 when the smoke selection passes on the wheels in ``dist``. A folder with no wheel is refused, and pytest
    exiting 5 (no test selected) fails, so an empty selection never passes; so does a selection with a skip."""
    wheels = sorted(wheel for wheel in dist.glob("*.whl") if not wheel.name.startswith(PROVIDER_ONLY))
    if not wheels:
        raise InstallRefusedError(f"{dist} holds no wheel to install")
    scratch = Path(tempfile.mkdtemp(prefix="benchhand-smoke-"))
    try:
        python = create_environment(scratch, wheels, command) / "bin" / "python"
        environment = child_environment() | {"BENCHHAND_EVAL_INSTALLED": "1"}
        junit = dist.parent / "eval-smoke-junit.xml"
        command_line = smoke_argv(python, junit)
        done = subprocess.run(  # noqa: S603
            [str(part) for part in command_line],
            cwd=CHECKOUT,
            env=environment,
            check=False,
            timeout=SMOKE_SECONDS,
        )
        return 0 if done.returncode == 0 else 1
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
