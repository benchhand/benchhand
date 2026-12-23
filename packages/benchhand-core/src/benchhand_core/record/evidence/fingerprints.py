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

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts.models.flow.flow_schema import ApprovedItemKind
from benchhand_contracts.models.record.common_schema import Obligation

from benchhand_core.record.evidence.fingerprinting.artifacts import _index_joints as _index_joints
from benchhand_core.record.evidence.fingerprinting.artifacts import artifacts_named as artifacts_named
from benchhand_core.record.evidence.fingerprinting.artifacts import (
    assembly_without_instructions as assembly_without_instructions,
)
from benchhand_core.record.evidence.fingerprinting.artifacts import record_artifacts as record_artifacts
from benchhand_core.record.evidence.fingerprinting.artifacts import with_cited_files as with_cited_files
from benchhand_core.record.evidence.fingerprinting.canonical import Canonical as Canonical
from benchhand_core.record.evidence.fingerprinting.canonical import canonical_json as canonical_json
from benchhand_core.record.evidence.fingerprinting.canonical import digest
from benchhand_core.record.evidence.fingerprinting.domains import CONCEPT as CONCEPT
from benchhand_core.record.evidence.fingerprinting.domains import (
    DOMAINS,
    JOINT,
    OPT_IN,
    PRODUCT,
    RECORD_FAMILIES,
    family_domains,
    reads_projection,
    subject_key,
)
from benchhand_core.record.evidence.fingerprinting.domains import ENVELOPE as ENVELOPE
from benchhand_core.record.evidence.fingerprinting.values_view import _Values
from benchhand_core.record.evidence.view import JsonMap, RecordView, mapping
from benchhand_core.record.rules.assembly import Inventory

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
