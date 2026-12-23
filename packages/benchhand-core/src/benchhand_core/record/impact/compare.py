# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a change between two record states affects (spec 013 FR-019 to FR-025, FR-030, FR-031, FR-041, FR-056,
FR-057, FR-070; research R6).

`compare(before, after)` composes spec 007's `subject_fingerprints`, `changed_domains`, `stale_obligations` and
`evidence_staleness` (`record/evidence/fingerprints.py`) and defines no second fingerprint set (FR-019). It reads
the two sides of `record/impact/sides.py` and writes nothing (FR-030). The in-process `Impact` is never cut;
`payload` sorts each list of the `flow.impact` payload by its key and keeps its first `IMPACT_MAX_ENTRIES`
(FR-056).

A side that could not be read is a `NoSide`. The comparison is then `incomplete`, never `unchanged`, and proves
no domain change (FR-070). The stale evidence and the carry-forward candidates read only the current side, so
an unread earlier side leaves them as they are (FR-076). A current side whose selection document alone did not
read is still a `Side`: only the selection is not compared, and the comparison is `incomplete` (FR-070).

A side whose guideline file was refused is still a `Side` too, and the comparison is `incomplete` (FR-059, FR-070).
It proves no change of a guideline set: `changed` compares `source` without the guideline sets, so only a cited
file's change shows there. The refused file may affect every part whose route names a capability profile, on
either side, and no evidence of such a part, or of a subject it is a member of, is a carry-forward candidate.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from benchhand_contracts.models.record.change_impact_schema import (
    ChangeImpact,
)

from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.obligations import required_checks, subject_of
from benchhand_core.record.evidence.service_downgrade import ServiceClassDowngrade, service_class_downgrade
from benchhand_core.record.evidence.view import JsonMap, RecordView, items, mapping, view
from benchhand_core.record.finding import Finding, pointer
from benchhand_core.record.impact.limits import IMPACT_MAX_ENTRIES
from benchhand_core.record.impact.sides import NoSide, Side, Since, is_guideline_input
from benchhand_core.record.model import Record, as_json
from benchhand_core.record.rules.assembly import ASSEMBLY, Occurrence
from benchhand_core.record.selection.digest import input_digest
from benchhand_core.record.selection.occurrences import INTERFACES, Placement, occurrence_of

if TYPE_CHECKING:
    from benchhand_core.record.impact.reopen import Reopened

ImpactStatus = Literal["unchanged", "impact", "incomplete"]
CARRY_FORWARD_NOTE = (
    "candidate only: counts for the new version once a new ledger entry for it cites the same evidence and an "
    "approving impact decision"
)
# The selection document, as a path of the current record or of a sealed snapshot ends.
_SELECTION_INPUT = "manufacturing/selection.yaml"


@dataclass(frozen=True)
class CarryForward:
    """Evidence whose inputs did not change: a candidate only, which impact never accepts (FR-021, IR-053)."""

    evidence: str
    note: str = CARRY_FORWARD_NOTE


@dataclass(frozen=True)
class SelectionComparison:
    """Whether the selection inputs changed, by each side's own `input_digest()` (FR-022). `changed` is None when
    the selection is not compared: either side has no selection.yaml, or a side could not be read."""

    compared: bool
    changed: bool | None = None


@dataclass(frozen=True)
class UnreadInput:
    """An input of a side that could not be read, by project-relative path, with the subjects it might affect.
    `subjects_unknown` is set when a side that was not formed did not read all its part folders: `subjects` then
    holds only the subjects that are known, and the input may affect others."""

    input: str
    subjects: tuple[str, ...]
    subjects_unknown: bool = False


