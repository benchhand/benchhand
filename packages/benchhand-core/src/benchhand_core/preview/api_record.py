# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record routes of the read API: the parts, decisions and interfaces of a saved version (design-v8.8-m6 §M6.1;
bead bhn-bn3w.9.1).

Each is read from the tree of the version's commit, a file at a time within the cap of its kind
(:func:`~benchhand_core.project.committed.read_blob`), and judged as the working file is. A file that is there and
doesn't load is ``serve.read_failed`` with the loader's findings, never a shorter list; a file that isn't there gives
no entry, as the version holds none."""

from __future__ import annotations

import json
import re
from http import HTTPStatus
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.serve.decisions_schema import ServeDecisions
from benchhand_contracts.models.serve.interfaces_schema import ServeInterfaces
from benchhand_contracts.models.serve.part_schema import ServePart
from benchhand_contracts.models.serve.parts_index_schema import ServePartsIndex
from benchhand_contracts.models.store.entities_schema import EntityDocument

from benchhand_core.preview.api_reply import NOT_FOUND, READ_FAILED, ApiError, Reply, json_reply
from benchhand_core.preview.api_saved import Saved
from benchhand_core.project.committed import load_committed, read_blob
from benchhand_core.project.decisions import APPROVAL_MISSING, APPROVAL_STALE, APPROVED, read_status
from benchhand_core.project.load import (
    DECISIONS_DIR,
    INTERFACES,
    INTERFACES_FILE,
    PART,
    Loaded,
    parse_decision,
    part_file,
)
from benchhand_core.project.manifest import ENTITIES_DIR
from benchhand_core.project.read import Refused, decode

__all__ = ["decisions", "interfaces", "part", "parts_index", "reading"]

_MISSING = "record.missing"
_PART_NUMBER = re.compile(r"[A-Z]{2,5}-[0-9]{4}")
_DECISION = re.compile(r"DR-(?P<number>[0-9]+)-[^/]*\.md")
_PART_KINDS = ("part", "parameter", "input", "hints", "drawing", "load_case")
"""The entity kinds of one part: the part, and its parameters, inputs, hints, drawing and load cases."""
_ENTITY_CAP_BYTES = 1024 * 1024
_MOST_FOLDER_DEPTH = 4


def failed(loaded: Loaded[Any]) -> ApiError:
    """``serve.read_failed`` with the findings of a file that doesn't load."""
    findings = list(loaded.findings) or [_unreadable(loaded.path)]
    return ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, findings)


def _unreadable(path: str) -> Finding:
    return ApiError.api_refusal(
        HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, f"{path} can't be read"
    ).findings[0]


def optional_file[T](loaded: Loaded[T]) -> T | None:
    """The model of ``loaded``, None for a file the version doesn't hold, and the refusal for one that doesn't load."""
    if loaded.model is not None:
        return loaded.model
    if [each.code for each in loaded.findings] == [_MISSING]:
        return None
    raise failed(loaded)


def _present(**fields: object) -> dict[str, object]:
    return {name: value for name, value in fields.items() if value is not None}


def parts_index(saved: Saved) -> Reply:
    """``GET /api/parts/index``: a row for each part of the version, by part number."""
    rows = []
    for pn in sorted(saved.manifest.parts):
        loaded = load_committed(saved.tree, part_file(pn), PART)
        if loaded.model is None:
            raise failed(loaded)
        model = loaded.model
        rows.append(
            _present(
                pn=pn, title=model.title, supply=model.supply, material=model.material, process=model.process
            )
        )
    body = ServePartsIndex.model_validate({"version": saved.version, "parts": rows})
    return json_reply(body)


def part(saved: Saved, pn: str) -> Reply:
    """``GET /api/parts/<PN>``: the part's ``part.toml`` and its entity documents."""
    if _PART_NUMBER.fullmatch(pn) is None or pn not in saved.manifest.parts:
        raise ApiError.api_refusal(
            HTTPStatus.NOT_FOUND, NOT_FOUND, f"version {saved.version} holds no part {pn}", pn
        )
    loaded = load_committed(saved.tree, part_file(pn), PART)
    if loaded.model is None:
        raise failed(loaded)
    body = ServePart.model_validate(
        {
            "version": saved.version,
            "pn": pn,
            "part": loaded.model.model_dump(mode="json", by_alias=True, exclude_unset=True),
            "entities": _entities(saved, pn),
        }
    )
    return json_reply(body)


