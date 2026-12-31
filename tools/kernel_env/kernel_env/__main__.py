# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``python -m kernel_env lock|env|test|conformance``: Taskfile.yml's ``kernel-lock``, ``kernel-env``, ``kernel-test``
and ``kernel-conformance``."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from benchhand_core.providers.environments.builder import EnvironmentBuildFailure

from kernel_env.environments import build_environment
from kernel_env.locks import KERNEL_ROOT, REPO_ROOT, SUITES, LockError, drift, write_locks

SUITE_VARIABLE = "BENCHHAND_KERNEL_SUITE"
"""The suite a ``kernel-test`` run is in, for the suite's own tests."""
BARE_VARIABLE = "BENCHHAND_STANDALONE_ENV"
"""The folder of the standalone suite's bare environment, which holds build123d and benchhand-sdk and no test tool: the
tests run a standalone model.py in it (spec 016, FR-050, SC-009)."""
_SCRUBBED = ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")
"""Variables of the workspace run that would leak its packages or its venv into the suite's interpreter."""
TEST_TIMEOUT_S = 3600
TEST_WORKERS = 4
"""The pytest-xdist workers of a ``kernel-test`` run: one per vCPU of CI's 4-vCPU runners (bead bhn-d02sq). A test
module runs on one worker (``--dist loadscope``), because its module-scoped fixtures compose sheets and build parts
that take minutes: spread over workers, each would build them again."""
SLOWEST_TESTS = 30
"""How many of the slowest tests a ``kernel-test`` run lists (``--durations``), so a stall names its test."""
CONFORMANCE_TIMEOUT_S = 1200
CONFORMANCE_TOOL = REPO_ROOT / "tools" / "provider_conformance"
CASES = ("initialize", "coverage", "call")
"""The conformance kit's cases for a kernel provider (spec 016, FR-007, SC-001; task review T7): ``initialize`` checks
the declared hooks against the manifest, ``coverage`` that a request the provider can't serve answers unknown, and
``call`` puts each typed case of its inputs, twice: both stages of ``kernel/build``, ``kernel/export`` and every
operation of ``kernel/inspect``. The kit validates every message of the run against the published schemas."""
CONFORMANCE_FOLDER = KERNEL_ROOT / "conformance"
"""Each kernel's ``<kernel>/conformance-inputs.json`` with its ``model.py``, and the ``geometry/`` they share."""


def _workers(text: str) -> int:
    count = int(text)
    if count < 1:
        raise argparse.ArgumentTypeError("needs at least one worker")
    return count


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="kernel_env", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    lock = commands.add_parser("lock", help="write the kernel locks, or check them for drift")
    lock.add_argument("--check", action="store_true", help="exit 1 when a lock or a manifest has drifted")
    lock.add_argument(
        "--frozen",
        action="store_true",
        help="with --check: compare the exports and manifests with the committed uv.lock files, without re-resolving",
    )
    lock.add_argument("--root", type=Path, default=KERNEL_ROOT, help="the providers/kernel folder to check")
    env = commands.add_parser("env", help="build a kernel provider's environment and print its folder")
    env.add_argument("suite", choices=[name for name, suite in SUITES.items() if suite.manifest])
    test = commands.add_parser("test", help="run a suite in its environment")
    test.add_argument("suite", choices=sorted(SUITES))
    test.add_argument("paths", nargs="*", help="the test paths, after --; the suite's tests by default")
    test.add_argument(
        "--workers",
        type=_workers,
        default=TEST_WORKERS,
        help="pytest-xdist workers; 1 runs the tests in one process (default %(default)s)",
    )
    conformance = commands.add_parser(
        "conformance",
        help="run the conformance kit's cases against a kernel provider, in its environment",
    )
    conformance.add_argument("suite", choices=[name for name, suite in SUITES.items() if suite.manifest])
    return parser


def _lock(check: bool, frozen: bool, root: Path) -> int:
    if not check:
        write_locks(root)
        return 0
    problems = drift(root, locked=not frozen)
    for problem in problems:
        print(f"kernel-lock: {problem}", file=sys.stderr)
    return 1 if problems else 0


def pytest_command(python: Path, paths: Sequence[str], workers: int) -> list[str]:
    """The suite's pytest run: ``workers`` xdist workers, a module to a worker, and the slowest tests listed."""
    config = str(KERNEL_ROOT / "pyproject.toml")
    command = [
        str(python),
        "-m",
        "pytest",
        "-c",
        config,
        "-p",
        "no:cacheprovider",
        f"--durations={SLOWEST_TESTS}",
    ]
    # One worker passes ``-n 0``, so a ``-n`` in PYTEST_ADDOPTS, which pytest reads first, can't start workers anyway.
    command += ["-n", str(workers), "--dist", "loadscope"] if workers > 1 else ["-n", "0"]
    return [*command, *paths]


def _test(suite_name: str, paths: Sequence[str], workers: int) -> int:
    suite = SUITES[suite_name]
    folder = build_environment(suite, test=True)
    environ = _scrubbed_environment()
    environ[SUITE_VARIABLE] = suite.name
    if suite.manifest is None:
        environ[BARE_VARIABLE] = str(build_environment(suite, test=False))
    command = pytest_command(folder / "bin" / "python", paths or [suite.tests], workers)
    done = subprocess.run(  # noqa: S603 - the environment's own python
        command, cwd=REPO_ROOT, env=environ, timeout=TEST_TIMEOUT_S, check=False
    )
    return done.returncode


def _scrubbed_environment() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if name not in _SCRUBBED}


def _conformance(suite_name: str) -> int:
    """The kit's per-manifest runner inside the provider's environment, built from its manifest's lock: that
    interpreter runs the kit and starts the provider, from the manifest and the kernel's
    ``conformance-inputs.json``. The kit comes from the environment's benchhand-provider, the runner from the checkout."""
    suite = SUITES[suite_name]
    manifest = suite.manifest_path(KERNEL_ROOT)
    if manifest is None:
        raise LockError(f"the {suite.name} suite has no provider")
    folder = build_environment(suite, test=False)
    environ = {**_scrubbed_environment(), "PYTHONPATH": str(CONFORMANCE_TOOL)}
    cases = [argument for case in CASES for argument in ("--case", case)]
    inputs = CONFORMANCE_FOLDER / suite.name / "conformance-inputs.json"
    command = [
        str(folder / "bin" / "python"),
        "-m",
        "provider_conformance",
        "--manifest",
        str(manifest),
        "--inputs",
        str(inputs),
        *cases,
    ]
    done = subprocess.run(  # noqa: S603 - the environment's own python
        command, cwd=REPO_ROOT, env=environ, timeout=CONFORMANCE_TIMEOUT_S, check=False
    )
    return done.returncode


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        if arguments.command == "lock":
            return _lock(arguments.check, arguments.frozen, arguments.root)
        if arguments.command == "env":
            print(build_environment(SUITES[arguments.suite], test=False))
            return 0
        if arguments.command == "conformance":
            return _conformance(arguments.suite)
        return _test(arguments.suite, arguments.paths, arguments.workers)
    except (LockError, EnvironmentBuildFailure) as failure:
        print(f"kernel-env: {failure}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
