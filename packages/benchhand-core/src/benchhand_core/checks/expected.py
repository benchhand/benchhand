# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The check registry and the expected set of a build (design-v8.7 §2 Check results, §14 M3.2; C-01).

The registry declares which (check, subject) pairs apply to a version: the core checks, and the checks each made
part's process expects. Every applicable pair is expected, whatever ``flow.toml``'s check lists say, so an
empty list or a missing ``[build]`` drops nothing. A pair its milestone's list leaves out is still expected and is marked
``excluded``: the build doesn't dispatch it, and matching records it as ``unknown`` with ``check.excluded``.

A pair may be declared inapplicable, with the reason. Only such a pair may end ``not_applicable`` (C-09); the
matching in :mod:`benchhand_core.checks.matching` turns any other ``not_applicable`` into ``unknown``.

A check whose implementation is deferred to a later bead is still expected, so it can't drop out of the aggregate in
silence. Each one in :data:`DEFERRED` gives one pair on :data:`PROJECT` when the loaded record makes it applicable, as
§2 Expected set derives it, whatever the lists say: ``no_interference`` for two or more placed solids, expanded
to one pair per two scene occurrences, ``<a>+<b>`` by instance path (:func:`_interference_subjects`),
``fea.strength`` and ``fea.stiffness`` for each load case of a made part (two pairs per case, on ``<PN>/<case>``),
and, when no made part declares a load case, each one a list names on :data:`PROJECT`, declared inapplicable with
``fea.no_load_case``, as there is nothing to analyse, and the release's own checks for every
build. ``cad.document`` is a core check, once per build on :data:`PROJECT` (design-v8.7 §22, M4.21). ``joint_sweep`` is expanded per joint: ``<joint>/low`` and ``<joint>/high`` for each revolute or prismatic
joint, and each fixed joint by its id, declared inapplicable with ``joint.fixed`` (C-23), so a record with only fixed
joints still expects each one. ``drawing.sheet`` is expanded per made part with a ``[drawing]`` table, on its part
number (design-v8.7 §10), and on each made part with none that needs a sheet, one a fit interface states an ISO 286
class or limits for, since no maker gets them otherwise: that pair has the gap ``no_sheet``, which no result fills, so
it reads ``unknown`` with ``drawing.sheet_missing`` and the release's ``build_checks`` lists it to waive (bead
bhn-fy1tc). The one exception is a custom flow whose milestone leaves ``drawing.sheet`` out: there the pair reads
``check.excluded``, as every pair of a check the flow leaves out does, since the flow's choice is why no result is
due; the pair stays ``unknown`` and the release still lists it to waive. With no subject, one a list names stands
on :data:`PROJECT`, declared inapplicable with
``drawing.no_sheet``; and ``drawing.limit_source`` per stated limit such a sheet draws, on ``<PN>/<IF-nnn>``
(C-10). ``mount`` is expanded per fixed joint that declares a mount, on the joint's id; a
joint without one has no pair (design-v8.7 §2, O28). ``motion.hold`` is expanded per held joint of each motion case,
on ``<case>/<joint>`` (design-v8.8 M6.9a). ``assembly.tool_reach`` is expanded per assembly step with ``tool_access``,
on the step's id (design-v8.8 M6.7b), and ``assembly.insertion_access`` per step whose kind installs a part, on the step's
id (bead bhn-i1lhf). A list may still add one the record doesn't make applicable, and then it
stands on :data:`PROJECT`; so does a listed ``joint_sweep`` or ``mount`` of a record with no joint, or no mount. With
no result the pair is ``unknown`` with ``check.not_built``, or with ``check.excluded`` when its list leaves it
out. A subject the record names twice, such as two load cases of one part with one id, is ambiguous: it gives one
pair per check with the gap ``ambiguous``, which takes no result and is ``fail`` with ``check.subject_ambiguous``, so
one case's result can't credit the other.
A made part whose process has no registered plugin gives one pair named
after the process, such as ``fdm`` on the part, which an entry of that process's family, such as ``fdm.*``, names;
with no result it is ``unknown`` with ``process.unsupported`` (§2).

