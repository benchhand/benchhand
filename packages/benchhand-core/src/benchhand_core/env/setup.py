# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The setup planner (spec 009, B5; research R8; data-model.md, Setup and Step states).

Each :class:`StepSource` plans one owner's steps, as ``env/setup``'s ``SetupStep``, and runs them. The
:class:`SetupPlanner` joins the steps of its sources, in source order, into the ``SetupResult`` payload of
``env.setup``. With nothing missing the plan has no step (FR-032), and a source that isn't installed is simply
not given to the planner, so it adds no step.

Consent and the reviewed plan (FR-032, FR-033, FR-067; security S2): a call without ``apply`` returns the plan
and runs nothing. An apply, or a FreeCAD download, without ``consent`` is refused with
``setup.consent_missing``. An apply recomputes the plan and compares its digest with the ``plan_sha256`` the user
reviewed; any difference is refused with ``setup.plan_changed`` and the new plan, before any step runs. The
digest is spec 011's RFC 8785 sha256 of what the contract binds: the project root's resolved path, each step's
id, kind, destination and branch, and each download's URL and SHA-256. A digest made before ADR-0026, which also
bound the folder's device and inode, is a different digest and gets the same refusal.

The run (FR-035, FR-036): steps run in plan order. A manual step is never run and stays ``planned``. A step that
needs FreeCAD is skipped when the FreeCAD download was declined, failed or was refused on its SHA-256, and every
other step still runs. So is one when a manual ``freecad.manual`` step stands where no download can be planned. A
failed step keeps the fix its source gave for that kind of failure.

The planner fails closed. A source that raises, or plans a step the contract refuses, is never read as "nothing
missing": the plan, from its first call on, is refused with ``setup.source_failed``, and none of that source's
steps is kept. A declined FreeCAD download adds the warning ``setup.freecad_declined``, with both ways to add
FreeCAD later. The planner writes nothing of its own and registers no agent host (FR-038); every effect is a
source's step. Its findings hold fixed messages, a step or source id and at most an errno, a provider host's
finding code or an exception name, never a host path or a value a source returned. The three ``setup.*`` codes beyond the contract's two are provisional (data-model.md)."""

from __future__ import annotations

import errno
import shlex
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from io import BufferedIOBase
from pathlib import Path
from typing import Protocol, runtime_checkable

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.env.setup_schema import (
    SetupInput,
    SetupResult,
    SetupStep,
    StepKind,
    StepState,
)
from benchhand_contracts.schema_ids import contract_id
from pydantic import JsonValue

from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.providers.diagnostics import ProviderFailure

__all__ = [
    "CONSENT_MISSING",
    "FREECAD_DECLINED",
    "FREECAD_DOWNLOAD_STEP",
    "FREECAD_MANUAL_STEP",
    "MAIN_LINE_STEP",
    "PLAN_CHANGED",
    "SOLVER_STEP_PREFIX",
    "SOLVER_UNVERIFIED",
    "SOURCE_FAILED",
    "STEP_FAILED",
    "WITHOUT_FREECAD",
    "SetupContext",
    "SetupInput",
    "SetupOutcome",
    "project_command",
    "setup_command",
    "BoundSource",
    "NotingSource",
    "SetupPlanner",
    "StepDone",
    "StepFailed",
    "StepOutcome",
    "StepSkipped",
    "StepSource",
    "display_path",
    "installed_sources",
    "render_plan",
]

CONSENT_MISSING = "setup.consent_missing"
"""An apply or a FreeCAD download without consent (FR-033)."""
PLAN_CHANGED = "setup.plan_changed"
"""An apply whose reviewed digest isn't the recomputed plan's (FR-067)."""
SOURCE_FAILED = "setup.source_failed"
"""A source raised while planning, or planned a step the contract refuses. Provisional."""
STEP_FAILED = "setup.step_failed"
"""A step whose source raised, or gave no outcome the planner knows, while it ran. Provisional."""
FREECAD_DECLINED = "setup.freecad_declined"
"""The warning of a declined FreeCAD download (data-model.md, the envelope). Provisional."""