def _entities(saved: Saved, pn: str) -> list[dict[str, Any]]:
    """The documents of ``pn``'s entities, ordered by key then kind."""
    found: list[tuple[str, str, dict[str, Any]]] = []
    for kind in _PART_KINDS:
        for path in _entity_paths(saved.tree, f"{ENTITIES_DIR}/{kind}", pn):
            document = _document(saved, path)
            found.append((str(document["key"]), kind, document))
    return [document for _, _, document in sorted(found, key=lambda each: each[:2])]


def _entity_paths(tree: pygit2.Tree, folder: str, pn: str) -> list[str]:
    """The entity files of ``pn`` in ``folder``: ``<PN>.json`` and each file below ``<PN>/``."""
    paths = [f"{folder}/{pn}.json"] if _is_file(tree, f"{folder}/{pn}.json") else []
    return [*paths, *_files_below(tree, f"{folder}/{pn}", _MOST_FOLDER_DEPTH)]


def _is_file(tree: pygit2.Tree, path: str) -> bool:
    try:
        return isinstance(tree[path], pygit2.Blob)
    except (KeyError, ValueError):
        return False


def _files_below(tree: pygit2.Tree, folder: str, depth: int) -> list[str]:
    try:
        entry = tree[folder]
    except (KeyError, ValueError):
        return []
    if not isinstance(entry, pygit2.Tree) or depth == 0:
        return []
    found: list[str] = []
    for child in entry:
        path = f"{folder}/{child.name}"
        found.extend([path] if isinstance(child, pygit2.Blob) else _files_below(tree, path, depth - 1))
    return sorted(found)


def _document(saved: Saved, path: str) -> dict[str, Any]:
    data = read_blob(saved.tree, path, cap=_ENTITY_CAP_BYTES)
    if isinstance(data, Refused):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, [data.finding])
    document = json.loads(data)
    checked = EntityDocument.model_validate(document)
    return checked.model_dump(mode="json", by_alias=True, exclude_unset=True)


def decisions(saved: Saved) -> Reply:
    """``GET /api/decisions``: each ``decisions/DR-nnn-<slug>.md`` of the version, by id."""
    names = _decision_names(saved.tree)
    entries = [_decision(saved, f"{DECISIONS_DIR}/{name}") for name in names]
    return json_reply(ServeDecisions.model_validate({"version": saved.version, "decisions": entries}))


def _decision_names(tree: pygit2.Tree) -> list[str]:
    try:
        folder = tree[DECISIONS_DIR]
    except KeyError:
        return []
    if not isinstance(folder, pygit2.Tree):
        return []
    names = [child.name for child in folder if child.name is not None and _DECISION.fullmatch(child.name)]
    return sorted(names, key=_decision_order)


def _decision_order(name: str) -> tuple[int, str]:
    match = _DECISION.fullmatch(name)
    return (int(match["number"]) if match else 0, name)


def _decision(saved: Saved, path: str) -> dict[str, Any]:
    data = read_blob(saved.tree, path)
    if isinstance(data, Refused):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, [data.finding])
    text = decode(path, data)
    if isinstance(text, Finding):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, [text])
    loaded = parse_decision(path, text)
    if loaded.model is None or loaded.document is None:
        raise failed(loaded)
    front = loaded.model.model_dump(mode="json", by_alias=True, exclude_unset=True)
    body = loaded.body or ""
    status, approval = reading(loaded.document, body)
    return {"path": path, "decision": front, "body": body, "status": status, "approval": approval}


def reading(document: dict[str, Any], body: str) -> tuple[str, str]:
    """The status a decision reads as (:func:`~benchhand_core.project.decisions.read_status`) and whether its approval
    holds, ``serve/decisions``' ``ServeApprovalState``: ``valid``, ``missing``, ``stale`` or ``none``."""
    status, code = read_status(document, body)
    if code == APPROVAL_MISSING:
        return status, "missing"
    if code == APPROVAL_STALE:
        return status, "stale"
    return status, "valid" if status in APPROVED else "none"


def interfaces(saved: Saved) -> Reply:
    """``GET /api/interfaces``: each interface of the version's ``interfaces.toml``, by id; none without the file."""
    model = optional_file(load_committed(saved.tree, INTERFACES_FILE, INTERFACES))
    items = {} if model is None else model.root
    entries = [
        {"id": key, "interface": items[key].model_dump(mode="json", by_alias=True, exclude_unset=True)}
        for key in sorted(items)
    ]
    return json_reply(ServeInterfaces.model_validate({"version": saved.version, "interfaces": entries}))
