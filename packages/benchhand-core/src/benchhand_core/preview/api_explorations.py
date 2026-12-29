# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The exploration routes of the read API: ``GET /api/explorations`` and ``GET /api/explorations/<EX>`` (proposal
"Exploration history on the Design page", 2026-12-24; bead bhn-bn3w.9.29, M6.10c).

Each reads the saved version's tree, never the live folder: every ``explorations/EX-nnn[-<slug>]/`` folder, its
``exploration.toml`` and its ``round-*.toml`` files, each loaded as ``project/exploration`` and
``project/exploration-round`` judge them. A folder of another name is no exploration, and a file that doesn't load is
``serve.read_failed``, never left out. What the body adds is derived on each answer:

- **Totals.** :func:`~benchhand_core.project.explorations.concept_total` over the round's criteria and the
  exploration's scale; a concept that lacks a criterion's score is ``incomplete`` and has no total.
- **Fates.** A round's ``decision_status`` is the status its decision reads as in this version
  (:func:`~benchhand_core.project.decisions.read_status`): ``proposed`` unless the user's approval counts. Only an
  ``accepted`` or ``rejected`` decision shows the round's fates; otherwise each concept's ``fate`` is null. A
  concept the round file names ``chosen`` reads as chosen only under an ``accepted`` decision: under any other it is
  a recommendation, its ``fate`` null, and the round file's own status stays in ``round``.
- **First versions.** The oldest saved version, up to this one, whose tree holds each file at its path.
- **Sketches.** A sketch the bounded file route gives, ``/api/files/<V>/<path>``, is its path and its URL there;
  any other, a link or a hidden name among them, is null.

Nothing is written and no lock is taken."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import pygit2
from benchhand_contracts.models.project.exploration_round_schema import RoundFile
from benchhand_contracts.models.project.exploration_schema import ExplorationFile
from benchhand_contracts.models.serve.exploration_schema import ServeExploration
from benchhand_contracts.models.serve.explorations_schema import ServeExplorations

from benchhand_core.preview.api_files import served_file
from benchhand_core.preview.api_record import failed
from benchhand_core.preview.api_reply import NOT_FOUND, READ_FAILED, ApiError, Reply, json_reply
from benchhand_core.preview.api_saved import Saved, saved_at
from benchhand_core.preview.kept import KeptBuilds
from benchhand_core.project.committed import load_committed, read_blob
from benchhand_core.project.decisions import read_status
from benchhand_core.project.explorations import (
    DEFAULT_SCALE,
    EXPLORATION,
    EXPLORATION_FILE,
    EXPLORATIONS_DIR,
    ROUND,
    concept_total,
    folder_key,
    folder_named,
)
from benchhand_core.project.load import DECISIONS_DIR, parse_decision
from benchhand_core.project.read import Refused, decode

__all__ = ["exploration", "explorations"]

_SHOWN = frozenset({"accepted", "rejected"})


@dataclass(frozen=True)
class _Folder:
    key: str
    path: str
    file: ExplorationFile
    rounds: tuple[tuple[str, RoundFile], ...]


def explorations(kept: KeptBuilds, saved: Saved) -> Reply:
    """``GET /api/explorations``: each exploration of the version's tree, by id."""
    folders = _folders(saved)
    first = _first_versions(kept, saved, [f"{each.path}/{EXPLORATION_FILE}" for each in folders])
    entries = [_entry(each, first) for each in folders]
    return json_reply(ServeExplorations.model_validate({"version": saved.version, "explorations": entries}))


def exploration(kept: KeptBuilds, saved: Saved, key: str) -> Reply:
    """``GET /api/explorations/<EX>``: one exploration of the version's tree and each of its rounds."""
    found = [each for each in _folders(saved) if each.key == key]
    if not found:
        message = f"version {saved.version} holds no exploration {key}"
        raise ApiError.api_refusal(HTTPStatus.NOT_FOUND, NOT_FOUND, message, key[:200] or None)
    (folder,) = found
    paths = [f"{folder.path}/{EXPLORATION_FILE}", *(path for path, _ in folder.rounds)]
    first = _first_versions(kept, saved, paths)
    scale = folder.file.scale or DEFAULT_SCALE
    rounds = [_round(saved, path, model, scale, first[path]) for path, model in folder.rounds]
    body = {"version": saved.version, "exploration": _entry(folder, first), "rounds": rounds}
    return json_reply(ServeExploration.model_validate(body))


def _folders(saved: Saved) -> list[_Folder]:
    """Each exploration folder of the tree, by key; two folders of one key are ``serve.read_failed``."""
    found: dict[str, _Folder] = {}
    for name in _names(saved.tree, EXPLORATIONS_DIR, folders=True):
        if not folder_named(name):
            continue
        path = f"{EXPLORATIONS_DIR}/{name}"
        key = folder_key(name)
        if key in found:
            message = f"version {saved.version} holds two folders of exploration {key}"
            raise ApiError.api_refusal(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, key)
        found[key] = _folder(saved.tree, path, key)
    return [found[key] for key in sorted(found)]