Later beads add their checks to :data:`CORE` (a scene pair, a joint's side), take them out of :data:`DEFERRED`, and
register process plugins in ``processes``; the expected set needs no other change."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from benchhand_contracts.models.process.check_result_schema import CheckResultMilestone
from benchhand_contracts.models.project.assembly_schema import AssemblyFile, ProjectJoint, ProjectJointType
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.interfaces_schema import ProjectInterface
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply

from benchhand_core.checks import features, fits, interference
from benchhand_core.kernel.scene import SceneRefusedError, build_scene
from benchhand_core.record.rules.steps.model import INSTALLING

__all__ = [
    "CORE",
    "CAD_DOCUMENT",
    "DEFERRED",
    "FEA_NO_LOAD_CASE",
    "JOINT_FIXED",
    "NO_SHEET",
    "SHEET_MISSING",
    "NO_STATED_LIMIT",
    "OUTPUTS_PRESENT",
    "PROJECT",
    "SWEEP_SIDES",
    "Parts",
    "Record",
    "CheckRegistry",
    "Deferred",
    "ExpectedPair",
    "Gap",
    "ExpectedSet",
    "declares_mount",
    "expected_set",
    "hold_subject",
    "load_case_subject",
    "names",
    "part_of",
    "insertion_subjects",
    "reach_subjects",
    "sweep_subject",
    "made_parts",
]

# The subject of a check that runs once per build. A part number never looks like it, so the two can't collide.
PROJECT = "project"
OUTPUTS_PRESENT = "outputs_present"
# The check of a build's FreeCAD document, once per build on PROJECT (design-v8.7 §22; M4.21).
CAD_DOCUMENT = "cad.document"
# The reason the registry declares ``joint_sweep`` inapplicable to a fixed joint: it has no travel to sweep (C-23).
JOINT_FIXED = "joint.fixed"
# The reason the registry declares ``fea.strength`` and ``fea.stiffness`` inapplicable to the project when a list
# names them and no made part declares a ``[[load_case]]``: FEA is per load case, so there is nothing to analyse
# (design-v8.7 §2 Expected set, §6 Static analysis).
FEA_NO_LOAD_CASE = "fea.no_load_case"
# The reason the registry declares ``drawing.limit_source`` inapplicable to the project when a list names it and no
# sheet draws a fit's stated limits: there is no limit whose source to check (design-v8.7 §10, C-10).
NO_STATED_LIMIT = "drawing.no_stated_limit"
# The reason the registry declares ``drawing.sheet`` inapplicable to the project when a list names it and no made part
# has a ``[drawing]`` table: a sheet is drawn per such part, so there is no sheet to draw (design-v8.7 §10, M4.12).
NO_SHEET = "drawing.no_sheet"
SHEET_MISSING = "drawing.sheet_missing"
# The two sides of a swept joint's ``nominal``, in the order the kernel gives them.
SWEEP_SIDES = ("low", "high")

Parts = Mapping[str, PartFile]


@dataclass(frozen=True)
class Record:
    """The loaded record a build plans from: its ``parts`` by part number, its merged ``assembly``, None when the
    project has no assembly file, and its ``interfaces`` by id, None when the caller gives none or the record's
    interfaces file is refused. An expected set made with none can't tell that the record names no feature, so it
    keeps ``features_present`` applicable and expects it."""

    parts: Parts
    assembly: AssemblyFile | None
    interfaces: Mapping[str, ProjectInterface] | None = None
    insertions: tuple[str, ...] | None = None
    """The subject of each step of the whole sequence, sub-build files' too, whose kind installs a part, as the
    build's insertion plan reads them, by the subject each step's result takes
    (:func:`benchhand_core.project.checks.order.installing_subjects`); None reads the merged ``assembly``'s steps by
    id."""


def part_of(record: Record, occ: str) -> str | None:
    """The part an interface end names: its occurrence's part, or the part of that number, else None."""
    placed = (record.assembly.occurrence or {}) if record.assembly is not None else {}
    occurrence = placed.get(occ)
    if occurrence is not None:
        return getattr(occurrence, "pn", None)
    return occ if occ in record.parts else None


# What a process plugin expects of one made part, by its part number, before dispatch: its check ids (design-v8.7
# §6, ``expected``), each with the reason the registry declares it inapplicable to the part, else None (C-09).
ProcessChecks = Callable[[str, PartFile], Mapping[str, str | None]]
# Why a pair can't get a result from this build: its check isn't built yet, its part's process has no plugin, or the
# record names its subject twice, so no result can be told to be of one of them.
Gap = Literal["not_built", "unsupported", "ambiguous", "no_sheet"]


@dataclass(frozen=True)
class ExpectedPair:
    """One (check, subject) the build expects exactly one result for. ``inapplicable`` is the reason the registry
    declares the check inapplicable to the subject, else None; ``excluded`` is true when the list of its ``milestone``
    leaves it out. A check belongs to the milestone whose list names it: ``outputs_present`` to ``release``, though a
    build computes it. ``gap`` says why no result can come yet: a deferred check, a process with no plugin, or a
    subject the record names twice."""

    check: str
    subject: str
    inapplicable: str | None = None
    excluded: bool = False
    milestone: CheckResultMilestone = CheckResultMilestone.build
    gap: Gap | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.check, self.subject)


