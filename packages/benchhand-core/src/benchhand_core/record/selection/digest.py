# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The selection digest and the currency fact (spec 013 FR-001, FR-044, FR-053, FR-067).

`input_digest` is the sha256 of the record inputs the selection assessment reads, listed once in `DIGEST_SCOPE`.
It hashes through `record.evidence.fingerprints.digest`, the one canonical JSON of record evidence, and keeps no
second canonical form. `is_current` says whether the assessment recorded in selection.yaml was made on the
record as it is now.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from benchhand_core.record import documents
from benchhand_core.record.evidence.fingerprints import digest
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.model import Record, as_json

ASSESSMENT_STALE = "selection.assessment_stale"
SELECTION = documents.manufacturing("selection").path

# The typed-record paths the selection assessment reads. A path is dot-separated keys into the record's JSON
# (the document names, `parts` keyed by PN, `manufacturing` keyed by document name); `*` is every element of a
# list or every value of a mapping. A path takes everything below it, so a field added to a document is a
# selection input until DIGEST_EXCLUDED names it.
DIGEST_SCOPE = (
    "product.use_case",
    "requirements",
    "interfaces",
    "manufacturing.capabilities",
    "manufacturing.materials",
    "manufacturing.selection",
    "parts.*.material",
    "parts.*.intent",
    "parts.*.make_buy",  # a made part can become a buy-to-drawing part on the same route; the recommendation changes
    "parts.*.procurement.mode",  # a catalog buy and a buy to drawing are eligible on different routes
    "parts.*.transparency",  # a transparent part's see-through result is not assessed, a translucent one's has none (FR-012)
    "parts.*.model_frame",  # an assembly_zero part placed off the identity or repeated refuses the inventory
    # The occurrence-to-part bindings the occurrence resolver reads (FR-053): each explicit occurrence's id and
    # part, and the parts a subassembly lists, which are implicit occurrences. The placements and parent links
    # compose each occurrence's placement, and a cycle or a non-identity assembly_zero placement refuses the
    # inventory, so every requirement on a part loses its binding.
    "assembly.occurrences.*.id",
    "assembly.occurrences.*.PN",
    "assembly.occurrences.*.placement",
    "assembly.subassemblies.*.id",
    "assembly.subassemblies.*.parts",
    "assembly.subassemblies.*.occurrences",
    "assembly.subassemblies.*.parent",
    "assembly.subassemblies.*.placement",
)

# What DIGEST_SCOPE leaves out by name (FR-001, FR-067). Each only displays or diagnoses the recorded choice, so
# recording or confirming a choice leaves the digest as it was.
DIGEST_EXCLUDED = (
    "parts.*.intent.color",  # a part's print colour
    "manufacturing.selection.status",  # the confirmation: not_assessed, assessed or confirmed
    "manufacturing.selection.recommendation",  # the recorded choice
    "manufacturing.selection.assessment",  # the recorded assessment: its digest, method, date and decision
)


def _record_json(record: Record) -> dict[str, Any]:
    """The documents of `record` that DIGEST_SCOPE reads, each as the JSON its file states. `as_json` builds new
    objects, so the exclusions can be removed in place."""
    manufacturing = {
        name: as_json(document) for name, document in record.manufacturing.items() if name != "evidence"
    }
    return {
        "product": as_json(record.product),
        "requirements": as_json(record.requirements),
        "interfaces": as_json(record.interfaces),
        "assembly": as_json(record.assembly),
        "parts": {pn: as_json(part) for pn, part in record.parts.items()},
        "manufacturing": manufacturing,
    }


def _children(node: Any, key: str) -> list[Any]:
    """The nodes `key` names under `node`: every element for `*`, else the one value, or none when it is absent."""
    if key == "*":
        return (
            list(node.values()) if isinstance(node, Mapping) else list(node) if isinstance(node, list) else []
        )
    return [node[key]] if isinstance(node, Mapping) and key in node else []


def _remove(node: Any, keys: Sequence[str]) -> None:
    """Delete the value at `keys` below `node`, wherever a `*` leads to one."""
    if len(keys) == 1:
        if isinstance(node, dict):
            node.pop(keys[0], None)
        return
    for child in _children(node, keys[0]):
        _remove(child, keys[1:])


def _pick(node: Any, keys: Sequence[str]) -> Any:
    """The value at `keys` below `node`, keeping its shape: a list or mapping at a `*`, None where absent."""
    if not keys:
        return node
    head, rest = keys[0], keys[1:]
    if head == "*":
        if isinstance(node, Mapping):
            return {key: _pick(value, rest) for key, value in node.items()}
        return [_pick(value, rest) for value in node] if isinstance(node, list) else None
    return _pick(node[head], rest) if isinstance(node, Mapping) and head in node else None


def input_digest(record: Record) -> str:
    """The selection digest of `record`: sha256 of the canonical JSON of its DIGEST_SCOPE values, less
    DIGEST_EXCLUDED."""
    data = _record_json(record)
    for path in DIGEST_EXCLUDED:
        _remove(data, path.split("."))
    return digest({path: _pick(data, path.split(".")) for path in DIGEST_SCOPE})


def _recorded_digest(record: Record) -> str | None:
    """`assessment.input_sha256` of selection.yaml, or None when there is no selection or no assessment."""
    selection = record.manufacturing.get("selection")
    assessment = as_json(selection).get("assessment") if selection is not None else None
    return None if assessment is None else str(assessment["input_sha256"])


def is_current(record: Record) -> bool | None:
    """Whether the recorded assessment was made on the record's current inputs (FR-044): true when
    `assessment.input_sha256` of selection.yaml equals `input_digest(record)`, false when it differs, and None
    when no assessment is recorded."""
    recorded = _recorded_digest(record)
    return None if recorded is None else recorded == input_digest(record)


def assessment_stale(record: Record) -> Finding | None:
    """`selection.assessment_stale` (error) when the recorded assessment is not of the current inputs (FR-005)."""
    recorded, current = _recorded_digest(record), input_digest(record)
    if recorded is None or recorded == current:
        return None
    return error(
        ASSESSMENT_STALE,
        SELECTION,
        "the recorded selection assessment is not of the current inputs "
        f"(recorded {recorded[:12]}, current {current[:12]})",
        pointer=pointer("assessment", "input_sha256"),
        action="run selection.assess to assess the current inputs",
    )