SOLVER_STEP_PREFIX = "solver."
"""The start of the id of the solver step, ``solver.freecad``, which ``env/solvers`` plans. It is manual: gmsh and
CalculiX come from the FreeCAD install, or from ``PATH``, and setup downloads neither on its own."""
SOLVER_UNVERIFIED = "setup.solver_unverified"
"""The note that FEA stays unavailable with gmsh and ccx installed, since setup reads only the versions they print
(``env/solvers``). A run whose findings carry it names FEA in ``unavailable``. Provisional."""

MAIN_LINE_STEP = "record.main_line"
"""The main-line step's id, the only step that names a branch (``env/setup`` 0.1.0)."""
FREECAD_DOWNLOAD_STEP = "freecad.download"
"""The managed FreeCAD download's step id, the contract's example id, which spec 28's source plans."""
FREECAD_MANUAL_STEP = "freecad.manual"
"""The manual step that stands where the download can't be planned: the supported list offers no download for this
machine, or ``FREECADCMD`` names a FreeCAD that isn't supported. What needs FreeCAD stays unavailable (FR-035)."""
WITHOUT_FREECAD = ("drawings", "assemblies", "FEA")
"""What stays unavailable until a supported FreeCAD is present (FR-035)."""

_STEP_SCHEMA = contract_id("env/setup.schema.json#/$defs/SetupStep")
_TOOL = "env.setup"
"""The subject of a finding about the whole call."""

_OS_ERROR_FIX = (
    "Check that the step's destination is writable and has free space, then run benchhand setup again."
)
_ERROR_FIX = "Run benchhand doctor to find what is missing, then run benchhand setup again."
_DECLINED = "The FreeCAD download was declined."
_FREECAD_FIXES = (
    "Run benchhand setup again and agree to the FreeCAD download, or set FREECADCMD to a supported FreeCAD."
)


def installed_sources() -> tuple[StepSource, ...]:
    """The step sources this install has, in plan order, for the ``env.setup`` body."""
    from benchhand_core.env.freecad_download import FreecadDownloadSource  # noqa: PLC0415 - it imports this module.
    from benchhand_core.env.solvers import SolverSource  # noqa: PLC0415 - solvers imports this module.
    from benchhand_core.env.steps import UvSource  # noqa: PLC0415 - steps imports this module.

    return (UvSource(), FreecadDownloadSource(), SolverSource())


Opener = Callable[[Path], BufferedIOBase]
"""Opens a file of the project for reading, as spec 011's ``ToolReport.open_input`` does, so the call's stamp names
the bytes read through it (FR-058)."""
PackageRead = Callable[[str, bytes], None]
"""Tells the call's report a file of the package a source read, by its path under the ``package`` root and the bytes
read, so the stamp names them too (FR-058)."""
Reported = Callable[[Mapping[str, str]], None]
"""Tells the call's report the project files a source read by itself, each by its project-relative path with the
sha256 of the bytes read, so the stamp names them too (FR-058)."""


@dataclass(frozen=True)
class SetupContext:
    """What a source plans and runs against: the resolved project root, and the home folder that ``~`` stands
    for in what the plan shows (FR-065), or None when there is none."""

    root: Path
    home: Path | None
    state: dict[str, object] = field(default_factory=dict, compare=False, repr=False)
    """What a source keeps for this one call: the planner makes a new context for each call, so nothing a source
    keeps here reaches the next call."""
    opener: Opener | None = field(default=None, compare=False, repr=False)
    """How a source reads a project file its plan depends on, once, so the stamp names the very bytes it planned
    from; None outside a tool call, where the source reads the file itself."""
    reported: Reported | None = field(default=None, compare=False, repr=False)
    """Where a source reports a project file it read by itself, such as a managed file it compared; None outside a
    tool call."""
    package_read: PackageRead | None = field(default=None, compare=False, repr=False)
    """Where a source reports a file of the package it read, such as the supported FreeCAD list; None outside a
    tool call."""

    def display(self, path: Path) -> str:
        """``path`` as a plan shows it, with ``~`` for the home folder."""
        return display_path(path, self.home)


@dataclass(frozen=True)
class StepDone:
    """The step did what it planned. ``written`` names each file it wrote, as :func:`display_path` shows it."""

    written: tuple[str, ...] = ()


@dataclass(frozen=True)
class StepSkipped:
    """The step's precondition doesn't hold, such as the main-line step outside a git repository."""

    reason: str


