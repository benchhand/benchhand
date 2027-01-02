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
repository with one commit. F8 gets a stampable seed, the record tests' sealed
project, and F9 and F10 the place of their job-service hosts, with ``jobs-start`` on. A tool schema that ``hypothesis-jsonschema`` can't
resolve gets ``fallback_strategy``, built from the same schema (research R1); one it filters too much on gets a
strategy built by construction, as ``write_exploration_arguments`` is."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
from benchhand.flags import FLAGS_FILE
from hypothesis import settings
from hypothesis import strategies as st
from release_eval.budget import BudgetCounter, load_profile, register_profiles, run_seed
from release_eval.fuzz import MEMORY_CAP_BYTES, DebugWorker, Halt, named_round_dir, schema_examples
from release_eval.guard import installed_run_failure
from release_eval.job_fuzz import HostPlace, flags_with_jobs_start
from release_eval.oracles import volatile_fields
from release_eval.paths import RULES_FOLDER
from release_eval.results import bound_document
from release_eval.runner import ChildLimits, Lane, Placement, build_celcheck, child_environment
from release_eval.tree_states import git

register_profiles(settings)
PROFILE = load_profile(settings, os.environ)

VOLATILE_FIELDS = volatile_fields()
CHECKOUT = Path(__file__).resolve().parents[2]
LAMP_ARM_HW = CHECKOUT / "reference" / "examples" / "lamp-arm" / "hw"
CORE_TESTS = CHECKOUT / "packages" / "benchhand-core" / "tests"
RECORD_SUPPORT = CORE_TESTS / "record_support.py"
V8_FIXTURE = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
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
def fuzz_budget() -> Iterator[BudgetCounter]:
    """The budget counter of this run: one independent cell per tool, path parameter or matrix cell. When the round
    names its folder, the session's end writes each cell's line to ``budget.json`` there, with the manifest's digest,
    which the round report reads for FR-043 item 5."""
    counter = BudgetCounter(fixed=PROFILE == "heavy")
    yield counter
    folder = named_round_dir(os.environ)
    if folder is not None:
        (folder / "budget.json").write_text(
            bound_document(os.environ, {"cells": counter.report()}), encoding="utf-8"
        )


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
    """The run's seed, which each reproducer records: fixed under ``ci``; under ``heavy``, ``nightly`` and ``round``
    the one ``BENCHHAND_FUZZ_SEED`` names, else random."""
    return run_seed(PROFILE, os.environ)


