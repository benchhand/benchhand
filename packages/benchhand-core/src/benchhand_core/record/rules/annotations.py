# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The annotation rules on design/annotations.yaml (spec 005, FR-035 to FR-037, FR-039, FR-040, FR-084;
data-model.md, Annotation set and Edit identity), which the contract can't state. A record without the file gives
no finding (FR-042).

- Each edit's id appears once in its subject's set, across every entry kind: `annotations.duplicate_id`.
- Every part, occurrence, feature, interface, joint and step an edit names, in its key or its entry, resolves in
  the record, and so does each set's subject: `annotations.dangling_reference`, one per edit and id, at the first
  place the edit names it. A feature named with a component resolves on that component (annotation_index). An
  assembly step's part reference resolves through the assembly inventory, so a PN placed more than once names no
  occurrence. An edit whose key or target no longer resolves stays in the file: no rule writes it.
  A group's key is a derived group's id, which only the derived set holds, so `check_set` checks it.
- A material, and a callout label's material, is the part record's: `annotations.material_mismatch`. A component
  states no material of its own, so a component's material is its part's.
- A fastener's restated torque is its assembly step's: `annotations.torque_mismatch`. A step that states no known
  torque can't confirm one.
- A sourcing group holds only parts of its make_buy, as spec 006 resolves it (`make`, `buy` or `existing`), so
  fasteners and purchased hardware go in buy, and no reference geometry. A buy group that names a purchased-part
  class holds only bought parts of that class, `other` for a part that states none. A reference or construction
  group holds no product or kit occurrence:
  `annotations.group_member` (FR-035). The record has no mark for construction geometry, so a construction
  group is checked only for that.
- A callout on a feature names a kind the record gives that feature (annotation_index): `annotations.callout_kind`
  (FR-036).

Work bounds (FR-083): `design/annotations.yaml` is read within the record reader's byte, depth and alias bounds, and
`check` admits a document whose work is at most `ANNOTATION_REFERENCES`. Its work is counted from the document's
shape alone, before any record lookup or resolution (`_past_reference_bound`): one for each set's subject, and for
each edit the ids it names (its reference slots), or one for an edit that names none, such as a note. Past any bound
the document's one finding is `record.work_limit` (error), naming the document and the bound, and no rule runs, so
there is no partial pass. Within them the count of findings follows: each rule gives at most one finding of a code
at a set, at an edit or at one id an edit names, each of which counts at least one, so there are at most
`ANNOTATION_REFERENCES` of each code, and no finding repeats at its location.

`check_set(derived, edits)` is the Phase 4 entry: a replace or remove whose key matches no derived entry of the
derived set is `annotations.orphan_edit`, a warning. `identities(edits, read)` gives each part and occurrence the
edits name its stable identity (spec 006, FR-052), for the consumers that tie an entry to its scene object.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, NamedTuple

from benchhand_contracts.models.common.quantity_schema import Quantity, Quantity4
from benchhand_contracts.models.record.assembly_schema import ContextGroup, Role
from pydantic import ValidationError

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordWorkLimitError
from benchhand_core.record.finding import Finding, error, pointer, warning
from benchhand_core.record.model import AnnotationEdits, AnnotationSet, as_json
from benchhand_core.record.rules import annotation_index
from benchhand_core.record.rules.annotation_index import JsonMap, RecordIndex
from benchhand_core.record.rules.assembly import Inventory, Occurrence, inventory
from benchhand_core.record.rules.completeness import resolution
from benchhand_core.record.rules.roles import ResolvedOccurrence
from benchhand_core.record.store import ANNOTATION_REFERENCES, RecordRead
from benchhand_core.record.units import Ordering, compare

ANNOTATIONS = documents.ANNOTATIONS.path
# The entry kinds of a set, as its keys name them, in the contract's order.
ENTRY_KINDS = ("groups", "callouts", "materials", "finishes", "notes", "welds", "assembly_steps")
SINGULAR = {
    "groups": "group",
    "callouts": "callout",
    "materials": "material",
    "finishes": "finish",
    "notes": "note",
    "welds": "weld",
    "assembly_steps": "assembly step",
}
# The field of an entry that a replace or remove names as its key (FR-084); a note has none.
KEY_FIELDS = {
    "groups": "id",
    "callouts": "target",
    "materials": "body",
    "finishes": "target",
    "welds": "joint",
    "assembly_steps": "step",
}