@dataclass(frozen=True)
class ExpectedSet:
    """Every pair the build expects, in the registry's order."""

    pairs: tuple[ExpectedPair, ...]

    def built(self, check: str) -> ExpectedSet:
        """The set of a build that ran ``check``, whose bead is built though the registry still defers it: its pairs
        have no ``not_built`` gap, so a subject the check gave no result for reads ``check.not_run``, not
        ``check.not_built``. A build that dispatched nothing for it keeps the set as it is."""
        return ExpectedSet(
            tuple(
                replace(pair, gap=None) if pair.check == check and pair.gap == "not_built" else pair
                for pair in self.pairs
            )
        )

    @property
    def to_dispatch(self) -> tuple[ExpectedPair, ...]:
        """The pairs a build runs: not left out of its list, not declared inapplicable, and with a check to run."""
        return tuple(
            pair
            for pair in self.pairs
            if not pair.excluded and pair.inapplicable is None and pair.gap is None
        )


def made_parts(parts: Parts) -> list[tuple[str, PartFile]]:
    """The parts the build makes, by part number."""
    return [(pn, part) for pn, part in sorted(parts.items()) if part.supply is PartSupply.make]


def load_case_subject(pn: str, case: str) -> str:
    """The subject of ``fea.strength`` and ``fea.stiffness`` on the load case ``case`` of the part ``pn``, as
    ``<PN>/<case>`` (design-v8.7 §2 Expected set, §6), like a joint side's ``<joint>/low``."""
    return f"{pn}/{case}"


def sweep_subject(joint: str, side: str) -> str:
    """The subject of ``joint_sweep`` on one side of ``joint``, as ``<joint>/low`` or ``<joint>/high`` (design-v8.7
    §6 Motion sweeps), like a load case's ``<PN>/<case>``."""
    return f"{joint}/{side}"


def hold_subject(case: str, joint: str) -> str:
    """The subject of ``motion.hold`` on the held joint ``joint`` of the motion case ``case``, as ``<case>/<joint>``
    (design-v8.8 M6.9a), like a joint side's ``<joint>/low``: a held joint's drift has its joint's unit, so each
    one is judged on its own."""
    return f"{case}/{joint}"


def _readback(parts: Parts) -> list[ExpectedPair]:
    return [ExpectedPair("readback", pn) for pn, _ in made_parts(parts)]


def _mass_target(parts: Parts) -> list[ExpectedPair]:
    return [
        ExpectedPair("mass_target", pn) for pn, part in made_parts(parts) if part.mass_target_g is not None
    ]


def _outputs_present(parts: Parts) -> list[ExpectedPair]:
    return [ExpectedPair(OUTPUTS_PRESENT, PROJECT, milestone=CheckResultMilestone.release)]


def _cad_document(parts: Parts) -> list[ExpectedPair]:
    """One pair per build on :data:`PROJECT`, whatever a list says (design-v8.7 §22, The check in the build): a build
    with no document result, such as a build of some parts, reads ``check.not_run``."""
    return [ExpectedPair(CAD_DOCUMENT, PROJECT)]


