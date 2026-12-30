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
- **First versions.** The oldest saved version, up to this one, whose tree holds the exploration, by its ``EX-nnn``
  key, with an ``exploration.toml``, and each round, by its key ``<EX-nnn>/NN``
  (:func:`~benchhand_core.project.explorations.round_key`), whatever the folder's slug was then: a renamed slug
  keeps the exploration's history (bead bhn-9wl3n). The walk reads each older version's folder listings, never its
  files, and at most :data:`MOST_VERSIONS_WALKED` of the versions before this one, the nearest; past them a first
  version is unknown (null) unless every older version was read.
- **Bounds.** A version whose tree holds more than :data:`MOST_EXPLORATIONS` exploration folders, or an exploration
  more than :data:`MOST_ROUNDS` round files, is ``serve.read_failed``, judged by the tree's listings before any file
  is read. The list reads each ``exploration.toml`` and counts the round files by name; only the detail reads the
  rounds, of the one exploration it names.
- **Sketches.** A sketch the bounded file route gives, ``/api/files/<V>/<path>``, is its path and its URL there;
  any other, a link or a hidden name among them, is null.

Nothing is written and no lock is taken."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from typing import Any, Final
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
from benchhand_core.project.committed import FILE_MODES, load_committed, read_blob
from benchhand_core.project.decisions import read_status
from benchhand_core.project.explorations import (
    DEFAULT_SCALE,
    EXPLORATION,
    EXPLORATION_FILE,
    EXPLORATIONS_DIR,
    ROUND,
    concept_total,
    exploration_path,
    folder_key,
    folder_named,
    round_key,
)
from benchhand_core.project.load import DECISIONS_DIR, parse_decision
from benchhand_core.project.read import Refused, decode

__all__ = ["MOST_EXPLORATIONS", "MOST_ROUNDS", "MOST_VERSIONS_WALKED", "exploration", "explorations"]

MOST_EXPLORATIONS: Final = 1000
"""The most exploration folders a version's tree may hold for these routes, ``serve/explorations``' own cap."""
MOST_ROUNDS: Final = 99
"""The most round files an exploration may hold for these routes, ``serve/exploration``'s own cap."""
MOST_VERSIONS_WALKED: Final = 512
"""The most saved versions before this one the first-version walk reads the listings of (an estimate)."""
_MOST_FOLDER_ENTRIES: Final = 256
"""The most entries an exploration folder may list: its file, its rounds, its ``sketches/`` and any other."""
_MOST_DECISIONS: Final = 10_000
"""The most entries ``decisions/`` may list for a round's decision to be looked up by its id."""
_SHOWN = frozenset({"accepted", "rejected"})


@dataclass(frozen=True)
class _Listed:
    """An exploration folder as the tree lists it: its key, its path and each round file's path and round key,
    with no file read."""

    key: str
    path: str
    rounds: tuple[tuple[str, str], ...]


class _OverCap(Exception):
    """A tree's listing holds more entries than a cap: ``what`` names them."""

    def __init__(self, what: str) -> None:
        super().__init__(what)
        self.what = what


def explorations(kept: KeptBuilds, saved: Saved) -> Reply:
    """``GET /api/explorations``: each exploration of the version's tree, by id, with its round files counted."""
    listed = _held(saved)
    first = _first_versions(kept, saved, [each.key for each in listed])
    entries = [_entry(each, _file(saved.tree, each), first) for each in listed]
    return json_reply(ServeExplorations.model_validate({"version": saved.version, "explorations": entries}))


