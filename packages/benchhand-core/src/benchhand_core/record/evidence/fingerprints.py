# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Dependency fingerprints: what each subject's evidence relied on, by domain, and what changed since a build.

A port of the prototype's impact.py (skills/cad-record/scripts/impact.py at release.toml reference_commit
412b5d9): DOMAINS and FAMILY_DOMAINS (lines 75-135), the per-subject values (`_Record`, lines 263-461),
`fingerprints` (463), `subject_fingerprints` (472), `changed_domains` (524), `stale_obligations` (535),
`unrecorded_domains` (556) and `evidence_staleness` (568). Values are read from the v3 documents as JSON, so
a digest is reproducible from the record; it is not byte-compatible with a prototype digest.

`item_subject_fingerprints` adds the concept, envelope and joint subjects of spec 012's approval scope (its FR-048),
through the same `digest`. They are not the prototype's and leave every existing subject's fingerprint as it was.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Any

from benchhand_contracts.models.flow.flow_schema import ApprovedItemKind
from benchhand_contracts.models.record.assembly_schema import Role
from benchhand_contracts.models.record.common_schema import Obligation
from pydantic import ValidationError

from benchhand_core.record import documents
from benchhand_core.record.evidence.built import FileState
from benchhand_core.record.evidence.guidelines import digests_for
from benchhand_core.record.evidence.view import JsonMap, RecordView, is_fact, items, mapping
from benchhand_core.record.finding import pointer
from benchhand_core.record.model import Assembly, Part
from benchhand_core.record.rules import assembly_steps, roles
from benchhand_core.record.rules.assembly import (
    AssemblyTooLargeError,
    Inventory,
    Occurrence,
    refuse_too_large,
)
from benchhand_core.record.selection.occurrences import INTERFACES, Placement, occurrence_of

DOMAINS = (
    "use_case",
    "load",
    "environment",
    "material",
    "condition",
    "lot",
    "process",
    "route",
    "capability",
    "setup",
    "orientation",
    "finish",
    "geometry",
    "interface",
    "occurrences",
    "criterion",
    "source",
    "appearance",
)
_EVERYTHING = frozenset(DOMAINS) - {"appearance", "occurrences"}
OPT_IN = frozenset(DOMAINS) - _EVERYTHING
_JUDGED = frozenset({"criterion", "source"})
_MAKING = frozenset(
    {"process", "route", "capability", "setup", "orientation", "finish", "material", "condition"}
)
_ENGINEERING = _JUDGED | {
    "use_case",
    "geometry",
    "material",
    "condition",
    "load",
    "environment",
    "orientation",
    "process",
    "route",
    "finish",
}
# The domains each check family depends on; the longest matching prefix decides (impact.py:101).
FAMILY_DOMAINS: tuple[tuple[str, frozenset[str]], ...] = (
    ("cad.", frozenset({"geometry"})),
    ("cad.glb_step_agreement", frozenset({"geometry", "occurrences"})),
    ("cad.product_exports", frozenset({"geometry", "occurrences"})),
    ("cad.declared_dimensions", frozenset({"occurrences"})),
    ("route.", _JUDGED | _MAKING),
    ("process.", _JUDGED | _MAKING | {"geometry"}),
    ("purchase.", _JUDGED | {"process", "route", "load", "environment", "geometry", "occurrences"}),
    ("optical.", _JUDGED | {"material", "process", "route", "finish"}),
    ("engineering.", _ENGINEERING),
    ("engineering.stop_reaction", _ENGINEERING | {"interface"}),
    ("feature.", _JUDGED | _MAKING | {"geometry", "interface"}),
    (
        "interface.",
        _JUDGED
        | {
            "geometry",
            "interface",
            "material",
            "condition",
            "process",
            "route",
            "capability",
            "finish",
            "load",
        }
        | {"environment"},
    ),
    (
        "contact.",
        _JUDGED | {"geometry", "interface", "material", "condition", "finish", "load", "environment"},
    ),
    ("motion.", _JUDGED | {"geometry", "interface", "material", "finish", "load", "process"}),
    ("assembly.", _JUDGED | {"geometry", "interface"}),
    (
        "function.",
        _JUDGED
        | {"geometry", "material", "condition", "load", "environment", "interface", "process", "finish"},
    ),
    ("export.3mf", frozenset({"geometry", "material", "appearance"})),
    ("requirement.", _EVERYTHING),
    ("policy.", _EVERYTHING),
)
# Obligations the record itself decides, recomputed on every read and never stale (impact.py:135).
RECORD_FAMILIES = ("intent.", "assembly.joint", "existing.")
# A part that records no model_frame is modelled in assembly zero (assembly_data.py:33).
DEFAULT_FRAME = "assembly_zero"
# The item subjects of spec 012's approval scope that are no obligation's subject (spec 012 FR-048): the record's one
# concept and one envelope, each with its kind as its id, and joint:<J-id> for each assembly.yaml joint.
CONCEPT = "concept"
ENVELOPE = "envelope"
JOINT = "joint:"
# The family whose evidence reads the access projection of a step: the parts its tool access cites as envelope join
# the step's members (FR-053), with the composed poses and geometry of the occurrences the access check reads.
# Installation order and closure (assembly.order) read none of them.
ACCESS = "assembly.access"
# The family whose evidence reads the export projection of the product: each shipped occurrence's group, label and frame.
EXPORT = "cad.product_exports"
PRODUCT = "product"
# The part fields a product export groups, labels and places a part by (roles.py `_resolve`, the part's model frame),
# fingerprinted as the record states them only when its occurrences don't resolve (fail closed).
EXPORT_FIELDS = ("make_buy", "purchased_class", "title", "rev", "model_frame")
# The roles whose occurrences a product export ships: context and tooling stay in the scene (FR-041).
SHIPPED = frozenset({Role.product, Role.kit})
# The step fields no product export reads, left out of the product's export projection. A shipped occurrence's
# placement comes from its occurrence and subassembly entries (`rules.assembly.inventory`), its group and label from
# `roles.resolve_occurrences` and the parts, and an exploded view's offsets from the drawing's `explode`. A step's
# travel direction (FR-028) and its retaining steps (FR-018) are read by the order, closure and access checks. The
# export tree's inventory also counts the `retained_by` ids against the assembly size limit, but assessment enforces
# that limit before it judges a ledger entry, so neither field changes the contents of an export that passes it.
# Every other step field stays in the projection: over-stale is the safe side.
EXPORT_UNREAD_STEP_FIELDS = ("direction", "retained_by")


def family_domains(family: str) -> frozenset[str]:
    """impact.py:138: an unlisted family depends on every domain but the opt-in ones."""
    best = max((prefix for prefix, _ in FAMILY_DOMAINS if family.startswith(prefix)), key=len, default=None)
    return dict(FAMILY_DOMAINS)[best] if best is not None else _EVERYTHING


def is_access(family: str | None) -> bool:
    """Whether `family` is assembly.access, the one family that reads a step's access projection (FR-053)."""
    return family is not None and family.startswith(ACCESS)


def reads_projection(family: str | None, key: str) -> bool:
    """Whether evidence of `family` on subject `key` reads that subject's family projection (`access_fingerprints`)
    rather than its shared fingerprints: assembly.access on a step, and cad.product_exports on the product."""
    if family is None:
        return False
    if is_access(family):
        return key.startswith("op:")
    return family.startswith(EXPORT) and key == PRODUCT


def subject_key(subject: Mapping[str, Any]) -> str:
    """The fingerprinted subject: a PN, an IF, op:<id>, a REQ or product (impact.py:144)."""
    if subject.get("PN"):
        return str(subject["PN"])
    if subject.get("interface"):
        return str(subject["interface"])
    if subject.get("assembly_operation"):
        return f"op:{subject['assembly_operation']}"
    if subject.get("requirements"):
        return str(list(subject["requirements"])[0])
    return "product"