# The core checks, each giving its applicable pairs for the version's parts.
CORE: tuple[Callable[[Parts], list[ExpectedPair]], ...] = (
    _readback,
    _mass_target,
    _outputs_present,
    _cad_document,
)


# Whether the loaded record makes a deferred check applicable (design-v8.7 §2 Expected set).
Applies = Callable[[Record], bool]


def _every_build(record: Record) -> bool:
    return True


def _placed_solids(record: Record) -> bool:
    """Two or more placements, so the scene has a pair for ``no_interference``. Each occurrence that places a part or
    a subassembly counts once: a count above the scene's only expects a pair that then reads unknown."""
    placed = (record.assembly.occurrence or {}) if record.assembly is not None else {}
    return len(placed) >= 2


def _limit_subjects(record: Record) -> list[str]:
    """``drawing.limit_source`` subjects: ``<PN>/<IF-nnn>`` for each stated limit a sheet of a made part draws
    (design-v8.7 §10, C-10), in part-number and interface order."""
    found = []
    for pn, part in made_parts(record.parts):
        if part.drawing is None:
            continue
        stated, _ = fits.part_fits(pn, record.interfaces or {}, lambda occ: part_of(record, occ))
        found += [
            fits.limit_subject(pn, each.interface)
            for each in fits.drawn_limits(stated, fits.fitted_sizes(part, stated))
        ]
    return found


def _limit_inapplicable(record: Record, subject: str) -> str | None:
    """The pair a list adds on PROJECT stands only when no sheet draws a stated limit, so there is no source to
    check. A limit's ``<PN>/<IF-nnn>`` holds a slash, so it is never PROJECT."""
    return NO_STATED_LIMIT if subject == PROJECT else None


def _sheet_subjects(record: Record) -> list[str]:
    """``drawing.sheet`` subjects: each made part whose ``part.toml`` has a ``[drawing]`` table (design-v8.7 §10 Part
    sheets, M4.12), and each that needs one and has none (:func:`needs_sheet`), in part-number order."""
    return [
        pn for pn, part in made_parts(record.parts) if part.drawing is not None or needs_sheet(record, pn)
    ]


def needs_sheet(record: Record, pn: str) -> bool:
    """Whether the made part ``pn`` needs a part sheet: a fit interface states an ISO 286 class or limits for one of
    its ends, which only a sheet carries to a maker (bead bhn-fy1tc)."""
    stated, _ = fits.part_fits(pn, record.interfaces or {}, lambda occ: part_of(record, occ))
    return bool(stated)


def _sheet_inapplicable(record: Record, subject: str) -> str | None:
    """The pair a list adds on PROJECT stands only when no made part has a ``[drawing]`` table or needs one, so there
    is no sheet to draw. A part number never looks like PROJECT."""
    return NO_SHEET if subject == PROJECT else None


def _sheet_gap(record: Record, subject: str) -> Gap | None:
    """The gap of a made part's pair when it needs a sheet and its ``part.toml`` has no ``[drawing]`` table: no build
    can draw one, so it reads ``unknown`` with ``drawing.sheet_missing`` (bead bhn-fy1tc)."""
    part = record.parts.get(subject)
    return "no_sheet" if part is not None and part.drawing is None else None


# The subjects a deferred check expands to for the loaded record, one pair each.
Subjects = Callable[[Record], Sequence[str]]
# The reason the registry declares a deferred check inapplicable to one of its subjects, else None (C-09).
Inapplicable = Callable[[Record, str], str | None]


def _joints(record: Record) -> Mapping[str, ProjectJoint]:
    return (record.assembly.joint or {}) if record.assembly is not None else {}


def _sweep_subjects(record: Record) -> list[str]:
    """``joint_sweep`` subjects in the record's joint order: both sides of a revolute or prismatic joint, and a fixed
    joint by its id. A record with only fixed joints still gives each one, so its results are never unexpected."""
    found: list[str] = []
    for joint_id, joint in _joints(record).items():
        if joint.type is ProjectJointType.fixed:
            found.append(joint_id)
        else:
            found.extend(sweep_subject(joint_id, side) for side in SWEEP_SIDES)
    return found