@dataclass(frozen=True)
class Impact:
    """The whole comparison, never cut (FR-056). `changed` holds the subjects on both sides, each with the domains
    that changed; a subject on one side only is an addition or a removal (FR-057). `removed_domains` holds each
    removal with every domain the earlier side recorded for it, which reopens stages (FR-058). `access_changed`
    holds the domains that changed in a family projection (`fingerprints.access_fingerprints`): a step's access
    projection (spec 006 FR-053) or the product's export projection, which no shared fingerprint carries: it counts in
    the status and reopens stages. `since` is the earlier side's sealed version, absent for an in-process comparison
    of two records. `service_downgrade` is set when the current product's service class is lower than the earlier
    side's (spec 007 FR-048); it counts in the status."""

    status: ImpactStatus
    changed: Mapping[str, tuple[str, ...]]
    additions: tuple[str, ...]
    removals: tuple[str, ...]
    stale_obligations: Mapping[str, tuple[str, ...]]
    stale_evidence: Mapping[str, tuple[str, ...]]
    carry_forward: tuple[CarryForward, ...]
    selection: SelectionComparison
    since: Since | None = None
    incomplete: tuple[UnreadInput, ...] = ()
    findings: tuple[Finding, ...] = ()
    removed_domains: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    access_changed: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    service_downgrade: ServiceClassDowngrade | None = None


def _evidence(
    record: RecordView,
    current: Mapping[str, Mapping[str, str]],
    since: Since | None,
    unproved: frozenset[str] = frozenset(),
    access: Mapping[str, Mapping[str, str]] | None = None,
) -> tuple[dict[str, tuple[str, ...]], tuple[CarryForward, ...]]:
    """The stale evidence of the current ledger, each entry with its domains or `unrecorded` (FR-020), and the
    current entries of the earlier side's version as carry-forward candidates (FR-021), each on a subject the
    current side has and not among the `unproved` subjects (FR-070). The ledger is never a fingerprint input
    (FR-024); it is only judged against the current fingerprints, and assembly.access evidence of a step, or
    cad.product_exports evidence of the product, against its `access` family projection (spec 006 FR-053)."""
    stale: dict[str, tuple[str, ...]] = {}
    carry: list[CarryForward] = []
    for entry in record.evidence:
        ident = str(entry.get("id"))
        key = fp.subject_key(mapping(entry.get("subject")))
        domains = fp.evidence_staleness(entry, fp.current_of(entry, current, access or {}))
        if domains:
            stale[ident] = domains
        elif (
            key in current
            and key not in unproved
            and since is not None
            and mapping(entry.get("configuration")).get("version") == since.version
        ):
            carry.append(CarryForward(ident))
    return stale, tuple(carry)


def _selection(before: Record, after: Record) -> SelectionComparison:
    """Each side's `input_digest()` of its own inputs, never the digest its assessment records (FR-022)."""
    if "selection" not in before.manufacturing or "selection" not in after.manufacturing:
        return SelectionComparison(compared=False)
    return SelectionComparison(compared=True, changed=input_digest(before) != input_digest(after))


# A reference the fingerprints resolve: the document path, a JSON Pointer into it, the reference and the part it
# must be an occurrence of (a functional surface's PN), or None.
_Reference = tuple[str, str, str, str | None]


def _interface_references(record: Record) -> Iterator[_Reference]:
    """Each `@occurrence` end of an interface (from, to, pair) and each functional surface's `occurrence`."""
    for index, interface in enumerate(items(as_json(record.interfaces).get("interfaces"))):
        for at, end in _interface_ends(index, mapping(interface)):
            if isinstance(end, str) and end.startswith("@"):
                yield INTERFACES, at, end, None
        yield from _surface_references(index, mapping(interface))


def _interface_ends(index: int, interface: JsonMap) -> list[tuple[str, Any]]:
    """The pointer and value of the `from`, the `to` and each `pair` end of interface ``index``."""
    ends = [(pointer("interfaces", index, key), interface.get(key)) for key in ("from", "to")]
    pair = enumerate(items(interface.get("pair")))
    return ends + [(pointer("interfaces", index, "pair", position), end) for position, end in pair]


def _surface_references(index: int, interface: JsonMap) -> Iterator[_Reference]:
    """Each functional surface of interface ``index`` that names an `occurrence`, with the part it is of."""
    surfaces = enumerate(items(mapping(interface.get("functional")).get("surfaces")))
    for position, surface in surfaces:
        ref, pn = mapping(surface).get("occurrence"), mapping(surface).get("PN")
        if isinstance(ref, str):
            at = pointer("interfaces", index, "functional", "surfaces", position, "occurrence")
            yield INTERFACES, at, ref, pn if isinstance(pn, str) else None