class Canonical:
    """A value already written as canonical JSON (`canonical_json`), to stand where the value would in one that
    `digest` forms. The text is the same as the value's own, so a digest does not change: a large value that many
    digests share is serialized once, and hashed once for each cached prefix that leads up to it (`hashed_after`)."""

    __slots__ = ("_states", "text")

    def __init__(self, value: Any) -> None:
        self.text = canonical_json(value)
        self._states: dict[str, Any] = {}

    def hashed_after(self, prefix: str) -> Any:
        """A sha256 that has hashed `prefix` and then this text, as UTF-8. The state after a prefix is kept, for a
        bounded number of prefixes (`_KEPT_STATES`), and each call is given a copy of it, so the text is hashed once per
        cached prefix. Once all the slots are full, a prefix that is not cached is hashed with the text again on every
        call: the bound limits memory, not the work for an uncached prefix."""
        state = self._states.get(prefix)
        if state is None:
            state = hashlib.sha256((prefix + self.text).encode("utf-8"))
            if len(self._states) < _KEPT_STATES:
                self._states[prefix] = state
        return state.copy()


_KEPT_STATES = 16  # the texts a Canonical keeps a hash state after; the fingerprints write it after one
_JSON: dict[str, Any] = {
    "sort_keys": True,
    "separators": (",", ":"),
    "ensure_ascii": False,
    "allow_nan": False,
}


class _HoldsCanonical(Exception):
    """A value being written holds a Canonical, so it is written around it (`_chunks`)."""


def _plain(other: Any) -> str:
    if isinstance(other, Canonical):
        raise _HoldsCanonical
    return str(other)


def _key(key: Any) -> str:
    """A mapping key as `json.dumps` writes it, by its own encoder, so a key it would refuse is refused."""
    return json.dumps({key: None}, **_JSON)[1 : -len(":null}")]


def _chunks(value: Any) -> list[str | Canonical]:
    """`value` as canonical JSON, in pieces: each Canonical stands as itself, each other piece is written by
    `json.dumps`. A value that holds no Canonical is one piece. One that does is a dict, list or tuple (`json.dumps`
    reaches a Canonical only through those), written as `json.dumps` writes it: the items of a dict sorted, then
    each key and value with no whitespace. No data value can stand for a Canonical: none is spliced in by text."""
    if isinstance(value, Canonical):
        return [value]
    try:
        return [json.dumps(value, default=_plain, **_JSON)]
    except _HoldsCanonical:
        pass
    if isinstance(value, dict):
        pairs = [(f"{_key(key)}:", child) for key, child in sorted(value.items())]
        return _joined("{", pairs, "}")
    return _joined("[", [("", child) for child in value], "]")


def _joined(opening: str, pairs: list[tuple[str, Any]], closing: str) -> list[str | Canonical]:
    found: list[str | Canonical] = [opening]
    for index, (label, child) in enumerate(pairs):
        found.append(("," if index else "") + label)
        found.extend(_chunks(child))
    found.append(closing)
    return found


def _text(chunk: str | Canonical) -> str:
    return chunk.text if isinstance(chunk, Canonical) else chunk


def canonical_json(value: Any) -> str:
    """`value` as canonical JSON: sorted keys, no whitespace, not ASCII-escaped. A `Canonical` inside it is
    written as its own text; any other value JSON can't hold is written as its `str`."""
    return "".join(_text(chunk) for chunk in _chunks(value))


def digest(value: Any) -> str:
    """sha256 of `value` as canonical JSON: sorted keys, no whitespace, UTF-8 (impact.py:172). The one canonical
    JSON of record evidence: the acceptance digest and every fingerprint go through it. NaN and Infinity raise
    ValueError (layout.py:767); any other value JSON can't hold is written as its `str`. The first `Canonical` in
    the text starts from the hash state it keeps after the text before it, so its own text is not hashed again."""
    chunks = _chunks(value)
    first = next((index for index, chunk in enumerate(chunks) if isinstance(chunk, Canonical)), None)
    if first is None:
        return hashlib.sha256("".join(map(_text, chunks)).encode("utf-8")).hexdigest()
    shared = chunks[first]
    assert isinstance(shared, Canonical)
    hashed = shared.hashed_after("".join(map(_text, chunks[:first])))
    hashed.update("".join(map(_text, chunks[first + 1 :])).encode("utf-8"))
    return str(hashed.hexdigest())


def _index_joints(assembly: Any) -> dict[str, list[JsonMap]]:
    """Each joint id -> every assembly.yaml joint entry with it, in record order."""
    found: dict[str, list[JsonMap]] = defaultdict(list)
    for joint in items(mapping(assembly).get("joints")):
        if isinstance(joint, Mapping) and isinstance(joint.get("id"), str):
            found[joint["id"]].append(joint)
    return dict(found)


def _interface_ends_of(interface: JsonMap | None) -> Any:
    """The `from`, `to` and `pair` of an interface entry, which is all the order rule reads of it (FR-016); None
    for an id no entry has."""
    if interface is None:
        return None
    return {key: interface.get(key) for key in ("from", "to", "pair")}


def _without(data: Any, *keys: str) -> Any:
    return {k: v for k, v in data.items() if k not in keys} if isinstance(data, Mapping) else data


def _recorded(value: Any) -> bool:
    """Whether a geometry value records something: it is present and is no open fact (unknown or not
    applicable)."""
    return value is not None and not (is_fact(value) and value.get("status") != "known")


def without_instructions(operations: Any) -> Any:
    """`operations` with the `instructions` field removed from each operation entry only. Instructions are
    display text for the build guide and the assembly sheets; no check reads them, so no fingerprint may cover
    them (FR-027). Other keys, such as a user-named profile, are never touched."""
    if isinstance(operations, list):
        return [_without(op, "instructions") for op in operations]
    return operations


def assembly_without_instructions(assembly: Any) -> Any:
    """`assembly` with its top-level `operations` projected through `without_instructions`."""
    if isinstance(assembly, Mapping) and "operations" in assembly:
        return {**assembly, "operations": without_instructions(assembly["operations"])}
    return assembly


def _with_export_steps(value: Any, key: str) -> Any:
    """`value` with each step of its list at `key` without `EXPORT_UNREAD_STEP_FIELDS`; any other value as it is."""
    if not isinstance(value, Mapping) or not isinstance(value.get(key), list):
        return value
    return {**value, key: [_without(step, *EXPORT_UNREAD_STEP_FIELDS) for step in value[key]]}


def _get(data: Any, *path: str) -> Any:
    for key in path:
        if not isinstance(data, Mapping):
            return None
        data = data.get(key)
    return data


def artifacts_named(value: Any) -> dict[str, Any]:
    """Every `artifact` path a structure names, with the sha256 beside it (impact.py:192)."""
    found: dict[str, Any] = {}

    def walk(item: Any) -> None:
        if isinstance(item, Mapping):
            if isinstance(item.get("artifact"), str):
                found.setdefault(item["artifact"], item.get("sha256"))
            for child in item.values():
                walk(child)
        elif isinstance(item, list):
            for child in item:
                walk(child)

    walk(value)
    return found


def record_artifacts(record: RecordView) -> dict[str, Any]:
    """Every source artifact (relative to design/) the record names, with the first sha256 named: the record
    documents, the project's guideline sets (their limits' citations), the selection and the ledger entries'
    source and criterion source (manufacturing_intent.py:1340 `source`, 2230, 2253-2264)."""
    ledger = [
        [mapping(entry).get("source"), mapping(mapping(entry).get("criterion")).get("source")]
        for entry in record.evidence
    ]
    return artifacts_named(
        [
            record.product,
            record.requirements_document,
            list(record.interfaces.values()),
            record.assembly,
            list(record.parts.values()),
            list(record.materials.values()),
            list(record.capabilities.values()),
            list(record.guidelines),
            record.selection,
            ledger,
        ]
    )


# The `source` value of a cited file that is missing or does not read: no sha256 is this string, so a fingerprint
# formed over it never matches one formed while the file read.
ABSENT = "absent"


def cited_file_state(files: Mapping[str, FileState], rel: str) -> str:
    """The sha256 the reader read for the cited file design/`rel` (no-follow, as a regular file under its root),
    or ABSENT. The one read behind every `source` value of the current record."""
    state = files.get(f"{documents.DESIGN}/{rel}")
    return state.sha256 if state is not None and state.sha256 is not None else ABSENT