def declares_mount(joint: ProjectJoint) -> bool:
    """Whether ``joint`` declares a mount: a fixed joint whose ``mount`` names a point. A mount on another joint type
    or without a point is the ``schema`` save check's finding, and gets no ``mount`` result (design-v8.7 §2, O28)."""
    return joint.type is ProjectJointType.fixed and joint.mount is not None and joint.mount.point is not None


def _mount_subjects(record: Record) -> list[str]:
    """``mount`` subjects: the id of each fixed joint that declares a mount, in the record's joint order. A joint
    without one gets no pair, so it has no result either."""
    return [joint_id for joint_id, joint in _joints(record).items() if declares_mount(joint)]


def _sweep_inapplicable(record: Record, subject: str) -> str | None:
    """A fixed joint has no travel to sweep. A joint id holds no slash, so it can't be the subject of a side."""
    joint = _joints(record).get(subject)
    return JOINT_FIXED if joint is not None and joint.type is ProjectJointType.fixed else None


def _load_case_subjects(record: Record) -> list[str]:
    """``<PN>/<case>`` for each load case of each made part, in part-number order and the order the part lists them.
    A part that repeats an id gives its subject twice, which the expected set marks ambiguous."""
    return [
        load_case_subject(pn, case.id)
        for pn, part in made_parts(record.parts)
        for case in part.load_case or []
    ]


def _fea_inapplicable(record: Record, subject: str) -> str | None:
    """FEA is per load case, so the pair a list adds on PROJECT, which stands only when no made part declares one,
    has nothing to analyse. A load case's ``<PN>/<case>`` holds a slash, so it is never PROJECT."""
    return FEA_NO_LOAD_CASE if subject == PROJECT else None


def _hold_subjects(record: Record) -> list[str]:
    """``<case>/<joint>`` for each held joint of each motion case, in the record's order. A case id given twice gives
    its subjects twice, which the expected set marks ambiguous."""
    cases = (record.assembly.motion_case or []) if record.assembly is not None else []
    return [hold_subject(case.id, joint) for case in cases for joint in case.held]


def _interference_subjects(record: Record) -> list[str]:
    """``<a>+<b>`` for each pair of the record's scene, in scene order (:func:`~benchhand_core.checks.interference.scene_pairs`).
    A record whose scene can't be made, or has more pairs than one request holds, gives none, so the check stands
    once on :data:`PROJECT` and is never credited."""
    if record.assembly is None:
        return []
    try:
        scene = build_scene("assembly", record.assembly, record.parts)
    except SceneRefusedError:
        return []
    return [f"{one}+{other}" for one, other in interference.scene_pairs(scene.instances)]


def _features_inapplicable(record: Record, subject: str) -> str | None:
    """``features_present`` has nothing to find in a record whose interfaces name no feature."""
    if record.interfaces is None:
        return None
    return (
        None
        if features.named_features(record.interfaces, record.assembly, record.parts)
        else features.NONE_NAMED
    )


def _names_features(record: Record) -> bool:
    """Whether ``features_present`` is applicable whatever the lists say: an interface end names a feature, or the
    record's interfaces can't be read (None), so no one can tell that none does."""
    if record.interfaces is None:
        return True
    return bool(features.named_features(record.interfaces, record.assembly, record.parts))


def reach_subjects(assembly: AssemblyFile | None) -> list[str]:
    """The id of each assembly step that declares a ``tool_access``, in the order of the sequence. A step id given twice
    gives its subject twice, which the expected set marks ambiguous. A step may be called :data:`PROJECT`: the check's
    placeholder stands on that subject only when this list is empty."""
    steps = (assembly.operation or []) if assembly is not None else []
    return [step.id for step in steps if step.tool_access]


def _reach_subjects(record: Record) -> list[str]:
    return reach_subjects(record.assembly)


def insertion_subjects(assembly: AssemblyFile | None) -> list[str]:
    """The id of each assembly step whose kind installs a part, in the order of the sequence. A step id given twice
    gives its subject twice, which the expected set marks ambiguous."""
    steps = (assembly.operation or []) if assembly is not None else []
    return [step.id for step in steps if step.kind.value in INSTALLING]