@dataclass(frozen=True)
class StepFailed:
    """The step failed. ``code`` is the finding code of this kind of failure and ``fix`` what to run next, distinct
    for each kind (FR-036). ``refused_sha256`` marks a download refused on its pinned SHA-256 (FR-034)."""

    code: str
    fix: str
    refused_sha256: bool = False


type StepOutcome = StepDone | StepSkipped | StepFailed


class StepSource(Protocol):
    """One owner's setup steps (data-model.md, Runtime entities)."""

    @property
    def name(self) -> str:
        """The source's stable id, in the step-id form, which a finding names."""
        ...

    def plan(self, context: SetupContext) -> Sequence[SetupStep]:
        """The steps that would install what this source finds missing, each ``planned``, in the order they
        run; empty when nothing is. It reads and never writes. Its destinations, the main-line branch and its
        downloads' URL and SHA-256 are what the plan digest binds, so it must plan the same steps for the same
        machine. It raises when it can't tell what is missing."""
        ...

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        """Run one of the automatic steps this source planned, a copy of it."""
        ...


@runtime_checkable
class BoundSource(Protocol):
    """A source whose steps run what the plan read then, beyond the fields a step shows: a provider's launch. It
    plans each step with a binding, which the plan digest binds too, so consent covers it, and its run is given the
    binding the plan it runs read, to refuse a step whose subject changed since (PR #1804 review r1)."""

    def plan_bound(self, context: SetupContext) -> Sequence[tuple[SetupStep, str | None]]:
        """``StepSource.plan``, each step with its binding, read with it."""
        ...

    def run_bound(self, step: SetupStep, context: SetupContext, bound: str | None) -> StepOutcome:
        """``StepSource.run`` of a step the plan bound to ``bound``."""
        ...


@runtime_checkable
class NotingSource(Protocol):
    """A source that also says what its plan leaves out, as ``info`` findings, such as why it plans no step. The
    planner asks it after ``plan``, on the same context, and shows the findings with the plan."""

    def notes(self, context: SetupContext) -> Sequence[Finding]:
        """The findings for the plan this source just made on ``context``."""
        ...


@dataclass(frozen=True)
class SetupOutcome:
    """The result of one ``env.setup`` call. ``refusal`` is the reason code of a refused call, and ``result``
    then holds the plan as it is now, with every step ``planned``. A plan that couldn't be made in full, from its
    first call on, is refused with ``setup.source_failed``. ``findings`` come in the order they arose: a failed step's finding, the declined download's warning, or the refusal's. ``written``
    names each file the run's steps wrote."""

    result: SetupResult
    findings: tuple[Finding, ...] = ()
    refusal: str | None = None
    written: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Planned:
    source: StepSource
    step: SetupStep
    bound: str | None = None
    """The binding a ``BoundSource`` planned ``step`` with, which the digest binds and its run is given."""


@dataclass(frozen=True)
class _Plan:
    context: SetupContext
    planned: tuple[_Planned, ...]
    findings: tuple[Finding, ...]
    refusal: str | None

    @property
    def steps(self) -> list[SetupStep]:
        return [item.step.model_copy(deep=True) for item in self.planned]

    @property
    def digest(self) -> str:
        # STUB(bhn-mol-rk7c.10): the document the digest hashes isn't in the contract yet; that bead pins it.
        return canonical_sha256(
            {"project_root": str(self.context.root), "steps": [_bound(item) for item in self.planned]}
        )

    def result(
        self, steps: list[SetupStep] | None = None, applied: bool = False, unavailable: Sequence[str] = ()
    ) -> SetupResult:
        return SetupResult(
            applied=applied,
            project_root=self.context.display(self.context.root),
            steps=self.steps if steps is None else steps,
            unavailable=list(unavailable),
            plan_sha256=self.digest,
        )