def exploration(kept: KeptBuilds, saved: Saved, key: str) -> Reply:
    """``GET /api/explorations/<EX>``: one exploration of the version's tree and each of its rounds; only its own
    files are read."""
    found = [each for each in _held(saved) if each.key == key]
    if not found:
        message = f"version {saved.version} holds no exploration {key}"
        raise ApiError.api_refusal(HTTPStatus.NOT_FOUND, NOT_FOUND, message, key[:200] or None)
    (listed,) = found
    file = _file(saved.tree, listed)
    rounds = sorted(_rounds(saved.tree, listed), key=lambda each: each[2].round)
    first = _first_versions(kept, saved, [listed.key, *(identity for _, identity, _ in rounds)])
    scale = file.scale or DEFAULT_SCALE
    shown = [_round(saved, path, model, scale, first[identity]) for path, identity, model in rounds]
    body = {"version": saved.version, "exploration": _entry(listed, file, first), "rounds": shown}
    return json_reply(ServeExploration.model_validate(body))


def _held(saved: Saved) -> list[_Listed]:
    """Each exploration folder of the version's tree, by key, as listed; a tree past a cap, or two folders of one
    key, is ``serve.read_failed``."""
    try:
        listed = _listed(saved.tree)
    except _OverCap as over:
        message = f"version {saved.version} holds {over.what}, more than these routes read"
        raise ApiError.api_refusal(
            HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, saved.version
        ) from None
    found: dict[str, _Listed] = {}
    for each in listed:
        if each.key in found:
            message = f"version {saved.version} holds two folders of exploration {each.key}"
            raise ApiError.api_refusal(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, each.key)
        found[each.key] = each
    return [found[key] for key in sorted(found)]


def _listed(tree: pygit2.Tree) -> list[_Listed]:
    """Each exploration folder ``tree`` lists, by name, and its round files; ``_OverCap`` past a cap."""
    folders = _names(tree, EXPLORATIONS_DIR, folders=True, most=MOST_EXPLORATIONS)
    if folders is None:
        raise _OverCap(f"more than {MOST_EXPLORATIONS} exploration folders")
    found = []
    for name in folders:
        if not folder_named(name):
            continue
        path, key = f"{EXPLORATIONS_DIR}/{name}", folder_key(name)
        files = _names(tree, path, folders=False, most=_MOST_FOLDER_ENTRIES)
        rounds = [
            (f"{path}/{each}", round_key(key, number))
            for each in files or ()
            if (number := _round_number(path, each)) is not None
        ]
        if files is None:
            raise _OverCap(f"more than {_MOST_FOLDER_ENTRIES} entries in {path}")
        if len(rounds) > MOST_ROUNDS:
            raise _OverCap(f"more than {MOST_ROUNDS} round files in {path}")
        found.append(_Listed(key, path, tuple(rounds)))
    return found


def _round_number(path: str, name: str) -> str | None:
    """The ``NN`` of the round file ``name`` of ``path``, None for another file."""
    parsed = exploration_path(f"{path}/{name}")
    return None if parsed is None else parsed[1]


def _file(tree: pygit2.Tree, listed: _Listed) -> ExplorationFile:
    loaded = load_committed(tree, f"{listed.path}/{EXPLORATION_FILE}", EXPLORATION)
    if loaded.model is None:
        raise failed(loaded)
    return loaded.model


def _rounds(tree: pygit2.Tree, listed: _Listed) -> list[tuple[str, str, RoundFile]]:
    rounds = []
    for path, identity in listed.rounds:
        loaded = load_committed(tree, path, ROUND)
        if loaded.model is None:
            raise failed(loaded)
        rounds.append((path, identity, loaded.model))
    return rounds


def _names(tree: pygit2.Tree, path: str, *, folders: bool, most: int) -> list[str] | None:
    """The names of the folders, or of the regular files, of ``path`` in ``tree``; none when it isn't a folder, and
    None when it lists more than ``most`` entries of any kind, judged by its length before any is read."""
    try:
        entry = tree[path]
    except (KeyError, ValueError):
        return []
    if not isinstance(entry, pygit2.Tree):
        return []
    if len(entry) > most:
        return None
    return sorted(
        child.name for child in entry if child.name is not None and _is_wanted(child, folders=folders)
    )