def _insertion_subjects(record: Record) -> list[str]:
    if record.insertions is not None:
        return list(record.insertions)
    return insertion_subjects(record.assembly)


@dataclass(frozen=True)
class Deferred:
    """A check the design declares and a later bead builds. ``applies`` says whether the loaded record makes it
    applicable, so it is expected whatever the lists say; None when the record can't, and then it is expected only
    when its ``milestone``'s list names it. ``subjects`` expands the check to one pair per subject of the record, and
    a record with any makes it applicable; with none, the check stands once on :data:`PROJECT`. A subject it gives
    more than once is one pair with the gap ``ambiguous``. ``inapplicable`` gives the reason a subject's pair can't
    be run, which then has no gap."""

    check: str
    milestone: CheckResultMilestone = CheckResultMilestone.build
    applies: Applies | None = None
    subjects: Subjects | None = None
    inapplicable: Inapplicable | None = None
    gap_of: Callable[[Record, str], Gap | None] | None = None
    """The gap of a subject no result of this build can fill, in place of ``not_built``, else None."""


_RELEASE = CheckResultMilestone.release

# The checks of design-v8.7 §§2, 5, 6, 10 and 22 that no bead has built yet. Each stands for all its subjects, on
# PROJECT, until its bead expands it per subject and takes it out of this table.
DEFERRED: tuple[Deferred, ...] = (
    Deferred("features_present", applies=_names_features, inapplicable=_features_inapplicable),
    Deferred("no_interference", applies=_placed_solids, subjects=_interference_subjects),
    Deferred("joint_sweep", subjects=_sweep_subjects, inapplicable=_sweep_inapplicable),
    Deferred("mount", subjects=_mount_subjects),
    Deferred("drawing.sheet", subjects=_sheet_subjects, inapplicable=_sheet_inapplicable, gap_of=_sheet_gap),
    Deferred(fits.LIMIT_CHECK, subjects=_limit_subjects, inapplicable=_limit_inapplicable),
    Deferred("fea.strength", subjects=_load_case_subjects, inapplicable=_fea_inapplicable),
    Deferred("fea.stiffness", subjects=_load_case_subjects, inapplicable=_fea_inapplicable),
    Deferred("motion.hold", subjects=_hold_subjects),
    Deferred("assembly.tool_reach", subjects=_reach_subjects),
    Deferred("assembly.insertion_access", subjects=_insertion_subjects),
    Deferred("save_checks", _RELEASE, _every_build),
    Deferred("build_checks", _RELEASE, _every_build),
    Deferred("requirements_met", _RELEASE, _every_build),
    Deferred("drift_accepted", _RELEASE),
    Deferred("machine_resolved", _RELEASE),
)


@dataclass(frozen=True)
class CheckRegistry:
    """The checks that apply: the ``core`` checks, for each process id the checks its plugin expects, and the
    ``deferred`` checks no bead has built yet."""

    core: tuple[Callable[[Parts], list[ExpectedPair]], ...] = CORE
    processes: Mapping[str, ProcessChecks] = field(default_factory=dict)
    deferred: tuple[Deferred, ...] = DEFERRED

    def pairs(self, parts: Parts) -> tuple[ExpectedPair, ...]:
        """Every applicable pair of ``parts``, a pair declared twice kept once. A process check the plugin declares
        inapplicable to a part carries the reason. A made part whose process has no plugin gets one pair named after
        the process, with the gap ``unsupported``."""
        found = [pair for declare in self.core for pair in declare(parts)]
        for pn, part in made_parts(parts):
            expects = self.processes.get(part.process or "")
            if expects is not None:
                declared = expects(pn, part).items()
                found.extend(ExpectedPair(check, pn, inapplicable=reason) for check, reason in declared)
            elif part.process is not None:
                found.append(ExpectedPair(part.process, pn, gap="unsupported"))
        return _unique(found)


def _unique(found: Iterable[ExpectedPair]) -> tuple[ExpectedPair, ...]:
    unique: dict[tuple[str, str], ExpectedPair] = {}
    for pair in found:
        unique.setdefault(pair.key, pair)
    return tuple(unique.values())