class SetupPlanner:
    """Plans and runs the steps of ``sources``, in their order, for the ``env.setup`` body."""

    def __init__(
        self,
        sources: Iterable[StepSource],
        home: Path | None,
        opener: Opener | None = None,
        reported: Reported | None = None,
        package_read: PackageRead | None = None,
    ) -> None:
        self._sources = tuple(sources)
        self._home = home
        self._opener = opener
        self._reported = reported
        self._package_read = package_read

    def plan(self, root: Path) -> SetupOutcome:
        """The plan for the project at ``root``, running nothing: the first call of research R8."""
        plan = self._plan(root)
        return SetupOutcome(plan.result(), plan.findings, plan.refusal)

    def call(self, root: Path, arguments: SetupInput) -> SetupOutcome:
        """One ``env.setup`` call for the project at ``root``: the plan, a refusal, or the run of the plan."""
        plan = self._plan(root)
        if plan.refusal is not None:
            return SetupOutcome(plan.result(), plan.findings, plan.refusal)
        if (arguments.apply or arguments.download_freecad) and not arguments.consent:
            message = "Setup changes nothing without consent to the plan."
            retry = setup_command(plan.result().project_root, "--yes")
            return _refused(plan, CONSENT_MISSING, message, f"Run {retry}, or answer yes at its prompt.")
        if not arguments.apply:
            return SetupOutcome(plan.result(), plan.findings)
        if arguments.plan_sha256 != plan.digest:
            message = "The plan changed after it was reviewed, so no step ran."
            again = setup_command(plan.result().project_root)
            return _refused(plan, PLAN_CHANGED, message, f"Review the new plan, then run {again} again.")
        return _Run(plan, arguments.download_freecad).outcome()

    def _plan(self, root: Path) -> _Plan:
        resolved, cause = _resolved_root(root)
        context = SetupContext(
            resolved,
            self._home,
            opener=self._opener,
            reported=self._reported,
            package_read=self._package_read,
        )
        if cause is not None:
            return _Plan(context, (), (_root_failure(cause),), SOURCE_FAILED)
        planned: list[_Planned] = []
        findings: list[Finding] = []
        for source in self._sources:
            steps, failure = _source_steps(source, context, {item.step.id for item in planned})
            planned += [_Planned(source, step, bound) for step, bound in steps]
            findings += [] if failure is None else [failure]
        findings = findings or _notes(self._sources, context)
        failed = any(finding.code == SOURCE_FAILED for finding in findings)
        return _Plan(context, tuple(planned), tuple(findings), SOURCE_FAILED if failed else None)


class _Freecad(Enum):
    """Whether FreeCAD is there for a step that needs it, and if not, why."""

    PRESENT = "present"
    PENDING = "pending"
    DECLINED = "declined"
    FAILED = "failed"
    REFUSED = "refused"
    ABSENT = "absent"


_NEEDS_FREECAD = {
    _Freecad.PENDING: "It needs FreeCAD, and the download hasn't run.",
    _Freecad.DECLINED: "It needs FreeCAD, and the download was declined.",
    _Freecad.FAILED: "It needs FreeCAD, and the download failed.",
    _Freecad.REFUSED: "It needs FreeCAD, and the download was refused on its SHA-256.",
    _Freecad.ABSENT: "It needs FreeCAD, and no supported FreeCAD is there to download.",
}


class _Run:
    """One run of a plan the user consented to."""

    def __init__(self, plan: _Plan, download_freecad: bool) -> None:
        self.plan = plan
        self.download_freecad = download_freecad
        self.solver_unmet = False
        ids = {item.step.id for item in plan.planned}
        if FREECAD_DOWNLOAD_STEP in ids:
            self.freecad = _Freecad.PENDING
        else:
            self.freecad = _Freecad.ABSENT if FREECAD_MANUAL_STEP in ids else _Freecad.PRESENT
        self.ran = False
        self.findings: list[Finding] = list(plan.findings)
        self.written: list[str] = []

    def outcome(self) -> SetupOutcome:
        steps = [self._take(item) for item in self.plan.planned]
        unavailable = () if self.freecad is _Freecad.PRESENT else WITHOUT_FREECAD
        unverified = any(finding.code == SOLVER_UNVERIFIED for finding in self.findings)
        if (self.solver_unmet or unverified) and "FEA" not in unavailable:
            unavailable = (*unavailable, "FEA")
        result = self.plan.result(steps, self.ran, unavailable)
        return SetupOutcome(result, tuple(self.findings), None, tuple(self.written))

    def _take(self, item: _Planned) -> SetupStep:
        step = item.step
        if step.kind is StepKind.manual:
            self.solver_unmet = self.solver_unmet or step.id.startswith(SOLVER_STEP_PREFIX)
            return step.model_copy(deep=True)
        if step.id == FREECAD_DOWNLOAD_STEP and not self.download_freecad:
            self.freecad = _Freecad.DECLINED
            self.findings.append(_declined_warning())
            return _settled(step, StepState.skipped, skip_reason=_DECLINED)
        if step.needs_freecad and self.freecad is not _Freecad.PRESENT:
            return _settled(step, StepState.skipped, skip_reason=_NEEDS_FREECAD[self.freecad])
        self.ran = True
        outcome, cause = _invoke(item, self.plan.context)
        if step.id == FREECAD_DOWNLOAD_STEP:
            self.freecad = _freecad_after(outcome)
        return self._settle(step, outcome, cause)

    def _settle(self, step: SetupStep, outcome: StepOutcome, cause: str | None) -> SetupStep:
        match outcome:
            case StepDone(written=written):
                self.written += written
                return _settled(step, StepState.done)
            case StepSkipped(reason=reason):
                return _settled(step, StepState.skipped, skip_reason=reason)
            case StepFailed(fix=fix) as failed:
                self.findings.append(_step_failure(step, failed.code, fix, cause))
                return _settled(step, StepState.failed, fix=fix)


