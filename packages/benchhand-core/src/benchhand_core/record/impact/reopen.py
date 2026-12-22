# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a change reopens (spec 013 FR-026 to FR-028, FR-043, FR-056 to FR-058, FR-070, FR-076; research R7 to
R9; D1).

`reopen(impact, before, after, table)` reads the whole, uncut comparison of `record/impact/compare.py` (FR-056)
and gives three things:

- the proposed recheck threshold (FR-026, FR-058). It is the earlier of the recorded `recheck_from` and the
  earliest stage at or before `flow.stage` that the change reopens. A stage reopens when its `recheck_domains`
  names a domain that changed on a subject of both sides or that a removed subject recorded. An addition reopens
  no stage;
- the recheck window, which is the stages a gate treats as not passed. These are the reopened stages, and for an
  incomplete comparison also the window of its unread inputs (FR-070, FR-076). When both sides were read, the
  selection document opens the stages whose gate reads the selection, a guideline file opens each stage at or
  before `flow.stage` whose `recheck_domains` names `source` (none when no stage names it), and any other input every stage at or before
  `flow.stage`; when a side was not read, every unread input opens every stage at or before `flow.stage`. Each
  unread input gets one `recheck.comparison_incomplete` finding;
- after design freeze, the affected parts (FR-028): the changed, added and removed parts, plus every part that a
  joint, an interface or an assembly step links to one of them, closed transitively over both sides.

It only proposes. It writes nothing, never writes `recheck_from` and never changes `flow.stage`. Spec 001's engine
applies the proposal at the next transition, and only when it lowers `recheck_from` (FR-043). The change set that
list item 16 reads is the comparison's own `changed`, `additions` and `removals` (FR-027, FR-057).

It fails closed. A domain that no stage names reopens the first stage and widens the window to every stage at or
before `flow.stage`, and a `flow.stage` that is no stage widens the window of any change to every stage. An
incomplete comparison widens the window the same way, unless both sides were read and only the selection or
guideline files are unread; a selection stage that is no stage widens that window too and keeps the known
selection stages. A reference that doesn't resolve
makes every part of its side affected.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Literal, NamedTuple

from benchhand_contracts.models.flow.flow_schema import FlowSingleHumanGate, FlowStagedGate
from benchhand_contracts.models.record.common_schema import Pn, Stage
from benchhand_contracts.models.record.product_schema import FlowDefinition
from pydantic import ValidationError

from benchhand_core.gateflow.definition import Flow
from benchhand_core.record import documents
from benchhand_core.record.evidence.view import items, mapping
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.impact.compare import Impact, UnreadInput
from benchhand_core.record.impact.sides import NoSide, Side, is_guideline_input, record_input
from benchhand_core.record.model import as_json
from benchhand_core.record.rules.assembly import ASSEMBLY, Occurrence
from benchhand_core.record.rules.stage_documents import HYBRID_2, shipped_flow
from benchhand_core.record.selection.occurrences import INTERFACES, Placement, occurrence_of

COMPARISON_INCOMPLETE = "recheck.comparison_incomplete"
AFFECTED_PARTS_UNRESOLVED = "impact.affected_parts_unresolved"
# The most subjects a `recheck.comparison_incomplete` finding names; it gives the count of the rest.
NAMED_SUBJECTS = 20
# The stages in flow order, as the record's Common.stage lists them.
STAGES: tuple[Stage, ...] = tuple(Stage)
# The selection document's path components under a record root (record/impact/sides.py `record_input`).
_SELECTION_INPUT = (
    PurePosixPath(f"{documents.MANUFACTURING_DIR}/selection.yaml").relative_to(documents.DESIGN).parts
)
# The domains a guideline file feeds: its sets fold into `source` alone (FR-029, FR-070).
GUIDELINE_DOMAINS = frozenset({"source"})


@dataclass(frozen=True)
class StageTable:
    """The flow data B5 reads. `recheck_domains` holds, for each stage, the dependency domains whose change
    reopens its checks. `selection_stages` holds the stages whose gate reads the selection (FR-076)."""

    recheck_domains: Mapping[Stage, frozenset[str]]
    selection_stages: frozenset[Stage]