def with_cited_files(record: RecordView, files: Mapping[str, FileState]) -> RecordView:
    """`record` with the state of every source artifact it names, from `files`: a cited file removed or changed
    with no record edit then changes the `source` fingerprint of every subject that relies on it."""
    return replace(
        record, cited_files={rel: cited_file_state(files, rel) for rel in record_artifacts(record)}
    )


def as_read(declared: Any, read: str) -> Any:
    """The fingerprint input of a citation naming `declared` for a file read as `read` (a sha256 or ABSENT):
    `declared` itself when they match, so a stored fingerprint over a matching file is unchanged, and both
    otherwise. Neither the file alone nor the citation alone can then change back to the sealed value."""
    return declared if declared == read else f"{declared} read as {read}"


def citations_as_read(value: Any, cited_files: Mapping[str, str]) -> Any:
    """`value` with the sha256 beside each `artifact` it cites taken through `as_read` against the state in
    `cited_files` (`with_cited_files`): a file that matches its citation leaves `value` as it was."""
    if isinstance(value, Mapping):
        found = {key: citations_as_read(child, cited_files) for key, child in value.items()}
        if isinstance(value.get("artifact"), str) and "sha256" in value:
            found["sha256"] = as_read(value["sha256"], cited_files.get(value["artifact"], ABSENT))
        return found
    if isinstance(value, list):
        return [citations_as_read(child, cited_files) for child in value]
    return value