def _operation_references(record: Record) -> Iterator[_Reference]:
    """Each `@occurrence` an assembly operation's `part` or `into` names."""
    for index, operation in enumerate(items(as_json(record.assembly).get("operations"))):
        for key in ("part", "into"):
            end = mapping(operation).get(key)
            if isinstance(end, str) and end.startswith("@"):
                yield ASSEMBLY, pointer("operations", index, key), end, None


def _unresolved(side: Side, label: str) -> Iterator[tuple[str | None, Finding]]:
    """One `selection.occurrence_unresolved` finding on each reference the fingerprints of `side` resolve that
    names no occurrence, through the resolver selection reads (FR-025, IR-068). Each is qualified by `label`, the
    side, and lies under the snapshot folder of a sealed side. Each comes with the PN the reference must be an
    occurrence of, which tells two lookups of one reference apart."""
    placed = Placement(side.inventory, ())
    for path, at, ref, pn in (*_interface_references(side.record), *_operation_references(side.record)):
        resolved = occurrence_of(placed, ref, at, path=path, pn=pn)
        if not isinstance(resolved, Occurrence):
            for found in resolved:
                yield pn, side.located(found.model_copy(update={"message": f"{label} side: {found.message}"}))


def _unresolved_references(before: Side | NoSide, after: Side | NoSide) -> tuple[Finding, ...]:
    """The unresolved references of each side that was read, each reported once: a reference at the same path
    and pointer on both sides, as two in-process records name it, is reported as the current side's, unless the
    two sides require it to be an occurrence of different parts."""
    found = [
        *(_unresolved(after, "current") if isinstance(after, Side) else ()),
        *(_unresolved(before, "earlier") if isinstance(before, Side) else ()),
    ]
    once: dict[tuple[str | None, str | None, str | None, str | None], Finding] = {}
    for pn, item in found:
        once.setdefault((item.path, item.pointer, item.subject, pn), item)
    return tuple(once.values())


def _status(changed: bool, unread: Sequence[Finding]) -> ImpactStatus:
    if unread:
        return "incomplete"
    return "impact" if changed else "unchanged"


def _in_both(
    differ: Mapping[str, tuple[str, ...]], old: Mapping[str, object], new: Mapping[str, object]
) -> dict[str, tuple[str, ...]]:
    """The changed domains of the keys that both sides have."""
    return {key: domains for key, domains in differ.items() if key in old and key in new}


def _selection_of(before: Side, after: Side, unread: Sequence[Finding]) -> SelectionComparison:
    """The selection comparison, not made while an input other than a guideline file went unread."""
    if any(not is_guideline_input(found.path) for found in unread):
        return SelectionComparison(compared=False)
    return _selection(before.record, after.record)


def _compared(before: Side, after: Side) -> Impact:
    """Both sides read. A side whose selection did not read (`Side.unread`) leaves the selection not compared and
    the comparison `incomplete`; every fingerprint, the stale evidence and the carry-forward stand, because no
    fingerprint domain reads the selection (FR-070). A refused guideline file leaves the comparison `incomplete`
    too: `source` is compared without the guideline sets, and no evidence it may affect carries forward."""
    unread = (*before.unread, *after.unread)
    guidelines = not any(is_guideline_input(found.path) for found in unread)
    old, new = before.fingerprints(guidelines=guidelines), after.fingerprints(guidelines=guidelines)
    unproved = frozenset() if guidelines else before.profile_subjects() | after.profile_subjects()
    differ = fp.changed_domains(old, new)
    changed = _in_both(differ, old, new)
    access_old, access_new = (side.access_fingerprints(guidelines=guidelines) for side in (before, after))
    access = _in_both(fp.changed_domains(access_old, access_new), old, new)
    additions, removals = tuple(sorted(new.keys() - old.keys())), tuple(sorted(old.keys() - new.keys()))
    record = view(after.record)
    obligations = [
        fp.SubjectOf(obligation, subject_of(obligation)) for obligation in required_checks(record).obligations
    ]
    current = new if guidelines else after.fingerprints()
    now = access_new if guidelines else after.access_fingerprints()
    stale_evidence, carry_forward = _evidence(record, current, before.since, unproved, now)
    selection = _selection_of(before, after, unread)
    downgrade = service_class_downgrade(view(before.record), record)
    return Impact(
        _status(any((changed, access, additions, removals, selection.changed, downgrade)), unread),
        changed,
        additions,
        removals,
        fp.stale_obligations(obligations, changed, access),
        stale_evidence,
        carry_forward,
        selection,
        before.since,
        _unread_inputs(unread, (before, after)),
        (*unread, *_unresolved_references(before, after)),
        {key: differ.get(key, ()) for key in removals},
        access,
        downgrade,
    )


