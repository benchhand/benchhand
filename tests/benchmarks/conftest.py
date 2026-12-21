# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CodSpeed benchmarks (docs/testing.md, "CodSpeed benchmarks"): small fixed inputs on the public APIs of the
packages, measured by `pytest-codspeed`. A benchmark measures and never asserts a time.

The folder is collected only when CodSpeed asks for it, so the normal run, its coverage and its timeouts see the
same tests as before: `uv run pytest tests/benchmarks --ignore=tests/benchmarks/walltime --codspeed` runs the
simulation set, `uv run pytest tests/benchmarks/walltime --codspeed` the wall-time set. Setup stays in fixtures,
outside the measured call."""

from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
BENCHMARKS = Path(__file__).resolve().parent
LAMP_ARM_HW = REPOSITORY / "reference" / "examples" / "lamp-arm" / "hw"

# `record_support` is the test helper of benchhand-core that converts the reference record to the current record
# version; the package's own tests find it through pytest's rootdir, so this folder adds it by hand.
sys.path.insert(0, str(REPOSITORY / "packages" / "benchhand-core" / "tests"))

from bench_support import grow_parts  # noqa: E402
from record_support import convert  # noqa: E402  # pyright: ignore[reportMissingImports]  (path added above)

SIMULATION_TIMEOUT_SECONDS = 1200
# CI sets CODSPEED_BENCH_ARCH to x64 or arm64; a local run maps the machine name to the same two ids.
ARCH = os.environ.get("CODSPEED_BENCH_ARCH") or {
    "x86_64": "x64",
    "amd64": "x64",
    "aarch64": "arm64",
    "arm64": "arm64",
}.get(platform.machine().lower(), platform.machine())


def _codspeed_asked(config: pytest.Config) -> bool:
    return bool(config.getoption("--codspeed", False)) or os.environ.get("CODSPEED_ENV") is not None


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """Collect nothing under tests/benchmarks unless CodSpeed runs it."""
    if collection_path.name.startswith("test_") and not _codspeed_asked(config):
        return True
    return None


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Give each benchmark a long timeout when CodSpeed runs: its simulation runs the interpreter under valgrind,
    which is far slower than the default 120 s allows for a benchmark's fixtures and its measured call together.
    Tests outside this folder keep the default limit."""
    if not _codspeed_asked(config):
        return
    for item in items:
        if BENCHMARKS in Path(item.path).parents:
            item.add_marker(pytest.mark.timeout(SIMULATION_TIMEOUT_SECONDS))


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    """Name each benchmark with the architecture that ran it: CodSpeed flags one benchmark that runs on both
    architectures of the matrix (docs/codspeed.md of ci-workflows, "Duplicate benchmarks")."""
    if "bench_arch" in metafunc.fixturenames:
        metafunc.parametrize("bench_arch", [ARCH], ids=[ARCH])


@pytest.fixture(autouse=True)
def private_user_state(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the platform's user state folder in a folder of the benchmark's own, apart from its project."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local" / "state"))


@pytest.fixture(scope="session")
def lamp_arm_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The reference lamp-arm record converted to the current record version, once per session: a `design/` folder."""
    return convert(LAMP_ARM_HW, tmp_path_factory.mktemp("lamp-arm-template"))


@pytest.fixture
def lamp_arm(tmp_path: Path, lamp_arm_template: Path) -> Path:
    """A project root whose `design/` is a copy of the converted lamp-arm record."""
    root = tmp_path / "lamp-arm"
    shutil.copytree(lamp_arm_template, root / lamp_arm_template.name)
    return root


@pytest.fixture
def lamp_arm_50_parts(lamp_arm: Path) -> Path:
    """The lamp-arm project grown to 50 parts, the size the plan's budgets name."""
    grow_parts(lamp_arm, 50)
    return lamp_arm