class _Values:
    """The values each domain of a subject depends on (impact.py:263 `_Record`)."""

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

    def part_values(self, pn: str) -> dict[str, Any]:
        """A part's values, formed once and read by every subject that has it as a member."""
        if pn not in self._parts:
            self._parts[pn] = self._part_values(pn)
        return self._parts[pn]

    def _part_values(self, pn: str) -> dict[str, Any]:
        part = self.record.parts.get(pn)
        if part is None:
            return {}
        values = self._making_values(pn, part)
        values.update(self._use_values(pn, part))
        sources = artifacts_named(
            [values["material"], values["capability"], part.get("procurement"), values["criterion"]]
        )
        values["source"] = {path: self._source(path, sha) for path, sha in sorted(sources.items())}
        values["source"].update(self._guideline_sources(pn))
        self._existing_values(values, part)
        mounting = self.mounting_inputs(pn)
        if mounting is not None:
            values["occurrences"] = mounting
        return values

    def _existing_values(self, values: dict[str, Any], part: JsonMap) -> None:
        """An existing part's `existing.dimensions` joins its geometry values, without its cited sources, and those
        sources join `source` (FR-006), each cited sha256 through `citations_as_read`: a cited file removed or
        changed with no record edit then changes the part's `source` digest. A part without `existing` is left as
        it was, so its digests don't move."""
        dimensions = mapping(part.get("existing")).get("dimensions")
        if dimensions is None:
            return
        values["geometry"]["existing"] = _without(dimensions, "sources")
        sources = items(mapping(dimensions).get("sources"))
        cited = self.record.cited_files
        values["source"]["existing.dimensions"] = (
            sources if cited is None else citations_as_read(sources, cited)
        )

    def _source(self, path: str, named: Any) -> Any:
        """The `source` value of a cited file: the sha256 the record names, through `as_read` against the file
        read now; a sealed snapshot's view reads no file, so its value is the first sha256 the record names."""
        declared = self.artifacts.get(path, named)
        if self.record.cited_files is None:
            return declared
        return as_read(declared, self.record.cited_files.get(path, ABSENT))

    def _guideline_sources(self, pn: str) -> dict[str, str]:
        """`guideline:<id@revision>` -> sha256 of every guideline set a capability profile of the part's
        route resolves through for its own materials, or for every material when one is undecided
        (impact.py:343-351)."""
        intent = self.intent(pn)
        components = [mapping(c) for c in items(intent.get("components"))]
        declared = [intent.get("material_profile")]
        declared += [c.get("material_profile") for c in components if c.get("material_profile") is not None]
        undecided = any(
            not isinstance(m, str) and mapping(m).get("status") != "not_applicable" for m in declared
        )
        names = [] if undecided else self.profiles(pn)
        found: dict[str, str] = {}
        for op in self.route(pn):
            profile = op.get("capability")
            if isinstance(profile, str):
                chosen = digests_for(self.record.guideline_digests.get(profile), names)
                found.update({f"guideline:{ref}": sha for ref, sha in chosen.items()})
        return found

    def _making_values(self, pn: str, part: JsonMap) -> dict[str, Any]:
        intent, route = self.intent(pn), self.route(pn)
        materials = [self._profile(self.record.materials, name) for name in self.profiles(pn)]
        capabilities = [
            self._profile(self.record.capabilities, op["capability"])
            for op in route
            if isinstance(op.get("capability"), str)
        ]
        state_keys = ("id", "material_state_in", "material_state_out", "input_state", "output_state")
        return {
            "material": {
                "declared": part.get("material"),
                "profile": intent.get("material_profile"),
                "profiles": materials,
            },
            "condition": {
                "profiles": [mapping(m).get("process_state") for m in materials],
                "route": [{k: op.get(k) for k in state_keys} for op in route],
            },
            "process": {
                "process": part.get("process"),
                "make_buy": part.get("make_buy"),
                "procurement": _get(part, "procurement", "mode"),
                "kinds": [op.get("kind") for op in route],
                "route": None if route else intent.get("route"),
            },
            "route": [
                _without(op, "setup", "orientation", "supports", "post_processing", "allowances")
                for op in route
            ],
            "capability": {
                "profiles": capabilities,
                "facts": [op.get("capability") for op in route if isinstance(op.get("capability"), Mapping)],
            },
            "setup": [{"id": op.get("id"), "setup": op.get("setup")} for op in route],
            "orientation": [
                {"id": op.get("id"), "orientation": op.get("orientation"), "supports": op.get("supports")}
                for op in route
            ],
            "finish": {
                "finish": part.get("finish"),
                "operations": [
                    {
                        "id": op.get("id"),
                        "post_processing": op.get("post_processing"),
                        "allowances": op.get("allowances"),
                    }
                    for op in route
                ],
            },
        }

    def _use_values(self, pn: str, part: JsonMap) -> dict[str, Any]:
        intent = self.intent(pn)
        service = intent.get("service")
        wanted = service.get("loads") if isinstance(service, Mapping) else None
        loads = _get(self.use_case, "loads")
        if isinstance(loads, list) and wanted:
            loads = [load for load in loads if isinstance(load, Mapping) and load.get("id") in wanted]
        return {
            "use_case": _without(self.use_case, "status", "decision"),
            "load": {
                "loads": loads,
                "motion": _get(self.use_case, "motion"),
                "service": _without(service, "environment"),
            },
            "environment": {
                "product": _get(self.use_case, "environment"),
                "part": _get(service, "environment"),
            },
            "geometry": {
                "model": self.geometry.get(pn),
                "manufacture": part.get("manufacture"),
                "components": intent.get("components"),
                "critical_surfaces": intent.get("critical_surfaces"),
            },
            "appearance": {"color": intent.get("color")},
            "interface": {
                "interfaces": [self.record.interfaces[i] for i in sorted(self.interfaces_of(pn))],
                "operations": self._steps_by_end.get(pn, []),
                "datums": _get(part, "drawing", "datum_features"),
            },
            "criterion": {
                "requirements": self.requirements_for(pn),
                "policy": _get(self.use_case, "evidence_policy"),
            },
        }

    def mounting_inputs(self, pn: str) -> Any:
        """The occurrences domain of a part (impact.py:357): a bought part's explicit occurrences, the
        operations naming them and its model_frame (impact.py:240-267); a made part, all of assembly.yaml with
        its model frame."""
        frame = self._frame(pn)
        if any(op.get("kind") == "purchased" for op in self.route(pn)):
            if self.inventory is None:
                return {"inventory": "unresolved", "model_frame": frame}
            mine = sorted(self.inventory.of(pn), key=lambda occurrence: occurrence.id)
            if not any(occurrence.explicit for occurrence in mine):
                return None
            explicit = {
                o.get("id"): o
                for o in items(self.record.assembly.get("occurrences"))
                if isinstance(o, Mapping)
            }
            occurrences = [
                {
                    "id": occurrence.id,
                    "ref": occurrence.ref,
                    "occurrence": explicit.get(occurrence.id),
                    "operations": sorted(
                        str(op.get("id")) for op in self._steps_by_end.get(occurrence.ref, ())
                    ),
                }
                for occurrence in mine
            ]
            return {"model_frame": frame, "occurrences": occurrences}
        if not self.record.made(pn):
            return None
        # assembly_zero, stated or omitted, is one frame: it hashes as the omitted default did, so stating the default
        # changes no digest
        stated = None if frame == DEFAULT_FRAME else frame
        return {"assembly": self.canonical_assembly, "model_frame": stated}

    def heat_set_inputs(self, if_id: str) -> Any:
        """impact.py:376."""
        if not _get(self.record.interfaces.get(if_id), "limits", "heat_set"):
            return None
        return {
            "interfaces": [self.record.interfaces[i] for i in sorted(self.record.interfaces)],
            "assembly": self.canonical_assembly,
            "geometry": {pn: self.part_values(pn).get("geometry") for pn in sorted(self.record.parts)},
        }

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

    def members(self, key: str) -> list[str]:
        """impact.py:413; a joint's members are the parts its parent and child name."""
        parts = self.record.parts
        if key in self.record.interfaces:
            return sorted(self._interface_ends(self.record.interfaces[key]))
        if key.startswith("op:"):
            return sorted(self._step_members(key[3:]))
        if key.startswith(JOINT):
            ends = [end for joint in self.joints(key) for end in (joint.get("parent"), joint.get("child"))]
            return sorted({pn for pn in map(self._end_part, ends) if pn is not None})
        if key in self.record.requirements:
            linked = sorted(pn for pn in parts if any(r.get("id") == key for r in self.requirements_for(pn)))
            return linked or sorted(parts)
        return sorted(parts)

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

    def _with_joint(self, retainer: JsonMap) -> JsonMap:
        """A retaining step with the joint record its `verify_joint` names, so a change to that joint stales the
        held placement's evidence (FR-020). A step that names no joint is as it was; a name no joint carries is
        named as missing."""
        named = retainer.get("verify_joint")
        if not isinstance(named, str):
            return retainer
        return {**retainer, "joint": self._joint_of(f"{JOINT}{named}")}

    def _step_members(self, ident: str) -> set[str]:
        """The parts of step `ident`: its `part` and `into`, and those of each step its `retained_by` names (FR-020).
        The parts its tool access cites are not among them: `envelope_parts` holds those for access evidence."""
        step = self._step_named(ident) or {}
        ends = [end for s in (step, *self._retaining(step)) for end in (s.get("part"), s.get("into"))]
        return {pn for pn in map(self._end_part, ends) if pn is not None}

    def envelope_parts(self, key: str) -> set[str]:
        """The project parts the `tool_access` entries of step `key` (`op:<id>`) cite as `envelope_part` (FR-053).
        Empty for any other subject."""
        if not key.startswith("op:"):
            return set()
        cited = (
            mapping(e).get("envelope_part")
            for e in items((self._step_named(key[3:]) or {}).get("tool_access"))
        )
        return {pn for pn in cited if isinstance(pn, str) and pn in self.record.parts}

    def values(self, key: str, *, access: bool = False) -> dict[str, Any]:
        """impact.py:427. With `access`, the values of the subject as its family projection reads them
        (`reads_projection`): for a step, its access projection, where the parts its tool access cites as envelope
        join its members, each member's geometry through `_envelope_geometry` (a bought part's STEP with it), and the
        occurrences the access check reads join its geometry (`_access_inputs`); for the product, its export
        projection (`_export_inputs`). No other family reads them (FR-053)."""
        if key in self.record.parts:
            return self.part_values(key)
        access = access and key.startswith("op:")
        envelope = self.envelope_parts(key) if access else set()
        members = {pn: self.part_values(pn) for pn in sorted({*self.members(key), *envelope})}
        combined: dict[str, Any] = {d: {pn: v.get(d) for pn, v in members.items()} for d in DOMAINS}
        if access:
            combined["geometry"] = {pn: self._envelope_geometry(pn) for pn in members}
        combined["use_case"] = _without(self.use_case, "status", "decision")
        own = self._subject_view(key, combined, access)
        # the subject's own criterion and operation cite files directly, not only through its member parts
        cited = self.record.cited_files
        combined.update(own if cited is None else citations_as_read(own, cited))
        combined.pop("lot", None)
        for domain in OPT_IN:
            combined.pop(domain, None)
        heat_sets = self.heat_set_inputs(key) if key in self.record.interfaces else None
        if heat_sets is not None:
            combined["occurrences"] = heat_sets
        # cad.product_exports places every delivered occurrence where the record does (impact.py:481). Stated
        # limit: the value covers every occurrence, so moving a context or tooling placement stales the row
        # too; role-aware narrowing is later work. That fails toward stale.
        if key == "product":
            combined["occurrences"] = {
                "assembly": self.canonical_assembly,
                "sourcing": {
                    pn: (part or {}).get("make_buy") for pn, part in sorted(self.record.parts.items())
                },
            }
        if access:
            combined["geometry"] = {"parts": combined["geometry"], "access": self._access_inputs(key[3:])}
        return combined

    def projection(self, key: str, *, export: bool = True) -> dict[str, Any]:
        """The family projection of subject `key`: a step's access projection, or the product's export projection,
        where each shipped part's geometry holds its bought STEP as read (`_export_geometry`), since an export writes a
        bought part as its STEP, and the occurrences add what the export groups, labels and places each shipped
        occurrence by (`_export_inputs`). With `export`, the product's steps leave out the fields no export reads
        (`_export_steps`); without it, they stay, for evidence that names no family (`viewed_fingerprints`)."""
        if key != PRODUCT:
            return self.values(key, access=True)
        combined = self.values(key)
        combined["geometry"] = self._export_geometry()
        combined["occurrences"] = {**combined["occurrences"], "export": self._export_inputs()}
        if export:
            self._export_steps(combined)
        return combined

    def _export_steps(self, combined: dict[str, Any]) -> None:
        """The product's steps in `combined`, as its sequence, its member parts and its assembly hold them, without
        `EXPORT_UNREAD_STEP_FIELDS`. Every other step field stays, so a step edit that could change what ships still
        stales the export."""
        interface = combined["interface"]
        parts = {pn: _with_export_steps(value, "operations") for pn, value in interface["parts"].items()}
        narrowed = {**_with_export_steps(interface, "assembly_sequence"), "parts": parts}
        combined["interface"] = narrowed
        combined["occurrences"]["assembly"] = self._export_assembly

    @cached_property
    def _export_assembly(self) -> Canonical:
        """The projected assembly (`canonical_assembly`) with each step's `EXPORT_UNREAD_STEP_FIELDS` left out."""
        return Canonical(_with_export_steps(self.assembly, "operations"))

    def _export_geometry(self) -> dict[str, Any]:
        """Each part's geometry domain, with its bought STEP beside it (`_envelope_geometry`) when a product or kit
        occurrence of it resolves (`SHIPPED`): only those parts are in a product file (FR-035), so a STEP of a part
        that is only context or tooling is no input of the export. A record whose occurrences don't resolve gives
        every part's STEP (fail closed)."""
        resolved = self._resolved
        shipped = None if resolved is None else {f.pn for f in resolved.values() if f.role in SHIPPED}
        return {
            pn: self._envelope_geometry(pn)
            if shipped is None or pn in shipped
            else self.part_values(pn).get("geometry")
            for pn in sorted(self.record.parts)
        }

    def _export_inputs(self) -> Any:
        """What a product export reads of each occurrence it ships (a product or kit one, `SHIPPED`) besides its
        geometry and placement, as `roles.resolve_occurrences` resolves it: its `PN@occurrence` identity and its
        group path in the product tree (its sourcing and purchased class, `other` when it states none), its part's
        title and revision (its label) and the frame the part is modelled in (`_frame`). A context or tooling
        occurrence ships in no product export, so its part's labels are not read. A record whose occurrences don't
        resolve gives every part's export fields as stated, so any edit to one stales the evidence (fail closed)."""
        resolved = self._resolved
        if resolved is None:
            return {
                "unresolved": {
                    pn: {field: mapping(part).get(field) for field in EXPORT_FIELDS}
                    for pn, part in sorted(self.record.parts.items())
                }
            }
        return {
            ident: self._shipped(found) for ident, found in sorted(resolved.items()) if found.role in SHIPPED
        }

    def _shipped(self, found: roles.ResolvedOccurrence) -> dict[str, Any]:
        part = mapping(self.record.parts.get(found.pn))
        return {
            "identity": found.identity,
            "role": found.role.value,
            "stowed": found.stowed,
            "product_path": None if found.product_path is None else list(found.product_path),
            "title": part.get("title"),
            "rev": part.get("rev"),
            "model_frame": self._frame(found.pn),
        }

    def _frame(self, pn: str) -> str:
        """The frame `pn` is modelled in: its model_frame, or assembly_zero when it states none (`DEFAULT_FRAME`)."""
        frame = mapping(self.record.parts.get(pn)).get("model_frame")
        return frame if isinstance(frame, str) else DEFAULT_FRAME

    @cached_property
    def _typed(self) -> tuple[Assembly, dict[str, Part]] | None:
        """The assembly and part records as the rules read them, validated back from the view. None when they don't
        validate: nothing the rules resolve from them is then known, and each input that needs it fails closed."""
        try:
            assembly = Assembly.model_validate(self.record.assembly)
            parts = {pn: Part.model_validate(part) for pn, part in self.record.parts.items()}
        except ValidationError:
            return None
        return assembly, parts

    @cached_property
    def _resolved(self) -> Mapping[str, roles.ResolvedOccurrence] | None:
        """Each occurrence's role, sourcing and product-tree path (`roles.resolve_occurrences`); None with no
        inventory, a refused one or records that don't validate."""
        placed, typed = self.inventory, self._typed
        if placed is None or placed.refused or typed is None:
            return None
        return roles.resolve_occurrences(typed[0], typed[1], placed)

    @cached_property
    def _facts(self) -> assembly_steps.BuildFacts | None:
        """What the build rules read of the rest of the record, formed as validate forms it
        (`assembly_steps.build_facts`): the existing occurrences, in place from the start of every build (FR-007),
        among them. None with no inventory, a refused one or records that don't validate."""
        placed, typed = self.inventory, self._typed
        if placed is None or placed.refused or typed is None:
            return None
        return assembly_steps.build_facts(typed[0], typed[1], placed)

    @cached_property
    def _normalized(self) -> assembly_steps.Operations | None:
        """The steps as the order and access rules read them (`assembly_steps.normalize`), or None when they don't
        normalize."""
        try:
            return assembly_steps.normalize(self.record.assembly)
        except assembly_steps.OperationsError:
            return None

    @cached_property
    def _state(self) -> assembly_steps.AssemblyState | None:
        """The build state the order and access rules read, with the existing occurrences validate gives them
        (`_facts`), or None when it can't be formed: no inventory, a refused one, records that don't validate, or
        steps that don't normalize."""
        placed, facts, operations = self.inventory, self._facts, self._normalized
        if placed is None or facts is None or operations is None:
            return None
        try:
            return assembly_steps.sequence(operations, placed, facts.existing)
        except assembly_steps.OperationsError:
            return None

    @cached_property
    def _steps(self) -> dict[str, assembly_steps.StepState]:
        """Each step id -> its first step state."""
        found: dict[str, assembly_steps.StepState] = {}
        for step in self._state.steps if self._state is not None else ():
            found.setdefault(step.operation.id, step)
        return found

    @cached_property
    def _placed(self) -> dict[str, str]:
        """Each occurrence id -> the digest of what the access check reads of it, filled as it is asked for."""
        return {}

    def _occurrence(self, ident: str) -> str:
        """The digest of occurrence `ident` as the access check places it: its part, the part's model frame and
        geometry domain, and its composed placement (FR-012), the subassemblies above it
        included. An id that names no occurrence is named as unresolved."""
        if ident not in self._placed:
            self._placed[ident] = digest(self._occurrence_value(ident))
        return self._placed[ident]

    def _occurrence_value(self, ident: str) -> Any:
        placed = self.inventory
        occurrence = None if placed is None else placed.occurrences.get(ident)
        if placed is None or occurrence is None:
            return {"unresolved": ident}
        chain = placed.placements.get(ident)
        pn = occurrence.pn
        return {
            "PN": pn,
            "model_frame": self._frame(pn),
            "geometry": self._part_geometry(pn),
            "placement": None if chain is None else [p.model_dump(mode="json") for p in chain],
            "incomplete_ancestry": ident in placed.incomplete_ancestry,
        }

    def _part_geometry(self, pn: str) -> Any:
        """The geometry domain of `pn` with its bought STEP as read (`_envelope_geometry`), since the access check
        places a bought part by its STEP; read once per part. A PN with no part record is named as missing."""
        if pn not in self._geometries:
            known = pn in self.record.parts
            self._geometries[pn] = self._envelope_geometry(pn) if known else {"missing": pn}
        return self._geometries[pn]

    @cached_property
    def _geometries(self) -> dict[str, Any]:
        return {}

    def _operated(self, step: assembly_steps.StepState) -> Any:
        """The operated occurrence of a step, or for a step whose part is a unit, every member of that unit."""
        if not step.operation.names_unit:
            return self._occurrence(step.part)
        state = self._state
        build = None if state is None else state.builds.get(step.part)
        if build is None:
            return {"unit": step.part, "unknown": True}
        members = build.members | build.installed | build.moved
        return {
            "unit": step.part,
            "base": self._resolved_base(step.part),
            "members": {ref: self._occurrence(ref) for ref in sorted(members)},
        }

    def _resolved_base(self, unit: str) -> Any:
        """The base of sub-build `unit` as the access check resolves it (`assembly_steps.unit_base`), with the
        occurrence it names: a bench part that is a bare id gives no base, whatever `Build.base` holds, and a base
        that names no occurrence is unresolved."""
        state = self._state
        base = None if state is None else assembly_steps.unit_base(state, unit)
        return "unresolved" if base is None else {"id": base, "occurrence": self._occurrence(base)}

    def access_resolves(self, ident: str) -> bool:
        """Whether the access check resolves step `ident` (`assembly_steps.sequence`): the build state holds it, the
        planner resolves every reference it names, and a unit it installs has a build, so `_access_inputs` reads the
        step itself, not the whole assembly."""
        state, step = self._state, self._steps.get(ident)
        if state is None or step is None or state.unresolved.get(ident) is not None:
            return False
        return not step.operation.names_unit or step.part in state.builds

    def placed_sealed(self) -> bool:
        """Whether every occurrence read so far through `_occurrence` resolves to a part with a model source
        sha256 in `geometry`."""
        placed = self.inventory
        if placed is None:
            return False
        found = (placed.occurrences.get(ident) for ident in self._placed)
        return all(
            occurrence is not None and self.geometry.get(occurrence.pn) is not None for occurrence in found
        )

    def _access_inputs(self, ident: str) -> Any:
        """What the access check of step `ident` reads of the build (`assembly_steps.access_plan`): the operated
        occurrence (a unit's members), the receiving one and every other occurrence present once the step is done,
        the obstacles, each through `_occurrence`; how the planner resolved each reference the step names
        (`_references`); and the joint the step verifies (`_access_joint`). A step the build state doesn't hold gives
        the whole assembly without its steps, and every part's frame and geometry, so any change to them stales the
        step's access evidence (fail closed)."""
        step = self._steps.get(ident)
        if step is None:
            return {
                "unresolved": _without(self.assembly, "operations"),
                "parts": {
                    pn: {"model_frame": self._frame(pn), "geometry": self._part_geometry(pn)}
                    for pn in sorted(self.record.parts)
                },
            }
        return {
            "operated": self._operated(step),
            "receiving": None if step.into is None else self._occurrence(step.into),
            # the obstacles: every occurrence present but the operated one
            "present": self._present(step.present),
            "operated_present": step.part in step.present,
            "references": self._references(step),
            **self._access_joint(step),
        }

    def _references(self, step: assembly_steps.StepState) -> dict[str, Any]:
        """Each reference the step names as the planner resolved it (`assembly_steps.sequence`): its part, its
        receiver and each part it closes, as occurrence ids, one that doesn't resolve standing for itself, and the
        planner's reason when one doesn't (it names no occurrence, or is ambiguous: its PN is placed more than once).
        That reason makes the step's access unknown (`assembly_steps._access_unknowns`), and an implicit occurrence's
        id is its PN, so the resolved ids alone don't show it."""
        state = self._state
        return {
            "part": step.part,
            "into": step.into,
            "closes": list(step.closes),
            "unresolved": "unresolved" if state is None else state.unresolved.get(step.operation.id),
        }

    def _access_joint(self, step: assembly_steps.StepState) -> dict[str, Any]:
        """The joint the step verifies, as the access check reads it (FR-028: a fasten's direction against the joint
        axis), for every step that names one; nothing for one that doesn't, so its digests don't move."""
        named = step.operation.verify_joint
        return {} if named is None else {"verified_joint": self._verified_joint(step.operation.id, named)}

    def _present(self, present: assembly_steps.Present) -> str:
        """The digest of the occurrences in `present`, each through `_occurrence`, formed once per snapshot: steps
        that share their build's state share it (`assembly_steps.MAX_STEP_STATE`)."""
        kept = self._presents.get(id(present))
        if kept is None or kept[0] is not present:
            kept = (present, digest({ref: self._occurrence(ref) for ref in sorted(present)}))
            self._presents[id(present)] = kept
        return kept[1]

    @cached_property
    def _presents(self) -> dict[int, tuple[assembly_steps.Present, str]]:
        return {}

    @cached_property
    def _placements(self) -> Mapping[str, assembly_steps.Placement] | None:
        """Each place step's retention as validate and the assessor resolve it, with the same build facts
        (`_facts`); None when they can't be formed."""
        placed, facts = self.inventory, self._facts
        if placed is None or facts is None:
            return None
        return assembly_steps.placements(self.record.assembly, placed, facts)

    def _retention(self, ident: str) -> Any:
        """FR-018 on place step `ident`: the ids its `retained_by` names that the order rule accepts, which record
        order decides (a later joining step of the place's build, before its unit's first install). A place the
        build state doesn't hold gives every step id in record order, so any move stales it (fail closed)."""
        found = (self._placements or {}).get(ident)
        if found is not None:
            return {"accepted": list(found.retainers)}
        return {"record_order": [op.get("id") for op in self.operations]}

    def _verified_joint(self, ident: str, named: str) -> dict[str, Any]:
        """The joint `verify_joint` names on step `ident`, as the access check reads it (FR-028: a fasten's direction
        against the joint axis): its record with its driver chain (`_joint_inputs`), the occurrence its child resolves
        to and, for a step whose part is a unit, that unit's base. What can't be resolved is named as unresolved."""
        facts = self._facts
        found: dict[str, Any] = {
            **self._joint_of(f"{JOINT}{named}"),
            "child": "unresolved" if facts is None else facts.joint_children.get(named),
        }
        step = self._steps.get(ident)
        if step is None or step.operation.names_unit:
            found["base"] = "unresolved" if step is None else self._resolved_base(step.part)
        return found

    @cached_property
    def _sequence(self) -> str:
        """The digest of the whole sequence as the order rule reads it (`assembly_steps.check_order`), formed once
        per view and held by every step's order values (`_step_view`): any reorder, membership or resolution change
        anywhere stales every step's order evidence. Over-staling is accepted: the rule reads other steps through
        positions, closures, units still pending and retainers, and only the whole sequence closes that input set."""
        return digest(self._sequence_inputs())

    def _sequence_inputs(self) -> dict[str, Any]:
        """Every step entry in record order, which holds each step's id, kind, position, part, receiver, `closes`,
        `retained_by`, `predecessors` and sub-build; what the rule resolves references and builds from
        (`_order_inventory`); every joint a step verifies, with its driver chain (FR-024); and every interface a place
        step cites (FR-016), as the rule reads it: the `from`, `to` and `pair` of the first entry of a repeated id
        (`record.first_interfaces`), and nothing else of the entry."""
        joints = sorted({n for op in self.operations if isinstance(n := op.get("verify_joint"), str)})
        places = (op.get("interface") for op in self.operations if op.get("kind") == "place")
        cited = sorted({i for i in places if isinstance(i, str)})
        first = self.record.first_interfaces
        return {
            "operations": self.assembly.get("operations"),
            "inventory": self._order_inventory(),
            "joints": {name: self._joint_of(f"{JOINT}{name}") for name in joints},
            "interfaces": {i: _interface_ends_of(first.get(i)) for i in cited},
        }

    def _order_inventory(self) -> Any:
        """What the order rule resolves references, builds, members and bases from: every occurrence in inventory
        order with its PN and whether it is listed, the subassembly each belongs to in that order, the PNs with a part
        record, and the build facts (`_facts`): the subassembly ids, each occurrence's role and the existing ones.
        Without an inventory, None; when the facts can't be formed, every part record (fail closed)."""
        placed, facts = self.inventory, self._facts
        if placed is None:
            return None
        return {
            "refused": placed.refused,
            "occurrences": [[ident, o.pn, o.explicit] for ident, o in placed.occurrences.items()],
            "subassembly_of": list(map(list, placed.subassembly_of.items())),
            "part_numbers": sorted(placed.part_numbers),
            "facts": {"parts": self.record.parts} if facts is None else self._order_facts(facts),
        }

    @staticmethod
    def _order_facts(facts: assembly_steps.BuildFacts) -> dict[str, Any]:
        return {
            "subassemblies": sorted(facts.subassemblies),
            "roles": {ident: role.value for ident, role in facts.roles.items()},
            "existing": sorted(facts.existing),
        }

    def _step_view(self, ident: str, combined: Mapping[str, Any], access: bool) -> dict[str, Any]:
        """Step `ident`'s entry, with each step its `retained_by` names and which of them record order accepts
        (FR-018), and, for its order values, the whole sequence (`_sequence`). The access projection reads no other
        step: what it reads of the build state is in its geometry (`_access_inputs`)."""
        operation = self._step_named(ident)
        retaining = self._retaining(operation) if operation is not None else []
        if operation is not None and retaining:
            operation = {
                **operation,
                "retaining": [self._with_joint(r) for r in retaining],
                "retention": self._retention(ident),
            }
        found: dict[str, Any] = {"operation": operation, "parts": combined["interface"]}
        if not access:
            found["sequence"] = self._sequence
        return {"interface": found}

    def _subject_view(self, key: str, combined: Mapping[str, Any], access: bool = False) -> dict[str, Any]:
        policy = _get(self.use_case, "evidence_policy")
        requirements = self.record.requirements
        if key in self.record.interfaces:
            interface = self.record.interfaces[key]
            return {
                "interface": {
                    "interface": interface,
                    "operations": self._steps_by_interface.get(key, []),
                },
                "criterion": {
                    "acceptance": _get(interface, "functional", "acceptance"),
                    "requirements": [
                        requirements[r]
                        for r in items(_get(interface, "functional", "requirements"))
                        if r in requirements
                    ],
                    "policy": policy,
                },
            }
        if key.startswith("op:"):
            return self._step_view(key[3:], combined, access)
        if key.startswith(JOINT):
            return {"interface": {"joint": self._joint_of(key), "parts": combined["interface"]}}
        if key in requirements:
            return {"criterion": {"requirement": requirements[key], "policy": policy}}
        view = {"criterion": {"requirements": [r for _, r in sorted(requirements.items())], "policy": policy}}
        if key == "product":
            view["interface"] = {
                "parts": combined["interface"],
                "assembly_sequence": self.operations,
                "assembly_inventory": _without(self.assembly, "operations"),
            }
        return view

    @cached_property
    def _joints_by_id(self) -> dict[str, list[JsonMap]]:
        """Each joint id -> every assembly.yaml joint entry with it, in record order, indexed once per view."""
        return _index_joints(self.assembly)

    def joints(self, key: str) -> list[JsonMap]:
        """Every assembly.yaml joint entry with the id of the subject key `joint:<id>`."""
        return list(self._joints_by_id.get(key.removeprefix(JOINT), ()))

    @cached_property
    def _joint_values(self) -> dict[str, dict[str, Any]]:
        return {}

    def _joint_of(self, key: str) -> dict[str, Any]:
        """`_joint_inputs` of joint subject `key`, formed once per view: every step that verifies or is retained
        through the joint, and the joint's own subject, share it."""
        if key not in self._joint_values:
            self._joint_values[key] = self._joint_inputs(key)
        return self._joint_values[key]

    def _joint_inputs(self, key: str) -> dict[str, Any]:
        """A joint's entry. A coupled joint follows a driver joint through a profile or a mechanism, so it
        also depends on its driver chain: each driver joint in turn, and the profile or mechanism each coupling
        names. One that is missing is named as missing."""
        mine = self.joints(key)
        if all(joint.get("coupling") is None for joint in mine):
            return {"joints": mine}
        return {"joints": mine, "kinematics": self._driver_chain(mine)}

    @cached_property
    def _mechanisms(self) -> dict[str, JsonMap]:
        return {str(m.get("id")): m for m in items(self.assembly.get("mechanisms")) if isinstance(m, Mapping)}

    def _driver_chain(self, mine: list[JsonMap]) -> dict[str, dict[str, Any]]:
        """The driver joints, profiles and mechanisms the couplings of `mine` follow, through each driver's own
        coupling, each visited once."""
        profiles, mechanisms = mapping(self.assembly.get("profiles")), self._mechanisms
        chain: dict[str, dict[str, Any]] = {"joints": {}, "profiles": {}, "mechanisms": {}}
        todo = [mapping(joint.get("coupling")) for joint in mine]
        while todo:
            coupling = todo.pop()
            driver = coupling.get("driver")
            profile, mechanism = coupling.get("profile"), coupling.get("mechanism")
            if isinstance(profile, str):
                chain["profiles"][profile] = self._profile(profiles, profile)
            if isinstance(mechanism, str):
                chain["mechanisms"][mechanism] = self._profile(mechanisms, mechanism)
                driver = mapping(mechanisms.get(mechanism)).get("driver")
            if isinstance(driver, str) and driver not in chain["joints"]:
                chain["joints"][driver] = self.joints(f"{JOINT}{driver}")
                todo += [mapping(joint.get("coupling")) for joint in chain["joints"][driver]]
        return chain

    def concept_values(self) -> dict[str, Any]:
        """The concept: the record's concept selection (manufacturing/selection.yaml), with the use case and the
        requirements it was proposed against and each file the three cite (a use-case fact's or an acceptance
        criterion's source as well as the selection's)."""
        selection = self.record.selection
        use_case = _without(self.use_case, "status", "decision")
        requirements = [r for _, r in sorted(self.record.requirements.items())]
        cited = artifacts_named([selection, use_case, requirements])
        return {
            "use_case": use_case,
            "process": {"selection": selection},
            "criterion": {
                "requirements": requirements,
                "policy": _get(self.use_case, "evidence_policy"),
            },
            "source": {path: self._source(path, sha) for path, sha in sorted(cited.items())},
        }

    def _step(self, part: Any) -> Any:
        """A bought part's STEP (`bought_geometry.step`): its artifact path and sha256, the sha256 through
        `citations_as_read` against the file read now when the STEP is a local artifact. None when it has none."""
        step = _get(part, "bought_geometry", "step")
        if not isinstance(step, Mapping):
            return None
        value = {"artifact": step.get("artifact"), "sha256": step.get("sha256")}
        cited = self.record.cited_files
        return value if cited is None else citations_as_read(value, cited)

    def _envelope_geometry(self, pn: str) -> Any:
        """A part's geometry domain, with its STEP beside it when it is a bought part that has one."""
        geometry = self.part_values(pn).get("geometry")
        step = self._step(self.record.parts.get(pn))
        return geometry if step is None else {**mapping(geometry), "step": step}

    def envelope_values(self) -> dict[str, Any]:
        """The envelope: the product's space claim, every part's geometry (a bought part's STEP with it) and where
        the assembly places it."""
        parts = self.record.parts
        return {
            "geometry": {pn: self._envelope_geometry(pn) for pn in sorted(parts)},
            "occurrences": {
                "assembly": _without(self.assembly, "operations"),
                "model_frames": {pn: (part or {}).get("model_frame") for pn, part in sorted(parts.items())},
            },
        }

    def envelope_held(self) -> bool:
        """Whether the envelope holds anything the record states, by what `envelope_values` reads: the assembly
        places a part the record holds (fail closed when no inventory is given), or a part has recorded geometry,
        a model source or a bought STEP."""
        if self.inventory is None:
            return True
        if any(occurrence.pn in self.record.parts for occurrence in self.inventory.occurrences.values()):
            return True
        return any(
            _recorded(value)
            for pn in sorted(self.record.parts)
            for value in mapping(self._envelope_geometry(pn)).values()
        )

    def item_values(self, key: str) -> dict[str, Any]:
        """The values of an item subject: the concept, the envelope or a joint."""
        if key == CONCEPT:
            return self.concept_values()
        if key == ENVELOPE:
            return self.envelope_values()
        if key.startswith(JOINT) and self.joints(key):
            return self.values(key)
        raise KeyError(key)

    def item_keys(self) -> list[str]:
        return [CONCEPT, ENVELOPE, *(f"{JOINT}{ident}" for ident in sorted(self._joints_by_id))]