DANGLING = "annotations.dangling_reference"
MATERIAL = "annotations.material_mismatch"
TORQUE = "annotations.torque_mismatch"
GROUP_MEMBER = "annotations.group_member"
CALLOUT_KIND = "annotations.callout_kind"
ORPHAN = "annotations.orphan_edit"

Where = tuple[str | int, ...]


@dataclass(frozen=True)
class _Edit:
    """One edit of a set, as its file states it, with its place."""

    subject: str
    kind: str
    index: int
    body: JsonMap

    def at(self, *parts: str | int) -> str:
        return pointer("sets", self.subject, self.kind, self.index, *parts)

    @property
    def name(self) -> str:
        return f"the {SINGULAR[self.kind]} edit {self.body['id']} at sets/{self.subject}/{self.kind}/{self.index}"

    @property
    def entry(self) -> JsonMap | None:
        return self.body.get("entry")


@dataclass(frozen=True)
class _Ref:
    """One id an edit names. `resolves` is None when the record document that holds it didn't read; `reason`
    says why one that doesn't resolve names nothing, when the resolver gives one. `occurrence` is the id of the
    occurrence an occurrence reference names: the one the inventory resolves it to, which a bare PN doesn't
    spell."""

    what: str
    ident: str
    where: Where
    resolves: bool | None
    reason: str | None = None
    occurrence: str | None = None


def _duplicate_ids(subject: str, edits: AnnotationEdits) -> Iterator[Finding]:
    """One finding at each edit of `subject`'s set whose id an earlier edit of the set already holds."""
    seen: set[str] = set()
    edit_set = edits.sets[subject]
    for kind in ENTRY_KINDS:
        for index, edit in enumerate(getattr(edit_set, kind) or ()):
            if edit.id in seen:
                message = (
                    f"the edit at sets/{subject}/{kind}/{index} repeats the id of an earlier edit in its set; "
                    "each edit id appears once in its set"
                )
                location = pointer("sets", subject, kind, index, "id")
                yield error(
                    "annotations.duplicate_id", ANNOTATIONS, message, pointer=location, subject=edit.id
                )
            seen.add(edit.id)


# --- references ------------------------------------------------------------------------------------------


def _part(record: RecordIndex, pn: str, where: Where) -> Iterator[_Ref]:
    yield _Ref("part", pn, where, record.has_part(pn))


def _part_ref(record: RecordIndex, ref: str, where: Where) -> Iterator[_Ref]:
    """A part number, or an occurrence by `@` and its id."""
    if not ref.startswith("@"):
        yield from _part(record, ref, where)
    else:
        occurrences = record.occurrences
        resolves = None if occurrences is None else ref[1:] in occurrences
        yield _Ref("occurrence", ref, where, resolves, occurrence=ref[1:])


def _step_part(record: RecordIndex, ref: str, where: Where) -> Iterator[_Ref]:
    """An assembly step's part reference: a PN's part, and the one occurrence the inventory resolves it to
    (rules/assembly.py), with that occurrence's id, so a bare PN of one explicit placement names that placement.
    It is unchecked while assembly.yaml doesn't read."""
    if not ref.startswith("@"):
        yield from _part(record, ref, where)
    placed: Inventory | None = record.inventory
    if placed is None:
        yield _Ref("occurrence", ref, where, None)
        return
    found = placed.resolve(ref)
    if isinstance(found, Occurrence):
        yield _Ref("occurrence", ref, where, True, occurrence=found.id)
    else:
        yield _Ref("occurrence", ref, where, False, found)


def _component(record: RecordIndex, pn: str, component: str, where: Where) -> _Ref:
    components = (record.parts[pn].get("intent") or {}).get("components") or []
    held = {item.get("id") for item in components if isinstance(item, Mapping)}
    return _Ref("component", f"{pn} component {component}", where, component in held)


