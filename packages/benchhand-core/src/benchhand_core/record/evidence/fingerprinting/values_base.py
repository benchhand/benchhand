# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record, its indexes and the lookups every subject's values share (see `record.evidence.fingerprints`)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from functools import cached_property
from typing import Any

from benchhand_core.record.evidence.fingerprinting.artifacts import (
    ABSENT,
    _get,
    _index_joints,
    as_read,
    assembly_without_instructions,
    citations_as_read,
    record_artifacts,
    without_instructions,
)
from benchhand_core.record.evidence.fingerprinting.canonical import Canonical
from benchhand_core.record.evidence.fingerprinting.domains import (
    DEFAULT_FRAME,
    JOINT,
)
from benchhand_core.record.evidence.view import JsonMap, RecordView, items, mapping
from benchhand_core.record.finding import pointer
from benchhand_core.record.rules.assembly import (
    AssemblyTooLargeError,
    Inventory,
    Occurrence,
    refuse_too_large,
)
from benchhand_core.record.selection.occurrences import INTERFACES, Placement, occurrence_of


class _Base:
    """The record, the indexes built once from it and the lookups the values of every subject share."""

    def __init__(self, record: RecordView, inventory: Inventory | None, geometry: Mapping[str, str | None]):
        # FR-055: no fingerprint is formed over a record past the size budget, before its assembly is read. The
        # assembly itself is counted, so an inventory kept from before an edit can't let it through.
        if inventory is not None and inventory.size_refusal is not None:
            raise AssemblyTooLargeError(inventory.size_refusal)
        refuse_too_large(record.assembly)
        self.record, self.inventory, self.geometry = record, inventory, geometry
        self.use_case = record.use_case or None
        self.assembly = assembly_without_instructions(record.assembly)
        self.operations = [
            op for op in items(without_instructions(record.operations)) if isinstance(op, Mapping)
        ]
        self.artifacts = record_artifacts(record)
        self._parts: dict[str, dict[str, Any]] = {}
        self._requirements: dict[str, list[Any]] = {}

    # --- indexes: each built once from the record, so no subject rescans the whole record ---------------

    @cached_property
    def canonical_assembly(self) -> Canonical:
        """The projected assembly as canonical JSON, written once for every subject whose values hold it, and
        hashed once for each text that leads up to it in a digest (every subject's begins `{"assembly":`)."""
        return Canonical(self.assembly)

    @cached_property
    def _steps_by_id(self) -> dict[str, JsonMap]:
        """Each step by its id, the first of a repeated one (`_step_named`)."""
        found: dict[str, JsonMap] = {}
        for op in self.operations:
            if isinstance(op.get("id"), str):
                found.setdefault(op["id"], op)
        return found

    @cached_property
    def _steps_by_end(self) -> dict[str, list[JsonMap]]:
        """The steps whose `part` or `into` is a given PN or `@occurrence`, in record order."""
        found: dict[str, list[JsonMap]] = defaultdict(list)
        for op in self.operations:
            part, into = op.get("part"), op.get("into")
            if isinstance(part, str):
                found[part].append(op)
            if isinstance(into, str) and into != part:
                found[into].append(op)
        return found

    @cached_property
    def _steps_by_interface(self) -> dict[str, list[JsonMap]]:
        found: dict[str, list[JsonMap]] = defaultdict(list)
        for op in self.operations:
            if isinstance(op.get("interface"), str):
                found[op["interface"]].append(op)
        return found

    @cached_property
    def _interfaces_by_part(self) -> dict[str, set[str]]:
        found: dict[str, set[str]] = defaultdict(set)
        for if_id, interface in self.record.interfaces.items():
            members = self._interface_ends(interface)
            members |= {mapping(s).get("PN") for s in items(_get(interface, "functional", "surfaces"))}
            for pn in members:
                if isinstance(pn, str):
                    found[pn].add(if_id)
        return found

    @cached_property
    def _requirements_by_part(self) -> dict[str, set[str]]:
        """The requirements whose `subjects` name each PN."""
        found: dict[str, set[str]] = defaultdict(set)
        for req_id, requirement in self.record.requirements.items():
            for subject in items(requirement.get("subjects")):
                pn = mapping(subject).get("PN")
                if isinstance(pn, str):
                    found[pn].add(req_id)
        return found

    def intent(self, pn: str) -> JsonMap:
        return mapping((self.record.parts.get(pn) or {}).get("intent"))

    def route(self, pn: str) -> list[JsonMap]:
        return [op for op in items(self.intent(pn).get("route")) if isinstance(op, Mapping)]

    def profiles(self, pn: str) -> list[str]:
        intent = self.intent(pn)
        names = [intent.get("material_profile")]
        names += [mapping(c).get("material_profile") for c in items(intent.get("components"))]
        return [name for name in names if isinstance(name, str)]

    def _profile(self, table: Mapping[str, JsonMap], name: str) -> Any:
        return table[name] if name in table else {"missing": name}

    def _source(self, path: str, named: Any) -> Any:
        """The `source` value of a cited file: the sha256 the record names, through `as_read` against the file
        read now; a sealed snapshot's view reads no file, so its value is the first sha256 the record names."""
        declared = self.artifacts.get(path, named)
        if self.record.cited_files is None:
            return declared
        return as_read(declared, self.record.cited_files.get(path, ABSENT))

    def _end_part(self, end: object) -> str | None:
        """The part an interface end or an operation's `part` or `into` names: a PN as it is, and an `@occurrence`
        through the occurrence resolver that selection and impact share (spec 013 FR-025, IR-068). None for any
        other end, such as a descriptive word, and for an occurrence that resolves to no part or through a refused
        inventory. The resolver's findings are dropped here; impact reports each unresolved reference."""
        if not isinstance(end, str):
            return None
        if end in self.record.parts:
            return end
        if not end.startswith("@") or self.inventory is None or self.inventory.refused:
            return None
        found = occurrence_of(Placement(self.inventory, ()), end, pointer("interfaces"), path=INTERFACES)
        return found.pn if isinstance(found, Occurrence) and found.pn in self.record.parts else None

    def _interface_ends(self, interface: JsonMap) -> set[str]:
        """The parts an interface's from, to and pair ends name."""
        ends = (interface.get("from"), interface.get("to"), *items(interface.get("pair")))
        return {pn for pn in map(self._end_part, ends) if pn is not None}

    def interfaces_of(self, pn: str) -> set[str]:
        return set(self._interfaces_by_part.get(pn, ()))

    def requirements_for(self, pn: str) -> list[Any]:
        """impact.py:397, formed once per part."""
        if pn not in self._requirements:
            self._requirements[pn] = self._requirements_for(pn)
        return self._requirements[pn]

    def _requirements_for(self, pn: str) -> list[Any]:
        intent = self.intent(pn)
        ids: set[str] = set()
        for entry in items(intent.get("functions")) + items(intent.get("critical_surfaces")) + self.route(pn):
            ids.update(items(mapping(entry).get("requirements")))
        ids.update(items(_get(intent, "service", "requirements")))
        ids |= self._requirements_by_part.get(pn, set())
        return [self.record.requirements[i] for i in sorted(ids) if i in self.record.requirements]

    def _step_named(self, ident: str) -> JsonMap | None:
        return self._steps_by_id.get(ident)

    def _retaining(self, step: JsonMap) -> list[JsonMap]:
        """The steps a `place` step's `retained_by` names, in the order it names them. An open fact, and an id
        that names no step, give none (FR-020)."""
        named = step.get("retained_by")
        found = (
            [self._step_named(ident) for ident in named if isinstance(ident, str)]
            if isinstance(named, list)
            else []
        )
        return [retainer for retainer in found if retainer is not None]

    def _step_members(self, ident: str) -> set[str]:
        """The parts of step `ident`: its `part` and `into`, and those of each step its `retained_by` names (FR-020).
        The parts its tool access cites are not among them: `envelope_parts` holds those for access evidence."""
        step = self._step_named(ident) or {}
        ends = [end for s in (step, *self._retaining(step)) for end in (s.get("part"), s.get("into"))]
        return {pn for pn in map(self._end_part, ends) if pn is not None}

    def _frame(self, pn: str) -> str:
        """The frame `pn` is modelled in: its model_frame, or assembly_zero when it states none (`DEFAULT_FRAME`)."""
        frame = mapping(self.record.parts.get(pn)).get("model_frame")
        return frame if isinstance(frame, str) else DEFAULT_FRAME

    @cached_property
    def _joints_by_id(self) -> dict[str, list[JsonMap]]:
        """Each joint id -> every assembly.yaml joint entry with it, in record order, indexed once per view."""
        return _index_joints(self.assembly)

    def joints(self, key: str) -> list[JsonMap]:
        """Every assembly.yaml joint entry with the id of the subject key `joint:<id>`."""
        return list(self._joints_by_id.get(key.removeprefix(JOINT), ()))

    def _step(self, part: Any) -> Any:
        """A bought part's STEP (`bought_geometry.step`): its artifact path and sha256, the sha256 through
        `citations_as_read` against the file read now when the STEP is a local artifact. None when it has none."""
        step = _get(part, "bought_geometry", "step")
        if not isinstance(step, Mapping):
            return None
        value = {"artifact": step.get("artifact"), "sha256": step.get("sha256")}
        cited = self.record.cited_files
        return value if cited is None else citations_as_read(value, cited)
