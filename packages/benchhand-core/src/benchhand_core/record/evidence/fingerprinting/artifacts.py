# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The artifacts a record cites and the citations of a record as read, for the fingerprints (see `record.evidence.fingerprints`)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from benchhand_core.record import documents
from benchhand_core.record.evidence.built import FileState
from benchhand_core.record.evidence.fingerprinting.domains import EXPORT_UNREAD_STEP_FIELDS
from benchhand_core.record.evidence.view import JsonMap, RecordView, is_fact, items, mapping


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