# The record field a gate reads to see the selection (spec 013, FR-044, FR-074). A stage whose gate requires any
# member of it (current, decision, the ?. and .? forms; a textual match, over-inclusion fails closed)
# is a selection stage: in hybrid revision 2, layout, the stage the layout_freeze gate closes.
_SELECTION_FACT = "record.selection"


def _gate_expressions(gate: FlowSingleHumanGate | FlowStagedGate) -> Iterator[str]:
    requires = gate.requires
    for step in ("provisional", "full", "human"):
        for expression in getattr(requires, step, ()):
            yield str(expression.root)


def stage_table(flow: Flow) -> StageTable:
    """The `StageTable` of the loaded `flow` (D1, FR-078): each stage's `recheck_domains`, and as selection
    stages the stages of the gates that read the selection currency fact. A stage that lists no domain names
    none, so a changed domain no stage names reopens the first stage (fail closed)."""
    domains = {
        Stage(name): frozenset(domain.value for domain in stage.recheck_domains or ())
        for name, stage in flow.stages
    }
    selection = frozenset(
        Stage(gate.stage)
        for gate in flow.gates
        if any(_SELECTION_FACT in expression for expression in _gate_expressions(gate))
    )
    return StageTable(recheck_domains=domains, selection_stages=selection)


def shipped_table(pin: FlowDefinition | None = HYBRID_2) -> StageTable:
    """The `StageTable` of the packaged flow of the profile `pin`, by default hybrid revision 2, the revision that
    lists `recheck_domains` (FR-078). The pinned legacy profiles list none, so under them every changed domain is
    unnamed and reopens the first stage (fail closed). FlowUnreadableError when the packaged flow doesn't read."""
    return stage_table(shipped_flow(pin))


@dataclass(frozen=True)
class Reopened:
    """What a comparison reopens, from the whole comparison and never cut (FR-056). `recheck_stages` is the window
    a gate treats as not passed, in flow order. `affected_parts` is empty before design freeze."""

    proposed_recheck_from: Stage | None
    recheck_stages: tuple[Stage, ...]
    affected_parts: tuple[str, ...]
    findings: tuple[Finding, ...]


def _up_to(stage: Stage) -> tuple[Stage, ...]:
    """The stages at or before `stage`, in flow order, or every stage for a stage name that is not in STAGES
    (fail closed)."""
    return STAGES[: STAGES.index(stage) + 1] if stage in STAGES else STAGES


def _unnamed(domains: Iterable[str], table: StageTable) -> set[str]:
    """The domains of `domains` that no stage of STAGES names in its `recheck_domains`. A domain only a stage
    name outside STAGES names reopens no stage, so it counts as unnamed (fail closed)."""
    named = (table.recheck_domains.get(stage, frozenset()) for stage in STAGES)
    return set(domains) - set().union(*named)


def reopened_stages(domains: Iterable[str], flow_stage: Stage, table: StageTable) -> tuple[Stage, ...]:
    """Each stage at or before `flow_stage` whose `recheck_domains` names one of `domains`, in flow order. A later
    stage reopens nothing, because its checks haven't run (FR-058)."""
    changed = frozenset(domains)
    reopened = {
        stage for stage in _up_to(flow_stage) if table.recheck_domains.get(stage, frozenset()) & changed
    }
    if _unnamed(changed, table):
        # Fail closed (lead ruling 4): a changed domain that no stage's recheck_domains names reopens the first
        # stage, and `recheck_window` widens the window to every stage at or before flow.stage.
        reopened.add(STAGES[0])
    return tuple(stage for stage in STAGES if stage in reopened)


def recheck_window(domains: Iterable[str], flow_stage: Stage, table: StageTable) -> tuple[Stage, ...]:
    """The stages a change of `domains` puts in the recheck window, in flow order: the stages it reopens, or every
    stage at or before `flow_stage` when one of `domains` is named by no stage, and every stage when `flow_stage`
    is a stage name that is not in STAGES (fail closed)."""
    changed = tuple(domains)
    if changed and (flow_stage not in STAGES or _unnamed(changed, table)):
        return _up_to(flow_stage)
    return reopened_stages(changed, flow_stage, table)


def proposed_recheck_from(
    reopened: Sequence[Stage], recheck_from: Stage | None, *, changed: bool
) -> Stage | None:
    """The earlier of the recorded `recheck_from` and the earliest reopened stage (FR-058). It is absent when no
    domain changed, or when no `recheck_from` is recorded and no stage reopens. It is never later than the
    recorded `recheck_from` (FR-026)."""
    candidates = [*reopened, *(() if recheck_from is None else (recheck_from,))]
    if not changed or not candidates:
        return None
    return min(candidates, key=STAGES.index)


