# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fuzz targets of the release eval (spec 017). This conftest registers the ``ci``, ``nightly`` and ``round``
hypothesis profiles and loads the one ``HYPOTHESIS_PROFILE`` names, ``ci`` by default. Each target counts its
cells' budgets with the session's ``fuzz_budget`` (FR-028). With ``BENCHHAND_EVAL_INSTALLED=1`` the installed-build
guard clears ``PYTHONPATH`` and ``VIRTUAL_ENV`` and fails the session when a ``benchhand*`` module loads from
outside the candidate environment's ``site-packages`` (FR-002, research R3). The fields O6 drops are read once at
start-up (research R6).

It also gives the targets their round folder, the run's seed, the debug-entry worker and the seeded fixture
project: the reference lamp-arm record converted to the current layout, as the record tests convert it, in a git
repository with one commit, which ``recheck.verify`` reads. F8 gets a stampable seed, the record tests' sealed
project, and F9 and F10 the place of their job-service hosts, with ``jobs-start`` on. A tool schema that ``hypothesis-jsonschema`` can't
resolve gets ``fallback_strategy``, built from the same schema (research R1)."""

from __future__ import annotations

import importlib.util
import os
import secrets
import shutil
import sys
from collections import defaultdict
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from benchhand.flags import FLAGS_FILE
from benchhand_core.storage.hashing import snapshot
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.staging import BuildWriter
from hypothesis import settings
from hypothesis import strategies as st
from release_eval.budget import BudgetCounter, load_profile, register_profiles
from release_eval.fuzz import MEMORY_CAP_BYTES, DebugWorker, Halt, named_round_dir, schema_examples
from release_eval.guard import installed_run_failure
from release_eval.job_fuzz import HostPlace, flags_with_jobs_start
from release_eval.oracles import volatile_fields
from release_eval.paths import RULES_FOLDER
from release_eval.runner import ChildLimits, Lane, Placement, build_celcheck, child_environment
from release_eval.tree_states import git

register_profiles(settings)
PROFILE = load_profile(settings, os.environ)

VOLATILE_FIELDS = volatile_fields()
CHECKOUT = Path(__file__).resolve().parents[2]
LAMP_ARM_HW = CHECKOUT / "reference" / "examples" / "lamp-arm" / "hw"
CORE_TESTS = CHECKOUT / "packages" / "benchhand-core" / "tests"
RECORD_SUPPORT = CORE_TESTS / "record_support.py"
GIT_IDENTITY = ("-c", "user.name=benchhand-eval", "-c", "user.email=eval@benchhand.invalid")


def pytest_configure(config: pytest.Config) -> None:
    failure = installed_run_failure(os.environ)
    if failure is not None:
        raise pytest.UsageError(failure)


@pytest.fixture(scope="session", autouse=True)
def serial_run(request: pytest.FixtureRequest) -> None:
    """The fuzz targets run serially, so the corpus replay item runs before any generation (lead ruling on
    bhn-ma9cz): in a pytest-xdist worker session every fuzz item fails at once. The session itself is asked, not
    the environment, which a child pytest inherits from its worker."""
    if hasattr(request.config, "workerinput"):
        pytest.fail("the fuzz targets run serially: run them with -p no:xdist, as `task test-fuzz` does")


@pytest.fixture(scope="session")
def fuzz_budget() -> BudgetCounter:
    """The budget counter of this run: one independent cell per tool, path parameter or matrix cell."""
    return BudgetCounter()


@pytest.fixture(scope="session")
def target_halts() -> dict[str, Halt]:
    """Each target's one stop switch for the whole session, its replay and its generation alike: a sentinel change
    in either stops the target, and only that target."""
    return defaultdict(Halt)


@pytest.fixture(scope="session")
def o6_volatile_fields() -> dict[str, frozenset[str]]:
    """The result locations O6 drops per tool, as JSON pointers, read once at start-up: a pointer missing from
    the published schemas fails the session (research R6)."""
    return VOLATILE_FIELDS


@pytest.fixture(scope="session")
def fuzz_seed() -> int:
    """The run's seed, which each reproducer records: fixed under ``ci``, random under ``nightly`` and
    ``round``."""
    return 0 if PROFILE == "ci" else secrets.randbits(32)


@pytest.fixture(scope="session")
def round_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The round's scratch folder that the runner names, refused before it is made when it overlaps the committed
    corpus, else one of this session (FR-005, FR-030)."""
    return named_round_dir(os.environ) or tmp_path_factory.mktemp("round")


def fallback_strategy(schema: Mapping[str, Any]) -> st.SearchStrategy[Any] | None:
    """The strategy of a tool schema ``hypothesis-jsonschema`` can't resolve: the schema's own examples (research
    R1)."""
    return schema_examples(schema)


def _core_support(name: str) -> Any:
    """A test-support module of the record tests, loaded from the checkout by its path. The folder goes on the import
    path, because a support module imports its siblings (``repo_support``) by name."""
    if str(CORE_TESTS) not in sys.path:
        sys.path.insert(0, str(CORE_TESTS))
    path = CORE_TESTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"{path} can't be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _convert(source_hw: Path, root: Path) -> None:
    _core_support("record_support").convert(source_hw, root)