FingerprintView = _Values
"""The values of one record, with the indexes and per-part values every subject shares. A caller that takes the
fingerprints of many subjects of one record forms one and passes it as `view`, so the work is done once."""


def _viewed(
    view: FingerprintView | None,
    record: RecordView,
    inventory: Inventory | None,
    geometry: Mapping[str, str | None],
) -> FingerprintView:
    return _Values(record, inventory, geometry) if view is None else view


def fingerprints(
    record: RecordView,
    inventory: Inventory | None,
    subject: Mapping[str, Any],
    geometry: Mapping[str, str | None],
    family: str | None = None,
) -> dict[str, str]:
    """sha256 per dependency domain of `subject` (impact.py:463). `geometry` maps a PN to the sha256 of
    its model source; the lot is a property of physical evidence, never fingerprinted here. For evidence of the
    family `assembly.access` on a step, or `cad.product_exports` on the product, the fingerprints are those of the
    subject's family projection (`access_fingerprints`). With no family, the product's are its export projection with
    every step field kept: it adds to the product's values only, so evidence that names no family is judged against
    the widest of them."""
    return viewed_fingerprints(_Values(record, inventory, geometry), subject, family)


def viewed_fingerprints(
    view: FingerprintView, subject: Mapping[str, Any], family: str | None = None
) -> dict[str, str]:
    """`fingerprints` of one subject through a view shared with the other subjects of the same record."""
    key = subject_key(subject)
    if reads_projection(family, key):
        values = view.projection(key)
    elif family is None and key == PRODUCT:
        values = view.projection(key, export=False)
    else:
        values = view.values(key)
    return {domain: digest(values[domain]) for domain in DOMAINS if domain in values}