def _is_selection(path: str) -> bool:
    """Whether `path` is exactly the selection document of the current record or of a sealed version. Any other
    path matches no rule, so its window widens (fail closed)."""
    return record_input(path) == _SELECTION_INPUT


def _selection_window(flow_stage: Stage, table: StageTable) -> tuple[Stage, ...]:
    """The stages whose gate reads the selection. A selection stage name that is not in STAGES adds every stage
    at or before `flow_stage`, and a `flow_stage` that is not in STAGES gives every stage (fail closed)."""
    stages = set(STAGES) & table.selection_stages
    if flow_stage not in STAGES or not table.selection_stages <= set(STAGES):
        stages |= set(_up_to(flow_stage))
    return tuple(stage for stage in STAGES if stage in stages)


def _guideline_window(flow_stage: Stage, table: StageTable) -> tuple[Stage, ...]:
    """Each stage at or before `flow_stage` whose `recheck_domains` names `source`, which is none when no stage
    names it: a guideline file feeds `source` alone, so it never opens the other stages (FR-070)."""
    return tuple(
        stage
        for stage in _up_to(flow_stage)
        if table.recheck_domains.get(stage, frozenset()) & GUIDELINE_DOMAINS
    )


def _input_window(path: str, flow_stage: Stage, table: StageTable) -> tuple[Stage, ...]:
    """The stages one unread input of two sides that were read opens: for the selection document every stage
    whose gate reads the selection, for a guideline file each stage at or before `flow_stage` that names
    `source` (`_guideline_window`), and for any other input every stage at or before `flow_stage` (fail closed)."""
    if _is_selection(path):
        return _selection_window(flow_stage, table)
    if is_guideline_input(path):
        return _guideline_window(flow_stage, table)
    return _up_to(flow_stage)


def _unread_window(
    impact: Impact, before: Side | NoSide, after: Side | NoSide, flow_stage: Stage, table: StageTable
) -> dict[str | None, tuple[Stage, ...]]:
    """Each unread input with the stages it opens (FR-070, FR-076). When both sides were read, each opens its own
    window (`_input_window`). A side that was not read proved nothing about the rest of the record, so each
    unread input then opens every stage at or before `flow_stage` (fail closed). An incomplete comparison that
    names no input opens that window under the key None, which gets no finding of its own."""
    if impact.status != "incomplete":
        return {}
    stages = _up_to(flow_stage)
    if not (isinstance(before, Side) and isinstance(after, Side)):
        return {unread.input: stages for unread in impact.incomplete} or {None: stages}
    found: dict[str | None, tuple[Stage, ...]] = {
        unread.input: _input_window(unread.input, flow_stage, table) for unread in impact.incomplete
    }
    return found or {None: stages}


def _named(subjects: Sequence[str]) -> str:
    """The count of `subjects` and the first NAMED_SUBJECTS of them in sorted order, with how many more."""
    named = sorted(subjects)
    shown = ", ".join(named[:NAMED_SUBJECTS])
    more = f" and {len(named) - NAMED_SUBJECTS} more" if len(named) > NAMED_SUBJECTS else ""
    return f"{len(named)} subject(s)" + (f": {shown}{more}" if named else "")


def _finding_path(path: str) -> str:
    """`path`, or `design` when it is a path a finding cannot hold (an empty, `.` or `..` component, or a
    backslash): such an input only reaches here when built directly, and its finding must not refuse."""
    parts = path.split("/")
    if "\\" in path or any(part in ("", ".", "..") for part in parts):
        return "design"
    return path


def _subjects(unread: UnreadInput) -> str:
    """The subjects an unread input may affect: named, or unknown, with the ones known to be among them."""
    if not unread.subjects_unknown:
        return _named(unread.subjects)
    return "unknown subjects" + (f", at least {_named(unread.subjects)}" if unread.subjects else "")