def _source_steps(
    source: StepSource, context: SetupContext, taken: set[str]
) -> tuple[list[tuple[SetupStep, str | None]], Finding | None]:
    """The steps ``source`` plans, each rebuilt from its JSON with the binding a ``BoundSource`` planned it with,
    or none and the finding of why they can't be planned. Reading, checking and copying them all happen inside the
    source's boundary, so a step that can't even be serialised fails its source, never the plan."""
    try:
        if isinstance(source, BoundSource):
            pairs = list(source.plan_bound(context))
        else:
            pairs = [(step, None) for step in source.plan(context)]
        steps = _normalised([step for step, _bound in pairs], taken)
    except Exception as error:  # A source that can't tell what is missing fails the plan, never empties it.
        return [], _source_failure(source, _cause(error))
    if steps is None or not all(bound is None or isinstance(bound, str) for _step, bound in pairs):
        return [], _source_failure(source, "a step the contract refuses")
    return [(step, bound) for step, (_step, bound) in zip(steps, pairs, strict=True)], None


def _notes(sources: Sequence[StepSource], context: SetupContext) -> list[Finding]:
    """The notes of each source that gives them, in source order. A source whose notes can't be made fails the
    plan with its ``setup.source_failed`` finding, in place of all the notes."""
    notes: list[Finding] = []
    for source in sources:
        if not isinstance(source, NotingSource):
            continue
        try:
            given = list(source.notes(context))
        except Exception as error:  # A source that can't say what it left out fails the plan.
            return [_source_failure(source, _cause(error))]
        if not all(isinstance(note, Finding) for note in given):
            return [_source_failure(source, "a note the contract refuses")]
        notes += given
    return notes


def _normalised(planned: Iterable[object], taken: set[str]) -> list[SetupStep] | None:
    """Each of ``planned`` as a new ``SetupStep`` validated from its JSON, or None when one isn't a ``planned``
    step the ``env/setup`` contract accepts, with its ``if``/``then`` rules, which the generated model leaves
    out (the branch on ``record.main_line`` only, no destination on a manual step), or repeats a step id."""
    copies: list[SetupStep] = []
    ids = set(taken)
    for step in planned:
        if not isinstance(step, SetupStep):
            return None
        document = step.model_dump(mode="json", exclude_none=True)
        if violations(_STEP_SCHEMA, document):
            return None
        copy = SetupStep.model_validate(document)
        if copy.state is not StepState.planned or copy.id in ids:
            return None
        ids.add(copy.id)
        copies.append(copy)
    return copies


def _invoke(item: _Planned, context: SetupContext) -> tuple[StepOutcome, str | None]:
    """The outcome of running ``item``, and the errno or exception name when its source raised."""
    step = item.step.model_copy(deep=True)
    try:
        if isinstance(item.source, BoundSource):
            outcome = item.source.run_bound(step, context, item.bound)
        else:
            outcome = item.source.run(step, context)
    except OSError as error:
        return StepFailed(STEP_FAILED, _OS_ERROR_FIX), _cause(error)
    except Exception as error:  # A step's source failing fails that step only (FR-035).
        return StepFailed(STEP_FAILED, _ERROR_FIX), _cause(error)
    if _wellformed(outcome):
        return outcome, None
    return StepFailed(STEP_FAILED, _ERROR_FIX), "an outcome setup doesn't know"


