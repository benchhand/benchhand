# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_order`` save check: the order, closure and access rules of ADR-0021's steps over the TOML
layout (design-v8.7 §2, Assembly operations; §14, M4.9, bead bhn-hdcaj.9).

The rules are ``record/rules/assembly_steps.py``'s: ``sequence`` and ``check_order``, and the in-place obstacles of
``access_plan``. This module gives them the project as they read a record:

- **The steps** are those of each ``assembly/<sub>.toml`` in name order, then of ``assembly.toml``
  (``project.assembly.in_sequence``), each read by the one step normalizer with ``ProjectOperation``'s rules, as
  ``assembly_operations`` reads them, once the record's admission check (``too_large``: FR-055's 2,000 steps and
  10,000 ``retained_by`` ids) passes, before any is read. A sub-build whose unit is placed more than once is walked
  once per installed instance of it, and a unit install names the instance's build (``instances.py``):
  ``unit@placement`` as ``placements.py`` resolves it for ``assembly_operations`` too, a bare unit only while its
  build holds one instance. One that names no instance is undecided and moves or encloses nothing.
- **The inventory** is one occurrence per expanded part instance, as ``kernel/scene.py`` expands the assembly,
  each named ``@`` and its id, the occurrence's own while it has one instance, else its instance path, and a part
  number names the one occurrence that places it. An occurrence belongs to the build of the subassembly its
  ``parent`` names, so a ``bench`` unit owns that subassembly's occurrences; one in an instance of a sub-build that no
  step installs, while another is installed, belongs to none: it is in place in no build, so it is never the
  main build's base, and it is ``assembly.never_installed`` unless a main-build step installs it.
- **The facts** are the scene's effective roles, the ``existing`` parts, each joint's child (by instance path,
  once both ends resolve; a joint whose parent or child names no instance is dangling, so a unit-joining step that
  verifies it fails), and the ends of each interface of ``interfaces.toml`` (an occurrence id, each of its instances,
  or a part number). An end is read only once it is a string: one that isn't, a schema failure the save still
  records, names nothing, so the interface's ends are unresolved.

