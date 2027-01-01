# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The setup planner (spec 009, B5): step sources, consent, step states and the plan digest (FR-032, FR-033,
FR-035, FR-036, FR-038, FR-067; security S2).

The sources here are doubles through the ``StepSource`` protocol: the Phase 3 sources are bead ``bhn-8cz7``'s, and
the real FreeCAD download source, over spec 015's step, is run by ``test_setup_freecad_download.py`` (bead
``bhn-unr7``). Each double's automatic step writes a marker file when it runs, so a test
that compares the folder before and after a call sees any step that ran."""

from __future__ import annotations

import dataclasses
import errno
import hashlib
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from api.wheel_support import FakeUv, lock_for
from benchhand_contracts.models.env.setup_schema import SetupResult, SetupStep
from benchhand_core.env.providers import ProviderEnvironmentSource, warm_provider
from benchhand_core.env.setup import (
    CONSENT_MISSING,
    FREECAD_DECLINED,
    FREECAD_DOWNLOAD_STEP,
    MAIN_LINE_STEP,
    PLAN_CHANGED,
    SOURCE_FAILED,
    STEP_FAILED,
    WITHOUT_FREECAD,
    SetupContext,
    SetupInput,
    SetupOutcome,
    SetupPlanner,
    StepDone,
    StepFailed,
    StepOutcome,
    StepSkipped,
    installed_sources,
    render_plan,
)
from benchhand_core.env.steps import (
    UV_STEP,
    UvSource,
)
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.providers.environments.store import environments_folder

from .provider_support import (
    FREECAD_WITH_FILES,
    SYSTEM,
    Session,
    manifest_text,
    select,
    selected,
    session,
    switch_link,
)
from .provider_support import UV as UV_ENVIRONMENT

FREECAD_URL = "https://github.com/FreeCAD/FreeCAD/releases/download/1.1.0/FreeCAD_1.1.0-Linux-x86_64.AppImage"
FREECAD_SHA = "9a1f3c5e7b9d1f3a5c7e9b1d3f5a7c9e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f1a"

CONSENT = {
    # A yes to the plan at the prompt, and a no to the separate FreeCAD question (FR-033).
    "prompt": {"consent": True, "download_freecad": False},
    # --yes agrees to the plan and to the download, in the same invocation as the planning call.
    "yes": {"consent": True, "download_freecad": True},
}


def step(identifier: str, **fields: Any) -> SetupStep:
    """A planned automatic step, with the fields given."""
    values = {
        "id": identifier,
        "title": f"Set up {identifier}",
        "reason": "It is missing.",
        "kind": "automatic",
        "needs_freecad": False,
        "state": "planned",
    }
    return SetupStep.model_validate(values | fields)


@dataclass
class Source:
    """A step source double: plans ``steps`` (or raises ``plan_error``), and runs a step by writing a marker under
    ``effects`` and returning its outcome in ``outcomes`` (or raising it), StepDone by default. ``runs`` names the
    steps it ran."""

    name: str
    steps: list[SetupStep]
    effects: Path
    outcomes: dict[str, StepOutcome | Exception] = field(default_factory=dict)
    plan_error: Exception | None = None
    runs: list[str] = field(default_factory=list)

    def plan(self, context: SetupContext) -> list[SetupStep]:
        if self.plan_error is not None:
            raise self.plan_error
        return [item.model_copy(deep=True) for item in self.steps]

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        self.runs.append(step.id)
        (self.effects / step.id).write_text("ran")
        outcome = self.outcomes.get(step.id, StepDone())
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


@dataclass
class Machine:
    home: Path
    root: Path
    effects: Path

    def source(self, name: str, *steps: SetupStep, **options: Any) -> Source:
        return Source(name, list(steps), self.effects, **options)

    def main_line(self, branch: str = "main") -> SetupStep:
        destination = self.root / "design" / "product.yaml"
        return step(MAIN_LINE_STEP, destination=display(self, destination), branch=branch)

    def freecad_download(self, url: str = FREECAD_URL, sha256: str = FREECAD_SHA) -> SetupStep:
        download = {"name": "FreeCAD 1.1", "url": url, "sha256": sha256, "size_bytes": 812646400}
        destination = display(self, self.home / ".local" / "share" / "benchhand" / "freecad")
        return step(FREECAD_DOWNLOAD_STEP, destination=destination, downloads=[download])


def display(machine: Machine, path: Path) -> str:
    return "~/" + path.resolve().relative_to(machine.home.resolve()).as_posix()


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    home = tmp_path / "home"
    root = home / "projects" / "lamp"
    effects = tmp_path / "effects"
    root.mkdir(parents=True)
    effects.mkdir()
    return Machine(home.resolve(), root, effects)


def snapshot(folder: Path) -> dict[str, bytes | None]:
    """Every file and folder under ``folder``, each file with its bytes."""
    return {
        item.relative_to(folder).as_posix(): item.read_bytes() if item.is_file() else None
        for item in sorted(folder.rglob("*"))
    }


def approve(planner: SetupPlanner, root: Path, reviewed: SetupOutcome, path: str) -> SetupOutcome:
    """Call 2 of research R8: apply what the user reviewed, with the consent ``path`` gives."""
    arguments = SetupInput(apply=True, plan_sha256=reviewed.result.plan_sha256, **CONSENT[path])
    return planner.call(root, arguments)


def states(outcome: SetupOutcome) -> dict[str, str]:
    return {item.id: item.state.value for item in outcome.result.steps}


# --- FR-032: the plan ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("planned", [False, True], ids=["no source", "nothing missing"])
def test_empty_plan_has_no_step(machine: Machine, planned: bool) -> None:
    sources = [machine.source("record.storage")] if planned else []
    planner = SetupPlanner(sources, machine.home)

    reviewed = planner.plan(machine.root)
    applied = approve(planner, machine.root, reviewed, "yes")

    assert reviewed.result.steps == []
    assert (reviewed.refusal, reviewed.findings) == (None, ())
    assert render_plan(reviewed) == "Nothing to set up for ~/projects/lamp.\n"
    assert (applied.refusal, applied.result.applied, applied.result.steps) == (None, False, [])


def test_without_apply_every_step_stays_planned(machine: Machine) -> None:
    source = machine.source("record.storage", machine.main_line(), step("record.managed_files"))
    before = snapshot(machine.home.parent)

    outcome = SetupPlanner([source], machine.home).call(machine.root, SetupInput(consent=True))

    assert states(outcome) == {MAIN_LINE_STEP: "planned", "record.managed_files": "planned"}
    assert (outcome.refusal, outcome.result.applied, source.runs) == (None, False, [])
    assert snapshot(machine.home.parent) == before


# --- FR-033: consent ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "arguments",
    [{"apply": True}, {"apply": True, "download_freecad": True}, {"download_freecad": True}],
    ids=["apply", "apply and download", "download"],
)
def test_without_consent_is_refused_and_changes_nothing(machine: Machine, arguments: dict[str, bool]) -> None:
    source = machine.source("freecad", machine.freecad_download(), step("freecad.addons", needs_freecad=True))
    planner = SetupPlanner([source], machine.home)
    reviewed = planner.plan(machine.root)
    before = snapshot(machine.home.parent)

    outcome = planner.call(machine.root, SetupInput(plan_sha256=reviewed.result.plan_sha256, **arguments))

    assert outcome.refusal == CONSENT_MISSING
    assert [finding.code for finding in outcome.findings] == [CONSENT_MISSING]
    assert "benchhand setup --yes" in (outcome.findings[0].action or "")
    assert outcome.result == reviewed.result
    assert source.runs == []
    assert snapshot(machine.home.parent) == before


# --- FR-035: steps that need FreeCAD --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "download", "download_state", "addons_reason"),
    [
        ("prompt", None, "skipped", "It needs FreeCAD, and the download was declined."),
        (
            "yes",
            StepFailed("setup.freecad.download_failed", "Check the network, then run benchhand setup again."),
            "failed",
            "It needs FreeCAD, and the download failed.",
        ),
        (
            "yes",
            StepFailed("setup.freecad.sha256_mismatch", "Run benchhand setup again.", refused_sha256=True),
            "failed",
            "It needs FreeCAD, and the download was refused on its SHA-256.",
        ),
    ],
    ids=["declined", "failed", "refused on its SHA-256"],
)
def test_only_freecad_steps_skip_without_freecad(
    machine: Machine, path: str, download: StepFailed | None, download_state: str, addons_reason: str
) -> None:
    outcomes: dict[str, StepOutcome | Exception] = (
        {} if download is None else {FREECAD_DOWNLOAD_STEP: download}
    )
    freecad = machine.source(
        "freecad", machine.freecad_download(), step("freecad.addons", needs_freecad=True), outcomes=outcomes
    )
    render = machine.source("render", step("render.chromium"))
    storage = machine.source("record.storage", machine.main_line())
    planner = SetupPlanner([storage, freecad, render], machine.home)

    outcome = approve(planner, machine.root, planner.plan(machine.root), path)

    assert states(outcome) == {
        MAIN_LINE_STEP: "done",
        FREECAD_DOWNLOAD_STEP: download_state,
        "freecad.addons": "skipped",
        "render.chromium": "done",
    }
    addons = next(item for item in outcome.result.steps if item.id == "freecad.addons")
    assert addons.skip_reason == addons_reason
    assert outcome.result.unavailable == list(WITHOUT_FREECAD)
    assert "freecad.addons" not in freecad.runs
    assert (storage.runs, render.runs) == ([MAIN_LINE_STEP], ["render.chromium"])
    assert outcome.result.applied


def test_declined_download_is_skipped_without_running(machine: Machine) -> None:
    freecad = machine.source("freecad", machine.freecad_download())
    planner = SetupPlanner([freecad], machine.home)

    outcome = approve(planner, machine.root, planner.plan(machine.root), "prompt")

    (download,) = outcome.result.steps
    assert (download.state.value, download.skip_reason) == ("skipped", "The FreeCAD download was declined.")
    assert freecad.runs == []


def test_declined_download_warns_with_both_fixes(machine: Machine) -> None:
    """Research R8: a declined download gives ``ok`` with a warning that names what stays unavailable, and the two
    ways to add FreeCAD later, a yes to setup's download or a supported FreeCAD through FREECADCMD (spec, Edge
    cases)."""
    freecad = machine.source(
        "freecad", machine.freecad_download(), step("freecad.addons", needs_freecad=True)
    )
    render = machine.source("render", step("render.chromium"))
    planner = SetupPlanner([freecad, render], machine.home)

    outcome = approve(planner, machine.root, planner.plan(machine.root), "prompt")

    assert outcome.refusal is None
    (warning,) = outcome.findings
    assert (warning.code, warning.severity.value, warning.subject) == (
        FREECAD_DECLINED,
        "warning",
        FREECAD_DOWNLOAD_STEP,
    )
    assert "drawings, assemblies and FEA stay unavailable" in warning.message
    assert "benchhand setup" in (warning.action or "") and "FREECADCMD" in (warning.action or "")


@pytest.mark.parametrize(
    "returned",
    [
        StepFailed("setup.uv.failed", 5),  # type: ignore[arg-type]
        StepSkipped(5),  # type: ignore[arg-type]
        StepDone(5),  # type: ignore[arg-type]
        StepFailed("setup.uv.failed", "Run benchhand setup again.", refused_sha256="yes"),  # type: ignore[arg-type]
    ],
    ids=["fix not text", "reason not text", "written not a tuple", "refused_sha256 not a bool"],
)
def test_outcome_of_the_wrong_type_fails_only_its_step(machine: Machine, returned: StepOutcome) -> None:
    """A source is typed by convention only: an outcome whose field has another type fails its step, never the
    run, and the steps after it still run."""
    source = machine.source("uv", step("uv.install"), step("uv.python"), outcomes={"uv.install": returned})
    planner = SetupPlanner([source], machine.home)

    outcome = approve(planner, machine.root, planner.plan(machine.root), "yes")

    assert states(outcome) == {"uv.install": "failed", "uv.python": "done"}
    assert [(finding.code, finding.subject) for finding in outcome.findings] == [(STEP_FAILED, "uv.install")]
    assert source.runs == ["uv.install", "uv.python"]


def test_freecad_steps_run_after_a_verified_download(machine: Machine) -> None:
    freecad = machine.source(
        "freecad", machine.freecad_download(), step("freecad.addons", needs_freecad=True)
    )
    planner = SetupPlanner([freecad], machine.home)

    outcome = approve(planner, machine.root, planner.plan(machine.root), "yes")

    assert states(outcome) == {FREECAD_DOWNLOAD_STEP: "done", "freecad.addons": "done"}
    assert outcome.result.unavailable == []


def test_manual_step_is_never_run_and_stays_planned(machine: Machine) -> None:
    libraries = step("system.libraries", kind="manual")
    source = machine.source("system", libraries, step("system.fonts"))
    planner = SetupPlanner([source], machine.home)

    outcome = approve(planner, machine.root, planner.plan(machine.root), "yes")

    assert states(outcome) == {"system.libraries": "planned", "system.fonts": "done"}
    assert source.runs == ["system.fonts"]


def test_precondition_skips_only_its_step(machine: Machine) -> None:
    outside = StepSkipped("The project isn't a git repository.")
    storage = machine.source("record.storage", machine.main_line(), outcomes={MAIN_LINE_STEP: outside})
    render = machine.source("render", step("render.chromium"))
    planner = SetupPlanner([storage, render], machine.home)

    outcome = approve(planner, machine.root, planner.plan(machine.root), "yes")

    main_line = outcome.result.steps[0]
    assert (main_line.state.value, main_line.skip_reason) == (
        "skipped",
        "The project isn't a git repository.",
    )
    assert states(outcome)["render.chromium"] == "done"
    assert outcome.findings == ()


# --- FR-036: each failure has its own fix -------------------------------------------------------------------------


def test_uv_and_environment_failures_name_different_actions(machine: Machine) -> None:
    """Ported from ``reference/skills/cad-flow/tests/test_setup.py:59``."""
    uv_fix = "Install uv from https://astral.sh/uv/install.sh, then run benchhand setup again."
    environment_fix = "Run benchhand doctor to see the provider environment's failure, then benchhand setup."
    uv = machine.source(
        "uv", step("uv.install"), outcomes={"uv.install": StepFailed("setup.uv.failed", uv_fix)}
    )
    environment = machine.source(
        "provider.cadquery",
        step("provider.cadquery.environment"),
        outcomes={
            "provider.cadquery.environment": StepFailed("setup.provider.environment_failed", environment_fix)
        },
    )
    planner = SetupPlanner([uv, environment], machine.home)

    outcome = approve(planner, machine.root, planner.plan(machine.root), "yes")

    uv_step, environment_step = outcome.result.steps
    assert (uv_step.state.value, environment_step.state.value) == ("failed", "failed")
    assert (uv_step.fix, environment_step.fix) == (uv_fix, environment_fix)
    assert [(item.code, item.action) for item in outcome.findings] == [
        ("setup.uv.failed", uv_fix),
        ("setup.provider.environment_failed", environment_fix),
    ]
    assert environment.runs == ["provider.cadquery.environment"]


def test_raising_step_fails_alone_without_quoting_the_error(machine: Machine) -> None:
    secret = str(machine.home / "private" / "token.txt")
    denied = PermissionError(errno.EACCES, "Permission denied", secret)
    broken = RuntimeError(secret)
    source = machine.source(
        "record.storage", step("record.managed_files"), step("record.hooks"), step("record.ignore"),
        outcomes={"record.managed_files": denied, "record.hooks": broken},
    )  # fmt: skip
    planner = SetupPlanner([source], machine.home)

    outcome = approve(planner, machine.root, planner.plan(machine.root), "yes")

    assert states(outcome) == {
        "record.managed_files": "failed",
        "record.hooks": "failed",
        "record.ignore": "done",
    }
    os_failure, other_failure = outcome.findings
    assert (os_failure.code, other_failure.code) == (STEP_FAILED, STEP_FAILED)
    assert "EACCES" in os_failure.message and "RuntimeError" in other_failure.message
    assert os_failure.action != other_failure.action
    for finding in outcome.findings:
        assert secret not in finding.model_dump_json()
        assert "Permission denied" not in finding.model_dump_json()


# --- FR-038: no agent host ----------------------------------------------------------------------------------------


def test_setup_registers_no_host(machine: Machine) -> None:
    """Ported from ``reference/skills/cad-flow/tests/test_setup.py:66``: a full consented run changes nothing in
    the home folder outside the project, so no agent host is registered."""
    (machine.home / ".config").mkdir()
    storage = machine.source("record.storage", machine.main_line(), step("record.managed_files"))
    freecad = machine.source(
        "freecad", machine.freecad_download(), step("freecad.addons", needs_freecad=True)
    )
    planner = SetupPlanner([storage, freecad], machine.home)
    before = snapshot(machine.home)

    outcome = approve(planner, machine.root, planner.plan(machine.root), "yes")

    assert set(states(outcome).values()) == {"done"}
    assert snapshot(machine.home) == before
    assert not any(item.id.startswith(("host", "harness")) for item in outcome.result.steps)


# --- Fail closed: a source that can't plan -----------------------------------------------------------------------


def _wrong_branch(machine: Machine) -> list[SetupStep]:
    return [step("record.managed_files", branch="main")]


def _missing_branch(machine: Machine) -> list[SetupStep]:
    return [step(MAIN_LINE_STEP, destination="~/projects/lamp/design/product.yaml")]


def _manual_destination(machine: Machine) -> list[SetupStep]:
    return [step("system.libraries", kind="manual", destination="~/lib")]


def _control_branch(machine: Machine) -> list[SetupStep]:
    return [machine.main_line("main\x1b[2J")]


def _already_done(machine: Machine) -> list[SetupStep]:
    return [step("record.managed_files", state="done")]


def _repeated_id(machine: Machine) -> list[SetupStep]:
    return [step("record.managed_files"), step("record.managed_files")]


@pytest.mark.parametrize(
    "steps",
    [_wrong_branch, _missing_branch, _manual_destination, _control_branch, _already_done, _repeated_id],
    ids=lambda case: case.__name__.strip("_"),
)
def test_invalid_step_fails_its_source(machine: Machine, steps: Callable[[Machine], list[SetupStep]]) -> None:
    bad = machine.source("record.storage", *steps(machine))
    good = machine.source("render", step("render.chromium"))
    planner = SetupPlanner([bad, good], machine.home)

    reviewed = planner.plan(machine.root)
    applied = approve(planner, machine.root, reviewed, "yes")

    assert [item.id for item in reviewed.result.steps] == ["render.chromium"]
    assert [(finding.code, finding.subject) for finding in reviewed.findings] == [
        (SOURCE_FAILED, "record.storage")
    ]
    assert (reviewed.refusal, applied.refusal) == (SOURCE_FAILED, SOURCE_FAILED)
    assert (bad.runs, good.runs) == ([], [])


def test_raising_source_is_never_nothing_missing(machine: Machine) -> None:
    secret = str(machine.home / "private")
    source = machine.source(
        "record.storage", plan_error=FileNotFoundError(errno.ENOENT, "No such file", secret)
    )
    planner = SetupPlanner([source], machine.home)
    before = snapshot(machine.home.parent)

    reviewed = planner.plan(machine.root)
    applied = approve(planner, machine.root, reviewed, "yes")

    (finding,) = reviewed.findings
    assert (finding.code, finding.severity.value) == (SOURCE_FAILED, "error")
    assert "ENOENT" in finding.message
    assert secret not in finding.model_dump_json() and "No such file" not in finding.message
    # The planning call itself is refused, so the edge never reads the empty plan as a successful one (R8).
    assert reviewed.refusal == SOURCE_FAILED
    assert render_plan(reviewed) == (
        "The setup plan for ~/projects/lamp is incomplete.\n"
        "Setup can't apply it until what its findings name is fixed.\n"
    )
    assert (applied.refusal, [item.code for item in applied.findings]) == (SOURCE_FAILED, [SOURCE_FAILED])
    assert snapshot(machine.home.parent) == before


class Unserialisable:
    """A value no JSON serialiser knows, in a step a source built without validation."""


def test_malformed_step_fails_its_source_inside_its_boundary(machine: Machine) -> None:
    """A step that can't even be serialised fails its own source, and none of that source's steps is kept."""
    malformed = step(MAIN_LINE_STEP, branch="main").model_copy(update={"destination": Unserialisable()})
    bad = machine.source("record.storage", step("record.hooks"), malformed)
    good = machine.source("render", step("render.chromium"))
    planner = SetupPlanner([bad, good], machine.home)

    reviewed = planner.plan(machine.root)

    assert [item.id for item in reviewed.result.steps] == ["render.chromium"]
    assert [(finding.code, finding.subject) for finding in reviewed.findings] == [
        (SOURCE_FAILED, "record.storage")
    ]
    assert reviewed.refusal == SOURCE_FAILED
    assert "Unserialisable" not in reviewed.findings[0].message


# --- FR-067, security S2: the plan digest --------------------------------------------------------------------------


@dataclass
class Scenario:
    """A plan with a root, a main line, a destination and a download, and what each change does to it."""

    machine: Machine
    storage: Source
    freecad: Source

    @property
    def sources(self) -> list[Source]:
        return [self.storage, self.freecad]

    def change(self, what: str) -> Path:
        """Change ``what`` between the two calls and return the root that the apply names."""
        changes: dict[str, Callable[[], Path]] = {
            "root": self._other_root,
            "branch": lambda: self._storage([self.machine.main_line("trunk"), self._hooks()]),
            "destination": lambda: self._storage(
                [self.machine.main_line(), self._hooks().model_copy(update={"destination": "~/x"})]
            ),
            "download url": lambda: self._download(url=FREECAD_URL.replace("1.1.0", "1.1.1")),
            "download sha256": lambda: self._download(sha256="0" * 64),
        }
        return changes[what]()

    def _other_root(self) -> Path:
        other = self.machine.home / "projects" / "other"
        other.mkdir()
        return other

    def _hooks(self) -> SetupStep:
        return self.storage.steps[1].model_copy(deep=True)

    def _storage(self, steps: list[SetupStep]) -> Path:
        self.storage.steps = steps
        return self.machine.root

    def _download(self, **identity: str) -> Path:
        self.freecad.steps = [self.machine.freecad_download(**identity)]
        return self.machine.root


@pytest.fixture
def scenario(machine: Machine) -> Scenario:
    hooks = step("record.hooks", destination=display(machine, machine.root / ".git" / "hooks"))
    storage = machine.source("record.storage", machine.main_line(), hooks)
    freecad = machine.source("freecad", machine.freecad_download())
    return Scenario(machine, storage, freecad)


@pytest.mark.parametrize("path", sorted(CONSENT))
@pytest.mark.parametrize("change", ["root", "branch", "destination", "download url", "download sha256"])
def test_plan_digest_binds(scenario: Scenario, change: str, path: str) -> None:
    machine = scenario.machine
    planner = SetupPlanner(scenario.sources, machine.home)
    reviewed = planner.plan(machine.root)
    root = scenario.change(change)
    before = snapshot(machine.home.parent)

    outcome = approve(planner, root, reviewed, path)

    assert outcome.refusal == PLAN_CHANGED
    assert [finding.code for finding in outcome.findings] == [PLAN_CHANGED]
    assert outcome.result.plan_sha256 != reviewed.result.plan_sha256
    assert outcome.result == SetupPlanner(scenario.sources, machine.home).plan(root).result
    assert set(states(outcome).values()) == {"planned"}
    assert not outcome.result.applied
    assert (scenario.storage.runs, scenario.freecad.runs) == ([], [])
    assert snapshot(machine.home.parent) == before


@pytest.mark.parametrize("path", sorted(CONSENT))
def test_same_resolved_root_keeps_the_digest(scenario: Scenario, path: str) -> None:
    """The digest binds the resolved path, so a link to the root, or the root replaced by a new folder at the same
    path, is the same root."""
    machine = scenario.machine
    planner = SetupPlanner(scenario.sources, machine.home)
    reviewed = planner.plan(machine.root)
    link = machine.home / "link"
    link.symlink_to(machine.root)

    assert planner.plan(link).result.plan_sha256 == reviewed.result.plan_sha256
    machine.root.rename(machine.root.with_name("lamp.old"))
    machine.root.mkdir()

    assert approve(planner, machine.root, reviewed, path).refusal is None


@pytest.mark.parametrize("path", sorted(CONSENT))
def test_digest_made_with_the_file_system_identity_is_refused(machine: Machine, path: str) -> None:
    """Before ADR-0026 the digest bound the root's device and inode as well. Such a digest is refused as a changed
    plan, with the fix to preview again."""
    source = machine.source("record.hooks", step("record.hooks"))
    planner = SetupPlanner([source], machine.home)
    status = machine.root.stat()
    old_document = {
        "project_root": {
            "path": str(machine.root.resolve()),
            "device": str(status.st_dev),
            "inode": str(status.st_ino),
        },
        "steps": [
            {"id": "record.hooks", "kind": "automatic", "destination": None, "branch": None, "downloads": []}
        ],
    }
    old = SetupInput(apply=True, plan_sha256=canonical_sha256(old_document), **CONSENT[path])

    outcome = planner.call(machine.root, old)

    assert outcome.refusal == PLAN_CHANGED
    assert [finding.action for finding in outcome.findings] == [
        "Review the new plan, then run benchhand setup --project ~/projects/lamp again."
    ]
    assert outcome.result.plan_sha256 != old.plan_sha256
    assert source.runs == []


@pytest.mark.parametrize("path", sorted(CONSENT))
def test_unchanged_plan_applies(scenario: Scenario, path: str) -> None:
    planner = SetupPlanner(scenario.sources, scenario.machine.home)

    outcome = approve(planner, scenario.machine.root, planner.plan(scenario.machine.root), path)

    assert outcome.refusal is None
    assert scenario.storage.runs == [MAIN_LINE_STEP, "record.hooks"]


def test_digest_ignores_what_it_does_not_bind(scenario: Scenario) -> None:
    """The digest binds the effects, not the wording: a new title, reason, download name or size still applies."""
    machine = scenario.machine
    planner = SetupPlanner(scenario.sources, machine.home)
    reviewed = planner.plan(machine.root)
    reworded = machine.freecad_download().model_copy(
        update={"title": "Fetch FreeCAD", "reason": "None found."}
    )
    assert reworded.downloads is not None
    reworded.downloads[0] = reworded.downloads[0].model_copy(update={"name": "FreeCAD", "size_bytes": 1})
    scenario.freecad.steps = [reworded]

    outcome = approve(planner, machine.root, reviewed, "yes")

    assert outcome.refusal is None
    assert scenario.freecad.runs == [FREECAD_DOWNLOAD_STEP]


def test_apply_without_reviewed_digest_is_refused(scenario: Scenario) -> None:
    planner = SetupPlanner(scenario.sources, scenario.machine.home)

    outcome = planner.call(scenario.machine.root, SetupInput(apply=True, consent=True))

    assert outcome.refusal == PLAN_CHANGED
    assert (scenario.storage.runs, scenario.freecad.runs) == ([], [])


# --- FR-067: what the user approves -------------------------------------------------------------------------------


def test_plan_display_shows_effects(scenario: Scenario) -> None:
    machine = scenario.machine
    planner = SetupPlanner(scenario.sources, machine.home)

    text = render_plan(planner.plan(machine.root))

    assert text.startswith("Setup plan for ~/projects/lamp:\n")
    for shown in [
        f"Step: {MAIN_LINE_STEP}\n",
        "Step: record.hooks\n",
        f"Step: {FREECAD_DOWNLOAD_STEP}\n",
        "~/projects/lamp/design/product.yaml",
        "~/projects/lamp/.git/hooks",
        "~/.local/share/benchhand/freecad",
        "Records the branch: main\n",
        f"Downloads FreeCAD 1.1 (812,646,400 bytes) from {FREECAD_URL}\n",
        FREECAD_SHA,
    ]:
        assert shown in text
    assert str(machine.home) not in text


def test_plan_display_escapes_control_characters(machine: Machine) -> None:
    """The contract refuses a control character in a branch, and the planner refuses such a step, so the display
    is the last guard: whatever plan it is given, no value can drive the terminal."""
    plan = SetupResult.model_validate(
        {
            "applied": False,
            "project_root": "~/projects/la\u202emp",
            "steps": [
                machine.main_line("main\x1b[2J\rdone").model_dump(mode="json", exclude_none=True),
                step("system.libraries", kind="manual", title="Install\nlibGL \\x1b").model_dump(
                    mode="json", exclude_none=True
                ),
            ],
            "unavailable": [],
            "plan_sha256": "0" * 64,
        }
    )

    text = render_plan(SetupOutcome(plan))

    assert "Records the branch: main\\x1b[2J\\x0ddone\n" in text
    assert "Install\\x0alibGL \\\\x1b" in text
    assert "~/projects/la\\u202emp" in text
    assert not any(char in text for char in "\x1b\r\u202e")


# --- FR-039: the Phase 3 step sources (bhn-8cz7) --------------------------------------------------------


def test_a_host_without_uv_plans_installing_it_as_a_manual_step_that_stays_planned(
    machine: Machine, tmp_path: Path
) -> None:
    """No uv on the PATH: the plan shows installing uv as a manual step, saying how to get it, and an approved run
    leaves it planned and applies nothing."""
    empty = tmp_path / "bin"
    empty.mkdir()
    planner = SetupPlanner([UvSource({"PATH": str(empty)})], machine.home)

    outcome = approve(planner, machine.root, planner.plan(machine.root), "yes")

    (uv,) = outcome.result.steps
    assert (uv.id, uv.kind.value, uv.state.value, uv.destination, uv.reason) == (
        UV_STEP,
        "manual",
        "planned",
        None,
        "benchhand builds provider environments with uv, and no uv is on PATH: install uv with its official "
        "installer or your system's package manager, then run benchhand setup again.",
    )
    assert outcome.result.applied is False
    assert any(isinstance(source, UvSource) for source in installed_sources())


def test_a_host_with_uv_plans_no_uv_step(machine: Machine, tmp_path: Path) -> None:
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "uv").write_text("#!/bin/sh\n", encoding="utf-8")
    (folder / "uv").chmod(0o755)
    assert SetupPlanner([UvSource({"PATH": str(folder)})], machine.home).plan(machine.root).result.steps == []


def test_the_installed_sources_plan_no_system_libraries_or_browser_step() -> None:
    """Design-v8.7 section 13 (``env/``) drops the Chromium and Debian setup step: the sources of ``env.setup`` are
    the uv, FreeCAD download and solver sources, so no plan holds a step whose run always fails. The old layout's
    storage source went in M5.7 slice (f2)."""
    assert [source.name for source in installed_sources()] == [
        "uv.install",
        FREECAD_DOWNLOAD_STEP,
        "solver.binaries",
    ]


def test_a_root_that_cant_be_resolved_is_refused_before_any_source(machine: Machine) -> None:
    """A symbolic-link loop as the project root gives the incomplete-plan refusal and names the folder, even with a
    source that never reads the root, so the preview can't report nothing to set up."""
    loop = machine.home / "loop"
    loop.symlink_to(loop)
    planner = SetupPlanner([UvSource({})], machine.home)

    outcome = planner.plan(loop)

    assert outcome.refusal == SOURCE_FAILED
    assert [finding.code for finding in outcome.findings] == [SOURCE_FAILED]
    assert "resolve the project folder" in outcome.findings[0].message
    assert outcome.result.steps == []


