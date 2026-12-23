# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand's shipped rule list, ``fidelity``, through its shipped bundle (spec 002, FR-021, FR-032, FR-033,
FR-034; SC-004, SC-007; design-v8.7 section 14, M2.14). The list is ``flow/data/fidelity.cel.toml``: it maps a stage
to the form-check fidelity F0 to F3 and reads only ``stage`` and ``stage_order``. ``rigor``, ``dispatch`` and
``checks-by-iteration`` retired with the gate machinery they served (design-v8.7 section 5), and so did their cases.

Every case loads the list from ``flow/data/`` by its bundle, as the host does for benchhand's own lists, and
evaluates it on the typed environment of its scope: no list is read as source, and no variable is ``dyn``."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.cel.bundle_schema import CompileReason, RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost
from benchhand_core.cel import compile as celcompile
from benchhand_core.cel.bundle import LoadedBundle, Origin, RuleListSource
from benchhand_core.cel.rule_lists import RuleListResult, evaluate_rule_list, load_rule_lists

from .test_rule_lists import celcheck as celcheck  # noqa: F401 - the fixture

REPO_ROOT = Path(__file__).resolve().parents[4]
DATA = REPO_ROOT / "packages" / "benchhand-core" / "src" / "benchhand_core" / "flow" / "data"
STEMS = {RuleListKind.fidelity: "fidelity"}
SCOPES = {ScopeSlot(kind.value): f"rule_list.{kind.value}" for kind in STEMS}
LIST = "fidelity.cel.toml"
STAGES = (
    "ground",
    "intent",
    "specify",
    "concept",
    "layout",
    "parts",
    "detail",
    "bom",
    "analysis",
    "critique",
    "reconcile",
    "design_freeze",
    "release",
)
STAGE_ORDER = {"entries": {name: index for index, name in enumerate(STAGES)}}


def _source(origin: Origin = Origin.benchhand, root: Path = DATA) -> RuleListSource:
    return RuleListSource(origin, RuleListKind.fidelity, LIST, root)


@pytest.fixture(scope="module")
def host() -> CelHost:
    return CelHost(SCOPES)


@pytest.fixture(scope="module")
def lists(host: CelHost) -> dict[RuleListKind, LoadedBundle]:
    """The list, loaded from the bundle beside it. No compiler is given: a bundle that isn't valid refuses the
    load, and nothing compiles a benchhand list at load."""
    report = load_rule_lists(host, [_source()])
    assert report.findings == ()
    return {loaded.source.kind: loaded for loaded in report.lists}


def _run(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle], kind: RuleListKind, activation: dict[str, Any]
) -> RuleListResult:
    return evaluate_rule_list(host, lists[kind], activation)


def _list() -> dict[str, Any]:
    """The shipped list's source, parsed."""
    return tomllib.loads((DATA / LIST).read_text(encoding="utf-8"))


# --- loading ----------------------------------------------------------------------------------------------------


def test_the_shipped_list_loads_from_its_bundle(host: CelHost) -> None:
    report = load_rule_lists(host, [_source()])
    assert report.findings == ()
    assert [loaded.source.kind for loaded in report.lists] == list(STEMS)
    assert report.compiles == ()
    assert report.written == ()


def test_rules_compile_compiles_the_shipped_list_and_the_host_judges_its_bundle_valid(
    tmp_path: Path,
    host: CelHost,
    celcheck: Path,
    monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    monkeypatch.setenv(celcompile.ENVIRONMENT_VARIABLE, str(celcheck))
    root = tmp_path / "provider"
    root.mkdir()
    shutil.copy(DATA / LIST, root / LIST)
    source = _source(Origin.provider, root)
    compiled = celcompile.compile_rule_list(source, (root / LIST).read_bytes(), CompileReason.requested)

    assert (compiled.file, compiled.bundle) == (LIST, "fidelity.celbundle.json")
    report = load_rule_lists(
        host, [RuleListSource(Origin.provider, RuleListKind.fidelity, LIST, root, "acme")]
    )
    assert report.findings == ()
    assert (root / "fidelity.celbundle.json").read_bytes() == (DATA / "fidelity.celbundle.json").read_bytes()


# --- fidelity ---------------------------------------------------------------------------------------------------

# For each of the 13 stages, the fidelity the prototype's fidelity.celpolicy bundle gave at 412b5d9 (flow.md,
# "Inner loop": F1 at layout, F2 at parts, F3 from detail on, and F0 before).
TODAYS_FIDELITY = {
    "ground": "F0",
    "intent": "F0",
    "specify": "F0",
    "concept": "F0",
    "layout": "F1",
    "parts": "F2",
    "detail": "F3",
    "bom": "F3",
    "analysis": "F3",
    "critique": "F3",
    "reconcile": "F3",
    "design_freeze": "F3",
    "release": "F3",
}


def test_the_list_names_each_of_the_13_stages_of_the_shipped_flow() -> None:
    shipped = tomllib.loads((DATA / "flow.toml").read_text(encoding="utf-8"))
    assert [stage["id"] for stage in shipped["stages"]] == list(TODAYS_FIDELITY)


@pytest.mark.parametrize(("stage", "fidelity"), list(TODAYS_FIDELITY.items()))
def test_the_fidelity_list_gives_each_stage_the_fidelity_the_celpolicy_bundle_gave(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle], stage: str, fidelity: str
) -> None:
    activation = {"stage": stage, "stage_order": STAGE_ORDER}
    assert _run(host, lists, RuleListKind.fidelity, activation).value == fidelity