def resolved_access_fingerprints(
    record: RecordView, inventory: Inventory | None, ident: str, geometry: Mapping[str, str | None]
) -> dict[str, str] | None:
    """The access fingerprints of step `ident` (`fingerprints` with `ACCESS`), but only of a step the access check
    resolves (`_Values.access_resolves`) whose every occurrence the projection places, each member of the unit it
    installs among them, the steps' own claims included, has a model source sha256 in `geometry`; None otherwise.
    The flow's attempt digest reads them (`flow.finding_inputs`), where an unresolved step or a member with no
    sealed source must leave the digest unknown. Evidence staleness keeps the whole-assembly fallback instead."""
    view = _Values(record, inventory, geometry)
    if not view.access_resolves(ident):
        return None
    found = viewed_fingerprints(view, {"assembly_operation": ident}, ACCESS)
    return found if view.placed_sealed() else None


def _subject_keys(record: RecordView, view: _Values) -> list[str]:
    keys = ["product", *sorted(record.parts), *sorted(record.interfaces)]
    keys += [f"op:{op['id']}" for op in view.operations if isinstance(op.get("id"), str)]
    return keys + sorted(record.requirements)


def _reaching(record: RecordView, view: _Values, parts: set[str]) -> frozenset[str]:
    """`parts` and every subject one of them is a member of."""
    return frozenset(
        key
        for key in _subject_keys(record, view)
        if key in parts or (key not in record.parts and parts & set(view.members(key)))
    )