def _folder(tree: pygit2.Tree, path: str, key: str) -> _Folder:
    loaded = load_committed(tree, f"{path}/{EXPLORATION_FILE}", EXPLORATION)
    if loaded.model is None:
        raise failed(loaded)
    rounds = []
    for name in _names(tree, path, folders=False):
        if name.startswith("round-") and name.endswith(".toml"):
            round_loaded = load_committed(tree, f"{path}/{name}", ROUND)
            if round_loaded.model is None:
                raise failed(round_loaded)
            rounds.append((f"{path}/{name}", round_loaded.model))
    rounds.sort(key=lambda each: each[1].round)
    return _Folder(key, path, loaded.model, tuple(rounds))


def _names(tree: pygit2.Tree, path: str, *, folders: bool) -> list[str]:
    """The names of the folders, or of the regular files, of ``path`` in ``tree``; none when it isn't a folder."""
    try:
        entry = tree[path]
    except (KeyError, ValueError):
        return []
    if not isinstance(entry, pygit2.Tree):
        return []
    kind = pygit2.Tree if folders else pygit2.Blob
    return sorted(child.name for child in entry if child.name is not None and isinstance(child, kind))


def _entry(folder: _Folder, first: dict[str, str]) -> dict[str, Any]:
    return {
        "id": folder.key,
        "path": folder.path,
        "file": folder.file.model_dump(mode="json", by_alias=True, exclude_unset=True),
        "rounds": len(folder.rounds),
        "first_version": first[f"{folder.path}/{EXPLORATION_FILE}"],
    }


def _round(saved: Saved, path: str, model: RoundFile, scale: int, first: str) -> dict[str, Any]:
    status = _decision_status(saved, model.decision)
    shown = status in _SHOWN
    accepted = status == "accepted"
    criteria = [(each.id, each.weight) for each in model.criteria or ()]
    folder = path.rsplit("/", 1)[0]
    return {
        "path": path,
        "round": model.model_dump(mode="json", by_alias=True, exclude_unset=True),
        "decision_status": status,
        "fate_shown": shown,
        "concepts": [
            _concept(
                saved,
                folder,
                each,
                (criteria, scale),
                _fate(each.status.value, shown=shown, accepted=accepted),
            )
            for each in model.concepts
        ],
        "first_version": first,
    }


def _fate(status: str, *, shown: bool, accepted: bool) -> str | None:
    """The fate a concept of round file status ``status`` is shown with: none while the round's fates aren't shown,
    and none for ``chosen`` unless the decision reads as accepted, since a rejected choice is no choice."""
    if not shown or (status == "chosen" and not accepted):
        return None
    return status


def _concept(
    saved: Saved, folder: str, concept: Any, scoring: tuple[Sequence[tuple[str, int]], int], fate: str | None
) -> dict[str, Any]:
    criteria, scale = scoring
    scores = concept.model_dump(mode="json").get("scores") or {}
    total = concept_total({str(key): int(value) for key, value in scores.items()}, criteria, scale)
    sketch = None if concept.sketch is None else _sketch(saved, f"{folder}/{concept.sketch}")
    return {
        "id": concept.id,
        "fate": fate,
        "total": {"percent": total.percent, "scored": total.scored, "of": total.of},
        "incomplete": total.of > 0 and total.percent is None,
        "sketch": sketch,
    }


def _sketch(saved: Saved, path: str) -> dict[str, str] | None:
    """The sketch at ``path`` and its URL, when the file route gives its bytes (:func:`served_file`): a link, a
    hidden name or a file past the route's cap is no sketch its URL can show."""
    if not served_file(saved, path):
        return None
    url = "/api/files/" + "/".join(quote(each, safe="") for each in (saved.version, *path.split("/")))
    return {"path": path, "url": url}


def _decision_status(saved: Saved, identifier: str | None) -> str | None:
    """The status the decision ``identifier`` reads as in the version, None when it names none the tree holds."""
    if identifier is None:
        return None
    names = [
        name for name in _names(saved.tree, DECISIONS_DIR, folders=False) if name.startswith(f"{identifier}-")
    ]
    if len(names) != 1:
        return None
    path = f"{DECISIONS_DIR}/{names[0]}"
    data = read_blob(saved.tree, path)
    text = decode(path, data) if not isinstance(data, Refused) else data.finding
    if not isinstance(text, str):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, [text])
    loaded = parse_decision(path, text)
    if loaded.model is None:
        raise failed(loaded)
    front = loaded.model.model_dump(mode="json", by_alias=True, exclude_unset=True)
    return read_status(front, loaded.body or "")[0]


def _first_versions(kept: KeptBuilds, saved: Saved, paths: Iterable[str]) -> dict[str, str]:
    """The oldest saved version, up to ``saved``, whose tree holds each of ``paths``: ``saved``'s own for a path no
    older one holds."""
    wanted = list(paths)
    found: dict[str, str] = {}
    store = saved.store
    tags = kept.tags(store)
    at = next((index for index, tag in enumerate(tags) if tag.version == saved.version), 0)
    for tag in reversed(tags[at + 1 :]):
        if tag.commit is None or len(found) == len(wanted):
            continue
        try:
            older = saved_at(kept, store, tag)
        except ApiError:
            continue  # a version that doesn't read holds nothing that can be shown as first
        for path in wanted:
            if path not in found and _holds(older.tree, path):
                found[path] = tag.version
    return {path: found.get(path, saved.version) for path in wanted}


def _holds(tree: pygit2.Tree, path: str) -> bool:
    try:
        return isinstance(tree[path], pygit2.Blob)
    except (KeyError, ValueError):
        return False