def _feature(record: RecordIndex, pn: str, feature: JsonMap, where: Where) -> Iterator[_Ref]:
    """The feature `feature` names on `pn`, on its component when it names one, and its region. On a component
    the part lacks, the component is a dangling id and the feature is checked on the part alone, so a feature the
    part lost too is a second one."""
    name, component = feature["feature"], feature.get("component")
    if component is not None:
        held = _component(record, pn, component, (*where, "component"))
        yield held
        if not held.resolves:
            component = None
    on = f"{pn} feature {name}" if component is None else f"{pn} component {component} feature {name}"
    yield _Ref("feature", on, (*where, "feature"), record.has_feature(pn, name, component))
    if "region" in feature:
        region = feature["region"]
        ident = f"{pn} feature {name} region {region}"
        yield _Ref("region", ident, (*where, "region"), (pn, name, region) in record.regions)


def _target(record: RecordIndex, target: JsonMap, where: Where) -> Iterator[_Ref]:
    """A part, and the feature, region and component of it that `target` names. Only a part record that read is
    checked for what it declares."""
    pn = target["PN"]
    yield from _part(record, pn, (*where, "PN"))
    feature = target.get("feature")
    if feature is not None and pn in record.parts:
        yield from _feature(record, pn, feature, (*where, "feature"))


def _body(record: RecordIndex, body: JsonMap, where: Where) -> Iterator[_Ref]:
    pn = body["PN"]
    yield from _part(record, pn, (*where, "PN"))
    if "component" in body and pn in record.parts:
        yield _component(record, pn, body["component"], (*where, "component"))


def _joint(record: RecordIndex, joint: str, where: Where) -> Iterator[_Ref]:
    """An interface by its IF- id, or an assembly joint."""
    if joint.startswith("IF-"):
        yield _Ref(
            "interface", joint, where, None if record.interfaces is None else joint in record.interfaces
        )
    else:
        yield _Ref("joint", joint, where, None if record.joints is None else joint in record.joints)


def _step(record: RecordIndex, step: str, where: Where) -> Iterator[_Ref]:
    yield _Ref("assembly step", step, where, None if record.steps is None else step in record.steps)


Refs = Callable[[RecordIndex, Any, Where], Iterator[_Ref]]
# What a replace or remove key names, per entry kind; the same field of the entry names the same.
_KEY_REFS: Mapping[str, Refs] = {
    "callouts": _target,
    "materials": _body,
    "finishes": _target,
    "welds": _joint,
    "assembly_steps": _step,
}


def _members(refs: Refs, items: list[Any], where: Where) -> Callable[[RecordIndex], Iterator[_Ref]]:
    def walk(record: RecordIndex) -> Iterator[_Ref]:
        for position, item in enumerate(items):
            yield from refs(record, item, (*where, position))

    return walk


def _entry_refs(record: RecordIndex, kind: str, entry: JsonMap) -> Iterator[_Ref]:
    if kind == "groups":
        yield from _members(_part_ref, entry["members"], ("entry", "members"))(record)
    elif kind == "callouts":
        yield from _target(record, entry["target"], ("entry", "target"))
        yield from _part(record, entry["label"]["PN"], ("entry", "label", "PN"))
    elif kind == "assembly_steps":
        yield from _step_refs(record, entry)
    elif kind in _KEY_REFS:
        field = KEY_FIELDS[kind]
        yield from _KEY_REFS[kind](record, entry[field], ("entry", field))


def _edit_refs(record: RecordIndex, edit: _Edit) -> Iterator[_Ref]:
    """Every id `edit` names, its key's first. A group's key is no record id (module docstring)."""
    key, entry = edit.body.get("key"), edit.entry
    if key is not None and edit.kind in _KEY_REFS:
        yield from _KEY_REFS[edit.kind](record, key, ("key",))
    if entry is not None:
        yield from _entry_refs(record, edit.kind, entry)


def _step_refs(record: RecordIndex, entry: JsonMap) -> Iterator[_Ref]:
    yield from _step(record, entry["step"], ("entry", "step"))
    yield from _members(_step_part, entry["adds"], ("entry", "adds"))(record)
    for position, fastener in enumerate(entry["fasteners"]):
        yield from _step_part(record, fastener["occurrence"], ("entry", "fasteners", position, "occurrence"))