@pytest.fixture(scope="session")
def seed_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The legal seeded fixture project of every F1 tool and F2 record kind: the lamp-arm record under
    ``design/``, committed in its own git repository, each git call bounded."""
    if not LAMP_ARM_HW.is_dir() or not RECORD_SUPPORT.is_file() or shutil.which("git") is None:
        pytest.fail("the seeded project needs the checkout's reference lamp-arm record and git")
    root = tmp_path_factory.mktemp("seed") / "lamp-arm"
    root.mkdir()
    _convert(LAMP_ARM_HW, root)
    for argv in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "seed"]):
        git(root, *argv)
    return root


@pytest.fixture(scope="session")
def paths_seed(tmp_path_factory: pytest.TempPathFactory, seed_project: Path) -> Path:
    """F5's seed: the seeded project with the folder of a project's own rule lists, which ``rules.compile`` takes
    as a root."""
    root = tmp_path_factory.mktemp("f05-seed") / "lamp-arm"
    shutil.copytree(seed_project, root, symlinks=True)
    (root / RULES_FOLDER).mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture(scope="session")
def scratch_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The scratch root every child of this session runs in."""
    return tmp_path_factory.mktemp("scratch").resolve()


@pytest.fixture(scope="session")
def lane() -> Lane:
    return Lane()


@pytest.fixture(scope="session")
def debug_worker(lane: Lane, scratch_root: Path) -> Iterator[DebugWorker]:
    """The debug-entry worker of this session, with a user configuration folder of its own in scratch."""
    user_config = scratch_root / "user-config"
    user_config.mkdir(exist_ok=True)
    worker = DebugWorker(
        lane, Placement(scratch_root, scratch_root), ChildLimits(MEMORY_CAP_BYTES), user_config
    )
    yield worker
    worker.close()


CELCHECK_VARIABLE = "BENCHHAND_CELCHECK"


@pytest.fixture(scope="session")
def celcheck(tmp_path_factory: pytest.TempPathFactory) -> Path | None:
    """The compile tool, built once from tools/celcheck/ into a folder of the session, which ``rules.compile``
    needs to reach its intended result. None locally without ``go``; in CI a missing ``go`` fails, so F5's valid
    seed can't drop out unseen."""
    if shutil.which("go") is None:
        if os.environ.get("CI"):
            pytest.fail("go not installed: F5's valid seed needs the compile tool, and CI installs go")
        return None
    out = tmp_path_factory.mktemp("celcheck") / "benchhand-celcheck"
    build_celcheck(CHECKOUT / "tools" / "celcheck", out)
    return out


@pytest.fixture(scope="session")
def paths_worker(lane: Lane, scratch_root: Path, celcheck: Path | None) -> Iterator[DebugWorker]:
    """F5's debug-entry worker: the session's worker's bounds and user configuration, with the compile tool selected
    when one was built, so a path-taking tool's valid path reaches its intended result."""
    user_config = scratch_root / "paths-user-config"
    user_config.mkdir(exist_ok=True)
    environment = child_environment()
    if celcheck is not None:
        environment[CELCHECK_VARIABLE] = str(celcheck)
    placement = Placement(scratch_root, scratch_root, environment)
    worker = DebugWorker(lane, placement, ChildLimits(MEMORY_CAP_BYTES), user_config)
    yield worker
    worker.close()


@pytest.fixture(scope="session")
def job_place(lane: Lane, scratch_root: Path) -> HostPlace:
    """Where every job-service host of F9 and F10 runs, with ``jobs-start`` turned on in a scratch copy of the
    shipped flags (research R11)."""
    folder = scratch_root / "job-flags"
    folder.mkdir(exist_ok=True)
    return HostPlace(lane, Placement(scratch_root, scratch_root), flags_with_jobs_start(FLAGS_FILE, folder))


@pytest.fixture(scope="session")
def stampable_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """F8's seed of ``recheck.stamp``: the record tests' sealed project, the template record staged at intent with
    v1 built and its gate decision approved, which the stamp stamps."""
    if not CORE_TESTS.is_dir() or shutil.which("git") is None:
        pytest.fail(f"the stampable seed needs the checkout's {CORE_TESTS} and git")
    recheck_support = _core_support("recheck_support")
    template = _core_support("record_support").convert(
        recheck_support.TEMPLATE_HW, tmp_path_factory.mktemp("f08-template")
    )
    return recheck_support.make_sealed_project(tmp_path_factory.mktemp("f08-seed"), template)


SEALABLE_STAGE = "layout"
"""The stage the sealable seed records: a seal is allowed from ``layout`` (spec 001, FR-043)."""
SEALABLE_JOB = "job-f08-seal"


@pytest.fixture(scope="session")
def sealable_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """F8's seed of ``version.seal``: the template record at stage ``layout``, outside git, with one completed staged
    build of that record, so a seal that the stage check lets run finds an eligible build and publishes ``v1``."""
    if not CORE_TESTS.is_dir():
        pytest.fail(f"the sealable seed needs the checkout's {CORE_TESTS}")
    recheck_support = _core_support("recheck_support")
    root = tmp_path_factory.mktemp("f08-seal-seed") / "sealable"
    root.mkdir()
    _core_support("record_support").convert(recheck_support.TEMPLATE_HW, root)
    recheck_support.set_stage(root, SEALABLE_STAGE)
    layout = ProjectLayout(root.resolve())
    writer = BuildWriter.start(layout, SEALABLE_JOB)
    writer.write_output("metrics/report.json", b'{"mass_g": 41}')
    writer.complete(snapshot(layout.root), {})
    return root


@pytest.fixture(scope="session")
def debug_view(debug_worker: DebugWorker, seed_project: Path) -> list[str]:
    """The tool names the chain offers on surface ``debug`` for the seeded project."""
    offered = debug_worker.offered(seed_project, 60.0)
    assert offered is not None, "the debug-entry worker listed no tools"
    return offered