# --- bhn-grp9: the provider-environment step over spec 010's real host and warmer (FR-035, FR-036) --------------------


def environment_source(live: Session) -> ProviderEnvironmentSource:
    warm = warm_provider(live.host.discover, lambda only: live.warmer.start(only), live.host.check_inputs)
    return ProviderEnvironmentSource(live.host, warm, live.cache)


def test_environment_step_plans_and_builds_a_missing_environment(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    live = session(
        tmp_path, wheels, fake_uv, {"alpha": SYSTEM, "beta": UV_ENVIRONMENT}, select=("alpha", "beta")
    )
    planner = SetupPlanner([environment_source(live)], machine.home)

    reviewed = planner.plan(machine.root)
    assert fake_uv.commands() == []
    (planned,) = reviewed.result.steps
    assert (planned.id, planned.kind.value, planned.needs_freecad, planned.state.value) == (
        "provider.environment.beta",
        "automatic",
        False,
        "planned",
    )
    assert planned.title == "Build the environment of beta"
    assert planned.destination == environments_folder(live.cache).as_posix()

    applied = approve(planner, machine.root, reviewed, "prompt")

    assert states(applied) == {"provider.environment.beta": "done"}
    assert fake_uv.commands() == ["python find", "venv", "pip sync"]
    assert live.warmer.state("beta").availability == "ready"
    assert planner.plan(machine.root).result.steps == []
    live.host.close()


def host_pythons(
    tmp_path: Path, fake_uv: FakeUv, *versions: str, downloads: tuple[str, ...] = ()
) -> dict[str, str]:
    """A host whose uv has one CPython for each of ``versions``, each a link to the test's interpreter under its own
    folder, so a test sees which one a command named, and lists ``downloads`` as CPythons it could download (its
    ``python install`` installs none of them)."""
    found = {}
    for version in versions:
        link = tmp_path / f"python-{version}" / "bin" / "python"
        link.parent.mkdir(parents=True)
        link.symlink_to(sys.executable)
        found[version] = str(link)
    fake_uv.set(FAKE_UV_PYTHONS=json.dumps(found), FAKE_UV_DOWNLOADS=json.dumps(list(downloads)))
    return found


def test_environment_step_builds_with_the_newest_supported_cpython_when_uv_has_a_newer_one(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """On a fresh home uv's pick for ``>=3.12`` is its newest CPython, 3.15, which has no wheels for some providers
    (bhn-k2jkn): setup asks for the supported range and builds with 3.14."""
    found = host_pythons(tmp_path, fake_uv, "3.13.9", "3.14.2", "3.15.0")
    live = session(tmp_path, wheels, fake_uv, {"beta": UV_ENVIRONMENT})
    planner = SetupPlanner([environment_source(live)], machine.home)

    applied = approve(planner, machine.root, planner.plan(machine.root), "prompt")
    live.host.close()

    assert states(applied) == {"provider.environment.beta": "done"}
    called = [call["arguments"] for call in fake_uv.arguments()]
    (find,) = (words for words in called if words[:2] == ["python", "find"])
    (venv,) = (words for words in called if words[0] == "venv")
    assert find[-1] == ">=3.12,<3.15"
    assert venv[venv.index("--python") + 1] == found["3.14.2"]


def test_environment_step_refuses_a_host_with_no_supported_cpython_and_says_how_to_get_one(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """A host that has only 3.15 and can't download another gets no environment: the step fails with the finding of
    the failed build, whose fix names the install command for the supported range, and builds nothing."""
    host_pythons(tmp_path, fake_uv, "3.15.0", downloads=("3.14.2",))
    live = session(tmp_path, wheels, fake_uv, {"beta": UV_ENVIRONMENT})
    planner = SetupPlanner([environment_source(live)], machine.home)

    applied = approve(planner, machine.root, planner.plan(machine.root), "prompt")
    live.host.close()

    assert states(applied) == {"provider.environment.beta": "failed"}
    assert (
        applied.result.steps[0].fix
        == "Run `uv python install '>=3.12,<3.15'`, then run benchhand setup again."
    )
    (finding,) = applied.findings
    assert (finding.code, finding.subject) == (
        "infra.provider.environment_failed",
        "provider.environment.beta",
    )
    failure = live.warmer.state("beta").failure
    assert failure is not None
    assert failure.message.startswith("no supported CPython (3.12 to 3.14) satisfies '>=3.12,<3.15'")
    assert "venv" not in fake_uv.commands()


def test_environment_step_refuses_a_provider_that_requires_an_unsupported_python_and_names_a_release_fix(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """A provider that needs ``>=3.15`` meets no CPython of the supported range, so no install could help even on a
    host that has 3.14 and 3.15: the step fails with a finding that names both ranges and a provider release, not
    `uv python install '>=3.15,>=3.12,<3.15'` (bhn-yy42e), and runs no build tool."""
    host_pythons(tmp_path, fake_uv, "3.14.2", "3.15.0")
    needs_new = UV_ENVIRONMENT.replace('">=3.12"', '">=3.15"')
    live = session(tmp_path, wheels, fake_uv, {"beta": needs_new})
    planner = SetupPlanner([environment_source(live)], machine.home)

    applied = approve(planner, machine.root, planner.plan(machine.root), "prompt")
    live.host.close()

    assert states(applied) == {"provider.environment.beta": "failed"}
    fix = applied.result.steps[0].fix
    assert fix is not None
    assert "uv python install" not in fix
    assert fix.startswith("Use a release of provider beta whose requires-python allows CPython 3.12 to 3.14")
    failure = live.warmer.state("beta").failure
    assert failure is not None
    assert failure.message.startswith("provider beta requires an unsupported Python")
    assert "'>=3.15'" in failure.message
    assert "'>=3.12,<3.15'" in failure.message
    assert "uv python install" not in failure.message
    assert fake_uv.commands() == []


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(("!=3.12.*,<3.13.1", "3.13.0", True), id="the-one-patch-no-endpoint-names"),
        pytest.param((">=3.12.0.1,<3.12.1", "3.12.5", False), id="a-four-part-version-is-not-a-cpython"),
        pytest.param(("==3.14.0rc1", "3.14.0rc1", True), id="an-installed-prerelease"),
    ],
)
def test_environment_step_intersects_a_provider_range_with_the_supported_one_over_the_cpythons_uv_can_select(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv, case: tuple[str, str, bool]
) -> None:
    """The range check asks uv which CPythons exist, not which versions the clauses name (bhn-yy42e): 3.13.0 meets
    ``!=3.12.*,<3.13.1`` and an installed 3.14.0rc1 meets ``==3.14.0rc1``, so those build; no CPython is
    ``>=3.12.0.1,<3.12.1``, so that one is refused with the release fix and builds nothing."""
    declared, present, built = case
    host_pythons(tmp_path, fake_uv, present, downloads=("3.12.0", "3.12.1", "3.13.1", "3.14.0"))
    live = session(tmp_path, wheels, fake_uv, {"beta": UV_ENVIRONMENT.replace('">=3.12"', f'"{declared}"')})
    planner = SetupPlanner([environment_source(live)], machine.home)

    applied = approve(planner, machine.root, planner.plan(machine.root), "prompt")
    live.host.close()

    if built:
        assert states(applied) == {"provider.environment.beta": "done"}
        assert "venv" in fake_uv.commands()
        return
    assert states(applied) == {"provider.environment.beta": "failed"}
    failure = live.warmer.state("beta").failure
    assert failure is not None
    assert failure.message.startswith("provider beta requires an unsupported Python")
    assert fake_uv.commands() == []  # it only listed the CPythons


def test_environment_step_plans_nothing_for_a_freecad_provider_the_warm_up_cant_build(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """A ``freecad`` provider's environment is built when it starts, under the FreeCAD found then, so a warm-up builds
    nothing for it and a step for it could only fail: setup plans none, whether FreeCAD is downloaded or not, and
    still builds the ``uv`` provider's (bhn-vlrmb)."""
    live = session(tmp_path, wheels, fake_uv, {"beta": UV_ENVIRONMENT, "gamma": FREECAD_WITH_FILES})
    download = machine.source("freecad", machine.freecad_download())
    planner = SetupPlanner([download, environment_source(live)], machine.home)

    reviewed = planner.plan(machine.root)
    assert {item.id: item.needs_freecad for item in reviewed.result.steps} == {
        FREECAD_DOWNLOAD_STEP: False,
        "provider.environment.beta": False,
    }

    applied = approve(planner, machine.root, reviewed, "yes")

    assert states(applied) == {FREECAD_DOWNLOAD_STEP: "done", "provider.environment.beta": "done"}
    assert live.warmer.state("gamma").warm_up == "missing"
    assert live.warmer.state("beta").warm_up == "finished"
    assert live.requested == ["beta"]
    live.host.close()


def test_environment_step_fails_with_a_fix_that_names_the_provider_and_others_still_run(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_FAIL="pip sync")
    live = session(tmp_path, wheels, fake_uv, {"beta": UV_ENVIRONMENT})
    effects = machine.source("after", step("after.step"))
    planner = SetupPlanner([environment_source(live), effects], machine.home)

    applied = approve(planner, machine.root, planner.plan(machine.root), "prompt")

    assert states(applied) == {"provider.environment.beta": "failed", "after.step": "done"}
    failed = applied.result.steps[0]
    assert failed.fix == (
        "Read the finding of the failed build of beta, correct what it names, then run benchhand setup again."
    )
    assert [(finding.code, finding.subject) for finding in applied.findings] == [
        ("infra.provider.environment_failed", "provider.environment.beta")
    ]
    assert "benchhand setup" in failed.fix and "Install uv" not in failed.fix
    live.host.close()


# --- r1 P1: an edit after discovery refuses the plan and fails the step, and nothing is built ------------------------

CHANGED = "infra.provider.manifest_changed"
RESTART_FIX = (
    "Fix the file the finding names, let the running calls end, or restart"
    " benchhand for a changed limit, then run benchhand setup again."
)


def edit_manifest(live: Session) -> None:
    (live.user / "beta" / "benchhand-provider.toml").write_text(
        manifest_text("beta", UV_ENVIRONMENT).replace('version = "1.0.0"', 'version = "1.0.1"')
    )


EDITS = pytest.mark.parametrize(
    "edit", [edit_manifest, lambda live: select(live, "alpha")], ids=["manifest edited", "beta deselected"]
)


@EDITS
def test_environment_step_an_edit_after_preview_refuses_the_apply_and_builds_nothing(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv, edit: Any
) -> None:
    live = session(
        tmp_path, wheels, fake_uv, {"alpha": SYSTEM, "beta": UV_ENVIRONMENT}, select=("alpha", "beta")
    )
    planner = SetupPlanner([environment_source(live)], machine.home)
    reviewed = planner.plan(machine.root)
    assert states(reviewed) == {"provider.environment.beta": "planned"}

    edit(live)
    applied = approve(planner, machine.root, reviewed, "prompt")
    live.host.close()

    assert applied.refusal == SOURCE_FAILED
    assert "done" not in states(applied).values()
    (finding,) = applied.findings
    assert finding.code == SOURCE_FAILED and f"({CHANGED})" in finding.message
    assert fake_uv.commands() == []
    assert live.requested == []
    assert live.warmer.state("beta").warm_up == "missing"


@EDITS
def test_environment_step_an_edit_after_the_plan_fails_the_step_before_any_warm_up(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv, edit: Any
) -> None:
    live = session(
        tmp_path, wheels, fake_uv, {"alpha": SYSTEM, "beta": UV_ENVIRONMENT}, select=("alpha", "beta")
    )
    source = environment_source(live)
    context = SetupContext(machine.root.resolve(), machine.home)
    ((planned, launch),) = source.plan_bound(context)

    edit(live)
    outcome = source.run_bound(planned, context, launch)
    live.host.close()

    assert outcome == StepFailed(CHANGED, RESTART_FIX)
    assert fake_uv.commands() == []
    assert live.requested == []
    assert live.warmer.state("beta").warm_up == "missing"


def test_environment_step_an_edit_during_the_warm_up_is_never_reported_done(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    live = session(
        tmp_path, wheels, fake_uv, {"alpha": SYSTEM, "beta": UV_ENVIRONMENT}, select=("alpha", "beta")
    )
    context = SetupContext(machine.root.resolve(), machine.home)
    warm = warm_provider(live.host.discover, lambda only: live.warmer.start(only), live.host.check_inputs)

    def warm_then_edit(name: str, wait_s: float) -> bool:
        ended = warm(name, wait_s)
        select(live, "alpha")
        return ended

    source = ProviderEnvironmentSource(live.host, warm_then_edit, live.cache)
    ((planned, launch),) = source.plan_bound(context)
    outcome = source.run_bound(planned, context, launch)
    live.host.close()

    assert outcome == StepFailed(CHANGED, RESTART_FIX)
    assert live.requested == ["beta"]


# --- PR #1572 r1 P0: a lock changed during the warm-up is never credited, and the next preview plans the build -----

LOCK_SETUP_FIX = (
    "Restore the lock the provider's manifest names, or update the lock's sha256 in the manifest to the new lock's "
    "digest, then run benchhand setup again."
)
LOCK_EDITS = pytest.mark.parametrize(
    "edit",
    [lambda lock: lock.write_text(lock.read_text() + "# edited\n"), lambda lock: lock.unlink()],
    ids=["lock edited", "lock removed"],
)


@LOCK_EDITS
def test_environment_step_a_lock_changed_during_the_warm_up_is_never_reported_done(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv, edit: Any
) -> None:
    """The warm-up builds from the lock bytes it opened; the user changes the lock while it builds. The build ends
    ready, but setup fails the step with the lock's finding, and the next preview plans the build again rather than
    an empty plan, as the next launch would refuse the current lock."""
    text = lock_for(wheels, "1.0")
    locked = f'{UV_ENVIRONMENT}\n\n[environment.lock]\npath = "requirements.txt"\nsha256 = "{hashlib.sha256(text.encode()).hexdigest()}"'
    live = session(tmp_path, wheels, fake_uv, {"beta": locked})
    lock = live.user / "beta" / "requirements.txt"
    lock.write_text(text)
    context = SetupContext(machine.root.resolve(), machine.home)
    warm = warm_provider(live.host.discover, lambda only: live.warmer.start(only), live.host.check_inputs)

    def warm_then_edit(name: str, wait_s: float) -> bool:
        ended = warm(name, wait_s)
        edit(lock)
        return ended

    source = ProviderEnvironmentSource(live.host, warm_then_edit, live.cache)
    ((planned, launch),) = source.plan_bound(context)
    outcome = source.run_bound(planned, context, launch)

    assert outcome == StepFailed("infra.provider.environment_failed", LOCK_SETUP_FIX)
    assert live.warmer.state("beta").availability == "ready"  # the opened bytes did build
    again = SetupPlanner([source], machine.home).plan(machine.root)
    assert again.refusal is None
    assert states(again) == {"provider.environment.beta": "planned"}
    live.host.close()


# --- r1 P2: a step that reuses another provider's warm-up still warms its own --------------------------------------


def test_environment_step_that_reuses_another_providers_warm_up_then_warms_its_own(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    live = session(
        tmp_path, wheels, fake_uv, {"alpha": UV_ENVIRONMENT, "beta": UV_ENVIRONMENT}, select=("alpha", "beta")
    )
    fake_uv.set(FAKE_UV_SLOW="venv", FAKE_UV_SLOW_SECONDS="2")
    discovery = live.host.discover()
    alpha = tuple(each for each in discovery.providers if each.name == "alpha")
    running = live.warmer.start(dataclasses.replace(discovery, providers=alpha))
    planner = SetupPlanner([environment_source(live)], machine.home)

    reviewed = planner.plan(machine.root)
    assert states(reviewed) == {"provider.environment.beta": "planned"}
    fake_uv.set(FAKE_UV_SLOW="")
    applied = approve(planner, machine.root, reviewed, "prompt")

    assert running.ended.is_set()
    assert states(applied) == {"provider.environment.beta": "done"}
    assert live.requested == ["alpha", "beta"]
    assert live.warmer.state("beta").availability == "ready"
    live.host.close()


# --- r2 P1: a settings or manifest link switched after the preview refuses the apply, and nothing is built ---------


def switch_manifest(live: Session) -> None:
    switch_link(
        live.user / "beta" / "benchhand-provider.toml",
        manifest_text("beta", UV_ENVIRONMENT).replace('version = "1.0.0"', 'version = "1.0.1"'),
    )


def switch_settings(live: Session) -> None:
    listing = live.user / "benchhand.toml"
    switch_link(listing, selected(listing.read_text(), "alpha"))


@pytest.mark.parametrize(
    "switch", [switch_manifest, switch_settings], ids=["manifest link switched", "settings link switched"]
)
def test_environment_step_a_link_switched_after_preview_refuses_the_apply_and_builds_nothing(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv, switch: Any
) -> None:
    # The old targets stay as discovery read them, so only the link shows the change.
    live = session(
        tmp_path,
        wheels,
        fake_uv,
        {"alpha": SYSTEM, "beta": UV_ENVIRONMENT},
        select=("alpha", "beta"),
        linked=True,
    )
    planner = SetupPlanner([environment_source(live)], machine.home)
    reviewed = planner.plan(machine.root)
    assert states(reviewed) == {"provider.environment.beta": "planned"}

    switch(live)
    applied = approve(planner, machine.root, reviewed, "prompt")
    live.host.close()

    assert applied.refusal == SOURCE_FAILED
    (finding,) = applied.findings
    assert finding.code == SOURCE_FAILED and f"({CHANGED})" in finding.message
    assert fake_uv.commands() == []
    assert live.requested == []


# --- r2 P3: an edit while the step waits on another provider's warm-up wins over a build or a generic failure -----


def test_environment_step_an_edit_during_another_providers_warm_up_starts_no_build_of_its_own(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    live = session(
        tmp_path, wheels, fake_uv, {"alpha": UV_ENVIRONMENT, "beta": UV_ENVIRONMENT}, select=("alpha", "beta")
    )
    fake_uv.set(FAKE_UV_SLOW="venv", FAKE_UV_SLOW_SECONDS="2")
    discovery = live.host.discover()
    alpha = tuple(each for each in discovery.providers if each.name == "alpha")
    running = live.warmer.start(dataclasses.replace(discovery, providers=alpha))
    context = SetupContext(machine.root.resolve(), machine.home)
    source = environment_source(live)
    ((planned, launch),) = source.plan_bound(context)
    fake_uv.set(FAKE_UV_SLOW="")
    start = live.warmer.start

    def start_then_edit(narrowed: Any) -> Any:
        started = start(narrowed)
        if started.reused:  # the step waits on alpha's warm-up, and beta's manifest is edited meanwhile
            edit_manifest(live)
        return started

    monkeypatch.setattr(live.warmer, "start", start_then_edit)
    outcome = source.run_bound(planned, context, launch)
    live.host.close()

    assert running.ended.is_set()
    assert outcome == StepFailed(CHANGED, RESTART_FIX)
    assert live.requested == ["alpha"]
    assert live.warmer.state("beta").warm_up == "missing"


def test_environment_step_an_edit_during_a_warm_up_that_timed_out_fails_with_manifest_changed(
    machine: Machine, tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    live = session(
        tmp_path, wheels, fake_uv, {"alpha": SYSTEM, "beta": UV_ENVIRONMENT}, select=("alpha", "beta")
    )
    context = SetupContext(machine.root.resolve(), machine.home)

    def edit_then_time_out(_name: str, _wait_s: float) -> bool:
        edit_manifest(live)
        return False

    source = ProviderEnvironmentSource(live.host, edit_then_time_out, live.cache)
    ((planned, launch),) = source.plan_bound(context)
    outcome = source.run_bound(planned, context, launch)
    live.host.close()

    assert outcome == StepFailed(CHANGED, RESTART_FIX)