Each step gets one result, whose subject is its id, and the product one more, whose subject is ``PRODUCT``
(``check_order``'s ``assembly.order@op:<id>`` and ``assembly.order@product``). No step id is ``PRODUCT``, since an id
is lower case; a step whose id the schema refuses as ``PRODUCT`` takes its file and index as its subject instead. A
result passes when the declared sequence is possible, each step judged in its own build (``assembly_steps.py``
``check_order``); it fails with the rule's findings, and is ``unknown`` with ``order.undecided`` and the rule's
reason when a fact it needs is open. A place whose ``retained_by`` is an open fact is ``unknown`` too, with the
fact's reason: the field is complete (FR-017), but no step is known to hold the part. The product result's
``assembly.never_installed`` names the part number of each occurrence no step installs, and points at the
occurrence of an instance. It names, too, each occurrence a sub-build puts in place that never reaches the product,
as the shared rule, which judges each build alone, doesn't: one not carried into the main build by the first install
of its unit, one install after another, such as a unit built on the bench whose install names no instance.
A tool's reach is no fact the contract holds (``assembly.tsp``), so a save judges none: a build's
``assembly.tool_reach`` does (``checks/reach.py``, M6.7b), from this module's :func:`sequenced` walk.

No geometry is judged here. A pass says which parts are in place at each step, in its build, and that the sequence
puts each one in place once, into a receiver already there, before anything closes over it; it never says the part
can get there. ``access_plan`` names the obstacles of each part's path, but nothing here sweeps them: a build's
``assembly.insertion_access`` does, in the kernel (``checks/insertion.py``, bead bhn-i1lhf), from the same walk.
``lamp-fdm-steps`` passes here and fails that check: its bushing goes in after the head is seated, from the side the
clevis cheek covers.

Never a pass on what isn't judged. Every result is ``unknown``, with a named reason, when the sequence can't be
read as a whole (``order.steps_unread``: a step that breaks its kind's rules, or an ``operation`` that isn't an
array of tables), when the steps pass the admission check (``assembly.too_large``), when the assembly or a part
record it places doesn't load or the scene refuses it (``order.input_invalid``), when the sub-builds' steps, once per
instance of their units, pass ``instances.MAX_WALKED``, and when the walk's states pass their fixed bound
(``assembly.too_large``). A known failure stays one [C-09]: once the steps are read, a step whose predecessor comes after it fails whatever else is
open, since that needs only the step ids and their order."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply
from benchhand_contracts.models.record.assembly_schema import Role

from benchhand_core.kernel.scene import Built, SceneRefusedError, build_scene
from benchhand_core.project.assembly import in_sequence
from benchhand_core.project.checks.instances import Frame, Tree, Walk, walk
from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.operations import RULES
from benchhand_core.project.checks.placements import Placements
from benchhand_core.project.checks.status import FAIL, UNKNOWN, Issue, issue, result
from benchhand_core.project.load import Loaded
from benchhand_core.record.finding import pointer
from benchhand_core.record.rules.assembly import ASSEMBLY, TOO_LARGE, Inventory, Occurrence, too_large
from benchhand_core.record.rules.steps.model import (
    INSTALLING,
    PRODUCT_ORDER,
    AssemblyOperation,
    AssemblyState,
    Operations,
    OperationsError,
    OrderReport,
    Problem,
)
from benchhand_core.record.rules.steps.normalize import normalize_step
from benchhand_core.record.rules.steps.order import check_order, predecessor_problems
from benchhand_core.record.rules.steps.sequence import BuildFacts, InterfaceEnds, sequence

ASSEMBLY_ORDER = "assembly_order"
PRODUCT = "PRODUCT"
"""The subject of the product's result. A step id is lower case (``ProjectEntityId``), so it is never this."""
OPERATIONS = "operation"
_STEP = "assembly.order@op:"
_NO_STEPS = "intent.assembly_operations@product"
"""The product row ``check_order`` gives when the assembly holds no steps at all."""

JsonDict = dict[str, Any]


@dataclass(frozen=True)
class _Place:
    """Where a step stands: the subject of its result, its id (``None`` while it has none), its file and its index in
    that file's array."""

    subject: str
    ident: str | None
    path: str
    index: int


Why = Callable[[str, str, str | None], Issue]
"""An unknown issue for a result whose subject, file and pointer are given."""


@dataclass(frozen=True)
class _Read:
    """The sequence as read: where each step stands, and its steps normalized, or why they aren't."""

    places: tuple[_Place, ...]
    operations: Operations | None
    why: Why | None


@dataclass(frozen=True)
class _Scene:
    """The expanded assembly: its model, the scene's instances, the part records and the instance tree."""

    model: AssemblyFile
    built: Built
    parts: Mapping[str, PartFile]
    tree: Tree


@dataclass(frozen=True)
class _Placed:
    """The inventory and facts the rules read."""

    inventory: Inventory
    facts: BuildFacts


@dataclass(frozen=True)
class _Files:
    """Which assembly file a product finding names: the file that holds the occurrence it is about, else the
    assembly's own path."""

    default: str
    holders: Mapping[str, str]

    def of(self, occurrence: str) -> str:
        return self.holders.get(occurrence, self.default)


def assembly_order_results(project: LoadedProject, also: Sequence[Issue] = ()) -> tuple[CheckResult, ...]:
    """One ``assembly_order`` result per step, then the product's; each carries ``also`` first."""
    judged = _judged(project)
    return tuple(
        result(ASSEMBLY_ORDER, [*also, *issues], subject=subject) for subject, issues in judged.items()
    )


@dataclass(frozen=True)
class Sequenced:
    """The project's steps read, walked and sequenced: what the order rules and the tool reach both judge from."""

    read: _Read
    scene: _Scene
    operations: Operations
    walked: Walk
    placed: _Placed
    state: AssemblyState
    files: _Files
    report: OrderReport


@dataclass(frozen=True)
class Stopped:
    """Why the project's steps aren't sequenced: each result's issues (``judged``), and the reason as one line."""

    judged: dict[str, list[Issue]]
    reason: str


def _stopped(read: _Read, path: str, why: Why, operations: Operations | None = None) -> Stopped:
    return Stopped(_every(read, path, why, operations), why(PRODUCT, path, None).finding.message)


def sequenced(project: LoadedProject) -> Sequenced | Stopped:
    """The steps of ``project`` in their walk and state, or the reason they aren't, as ``assembly_order`` judges."""
    assembly = project.assembly
    if assembly.document is None:
        message = f"{assembly.path} isn't one readable document, so the order of its steps isn't judged"
        why = _input_invalid(message)
        return Stopped(
            {PRODUCT: [why(PRODUCT, assembly.path, None)]}, why(PRODUCT, assembly.path, None).finding.message
        )
    read = _read(assembly)
    if read.operations is None:
        return _stopped(read, assembly.path, read.why or _steps_unread("the steps aren't read"))
    scene = _scene(project)
    if not isinstance(scene, _Scene):
        return _stopped(read, assembly.path, scene, read.operations)
    operations = read.operations
    files = _Files(assembly.path, _holders(assembly))
    builds = {op.sub_build for op in operations.items}
    try:
        walked = walk(operations, scene.tree, Placements.index(assembly.document, builds))
        placed = _Placed(_inventory(scene, walked, project), _facts(scene, walked, project))
        report = check_order(walked.operations, placed.inventory, placed.facts)
        state = sequence(walked.operations, placed.inventory, placed.facts.existing)
    except OperationsError as refused:
        return _stopped(read, assembly.path, _refused(refused), operations)
    return Sequenced(read, scene, operations, walked, placed, state, files, report)


def _judged(project: LoadedProject) -> dict[str, list[Issue]]:
    found = sequenced(project)
    if isinstance(found, Stopped):
        return found.judged
    read, scene, walked, placed, state = found.read, found.scene, found.walked, found.placed, found.state
    judged = _results(read, (found.files, walked), (found.report.outcomes, found.report.findings))
    labels = {key: _label(key, scene.tree.frames[frame]) for frame, key in walked.keys.items()}
    judged[PRODUCT].extend(_stranded(state, placed.inventory, (found.files, labels)))
    return judged


# --------------------------------------------------------------------------- the steps


def _read(assembly: Loaded[Any]) -> _Read:
    """Every step of the sequence, normalized once the admission check passes; the first reason the sequence can't be
    read as a whole."""
    documents = _documents(assembly)
    entries, problems = _entries(documents)
    places = tuple(place for place, _ in entries)
    refusal = too_large({"operations": [entry for _, entry in entries]})
    if refusal is not None:
        return _Read(places, None, _too_large(refusal))
    items: list[AssemblyOperation] = []
    for number, (place, entry) in enumerate(entries):
        problems.extend(_normalized(entry, number, place.subject, items))
    if problems:
        return _Read(places, None, _steps_unread(problems[0]))
    if not any(OPERATIONS in document for document in documents.values()):
        return _Read((), Operations("none", (), "the assembly holds no steps"), None)
    return _Read(places, Operations("operations", tuple(items)), None)


def _holders(assembly: Loaded[Any]) -> dict[str, str]:
    """Each occurrence key -> the assembly file that holds it, the first in the order of the sequence."""
    holders: dict[str, str] = {}
    for path, document in _documents(assembly).items():
        table = document.get("occurrence")
        if isinstance(table, Mapping):
            for key in table:
                holders.setdefault(str(key), path)
    return holders


def installing_subjects(assembly: Loaded[Any]) -> list[str]:
    """The subject of each step of the whole sequence, the root file's and each sub-build file's, whose kind installs
    a part, in the order of the sequence: what ``assembly.insertion_access`` expects a result of and what its plan
    sweeps (:mod:`benchhand_core.project.checks.insertion_plan`), from the one reading (PR #1778 review r1, P1). A
    subject given twice is given twice, which the expected set marks ambiguous."""
    entries, _ = _entries(_documents(assembly))
    return [
        place.subject
        for place, entry in entries
        if isinstance(entry, Mapping) and entry.get("kind") in INSTALLING
    ]


def _entries(documents: Mapping[str, Mapping[str, Any]]) -> tuple[list[tuple[_Place, Any]], list[str]]:
    """Each step's place and raw table, in the order of the sequence; a file whose ``operation`` isn't an array."""
    entries: list[tuple[_Place, Any]] = []
    problems: list[str] = []
    for path, document in documents.items():
        tables = document.get(OPERATIONS, [])
        if not isinstance(tables, list):
            problems.append(f"{path} holds {OPERATIONS} as something other than an array of tables")
            continue
        entries.extend((_place(path, index, entry), entry) for index, entry in enumerate(tables))
    return entries, problems


def _place(path: str, index: int, entry: Any) -> _Place:
    """Where a step stands; its subject is its id, or its file and index while it has none or its id is the
    product's subject, which only an id the schema refuses can be."""
    raw = entry.get("id") if isinstance(entry, Mapping) else None
    ident = raw if isinstance(raw, str) and raw else None
    subject = ident if ident is not None and ident != PRODUCT else f"{path}/{OPERATIONS}/{index}"
    return _Place(subject, ident, path, index)


def _normalized(entry: Any, number: int, subject: str, items: list[AssemblyOperation]) -> list[str]:
    """The step ``entry``, the ``number``-th of the sequence, normalized onto ``items``; why it can't be, else
    nothing."""
    try:
        items.append(normalize_step(entry, number, subject, RULES, intervals=True))
    except OperationsError as broken:
        return [f"{subject} breaks its kind's rules ({broken}): see assembly_operations"]
    return []


def _documents(assembly: Loaded[Any]) -> Mapping[str, Mapping[str, Any]]:
    """Each assembly file's document, by its path, in the order of the sequence."""
    documents = assembly.documents or {assembly.path: assembly.document or {}}
    return {path: documents[path] for path in in_sequence(documents)}


# --------------------------------------------------------------------------- the inventory and the facts


def _scene(project: LoadedProject) -> _Scene | Why:
    """The expanded assembly, or why there is none."""
    model = project.assembly.model
    parts = {pn: part.model for pn, part in project.parts.items() if isinstance(part.model, PartFile)}
    if not isinstance(model, AssemblyFile):
        return _input_invalid("the assembly breaks its contract, so its occurrences aren't known")
    try:
        built = build_scene(ASSEMBLY_ORDER, model, parts)
    except SceneRefusedError as refused:
        return _input_invalid(f"the assembly can't be expanded ({refused}), so its occurrences aren't known")
    tree = Tree.expand(model)
    if sorted(leaf.path for leaf in tree.leaves) != sorted(each.path for each in built.instances):
        return _input_invalid(
            "the occurrence tree and the scene's instances differ, so the occurrences aren't known"
        )
    return _Scene(model, built, parts, tree)


def _mapping(value: Any) -> Mapping[Any, Any]:
    return value if isinstance(value, Mapping) else {}


def _inventory(scene: _Scene, walked: Walk, project: LoadedProject) -> Inventory:
    """One explicit occurrence per part instance, in the order the assembly files hold the occurrences, each in the
    build of the frame its ``parent`` opens: the walked sub-build's, the subassembly's while no step builds it, and
    none, ``unbuilt``, in a frame of a sub-build that no step installs (``instances.py``)."""
    tree = scene.tree
    by_occurrence: dict[str, list[str]] = {}
    belongs: dict[str, str] = {}
    unbuilt: set[str] = set()
    for leaf in tree.leaves:
        ident = tree.ids[leaf.path]
        by_occurrence.setdefault(leaf.occurrence, []).append(ident)
        sub = tree.frames[leaf.frame].sub
        key = walked.keys.get(leaf.frame)
        if key is not None:
            belongs[ident] = key
        elif sub is not None and sub not in walked.builds:
            belongs[ident] = sub
        elif sub is not None:
            unbuilt.add(ident)
    occurrences = scene.model.occurrence or {}
    order = [
        *(ident for key in occurrences for ident in by_occurrence.get(key, ())),
        *(ident for key, found in by_occurrence.items() if key not in occurrences for ident in found),
    ]
    pns = {tree.ids[leaf.path]: leaf.pn for leaf in tree.leaves}
    return Inventory(
        {ident: Occurrence(ident, pns[ident], explicit=True) for ident in order},
        frozenset(project.parts),
        subassembly_of=belongs,
        unbuilt=frozenset(unbuilt),
    )


def _facts(scene: _Scene, walked: Walk, project: LoadedProject) -> BuildFacts:
    """The roles, existing parts, joint children and interface ends, by the walk's occurrence ids. A joint is
    credited only once both its ends name an instance: one whose parent or child names none is dangling. Each walked
    frame's build key is a subassembly of the walk."""
    model, ids = scene.model, scene.tree.ids
    instances = {ids[each.path]: each for each in scene.built.instances}
    existing = frozenset(
        key for key, each in instances.items() if scene.parts[each.pn].supply is PartSupply.existing
    )
    joints = model.joint or {}
    joined = {ident: joint for ident, joint in joints.items() if {joint.parent, joint.child} <= ids.keys()}
    named: dict[str, set[str]] = {}
    for leaf in scene.tree.leaves:
        named.setdefault(leaf.occurrence, set()).add(ids[leaf.path])
    return BuildFacts(
        frozenset(model.subassembly or {}) | frozenset(walked.keys.values()),
        {key: Role(each.role.value) for key, each in instances.items()},
        existing,
        {ident: ids[joint.child] for ident, joint in joined.items()},
        frozenset(joints),
        _interface_ends(project, named, {each.pn for each in instances.values()}),
        {key: each.pn for key, each in instances.items()},
        dangling_joints=frozenset(joints.keys() - joined.keys()),
        joint_parents={ident: ids[joint.parent] for ident, joint in joined.items()},
    )


def _interface_ends(
    project: LoadedProject, known: Mapping[str, set[str]], pns: set[str]
) -> Mapping[str, InterfaceEnds] | None:
    """Each interface id -> what its ends name: an occurrence id, each of whose instances is at that end, or a part
    number some occurrence places. An end that names neither, or isn't a string, leaves the interface unresolved;
    whether each end resolves is decided before the ends that do are collected, so two ends that name one part are
    both resolved. ``None`` while interfaces.toml isn't one readable document, so no end is judged."""
    document = project.interfaces.document
    if document is None:
        return None
    ends: dict[str, InterfaceEnds] = {}
    for ident, interface in document.items():
        named = [_mapping(_mapping(interface).get(side)).get("occ") for side in ("a", "b")]
        at = [each for each in named if isinstance(each, str) and each in known]
        by_pn = [each for each in named if isinstance(each, str) and each not in known and each in pns]
        instances = frozenset(ident for each in at for ident in known[each])
        ends[str(ident)] = InterfaceEnds(instances, frozenset(by_pn), len(at) + len(by_pn) == len(named))
    return ends


def _stranded(
    state: AssemblyState, inventory: Inventory, where: tuple[_Files, Mapping[str, str]]
) -> list[Issue]:
    """A product ``assembly.never_installed`` per occurrence a sub-build puts in place that never reaches the
    product: in place in a sub-build at its end, but neither in the main build nor moved into it by the first install
    of a sub-build that a main-build step makes. That install's ``moved`` snapshot already holds what a child unit
    carried into the sub-build before it, so a child installed into it afterwards, or into a sub-build that never
    reaches the main build, is never credited. The shared rule judges only what floats in each build, so a unit built
    on the bench whose install names no instance would otherwise leave the product passing. One that floats in its
    own build is the shared rule's already, and is left to it. ``where`` is the file of each occurrence and each
    walked build's name in a message."""
    files, labels = where
    main = state.builds.get(None)
    subs = {key: build for key, build in state.builds.items() if key is not None}
    into_main = {step.operation.id for step in state.steps if step.build is None}
    delivered = set(main.starting.own | main.installed) if main is not None else set()
    for build in subs.values():
        delivered |= build.starting.own - {build.base}
        if build.unit_installs and build.unit_installs[0] in into_main:
            delivered |= build.moved
    stranded: dict[str, str] = {}
    for key, build in subs.items():
        for ident in build.present.own - delivered:
            stranded.setdefault(ident, key)
    return [
        _never_reached(inventory.occurrences[ident], labels.get(key, key), files)
        for ident, key in sorted(stranded.items())
        if ident in inventory.occurrences
    ]


def _label(key: str, frame: Frame) -> str:
    """A walked build as a message names it: its subassembly, and the instance while the walk keys it apart."""
    sub = frame.sub or key
    return sub if key == sub else f"{sub} (its instance at {frame.prefix})"


def _never_reached(occurrence: Occurrence, build: str, files: _Files) -> Issue:
    """The product's ``assembly.never_installed`` for ``occurrence``, in place in the sub-build ``build`` only, in
    the file that holds the occurrence."""
    ref = occurrence.ref
    message = (
        f"{ref} is in place in the sub-build of {build}, but no install carries it into the product, so the "
        f"product never holds it: after {ref} is in place, install the unit with a step whose part names one "
        f"instance of it in that step's own build ({occurrence.pn})"
    )
    key = ref.removeprefix("@").rsplit("/", 1)[-1]
    where = pointer("occurrence", key) if occurrence.explicit else None
    return issue(
        FAIL, "assembly.never_installed", files.of(key), message, pointer=where, subject=occurrence.pn
    )


# --------------------------------------------------------------------------- the results


def _results(
    read: _Read,
    sequence_read: tuple[_Files, Walk],
    report: tuple[Sequence[JsonDict], Sequence[JsonDict]],
) -> dict[str, list[Issue]]:
    """Each authored step's issues, from the rows of each of its steps in the walk, and the product's."""
    files, walked = sequence_read
    outcomes, findings = report
    rows = {row["obligation"]: row for row in outcomes}
    mine: dict[str, list[JsonDict]] = {}
    for each in findings:
        mine.setdefault(each["obligation"], []).append(each)
    steps = {op.id: op for op in (read.operations.items if read.operations is not None else ())}
    judged: dict[str, list[Issue]] = {}
    for place in read.places:
        ident = str(place.ident)
        where = (place.subject, place.path, pointer(OPERATIONS, place.index))
        issues: list[Issue] = []
        copies = walked.copies.get(ident, (ident,))
        for each in copies:
            obligation = _STEP + each
            row = _doubted(rows.get(obligation), walked.doubts.get(each))
            issues.extend(_row_issues(row, mine.get(obligation, []), where, files))
        issues.extend(_open_retention(steps.get(ident), where))
        judged[place.subject] = _distinct(issues)
    product = rows.get(PRODUCT_ORDER) or rows.get(_NO_STEPS)
    judged[PRODUCT] = list(
        _row_issues(product, mine.get(PRODUCT_ORDER, []), (PRODUCT, files.default, None), files)
    )
    return judged


def _doubted(row: JsonDict | None, doubt: str | None) -> JsonDict | None:
    """``row`` with the walk's reason a unit install names no one instance, while the rules leave it undecided."""
    if row is None or doubt is None or row.get("outcome") != "unknown":
        return row
    return {**row, "uncertainty": doubt}


def _distinct(issues: list[Issue]) -> list[Issue]:
    """``issues`` with each repeat of one, as the copies of a step may give, kept once, in order."""
    seen: set[tuple[str, str, str, str | None]] = set()
    kept: list[Issue] = []
    for each in issues:
        key = (each.status.value, each.finding.code, each.finding.message, each.finding.pointer)
        if key not in seen:
            seen.add(key)
            kept.append(each)
    return kept


def _row_issues(
    row: JsonDict | None, findings: list[JsonDict], where: tuple[str, str, str | None], files: _Files
) -> Iterator[Issue]:
    """The issues of one outcome row: a ``fail`` per finding, an ``unknown`` for a row the facts can't decide or a
    row the rules didn't give, and none for a pass."""
    subject, path, at = where
    if row is None:
        yield _undecided(f"the order rules gave {subject} no outcome", subject, path, at)
        return
    for each in findings:
        yield _from_finding(each, (subject, path, at), files)
    if row.get("outcome") == "unknown":
        yield _undecided(str(row.get("uncertainty") or "the facts don't decide it"), subject, path, at)
    elif row.get("outcome") != "pass" and not findings:
        yield _undecided(
            f"the order rules gave {subject} the outcome {row.get('outcome')!r}", subject, path, at
        )


def _from_finding(found: JsonDict, where: tuple[str, str, str | None], files: _Files) -> Issue:
    """A rule's finding as a ``fail``. A product finding is about an occurrence: its subject is the part number,
    and it points at the occurrence, in the file that holds it."""
    subject, path, at = where
    text = f"{found['measured']['text']}: {found['remedy']}"
    named = _mapping(found.get("subject"))
    if subject == PRODUCT and isinstance(named.get("PN"), str):
        occurrence = str(named.get("occurrence") or "").removeprefix("@").rsplit("/", 1)[-1]
        at_occurrence = pointer("occurrence", occurrence) if occurrence else None
        return issue(
            FAIL,
            found["code"],
            files.of(occurrence),
            f"{text} ({named['PN']})",
            pointer=at_occurrence,
            subject=named["PN"],
        )
    return issue(FAIL, found["code"], path, text, pointer=at, subject=subject)


def _open_retention(op: AssemblyOperation | None, where: tuple[str, str, str | None]) -> Iterator[Issue]:
    """``unknown`` for a place whose ``retained_by`` is an open fact, with the fact's reason: the field is complete
    (FR-017), but no step is known to hold what it places."""
    if op is None or op.kind != "place" or not isinstance(op.retained_by, Mapping):
        return
    subject, path, at = where
    reason = op.retained_by.get("reason")
    message = f"{subject}'s retained_by is an open fact, so no step is known to hold the placed part"
    yield _undecided(
        f"{message}: {reason}" if isinstance(reason, str) and reason else message, subject, path, at
    )


def _every(read: _Read, path: str, why: Why, operations: Operations | None = None) -> dict[str, list[Issue]]:
    """Every step's result and the product's, each ``unknown`` for the same reason; a step whose predecessor comes
    after it, once ``operations`` are read, fails as well, since that needs no build state."""
    late = predecessor_problems(operations) if operations is not None else {}
    judged: dict[str, list[Issue]] = {}
    for place in read.places:
        at = pointer(OPERATIONS, place.index)
        failed = [
            _from_problem(each, (place.subject, place.path, at)) for each in late.get(str(place.ident), ())
        ]
        judged[place.subject] = [*failed, why(place.subject, place.path, at)]
    judged[PRODUCT] = [why(PRODUCT, path, None)]
    return judged


def _from_problem(problem: Problem, where: tuple[str, str, str | None]) -> Issue:
    subject, path, at = where
    message = f"{problem.measured}: {problem.remedy}"
    return issue(FAIL, problem.code, path, message, pointer=at, subject=subject)


def _undecided(message: str, subject: str, path: str, at: str | None) -> Issue:
    return issue(UNKNOWN, "order.undecided", path, message, pointer=at, subject=subject)


def _steps_unread(problem: str) -> Why:
    message = f"the sequence isn't read as a whole, so no step's order is judged: {problem}"
    return lambda subject, path, at: issue(
        UNKNOWN, "order.steps_unread", path, message, pointer=at, subject=subject
    )


def _too_large(refusal: Finding) -> Why:
    """The admission check's refusal, naming the bound and the count, and no record value."""
    counted = refusal.message.removeprefix(f"{ASSEMBLY} has ")
    message = f"the order isn't judged: the assembly files hold {counted}, so no step is read"
    return lambda subject, path, at: issue(UNKNOWN, TOO_LARGE, path, message, pointer=at, subject=subject)


def _input_invalid(problem: str) -> Why:
    message = f"the order isn't judged: {problem}"
    return lambda subject, path, at: issue(
        UNKNOWN, "order.input_invalid", path, message, pointer=at, subject=subject
    )


def _refused(refused: OperationsError) -> Why:
    message = f"the order isn't judged: {refused}"
    return lambda subject, path, at: issue(UNKNOWN, refused.code, path, message, pointer=at, subject=subject)