def _decided_parts(record: Record) -> set[str]:
    """The parts a selection decision is on: each PN a candidate of selection.yaml names."""
    selection = record.manufacturing.get("selection")
    candidates = items(as_json(selection).get("candidates")) if selection is not None else []
    parts = (
        mapping(part).get("PN") for candidate in candidates for part in items(mapping(candidate).get("parts"))
    )
    return {pn for pn in parts if isinstance(pn, str)}


def _profile_parts(read: Sequence[Side]) -> tuple[str, ...]:
    """The parts of the sides that were read whose route names a capability profile."""
    return tuple(
        sorted({key for side in read for key in side.profile_subjects() if key in side.record.parts})
    )


def _unread_inputs(
    unread: Iterable[Finding], read: Sequence[Side], unformed: Sequence[NoSide] = ()
) -> tuple[UnreadInput, ...]:
    """Each input the findings of an unread side or document name, with the subjects it might affect on the sides
    that were read: the decision-bearing parts for the selection document; when both sides were read, every part
    whose route names a capability profile for a guideline file, whether or not its `source` holds a set; and for
    any other input every subject, with each part a side that was not formed read (`NoSide.parts`), and the
    subjects marked unknown when it did not read them all (FR-070)."""
    paths = dict.fromkeys(found.path for found in unread if found.path)
    if not paths:
        return ()
    decided = sorted(set().union(*(_decided_parts(side.record) for side in read)))
    every: list[str] = []
    if not all(path.endswith(_SELECTION_INPUT) for path in paths):
        parts = {fp.subject_key({"PN": pn}) for side in unformed for pn in side.parts or ()}
        every = sorted(set(decided).union(parts, *(side.fingerprints() for side in read)))
    unknown = any(not side.parts_complete for side in unformed)

    def subjects(path: str) -> UnreadInput:
        if path.endswith(_SELECTION_INPUT):
            return UnreadInput(path, tuple(decided))
        if not unformed and is_guideline_input(path):
            return UnreadInput(path, _profile_parts(read))
        return UnreadInput(path, tuple(every), subjects_unknown=unknown)

    return tuple(subjects(path) for path in paths)


def _incomplete(before: Side | NoSide, after: Side | NoSide) -> Impact:
    """A comparison with a side that could not be read: no domain change is proved, the selection is not
    compared, and the current side's stale evidence and carry-forward stand as computed (FR-070, FR-076), but for
    the evidence a refused guideline file may affect, which never carries forward."""
    read = [side for side in (before, after) if isinstance(side, Side)]
    unformed = [side for side in (before, after) if isinstance(side, NoSide)]
    unread = [
        found
        for side in (before, after)
        for found in (side.findings if isinstance(side, NoSide) else side.unread)
    ]
    since = before.since
    stale_evidence: dict[str, tuple[str, ...]] = {}
    carry_forward: tuple[CarryForward, ...] = ()
    if isinstance(after, Side):
        guideline = any(is_guideline_input(found.path) for found in unread)
        unproved = after.profile_subjects() if guideline else frozenset()
        stale_evidence, carry_forward = _evidence(
            view(after.record), after.fingerprints(), since, unproved, after.access_fingerprints()
        )
    return Impact(
        "incomplete",
        {},
        (),
        (),
        {},
        stale_evidence,
        carry_forward,
        SelectionComparison(compared=False),
        since,
        _unread_inputs(unread, read, unformed),
        (*unread, *_unresolved_references(before, after)),
    )