def guideline_subjects(
    record: RecordView, inventory: Inventory | None, geometry: Mapping[str, str | None]
) -> frozenset[str]:
    """The subject keys whose `source` domain holds a guideline set: a part whose route's capability
    profile resolves one, and every subject that part is a member of."""
    view = _Values(record, inventory, geometry)
    return _reaching(record, view, {pn for pn in record.parts if view._guideline_sources(pn)})


def profile_subjects(
    record: RecordView, inventory: Inventory | None, geometry: Mapping[str, str | None]
) -> frozenset[str]:
    """The subject keys a guideline set may reach: each part whose route names a capability profile, whether or
    not its `source` holds a set now, and every subject that part is a member of (spec 013 FR-070)."""
    view = _Values(record, inventory, geometry)
    on_profile = {
        pn for pn in record.parts if any(isinstance(op.get("capability"), str) for op in view.route(pn))
    }
    return _reaching(record, view, on_profile)


def subject_fingerprints(
    record: RecordView,
    inventory: Inventory | None,
    geometry: Mapping[str, str | None],
    view: FingerprintView | None = None,
) -> dict[str, dict[str, str]]:
    """The fingerprints of every subject: product, parts, interfaces, operations and requirements
    (impact.py:472)."""
    view = _viewed(view, record, inventory, geometry)
    found = {}
    for key in _subject_keys(record, view):
        values = view.values(key)
        found[key] = {domain: digest(values[domain]) for domain in DOMAINS if domain in values}
    return found