def _incomplete_findings(impact: Impact, window: Mapping[str | None, Sequence[Stage]]) -> tuple[Finding, ...]:
    """One `recheck.comparison_incomplete` finding on each unread input, an empty path among them, naming the
    subjects it may affect, or saying they are unknown, and the stages it opens (FR-070)."""
    unread = {item.input: item for item in impact.incomplete}
    return tuple(
        error(
            COMPARISON_INCOMPLETE,
            _finding_path(path),
            f"the comparison is incomplete: {path!r} could not be read, so it may affect "
            f"{_subjects(unread[path])}, "
            f"and stage(s) {', '.join(stages) or 'none'} need a recheck",
        )
        for path, stages in window.items()
        if path is not None
    )


class _End(NamedTuple):
    """One end of a link: its JSON Pointer, the value, and how it names a part. A `joint` end must name a part. An
    `occurrence` end is a functional surface's occurrence, which must resolve to an occurrence of `pn`, the
    surface's PN. An `end` of an interface or an assembly step names a part, an `@occurrence` or neither."""

    at: str
    value: object
    kind: Literal["joint", "end", "occurrence"] = "end"
    pn: str | None = None


# A link of one side: the document and its ends.
_Link = tuple[str, list[_End]]


def _joint_links(assembly: Mapping[str, Any]) -> Iterator[_Link]:
    for index, joint in enumerate(items(assembly.get("joints"))):
        ends = [
            _End(pointer("joints", index, end), mapping(joint).get(end), "joint")
            for end in ("parent", "child")
        ]
        yield ASSEMBLY, ends


def _surface_ends(at: str, surface: Mapping[str, Any]) -> list[_End]:
    pn = surface.get("PN")
    return [
        _End(f"{at}/PN", pn),
        _End(
            f"{at}/occurrence", surface.get("occurrence"), "occurrence", pn if isinstance(pn, str) else None
        ),
    ]


def _interface_links(interfaces: Mapping[str, Any]) -> Iterator[_Link]:
    for index, interface in enumerate(items(interfaces.get("interfaces"))):
        ends = [
            _End(pointer("interfaces", index, key), mapping(interface).get(key)) for key in ("from", "to")
        ]
        ends += [
            _End(pointer("interfaces", index, "pair", position), end)
            for position, end in enumerate(items(mapping(interface).get("pair")))
        ]
        for position, surface in enumerate(
            items(mapping(mapping(interface).get("functional")).get("surfaces"))
        ):
            ends += _surface_ends(
                pointer("interfaces", index, "functional", "surfaces", position), mapping(surface)
            )
        yield INTERFACES, ends


def _operation_links(assembly: Mapping[str, Any]) -> Iterator[_Link]:
    for index, operation in enumerate(items(assembly.get("operations"))):
        yield (
            ASSEMBLY,
            [
                _End(pointer("operations", index, key), mapping(operation).get(key))
                for key in ("part", "into")
            ],
        )


def _is_pn(value: str) -> bool:
    """Whether `value` has the shape of a part number (record/common `pn`)."""
    try:
        Pn.model_validate(value)
    except ValidationError:
        return False
    return True


def _end_part(placed: Placement, path: str, end: _End) -> str | Finding | None:
    """The part `end` names: a known PN as it is, and an occurrence through the shared occurrence resolver
    (FR-025). A word that is neither a PN nor an `@occurrence` names no part (None). A joint end must name a
    part, a surface's occurrence must be an occurrence of the surface's PN, an `@occurrence` must resolve and a
    PN must be a part of the side, or the end gives its finding."""
    if not isinstance(end.value, str):
        return None
    if (
        end.kind == "occurrence"
        or end.value.startswith("@")
        or (end.kind == "joint" and end.value not in placed.inventory.part_numbers)
    ):
        found = occurrence_of(placed, end.value, end.at, path=path, pn=end.pn)
        return found.pn if isinstance(found, Occurrence) else found[0]
    if end.value in placed.inventory.part_numbers:
        return end.value
    if _is_pn(end.value):
        message = f"{end.value} names no part of this side"
        return error(AFFECTED_PARTS_UNRESOLVED, path, message, pointer=end.at, subject=end.value)
    return None


def _side_parts(side: Side) -> set[str]:
    return set(side.inventory.part_numbers) | {
        occurrence.pn for occurrence in side.inventory.occurrences.values()
    }