@pytest.fixture(scope="session")
def round_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The round's scratch folder that the runner names, refused before it is made when it overlaps the committed
    corpus, else one of this session (FR-005, FR-030)."""
    return named_round_dir(os.environ) or tmp_path_factory.mktemp("round")


def fallback_strategy(schema: Mapping[str, Any]) -> st.SearchStrategy[Any] | None:
    """The strategy of a tool schema ``hypothesis-jsonschema`` can't resolve: the schema's own examples (research
    R1)."""
    return schema_examples(schema)


_LOWER = "abcdefghijklmnopqrstuvwxyz"
_NAME_TAIL = _LOWER + "0123456789_-"


def _text(max_size: int) -> st.SearchStrategy[str]:
    """Text the schema's non-blank pattern accepts, by construction: a letter first, then letters, digits,
    punctuation, symbols and spaces. The tail has no newline, so one text fits a one-line member too."""
    tail = st.text(
        alphabet=st.one_of(st.characters(categories=("L", "N", "P", "S")), st.just(" ")),
        max_size=max_size - 1,
    )
    return st.builds(lambda head, rest: head + rest, st.sampled_from(_LOWER), tail)


def _entity_id() -> st.SearchStrategy[str]:
    return st.builds(
        lambda head, rest: head + rest, st.sampled_from(_LOWER), st.text(alphabet=_NAME_TAIL, max_size=20)
    )


def _numbered(prefix: str) -> st.SearchStrategy[str]:
    return st.integers(0, 999).map(lambda number: f"{prefix}-{number:03d}")


def _with_status_rules(
    optional: dict[str, st.SearchStrategy[Any]], statuses: list[str], reason: st.SearchStrategy[str]
) -> st.SearchStrategy[dict[str, Any]]:
    """A concept or a fate as the schema's status rules have it: dropped gives a reason, merged an ``into`` and a
    reason, and no other status an ``into``. Each rule is its own branch, so nothing is filtered out."""
    plain = [status for status in statuses if status not in ("dropped", "merged")]
    return st.one_of(
        st.fixed_dictionaries({"status": st.just("dropped"), "reason": reason}, optional=optional),
        st.fixed_dictionaries(
            {"status": st.just("merged"), "reason": reason, "into": _entity_id()}, optional=optional
        ),
        st.fixed_dictionaries({"status": st.sampled_from(plain)}, optional={**optional, "reason": reason}),
    )


def _concept() -> st.SearchStrategy[dict[str, Any]]:
    sketch = st.builds(
        lambda name, extension: f"sketches/{name}.{extension}",
        st.text(alphabet=_LOWER + "0123456789", min_size=1, max_size=12),
        st.sampled_from(["png", "jpg", "jpeg", "webp"]),
    )
    scores = st.dictionaries(_entity_id(), st.integers(0, 10), max_size=12)
    optional = {
        "summary": _text(1000),
        "sketch": sketch,
        "from": st.lists(_entity_id(), unique=True, max_size=12),
        "scores": scores,
    }
    statuses = ["open", "carried", "dropped", "merged", "chosen"]
    return st.builds(
        lambda concept, ident, label: {"id": ident, "label": label, **concept},
        _with_status_rules(optional, statuses, _text(500)),
        _entity_id(),
        _text(60),
    )


def _fate() -> st.SearchStrategy[dict[str, Any]]:
    return st.builds(
        lambda fate, ident: {"id": ident, **fate},
        _with_status_rules({}, ["carried", "dropped", "merged", "chosen"], _text(500)),
        _entity_id(),
    )


def _criterion() -> st.SearchStrategy[dict[str, Any]]:
    return st.fixed_dictionaries(
        {"id": _entity_id(), "label": _text(120), "weight": st.integers(1, 100)},
        optional={"requirement": _numbered("REQ")},
    )


def _round() -> st.SearchStrategy[dict[str, Any]]:
    return st.fixed_dictionaries(
        {"title": _text(120), "concepts": st.lists(_concept(), min_size=1, max_size=12)},
        optional={
            "stage": _entity_id(),
            "decision": _numbered("DR"),
            "summary": _text(2000),
            "criteria": st.lists(_criterion(), max_size=12),
        },
    )


def _sketch() -> st.SearchStrategy[dict[str, Any]]:
    segment = st.text(alphabet=_NAME_TAIL, min_size=1, max_size=12)
    path = st.lists(segment, min_size=1, max_size=4).map("/".join)
    return st.fixed_dictionaries({"concept": _entity_id(), "from": path})


def write_exploration_arguments() -> st.SearchStrategy[dict[str, Any]]:
    """The valid arguments of ``record.write_exploration``, built by construction, one branch per action. The
    schema's ``allOf`` of ``if``/``then`` rules, which each action's member set hangs on, makes
    ``hypothesis-jsonschema`` draw a whole call and keep it only if the rules hold, and the health check
    ``filter_too_much`` fails the cell. Each branch here gives the members its action needs and takes only those
    it takes."""
    op_id = st.from_regex(r"[0-7][0-9A-HJKMNP-TV-Z]{25}", fullmatch=True)
    exploration = _numbered("EX")
    sketches = st.lists(_sketch(), max_size=12)
    create = st.fixed_dictionaries(
        {"op_id": op_id, "action": st.just("create"), "title": _text(120)},
        optional={"question": _text(1000), "scale": st.integers(2, 10)},
    )
    add_round = st.fixed_dictionaries(
        {"op_id": op_id, "action": st.just("add_round"), "exploration": exploration, "round": _round()},
        optional={"fates": st.lists(_fate(), max_size=12), "sketches": sketches},
    )
    update_round = st.fixed_dictionaries(
        {
            "op_id": op_id,
            "action": st.just("update_round"),
            "exploration": exploration,
            "round": _round(),
            "number": st.integers(1, 99),
            "sha256": st.from_regex(r"[0-9a-f]{64}", fullmatch=True),
        },
        optional={"sketches": sketches},
    )
    return st.one_of(create, add_round, update_round)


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
    """The legal seeded fixture project of every F2 record kind and of F9 and F10: the lamp-arm record under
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
def paths_seed(tmp_path_factory: pytest.TempPathFactory, v8_seed_project: Path) -> Path:
    """F5's seed: the v8 seed with the folder of a project's own rule lists, which ``rules.compile`` takes as a
    root."""
    root = tmp_path_factory.mktemp("f05-seed") / "lamp-fdm"
    shutil.copytree(v8_seed_project, root, symlinks=True)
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
    """F5's debug-entry worker, on ``benchhand mcp``'s edge over a v8 project as ``v8_worker`` is: the session's
    worker's bounds and a user configuration of its own, with the compile tool selected when one was built, so a
    path-taking tool's valid path reaches its intended result."""
    user_config = scratch_root / "paths-user-config"
    user_config.mkdir(exist_ok=True)
    environment = child_environment()
    if celcheck is not None:
        environment[CELCHECK_VARIABLE] = str(celcheck)
    placement = Placement(scratch_root, scratch_root, environment)
    worker = DebugWorker(lane, placement, ChildLimits(MEMORY_CAP_BYTES), user_config, v8=True)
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
    """The prototype's layout for F8's CLI-edge refusal: the record tests' sealed project, the template record staged
    at intent with v1 built and its gate decision accepted as a v8 decision, which ``recheck.stamp`` stamped until the
    tool went (M5.7b). It holds ``design/``, so the CLI's edge refuses it before any call."""
    if not CORE_TESTS.is_dir() or shutil.which("git") is None:
        pytest.fail(f"the stampable seed needs the checkout's {CORE_TESTS} and git")
    recheck_support = _core_support("recheck_support")
    template = _core_support("record_support").convert(
        recheck_support.TEMPLATE_HW, tmp_path_factory.mktemp("f08-template")
    )
    return recheck_support.make_sealed_project(tmp_path_factory.mktemp("f08-seed"), template)