def _wellformed(outcome: object) -> bool:
    """Whether ``outcome`` is one the planner knows, each field of the type it declares: a source is typed
    only by convention, and a field of another type would fail the finding or the step it fills."""
    match outcome:
        case StepDone(written=tuple() as written):
            return all(isinstance(path, str) for path in written)
        case StepSkipped(reason=str() as reason):
            return bool(reason)
        case StepFailed(code=str() as code, fix=str() as fix, refused_sha256=bool()):
            return bool(fix) and not violations(_FINDING_CODE_SCHEMA, code)
        case _:
            return False


_FINDING_CODE_SCHEMA = contract_id("common/finding.schema.json#/$defs/FindingCode")


def _freecad_after(outcome: StepOutcome) -> _Freecad:
    match outcome:
        case StepDone():
            return _Freecad.PRESENT
        case StepFailed(refused_sha256=True):
            return _Freecad.REFUSED
        case _:
            return _Freecad.FAILED


def _settled(step: SetupStep, state: StepState, **fields: str) -> SetupStep:
    return step.model_copy(deep=True, update={"state": state, **fields})


def _bound(item: _Planned) -> dict[str, JsonValue]:
    """What the plan digest binds of ``item``'s step (``env/setup`` 0.1.0, ``SetupResult.plan_sha256``), with the
    binding its source planned it with, such as a provider's launch digest, when it has one."""
    # STUB(bhn-mol-rk7c.10): this per-step layout is the planner's until that bead pins it in the contract.
    step = item.step
    downloads: list[JsonValue] = [{"url": each.url, "sha256": each.sha256} for each in step.downloads or ()]
    bound: dict[str, JsonValue] = {
        "id": step.id,
        "kind": step.kind.value,
        "destination": step.destination,
        "branch": step.branch,
        "downloads": downloads,
    }
    if item.bound is not None:
        bound["bound"] = item.bound
    return bound


def _resolved_root(root: Path) -> tuple[Path, str | None]:
    """``root`` resolved, which is what the plan digest binds, and None; or ``root`` as given and why it can't be
    resolved, such as a symbolic-link loop. The planner then refuses before any source runs."""
    try:
        return root.resolve(strict=True), None
    except (OSError, RuntimeError) as error:  # RuntimeError: a symbolic-link loop, before Python 3.13.
        return root, type(error).__name__


def _cause(error: BaseException) -> str:
    """An errno name, such as EACCES, a provider host's finding code, such as ``infra.provider.manifest_changed``,
    or the exception's type name: never its text, which can hold a host path."""
    if isinstance(error, ProviderFailure):
        return error.code
    number = getattr(error, "errno", None)
    if isinstance(error, OSError) and isinstance(number, int) and number in errno.errorcode:
        return errno.errorcode[number]
    return type(error).__name__


def _refused(plan: _Plan, code: str, message: str, action: str) -> SetupOutcome:
    finding = Finding.model_validate(
        {"code": code, "severity": Severity.error, "message": message, "action": action, "subject": _TOOL}
    )
    return SetupOutcome(plan.result(), (finding,), code)


def _root_failure(cause: str) -> Finding:
    message = f"Setup can't resolve the project folder ({cause}), so it made no plan."
    action = "Check that the project folder exists and is not a broken link, then run benchhand setup again."
    fields = {"code": SOURCE_FAILED, "severity": Severity.error, "message": message, "action": action}
    return Finding.model_validate(fields | {"subject": _TOOL})


def _source_failure(source: StepSource, cause: str) -> Finding:
    message = f"A setup step source couldn't plan its steps ({cause}), so the plan isn't complete."
    fields = {"code": SOURCE_FAILED, "severity": Severity.error, "message": message, "action": _ERROR_FIX}
    return Finding.model_validate(fields | _subject(source.name))


def _declined_warning() -> Finding:
    unavailable = ", ".join(WITHOUT_FREECAD[:-1]) + " and " + WITHOUT_FREECAD[-1]
    message = f"The FreeCAD download was declined, so {unavailable} stay unavailable until a supported FreeCAD is present."
    fields = {"code": FREECAD_DECLINED, "severity": Severity.warning, "message": message}
    return Finding.model_validate(fields | {"action": _FREECAD_FIXES, "subject": FREECAD_DOWNLOAD_STEP})