def _links(side: Side) -> tuple[list[set[str]], Finding | None]:
    """The parts each joint, interface and assembly step of `side` links, or the first reference that names no
    part. A side with such a reference proves no part of it unrelated, so the caller counts every part of it."""
    placed = Placement(side.inventory, ())
    assembly, interfaces = as_json(side.record.assembly), as_json(side.record.interfaces)
    groups: list[set[str]] = []
    for path, ends in (*_joint_links(assembly), *_interface_links(interfaces), *_operation_links(assembly)):
        parts: set[str] = set()
        for end in ends:
            found = _end_part(placed, path, end)
            if isinstance(found, Finding):
                return [], side.located(found)
            if found is not None:
                parts.add(found)
        groups.append(parts)
    return groups, None


def _closure(seeds: set[str], groups: Sequence[set[str]]) -> set[str]:
    """`seeds` and every part a group links to one of them, closed transitively."""
    affected = set(seeds)
    grown = True
    while grown:
        grown = False
        for group in groups:
            if group & affected and not group <= affected:
                affected |= group
                grown = True
    return affected


def _access_seeds(impact: Impact, sides: Sequence[Side]) -> set[str]:
    """For each step in `access_changed`, the envelope parts its `tool_access` cites and the parts the step
    places, on either side: its access projection moved, so those parts and their dependents are affected."""
    seeds: set[str] = set()
    for side in sides:
        for operation in items(as_json(side.record.assembly).get("operations")):
            step = mapping(operation)
            if f"op:{step.get('id')}" not in impact.access_changed:
                continue
            seeds.update(value for value in (step.get("part"), step.get("into")) if isinstance(value, str))
            seeds.update(
                cited
                for access in items(step.get("tool_access"))
                if isinstance(cited := mapping(access).get("envelope_part"), str)
            )
    return seeds


def _affected_parts(
    impact: Impact, sides: Sequence[Side], after: Side
) -> tuple[tuple[str, ...], tuple[Finding, ...]]:
    """After design freeze, the changed, added and removed parts, the parts behind an access change and every part a joint, an interface or an
    assembly step links to one of them, closed transitively over the sides that were read (FR-028). A side with a
    reference that names no part adds every part it has and one finding (fail closed), even when no part changed;
    a reference both sides name at the same place gives one finding. Before freeze, none."""
    if after.record.product.flow.frozen is None:
        return (), ()
    parts = set().union(*(_side_parts(side) for side in sides))
    seeds = {*impact.changed, *impact.additions, *impact.removals, *_access_seeds(impact, sides)}
    affected = {key for key in seeds if key in parts}
    groups: list[set[str]] = []
    findings: dict[tuple[str | None, str | None, str | None], Finding] = {}
    for side in sides:
        linked, unresolved = _links(side)
        groups += linked
        if unresolved is not None:
            affected |= _side_parts(side)
            message = f"{unresolved.message}; every part of this side counts as affected"
            findings.setdefault(
                (unresolved.path, unresolved.pointer, unresolved.subject),
                unresolved.model_copy(update={"code": AFFECTED_PARTS_UNRESOLVED, "message": message}),
            )
    return tuple(sorted(_closure(affected, groups))), tuple(findings.values())


def reopen(impact: Impact, before: Side | NoSide, after: Side | NoSide, table: StageTable) -> Reopened:
    """What the comparison `impact` of `before` and `after` reopens under the flow data `table`. It proposes only
    and writes nothing (FR-026, FR-043). An unread current side has no flow state, so its window covers every
    stage (fail closed)."""
    flow = after.record.product.flow if isinstance(after, Side) else None
    flow_stage = STAGES[-1] if flow is None else flow.stage
    domains = {
        domain
        for changed in (impact.changed, impact.removed_domains, impact.access_changed)
        for subject_domains in changed.values()
        for domain in subject_domains
    }
    reopened = reopened_stages(domains, flow_stage, table)
    window = _unread_window(impact, before, after, flow_stage, table)
    stages = set(recheck_window(domains, flow_stage, table)).union(*window.values())
    affected: tuple[tuple[str, ...], tuple[Finding, ...]] = ((), ())
    if isinstance(after, Side):
        sides = [side for side in (before, after) if isinstance(side, Side)]
        affected = _affected_parts(impact, sides, after)
    return Reopened(
        proposed_recheck_from(reopened, None if flow is None else flow.recheck_from, changed=bool(domains)),
        tuple(stage for stage in STAGES if stage in stages),
        affected[0],
        (*_incomplete_findings(impact, window), *affected[1]),
    )