@pytest.fixture(scope="session")
def project_seed(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A project folder holding the first valid file of every kind, planted once and copied for each cell."""
    from project_fuzz_support import (
        plant,
    )  # not at import: the guard's copy of this file has no helpers beside it

    root = tmp_path_factory.mktemp("f02-seed") / "project"
    plant(root)
    return root


@pytest.fixture(scope="session")
def project_load_worker(lane: Lane, scratch_root: Path) -> Iterator[Any]:
    """F2 and F3's load worker (``project_loads.py``) on the session's lane, under the debug-entry worker's bounds."""
    from project_loads import (
        LOAD_OUTPUT_BOUND_BYTES,
        ProjectLoadWorker,  # not at import: the guard's copy of this file has no helpers beside it
    )

    limits = ChildLimits(MEMORY_CAP_BYTES, output_bound_bytes=LOAD_OUTPUT_BOUND_BYTES)
    worker = ProjectLoadWorker(lane, Placement(scratch_root, scratch_root), limits)
    yield worker
    worker.close()


@pytest.fixture(scope="session")
def v8_worker(lane: Lane, scratch_root: Path) -> Iterator[DebugWorker]:
    """The debug-entry worker on ``benchhand mcp``'s edge over a v8 project, with a user configuration folder of its
    own, whose machine library is empty: F6, F7 and F8's v8 cells."""
    user_config = scratch_root / "v8-user-config"
    user_config.mkdir(exist_ok=True)
    worker = DebugWorker(
        lane, Placement(scratch_root, scratch_root), ChildLimits(MEMORY_CAP_BYTES), user_config, v8=True
    )
    yield worker
    worker.close()


INIT_UNCONFIRMED = "project.init_unconfirmed"


def confirmed_init(
    call_envelope: Callable[[Path, str, str, float], tuple[Any, dict[str, Any] | None]], root: Path
) -> dict[str, Any] | None:
    """``project.open`` with ``init`` on ``root`` through a server's edge, as an agent whose user said yes makes it:
    the first call is refused with ``project.init_unconfirmed``, which is checked here, and the call its next action
    names carries the confirmation. The second call's envelope comes back, or the first's when it wasn't that
    refusal, so the caller's own check reports it (bead bhn-4qttp)."""
    _, refused = call_envelope(root, "project.open", '{"init": true}', 60.0)
    if refused is None or [finding["code"] for finding in refused.get("findings", [])] != [INIT_UNCONFIRMED]:
        return refused
    [action] = refused["next_actions"]
    assert (action["tool"], action["needs_user"]) == ("project.open", True), action
    _, envelope = call_envelope(root, "project.open", json.dumps(action["arguments"]), 60.0)
    return envelope


@pytest.fixture(scope="session")
def v8_seed_project(tmp_path_factory: pytest.TempPathFactory, v8_worker: DebugWorker) -> Path:
    """The v8 seed of F6, F7 and F8: ``tests/fixtures/lamp-fdm`` in a repository of its own, opened with ``init``
    (its ``benchhand.toml`` names no project id before) and committed, ``.benchhand/`` left out, so a write tool
    reaches its write, a reader its files and a git reader the repository. The open runs on a folder no cell uses,
    so no cell's edge was built before it."""
    if not V8_FIXTURE.is_dir() or shutil.which("git") is None:
        pytest.fail(f"the v8 seed needs the checkout's {V8_FIXTURE} and git")
    root = tmp_path_factory.mktemp("v8-seed") / "lamp-fdm"
    shutil.copytree(V8_FIXTURE, root)
    git(root, "init", "-q")
    (root / ".git" / "info" / "exclude").write_text(".benchhand/\n", encoding="utf-8")
    envelope = confirmed_init(v8_worker.call_envelope, root)
    if envelope is None or envelope.get("status") != "ok" or envelope.get("findings"):
        pytest.fail(f"the init of the v8 seed gave {envelope}")
    for argv in (["add", "-A"], ["commit", "-q", "-m", "seed"]):
        git(root, *argv)
    return root


@pytest.fixture(scope="session")
def debug_view(v8_worker: DebugWorker, v8_seed_project: Path) -> list[str]:
    """The tool names the chain offers on surface ``debug`` for the v8 seed, on ``benchhand mcp``'s edge."""
    offered = v8_worker.offered(v8_seed_project, 60.0)
    assert offered is not None, "the debug-entry worker listed no tools"
    return offered