# --- the final default of each kind (FR-032) --------------------------------------------------------------------


def test_the_list_ends_with_the_default_its_kind_gives() -> None:
    *_, last = _list()["rule"]["match"]
    assert "condition" not in last
    assert last["output"] == '"F0"'


def test_an_activation_no_choice_names_gives_the_final_default(
    host: CelHost, lists: dict[RuleListKind, LoadedBundle]
) -> None:
    activation = {"stage": "ground", "stage_order": STAGE_ORDER}
    assert _run(host, lists, RuleListKind.fidelity, activation).value == "F0"


# --- stale bundles (FR-021, SC-007) -----------------------------------------------------------------------------


def _need_task_and_go() -> None:
    if shutil.which("task") and shutil.which("go"):
        return
    message = "task and go are needed to run `task cel-bundles-check`: run `mise install`"
    if os.environ.get("CI"):
        pytest.fail(message)
    pytest.skip(message)


def _go_caches() -> dict[str, str]:
    """Go's module and build caches as the real home has them. The package's conftest points HOME at a temporary
    folder, and `go` would find no module there; read at import, before that."""
    if not shutil.which("go"):
        return {}
    ran = subprocess.run(  # noqa: S603
        ["go", "env", "GOMODCACHE", "GOCACHE"],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    modcache, _, gocache = ran.stdout.strip().partition("\n")
    return {"GOMODCACHE": modcache, "GOCACHE": gocache} if ran.returncode == 0 and gocache else {}


GO_CACHES = _go_caches()


def _task(name: str, folder: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["task", name, "--", str(folder)],  # noqa: S607
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        env={**os.environ, **GO_CACHES},
    )


def _check_bundles(folder: Path) -> subprocess.CompletedProcess[str]:
    return _task("cel-bundles-check", folder)


def _recompile(folder: Path) -> subprocess.CompletedProcess[str]:
    return _task("cel-bundles-recompile", folder)


@pytest.fixture(scope="module")
def pristine_bundles(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The shipped lists and bundles in a folder of the module, which both the bundle check and the recompile
    accept: that control runs once, and each test edits its own copy."""
    _need_task_and_go()
    folder = tmp_path_factory.mktemp("pristine")
    for stem in STEMS.values():
        for suffix in (".cel.toml", ".celbundle.json"):
            shutil.copy(DATA / f"{stem}{suffix}", folder / f"{stem}{suffix}")
    assert _check_bundles(folder).returncode == 0
    assert _recompile(folder).returncode == 0
    return folder


@pytest.fixture
def copied(pristine_bundles: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(pristine_bundles, tmp_path / "data"))


@pytest.mark.parametrize("stem", STEMS.values())
def test_editing_a_shipped_list_without_recompiling_fails_the_bundle_check(copied: Path, stem: str) -> None:
    path = copied / f"{stem}.cel.toml"
    path.write_text(path.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    ran = _check_bundles(copied)
    assert ran.returncode != 0
    assert f"stale bundle: {copied / (stem + '.celbundle.json')}" in ran.stderr
    others = [other for other in STEMS.values() if other != stem]
    assert not any(f"stale bundle: {copied / (other + '.celbundle.json')}" in ran.stderr for other in others)


@pytest.mark.parametrize("stem", STEMS.values())
def test_a_bundle_that_differs_from_a_fresh_compile_fails_the_recompile_check(
    copied: Path, stem: str
) -> None:
    # FR-021, FR-041: CI compiles each list with the pinned tool and requires the committed bundle to match byte for
    # byte. A bundle `verify` would still accept (same content, other bytes) differs from the compile.
    bundle = copied / f"{stem}.celbundle.json"
    bundle.write_bytes(bundle.read_bytes() + b"\n")
    ran = _recompile(copied)
    assert ran.returncode != 0
    assert f"bundle differs from a fresh compile: {bundle}" in ran.stderr
    others = [other for other in STEMS.values() if other != stem]
    assert not any(f"fresh compile: {copied / (other + '.celbundle.json')}" in ran.stderr for other in others)
    assert (copied / f"{stem}.cel.toml").read_bytes() == (DATA / f"{stem}.cel.toml").read_bytes()


def test_ci_runs_the_recompile_check() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "run: task cel-bundles-recompile" in workflow
    assert "run: task cel-bundles-check" in workflow


def test_task_check_runs_the_bundle_check() -> None:
    taskfile = yaml.safe_load((REPO_ROOT / "Taskfile.yml").read_text(encoding="utf-8"))
    script = taskfile["tasks"]["check"]["cmds"][0]
    found = re.search(r'^\s*checks="([^"]+)"$', script, flags=re.MULTILINE)
    assert found is not None
    assert "cel-bundles-check" in found[1].split()