def _dangling(record: RecordIndex, edit: _Edit) -> Iterator[Finding]:
    """One finding per id `edit` names that doesn't resolve, at the first place it names it."""
    reported: set[str] = set()
    for ref in _edit_refs(record, edit):
        if ref.resolves is not False or ref.ident in reported:
            continue
        reported.add(ref.ident)
        message = f"{edit.name} names the {ref.what} {ref.ident}, which the record doesn't hold"
        if ref.reason is not None:
            message = f"{edit.name} names {ref.ident}, which resolves to no one {ref.what}: {ref.reason}"
        yield error(DANGLING, ANNOTATIONS, message, pointer=edit.at(*ref.where), subject=ref.ident)


def _subject(record: RecordIndex, subject: str) -> Iterator[Finding]:
    """The set's subject: a part, or a subassembly while assembly.yaml reads."""
    if record.has_part(subject) or record.subassemblies is None or subject in record.subassemblies:
        return
    message = f"the set sets/{subject} is for {subject}, which is no part or subassembly of the record"
    yield error(DANGLING, ANNOTATIONS, message, pointer=pointer("sets", subject), subject=subject)


# --- the record's values ----------------------------------------------------------------------------------


def _material_mismatch(
    edit: _Edit, pn: str, stated: str, record: RecordIndex, where: Where
) -> Iterator[Finding]:
    part = record.parts.get(pn)
    if part is None or stated == part.get("material"):
        return
    message = f"{edit.name} states a material for {pn} that differs from its part record's material"
    yield error(MATERIAL, ANNOTATIONS, message, pointer=edit.at(*where), subject=pn)


def _materials(record: RecordIndex, edit: _Edit) -> Iterator[Finding]:
    """A material entry's material, and a callout label's, is its part record's (FR-037)."""
    entry = edit.entry
    if entry is None:
        return
    if edit.kind == "materials":
        yield from _material_mismatch(
            edit, entry["body"]["PN"], entry["material"], record, ("entry", "material")
        )
    elif edit.kind == "callouts":
        label = entry["label"]
        yield from _material_mismatch(
            edit, label["PN"], label["material"], record, ("entry", "label", "material")
        )


def _quantity(value: Any) -> Quantity | Quantity4 | None:
    if not isinstance(value, Mapping):
        return None
    try:
        return Quantity4.model_validate(value) if "lower" in value else Quantity.model_validate(value)
    except ValidationError:
        return None


def _step_torque(step: JsonMap) -> Quantity | Quantity4 | None:
    """The known torque the assembly step states, or None."""
    fact = step.get("torque")
    if not isinstance(fact, Mapping) or fact.get("status") != "known":
        return None
    return _quantity(fact.get("value"))


def _torques(record: RecordIndex, edit: _Edit) -> Iterator[Finding]:
    """Each fastener's restated torque is its step's (FR-039; plan M9). A step that doesn't resolve has its
    dangling reference instead."""
    entry = edit.entry
    if (
        edit.kind != "assembly_steps"
        or entry is None
        or record.steps is None
        or entry["step"] not in record.steps
    ):
        return
    stated = _step_torque(record.steps[entry["step"]])
    for position, fastener in enumerate(entry["fasteners"]):
        if "torque" not in fastener:
            continue
        restated = _quantity(fastener["torque"])
        if stated is not None and restated is not None and compare(restated, stated) is Ordering.equal:
            continue
        message = (
            f"{edit.name} restates a torque for {fastener['occurrence']} that differs from the torque of the "
            f"assembly step {entry['step']}, or that step states no known torque"
        )
        where = edit.at("entry", "fasteners", position, "torque")
        yield error(TORQUE, ANNOTATIONS, message, pointer=where, subject=entry["step"])


def _unsourced(record: RecordIndex, sourcing: JsonMap, member: str) -> str | None:
    """Why `member` doesn't belong in a sourcing group of `sourcing`, by spec 006's sourcing of its part, or None.
    A group that names a purchased-part class holds only bought parts of that class, so the drawing groups them as
    the scene's `[Purchased]` subgroup does (plan M8)."""
    found = record.sourcing(member)
    if found is None:
        return None
    make_buy, purchased = found
    wanted = sourcing["make_buy"]
    if make_buy.value != wanted:
        return f"its part is {make_buy.value}, so it belongs in the {make_buy.value} group, not the {wanted} group"
    wanted_class = sourcing.get("purchased_class")
    if wanted_class is not None and purchased is not None and purchased.value != wanted_class:
        return (
            f"its part is a bought part of class {purchased.value}, so it belongs in a group of that class, "
            f"not in one of class {wanted_class}"
        )
    return None