def _step_failure(step: SetupStep, code: str, fix: str, cause: str | None) -> Finding:
    message = f"The step {step.id} failed." if cause is None else f"The step {step.id} failed ({cause})."
    fields = {"code": code, "severity": Severity.error, "message": message, "action": fix, "subject": step.id}
    return Finding.model_validate(fields)


def _subject(name: object) -> dict[str, str]:
    """A source's name as a finding's subject when it is a plain id, else the tool's: a source can name itself
    anything."""
    if isinstance(name, str) and name and not violations(_FINDING_CODE_SCHEMA, name + ".source"):
        return {"subject": name}
    return {"subject": _TOOL}


def setup_command(project: str, *flags: str) -> str:
    """The command that runs setup again for ``project``, as the plan shows it (``~`` for the home folder), with
    ``flags``. It names ``--project``, since the command is run from anywhere: without it, the call that was given a
    folder would be refused outside that folder (``cli.project_required``; bead bhn-1m7qy)."""
    return project_command(("setup", *flags), project)


def project_command(words: Sequence[str], project: str) -> str:
    """The ``benchhand`` command of ``words`` with ``--project`` for ``project``, which is quoted for a shell, with the
    leading ``~/`` left bare so the shell still expands it."""
    if project == "~":
        folder = "~"
    elif project.startswith("~/"):
        folder = "~/" + shlex.quote(project[2:])
    else:
        folder = shlex.quote(project)
    return " ".join(["benchhand", *words, "--project", folder])


def display_path(path: Path, home: Path | None) -> str:
    """``path`` as setup shows it: ``~`` for the home folder and ``~/…`` below it (FR-065), else the path."""
    if home is not None and path == home:
        return "~"
    if home is not None and path.is_relative_to(home):
        return "~/" + path.relative_to(home).as_posix()
    return path.as_posix()


def render_plan(outcome: SetupOutcome) -> str:
    """The plan as the user approves it, at the prompt or in what ``--yes`` prints before it applies (FR-067):
    the root, and each step with its id, why it is needed, its destination, its branch and each download's
    URL, SHA-256 and size when known. A plan that couldn't be made in full says so, and is never "Nothing to set
    up", which only a complete plan with no step is. Every value has its control characters escaped, so none
    can rewrite the terminal."""
    result = outcome.result
    root = _escaped(result.project_root)
    complete = outcome.refusal != SOURCE_FAILED
    if complete and not result.steps:
        return f"Nothing to set up for {root}.\n"
    end = ":" if result.steps else "."
    lines = [f"Setup plan for {root}{end}" if complete else f"The setup plan for {root} is incomplete{end}"]
    if not complete:
        lines.append("Setup can't apply it until what its findings name is fixed.")
    for number, step in enumerate(result.steps, 1):
        lines += _step_lines(number, step)
    return "\n".join(lines) + "\n"


def _step_lines(number: int, step: SetupStep) -> list[str]:
    kind = "you run this step yourself" if step.kind is StepKind.manual else "setup runs this step"
    lines = [
        f"{number}. {_escaped(step.title)} ({kind})",
        f"   Step: {_escaped(step.id)}",
        f"   Why: {_escaped(step.reason)}",
    ]
    if step.destination is not None:
        lines.append(f"   Writes to: {_escaped(step.destination)}")
    if step.branch is not None:
        lines.append(f"   Records the branch: {_escaped(step.branch)}")
    for download in step.downloads or ():
        size = "" if download.size_bytes is None else f" ({download.size_bytes:,} bytes)"
        lines.append(f"   Downloads {_escaped(download.name)}{size} from {_escaped(download.url)}")
        lines.append(f"     SHA-256 {_escaped(download.sha256)}")
    return lines


def _escaped(text: str) -> str:
    """``text`` with each backslash doubled, and each control, format or line-separator character, such as an
    escape, a newline or a bidirectional override, written as its ``\\x``, ``\\u`` or ``\\U`` escape."""
    return "".join(_escape(char) for char in text)


def _escape(char: str) -> str:
    if char == "\\":
        return "\\\\"
    if unicodedata.category(char) not in ("Cc", "Cf", "Zl", "Zp"):
        return char
    code = ord(char)
    if code <= 0xFF:
        return f"\\x{code:02x}"
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"