def compare(before: Side | NoSide, after: Side | NoSide) -> Impact:
    """The impact of changing the record state `before` into `after`, usually the current record. A side that
    could not be read gives an `incomplete` comparison (FR-070). A refused side (`impact.version_unknown`)
    refuses the whole call before any comparison (FR-064), so it raises ValueError here."""
    if any(isinstance(side, NoSide) and side.refused for side in (before, after)):
        raise ValueError("a refused side has no comparison: refuse the call with its findings")
    if isinstance(before, Side) and isinstance(after, Side):
        return _compared(before, after)
    return _incomplete(before, after)


def _cut(name: str, entries: Sequence[Any], truncated: dict[str, int]) -> list[Any]:
    """`entries`, already sorted by their key, cut at IMPACT_MAX_ENTRIES; the count left out goes in `truncated`."""
    if len(entries) > IMPACT_MAX_ENTRIES:
        truncated[name] = len(entries) - IMPACT_MAX_ENTRIES
    return list(entries[:IMPACT_MAX_ENTRIES])


def _cut_map(
    name: str, entries: Mapping[str, tuple[str, ...]], truncated: dict[str, int]
) -> dict[str, list[str]]:
    return {key: list(domains) for key, domains in _cut(name, sorted(entries.items()), truncated)}


def payload(impact: Impact, reopened: Reopened) -> ChangeImpact:
    """The `flow.impact` payload of `impact` and what it reopens (`record/impact/reopen.py`): each list and map
    sorted by its key (subject key, obligation id, evidence id, input path or PN) and cut at IMPACT_MAX_ENTRIES,
    with `truncated` naming each cut list and the count left out (FR-056). Both are computed whole before the
    cut. Each unread input's `subjects` is cut at the same bound; `truncated["incomplete"]` counts
    those subjects too, summed with the inputs the cut of `incomplete` left out. Findings have no key and keep
    their order. A reader treats a non-empty `truncated` as an incomplete result."""
    truncated: dict[str, int] = {}
    since = (
        {}
        if impact.since is None
        else {"version": impact.since.version, "manifest_sha256": impact.since.manifest_sha256}
    )
    incomplete = _cut("incomplete", sorted(impact.incomplete, key=lambda unread: unread.input), truncated)
    subjects_left_out = sum(max(len(unread.subjects) - IMPACT_MAX_ENTRIES, 0) for unread in incomplete)
    if subjects_left_out:
        truncated["incomplete"] = truncated.get("incomplete", 0) + subjects_left_out
    carry_forward = _cut(
        "carry_forward", sorted(impact.carry_forward, key=lambda item: item.evidence), truncated
    )
    data = {
        "since": since,
        "status": impact.status,
        "incomplete": [
            {"input": unread.input, "subjects": list(unread.subjects[:IMPACT_MAX_ENTRIES])}
            for unread in incomplete
        ],
        "recheck": {
            "status": "incomplete" if impact.status == "incomplete" else "complete",
            "stages": list(reopened.recheck_stages),
        },
        "changed": _cut_map("changed", impact.changed, truncated),
        "additions": _cut("additions", sorted(impact.additions), truncated),
        "removals": _cut("removals", sorted(impact.removals), truncated),
        "stale_obligations": _cut_map("stale_obligations", impact.stale_obligations, truncated),
        "stale_evidence": _cut_map("stale_evidence", impact.stale_evidence, truncated),
        "carry_forward": [{"evidence": item.evidence, "note": item.note} for item in carry_forward],
        "selection": {"compared": impact.selection.compared}
        | ({} if impact.selection.changed is None else {"changed": impact.selection.changed}),
        "affected_parts": _cut("affected_parts", sorted(reopened.affected_parts), truncated),
        "findings": [
            as_json(found) for found in _cut("findings", (*impact.findings, *reopened.findings), truncated)
        ],
        "truncated": truncated,
    }
    if impact.service_downgrade is not None:
        waived = _cut("service_class_downgrade", impact.service_downgrade.waived_obligations, truncated)
        data["service_class_downgrade"] = {
            "before": impact.service_downgrade.before,
            "after": impact.service_downgrade.after,
            "waived_obligations": waived,
        }
    if reopened.proposed_recheck_from is not None:
        data["proposed_recheck_from"] = reopened.proposed_recheck_from
    return ChangeImpact.model_validate(data)