def _misplaced(record: RecordIndex, group: JsonMap, member: str) -> str | None:
    """Why `member` doesn't belong in `group` (FR-035), or None. Reference geometry is a context occurrence of
    the reference group (spec 006, FR-036, FR-037)."""
    resolved = record.role(member)
    if resolved is None:
        return None
    role, context_group = resolved
    if group["kind"] == "sourcing":
        if role is Role.context and context_group is ContextGroup.reference:
            return "it is reference geometry, which goes in its own reference group"
        return _unsourced(record, group["sourcing"], member)
    if group["kind"] in ("reference", "construction") and role in (Role.product, Role.kit):
        return f"it is a {role.value} occurrence, not reference or construction geometry"
    return None


def _group_members(record: RecordIndex, edit: _Edit) -> Iterator[Finding]:
    entry = edit.entry
    if edit.kind != "groups" or entry is None:
        return
    for position, member in enumerate(entry["members"]):
        reason = _misplaced(record, entry, member)
        if reason is not None:
            message = f"{edit.name} puts {member} in the group {entry['id']}: {reason}"
            where = edit.at("entry", "members", position)
            yield error(GROUP_MEMBER, ANNOTATIONS, message, pointer=where, subject=member)


def _callout_kind(record: RecordIndex, edit: _Edit) -> Iterator[Finding]:
    """A callout on a feature names a kind the record gives the feature (FR-036). A feature that doesn't
    resolve has its dangling reference instead."""
    entry = edit.entry
    if edit.kind != "callouts" or entry is None:
        return
    target = entry["target"]
    kind, feature = target.get("feature_kind"), target.get("feature")
    if kind is None or feature is None or target["PN"] not in record.parts:
        return
    declared = (target["PN"], feature["feature"])
    if declared not in record.features or kind in record.kinds.get(declared, frozenset()):
        return
    message = (
        f"{edit.name} calls out {target['PN']} feature {feature['feature']} as a {kind}, which the record "
        "doesn't state that feature is"
    )
    where = edit.at("entry", "target", "feature_kind")
    yield error(CALLOUT_KIND, ANNOTATIONS, message, pointer=where, subject=feature["feature"])


RULES = (_dangling, _materials, _torques, _group_members, _callout_kind)


def _edits(document: JsonMap) -> Iterator[_Edit]:
    for subject, edit_set in document["sets"].items():
        for kind in ENTRY_KINDS:
            for position, body in enumerate(edit_set.get(kind) or ()):
                yield _Edit(subject, kind, position, body)


def _target_slots(target: JsonMap) -> int:
    """The ids a callout's or a finish's target names (`_target`): its part, and its feature's own ids."""
    feature = target.get("feature")
    if feature is None:
        return 1
    return 2 + (feature.get("component") is not None) + ("region" in feature)


def _body_slots(body: JsonMap) -> int:
    return 1 + ("component" in body)


def _one_slot(_value: Any) -> int:
    return 1


# The ids a key, or the same field of an entry, names per entry kind, as `_KEY_REFS` resolves them.
_KEY_SLOTS: Mapping[str, Callable[[Any], int]] = {
    "callouts": _target_slots,
    "materials": _body_slots,
    "finishes": _target_slots,
    "welds": _one_slot,
    "assembly_steps": _one_slot,
}


def _entry_slots(kind: str, entry: JsonMap) -> int:
    """The ids `entry` names, as `_entry_refs` resolves them, counted from its shape alone."""
    if kind == "groups":
        return len(entry["members"])
    if kind == "callouts":
        return _target_slots(entry["target"]) + 1
    if kind == "assembly_steps":
        return 1 + len(entry["adds"]) + len(entry["fasteners"])
    return _KEY_SLOTS[kind](entry[KEY_FIELDS[kind]]) if kind in _KEY_SLOTS else 0


def _edit_work(edit: _Edit) -> int:
    """The reference slots `edit` names, its key's and its entry's, by no lookup; one for an edit that names none."""
    key, entry = edit.body.get("key"), edit.entry
    slots = _KEY_SLOTS[edit.kind](key) if key is not None and edit.kind in _KEY_SLOTS else 0
    if entry is not None:
        slots += _entry_slots(edit.kind, entry)
    return max(1, slots)