def names(entry: str, check: str) -> bool:
    """Whether a list entry names ``check``: the id itself, or ``<family>.*`` for each process check of the family,
    such as ``fdm.enclosure``. A wildcard never names a bare id, its family's own included, so ``outputs_present.*``
    doesn't name ``outputs_present``."""
    if entry.endswith(".*"):
        return check.startswith(entry[:-1])
    return entry == check


def _names_pair(entry: str, pair: ExpectedPair) -> bool:
    # The pair of a process with no plugin stands for that process's checks, so an entry of its family names it.
    if pair.gap == "unsupported":
        return entry.startswith(f"{pair.check}.")
    return names(entry, pair.check)


def _entries(flow: FlowFile | None, milestone: CheckResultMilestone) -> list[str]:
    table = getattr(flow, milestone.value, None)
    return list(table.checks) if table is not None else []


class _Lists:
    """Whether the lists of ``flow`` name a pair. The answer turns only on the pair's milestone, its check and
    whether it stands for a process with no plugin, so each is scanned once, however many subjects the check has."""

    def __init__(self, flow: FlowFile | None) -> None:
        self._flow = flow
        self._known: dict[tuple[CheckResultMilestone, str, bool], bool] = {}

    def name(self, pair: ExpectedPair) -> bool:
        key = (pair.milestone, pair.check, pair.gap == "unsupported")
        found = self._known.get(key)
        if found is None:
            found = any(_names_pair(entry, pair) for entry in _entries(self._flow, pair.milestone))
            self._known[key] = found
        return found


def _expand(pair: ExpectedPair, subjects: Sequence[str]) -> list[ExpectedPair]:
    """``pair`` on each of ``subjects`` in order, or on PROJECT when there are none. A subject given more than once
    is one pair, with the gap ``ambiguous``."""
    if not subjects:
        return [pair]
    counts = Counter(subjects)
    return [
        replace(pair, subject=subject, gap="ambiguous" if counts[subject] > 1 else pair.gap)
        for subject in counts
    ]


def _declare(each: Deferred, record: Record, pairs: list[ExpectedPair]) -> list[ExpectedPair]:
    """``pairs`` with the reason ``each`` declares a subject inapplicable, such a pair with no gap, as nothing runs,
    and else with the gap ``each`` gives a subject no result can fill."""
    found = pairs
    if each.gap_of is not None:
        gap_of = each.gap_of
        found = [replace(pair, gap=gap) if (gap := gap_of(record, pair.subject)) else pair for pair in found]
    if each.inapplicable is None:
        return found
    declared = [(pair, each.inapplicable(record, pair.subject)) for pair in found]
    return [
        replace(pair, inapplicable=reason, gap=None) if reason is not None else pair
        for pair, reason in declared
    ]


def _deferred(registry: CheckRegistry, record: Record, lists: _Lists) -> list[ExpectedPair]:
    """The pairs of each deferred check that the record makes applicable or that its list names: one per subject of
    a check that expands, else one on PROJECT."""
    found: list[ExpectedPair] = []
    for each in registry.deferred:
        subjects = list(each.subjects(record)) if each.subjects is not None else []
        applies = bool(subjects) or (each.applies is not None and each.applies(record))
        pair = ExpectedPair(each.check, PROJECT, milestone=each.milestone, gap="not_built")
        if applies or lists.name(pair):
            found.extend(_declare(each, record, _expand(pair, subjects)))
    return found


def expected_set(registry: CheckRegistry, record: Record, flow: FlowFile | None) -> ExpectedSet:
    """The pairs the build expects of ``record``: every applicable pair of the registry and each deferred check the
    record makes applicable, whatever the lists say, and each other deferred check a list names.

    A pair no entry of its milestone's list in ``flow`` names is marked excluded. An entry that names no registry
    check adds nothing here: the flow loader reports it as ``check.unknown_id``."""
    lists = _Lists(flow)
    found = _unique([*registry.pairs(record.parts), *_deferred(registry, record, lists)])
    return ExpectedSet(tuple(replace(pair, excluded=not lists.name(pair)) for pair in found))