def access_fingerprints(
    record: RecordView,
    inventory: Inventory | None,
    geometry: Mapping[str, str | None],
    view: FingerprintView | None = None,
) -> dict[str, dict[str, str]]:
    """The fingerprints of each subject's family projection (`reads_projection`): every step as its access evidence
    reads it (FR-053), the step's own with each cited envelope part's geometry (and a bought part's STEP) and the
    occurrences the access check places joining it, and the product as its export evidence reads it. Kept apart from
    `subject_fingerprints`, so no change-impact report or other family's staleness rule reads them."""
    view = _viewed(view, record, inventory, geometry)
    found = {}
    for key in _subject_keys(record, view):
        if key == PRODUCT or key.startswith("op:"):
            values = view.projection(key)
            found[key] = {domain: digest(values[domain]) for domain in DOMAINS if domain in values}
    return found


def item_subject_key(kind: ApprovedItemKind, ident: str) -> str | None:
    """The fingerprinted subject of an approved item of a kind the evidence service fingerprints per domain: a part
    or an interface by its id (`subject_fingerprints`), and the concept, the envelope or a joint
    (`item_subject_fingerprints`). None for any other kind, and for a concept or envelope id other than the kind's
    own name: such an item has no subject here."""
    if kind in (ApprovedItemKind.part, ApprovedItemKind.interface):
        return ident
    if kind is ApprovedItemKind.joint:
        return f"{JOINT}{ident}"
    if kind in (ApprovedItemKind.concept, ApprovedItemKind.envelope) and ident == kind.value:
        return ident
    return None


def item_subject_fingerprints(
    record: RecordView,
    inventory: Inventory | None,
    geometry: Mapping[str, str | None],
    view: FingerprintView | None = None,
) -> dict[str, dict[str, str]]:
    """The fingerprints of the concept, the envelope and each joint, per domain through `digest` (spec 012 FR-048).
    They are kept apart from `subject_fingerprints`, so no existing subject, change-impact report or staleness rule
    reads them."""
    view = _viewed(view, record, inventory, geometry)
    found = {}
    for key in view.item_keys():
        values = view.item_values(key)
        found[key] = {domain: digest(values[domain]) for domain in DOMAINS if domain in values}
    return found


def envelope_held(
    record: RecordView, inventory: Inventory | None, geometry: Mapping[str, str | None]
) -> bool:
    """Whether the record holds an envelope (spec 012 FR-048): the assembly places a part it holds, or a part has
    recorded geometry, a model source or a bought STEP. An open fact records no geometry; the part's own
    fingerprint still covers it."""
    return _Values(record, inventory, geometry).envelope_held()


def changed_domains(
    before: Mapping[str, Mapping[str, str]], after: Mapping[str, Mapping[str, str]]
) -> dict[str, tuple[str, ...]]:
    """Per subject key, the fingerprint domains that differ, appear or disappear (impact.py:524)."""
    changed = {}
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key, {}), after.get(key, {})
        domains = tuple(d for d in DOMAINS if old.get(d) != new.get(d))
        if domains:
            changed[key] = domains
    return changed


@dataclass(frozen=True)
class SubjectOf:
    """An obligation with its subject JSON, as the staleness rules read it."""

    obligation: Obligation
    subject: JsonMap


def stale_obligations(
    obligations: Iterable[SubjectOf],
    changed: Mapping[str, Iterable[str]],
    access: Mapping[str, Iterable[str]] | None = None,
) -> dict[str, tuple[str, ...]]:
    """The obligations whose subject changed in a domain their family depends on; record-derived
    obligations are recomputed, never stale (impact.py:535). `access` holds the domains that changed in a step's
    access and the product's export projection (`access_fingerprints`), which an assembly.access obligation on a step
    and a cad.product_exports obligation on the product read instead of the subject's own (`reads_projection`): each
    projection holds every input of the subject's own values but a step's whole-sequence order digest (`_sequence`),
    which only the order rule reads, so an edit that changes none of what the projection resolves leaves the
    obligation as it was. Without `access`, those obligations read the subject's own."""
    stale = {}
    for item in obligations:
        family = item.obligation.family
        if family.startswith(RECORD_FAMILIES):
            continue
        key = subject_key(item.subject)
        read = access if access is not None and reads_projection(family, key) else changed
        hit = set(read.get(key, ()))
        domains = tuple(d for d in DOMAINS if d in hit and d in family_domains(family))
        if domains:
            stale[item.obligation.id] = domains
    return stale


def declared_domains(entry: Mapping[str, Any]) -> frozenset[str]:
    """impact.py:549."""
    obligation = entry.get("obligation")
    return family_domains(obligation.split("@", 1)[0]) if isinstance(obligation, str) else frozenset()


def unrecorded_domains(entry: Mapping[str, Any], current: Mapping[str, str]) -> tuple[str, ...]:
    """The domains the entry's family declares and the subject has that it records no fingerprint of
    (impact.py:556)."""
    recorded, declared = mapping(entry.get("fingerprints")), declared_domains(entry)
    return tuple(d for d in DOMAINS if d in declared and d in current and d not in recorded)


def current_of(
    entry: Mapping[str, Any],
    current: Mapping[str, Mapping[str, str]],
    access: Mapping[str, Mapping[str, str]],
) -> Mapping[str, str]:
    """The current fingerprints an evidence entry is judged against: its subject's, or for assembly.access
    evidence of a step, or cad.product_exports evidence of the product, its family projection (`access_fingerprints`)."""
    key = subject_key(mapping(entry.get("subject")))
    obligation = entry.get("obligation")
    family = obligation.split("@", 1)[0] if isinstance(obligation, str) else None
    if reads_projection(family, key) and key in access:
        return access[key]
    return current.get(key, {})


def evidence_staleness(entry: Mapping[str, Any], current: Mapping[str, str]) -> tuple[str, ...]:
    """The domains in which accepted evidence no longer matches the current subject; ("unrecorded",) when it
    records none (impact.py:568)."""
    recorded = mapping(entry.get("fingerprints"))
    if not recorded:
        return ("unrecorded",)
    declared, missing = declared_domains(entry), unrecorded_domains(entry, current)
    return tuple(
        d
        for d in DOMAINS
        if d in missing
        or (d in recorded and recorded[d] != current.get(d) and (d not in OPT_IN or d in declared))
    )