def _is_wanted(child: pygit2.Object, *, folders: bool) -> bool:
    """Whether the tree entry ``child`` is a folder, or a regular file: told by its mode, so a Git link, whose blob is a
    ``pygit2.Blob`` too, is no file here, as it is none for the route that reads it (bead bhn-asfud)."""
    if folders:
        return isinstance(child, pygit2.Tree)
    return isinstance(child, pygit2.Blob) and child.filemode in FILE_MODES


def _entry(listed: _Listed, file: ExplorationFile, first: Mapping[str, str | None]) -> dict[str, Any]:
    return {
        "id": listed.key,
        "path": listed.path,
        "file": file.model_dump(mode="json", by_alias=True, exclude_unset=True),
        "rounds": len(listed.rounds),
        "first_version": first[listed.key],
    }


def _round(saved: Saved, path: str, model: RoundFile, scale: int, first: str | None) -> dict[str, Any]:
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
    """The status the decision ``identifier`` reads as in the version, None when it names none the tree holds: a file
    named for ``identifier`` whose own ``id`` is another is none."""
    if identifier is None:
        return None
    listed = _names(saved.tree, DECISIONS_DIR, folders=False, most=_MOST_DECISIONS)
    if listed is None:
        message = f"version {saved.version} holds more than {_MOST_DECISIONS} entries in {DECISIONS_DIR}"
        raise ApiError.api_refusal(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, saved.version)
    names = [name for name in listed if name.startswith(f"{identifier}-")]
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
    if front.get("id") != identifier:
        return (
            None  # a file moved to another decision's name carries that decision's approval, not this one's
        )
    return read_status(front, loaded.body or "")[0]


def _first_versions(kept: KeptBuilds, saved: Saved, identities: Iterable[str]) -> dict[str, str | None]:
    """The oldest saved version, up to ``saved``, whose tree holds each of ``identities``, an exploration's key or a
    round's key, at any folder of that key: ``saved``'s own for one that no older version holds. Only the nearest
    :data:`MOST_VERSIONS_WALKED` older versions are walked, oldest first, and only their listings are read.

    None is *unknown*: the answer is only exact when every version older than the one it names was read. A walk
    cut by the cap, or past a version that has no commit, doesn't read or lists past a cap, can't say that an
    older version holds nothing, so what it finds after the gap, and what it doesn't find, are None, never the
    oldest version it visited."""
    wanted = set(identities)
    found: dict[str, str | None] = {}
    store = saved.store
    tags = kept.tags(store)
    at = next((index for index, tag in enumerate(tags) if tag.version == saved.version), 0)
    older = tags[at + 1 :]
    complete = len(older) <= MOST_VERSIONS_WALKED
    for tag in reversed(older[:MOST_VERSIONS_WALKED]):
        try:
            held = _identities(saved_at(kept, store, tag).tree) if tag.commit is not None else None
        except (ApiError, _OverCap):
            held = None  # a version that doesn't read, or lists past a cap
        if held is None:
            complete = False
            continue
        for identity in (wanted & held) - found.keys():
            found[identity] = tag.version if complete else None
        if len(found) == len(wanted):
            break
    unseen = saved.version if complete else None
    return {identity: found.get(identity, unseen) for identity in wanted}


def _identities(tree: pygit2.Tree) -> set[str]:
    """The key of each exploration ``tree`` holds with its ``exploration.toml``, and of each of its rounds."""
    held: set[str] = set()
    for listed in _listed(tree):
        if _holds(tree, f"{listed.path}/{EXPLORATION_FILE}"):
            held.add(listed.key)
        held.update(identity for _, identity in listed.rounds)
    return held


def _holds(tree: pygit2.Tree, path: str) -> bool:
    try:
        entry = tree[path]
    except (KeyError, ValueError):
        return False
    return isinstance(entry, pygit2.Blob) and entry.filemode in FILE_MODES