def _past_reference_bound(document: JsonMap) -> bool:
    """Whether the work of `document` is past `ANNOTATION_REFERENCES` (FR-083): one per set's subject, and each
    edit's `_edit_work`, counted from the document's shape alone, before any record lookup, and stopped past the
    bound."""
    work = len(document["sets"])
    for edit in _edits(document):
        work += _edit_work(edit)
        if work > ANNOTATION_REFERENCES.value:
            return True
    return work > ANNOTATION_REFERENCES.value


def check(
    edits: AnnotationEdits,
    read: RecordRead,
    resolved: Mapping[str, ResolvedOccurrence] | None = None,
    placed: Inventory | None = None,
) -> list[Finding]:
    """The annotation findings on a contract-valid design/annotations.yaml, against the record `read`;
    `resolved` is its occurrences' role resolution, None where that can't run, and `placed` its assembly's
    inventory, built from `read` when not given."""
    document = as_json(edits)
    if _past_reference_bound(document):
        return RecordWorkLimitError(ANNOTATIONS, ANNOTATION_REFERENCES).findings()
    record = annotation_index.index(read, resolved, placed)
    findings = [finding for subject in edits.sets for finding in _duplicate_ids(subject, edits)]
    for subject in document["sets"]:
        findings.extend(_subject(record, subject))
    for edit in _edits(document):
        for rule in RULES:
            findings.extend(rule(record, edit))
    return findings


class Reference(NamedTuple):
    """A part or occurrence reference an edit names: `what` is `part` or `occurrence`, `ref` as the edit writes
    it. One authored PN can name both: a step's bare PN names its part and the occurrence it resolves to."""

    what: str
    ref: str


def identities(edits: AnnotationEdits, read: RecordRead) -> dict[Reference, str]:
    """Each part and occurrence reference a contract-valid `edits` names, with its stable identity in spec 006's
    resolution of the record `read` (rules/roles.py; FR-052): the resolver's `PN@occurrence` for an occurrence,
    even one a bare PN names, and the part number for a part. A reference that resolves to no identity is left
    out: its dangling reference reports it, or its document's own finding. Past `ANNOTATION_REFERENCES` it gives
    none, and `check` gives the refusal."""
    document = as_json(edits)
    if _past_reference_bound(document):
        return {}
    placed = None if read.assembly is None else inventory(read.assembly, read.parts, read.refused_parts)[0]
    resolved = resolution(read, placed)
    record = annotation_index.index(read, resolved, placed)
    found: dict[Reference, str] = {}
    for edit in _edits(document):
        for ref in _edit_refs(record, edit):
            identity = _identity(record, ref)
            if identity is not None:
                found[Reference(ref.what, ref.ident)] = identity
    return found


def _identity(record: RecordIndex, ref: _Ref) -> str | None:
    if ref.what == "part":
        return record.part_identity(ref.ident)
    if ref.what == "occurrence" and ref.occurrence is not None:
        return record.occurrence_identity(ref.occurrence)
    return None


def check_set(derived: AnnotationSet, edits: AnnotationEdits) -> list[Finding]:
    """The orphan edits of `derived`'s subject (FR-084): each replace or remove whose key matches no entry of
    `derived` marked derived. `derived` is the set the record derives before the edits apply, since a removed
    entry is left out once they do."""
    document = as_json(edits)
    edit_set = document["sets"].get(derived.subject)
    if edit_set is None:
        return []
    entries = as_json(derived)
    findings: list[Finding] = []
    for kind, field in KEY_FIELDS.items():
        keys = [item["entry"][field] for item in entries[kind] if item["origin"] == "derived"]
        for position, body in enumerate(edit_set.get(kind) or ()):
            if body["op"] == "add" or body["key"] in keys:
                continue
            edit = _Edit(derived.subject, kind, position, body)
            message = f"{edit.name} names a key that no derived {SINGULAR[kind]} of the set holds"
            findings.append(warning(ORPHAN, ANNOTATIONS, message, pointer=edit.at("key"), subject=body["id"]))
    return findings
