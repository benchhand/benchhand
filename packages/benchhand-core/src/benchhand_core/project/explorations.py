# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Explorations: one design question explored over rounds, ``explorations/EX-nnn-<slug>/`` at the project root
(proposal "Exploration history on the Design page", 2026-12-24, §1; bead bhn-bn3w.9.27, M6.10a).

- **The files.** ``exploration.toml`` (contract ``project/exploration``) and one ``round-NN.toml`` per round
  (``project/exploration-round``) are project files a loader reads. Any ``round-*.toml`` of a folder is one, so a
  misnamed round is judged, never left out, and the ``schema`` check fails it with ``exploration.round_number``. The concepts' images are ``sketches/<name>.png``, ``.jpg``, ``.jpeg`` or ``.webp``
  in the same folder: source, not project files.
- **Keys.** The folder's name gives the key: ``EX-nnn`` for a folder named ``EX-nnn`` or ``EX-nnn-<slug>``, and the
  whole name for any other, which the ``schema`` check fails with ``exploration.folder_name``. A round is
  ``<key>/<NN>``, and a misnamed one ``<key>/round-<what its name holds>`` (:func:`round_key`).
- **Sketches** are read with no link followed, at most :data:`SKETCH_CAP_BYTES` of each, and judged by their first
  bytes: a PNG, JPEG or WebP signature. SVG is never one, as it can carry script. A judge (:data:`SketchJudge`)
  reads one sketch at a time and keeps only its verdict: :func:`on_disk` over a folder, and
  :func:`captured_sketch` over a capture's blobs, whose size it reads before any byte.
- **Totals** are never stored. :func:`concept_total` derives one from a concept's scores, and a concept that lacks
  any criterion's score has none: it is incomplete, never a total that counts the gap as 0. Nor has a round whose
  criteria hold an id twice."""

from __future__ import annotations

import errno
import hashlib
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.models.project.exploration_round_schema import RoundFile
from benchhand_contracts.models.project.exploration_schema import ExplorationFile
from benchhand_contracts.models.store.result_schema import ExplorationReply

from benchhand_core.project.load import CONTRACTS, FileKind, Loaded, load_toml
from benchhand_core.project.source_read import (
    LinkedFolder,
    Moved,
    TooLarge,
    Unreadable,
    load,
    project_root,
)

EXPLORATIONS_DIR = "explorations"
EXPLORATION_FILE = "exploration.toml"
SKETCHES_DIR = "sketches"
SKETCH_CAP_BYTES = 2 * 1024 * 1024
"""The most bytes of one sketch: past it, ``exploration.sketch_too_large``."""
DEFAULT_SCALE = 5
EXPLORATION = FileKind(CONTRACTS + "exploration.schema.json", ExplorationFile)
ROUND = FileKind(CONTRACTS + "exploration-round.schema.json", RoundFile)

SKETCH_MISSING = "exploration.sketch_missing"
SKETCH_OUTSIDE = "exploration.sketch_outside"
SKETCH_TYPE = "exploration.sketch_type"
SKETCH_TOO_LARGE = "exploration.sketch_too_large"
ROUND_CLOSED = "exploration.round_closed"

_ROUND_FILE = re.compile(r"^round-(?P<number>.*)\.toml$")
"""A round's file name as a capture's ``round-*.toml`` matches it: ``round-.toml`` too, with an empty ``NN``."""
_ROUND_NUMBER = re.compile(r"^(0[1-9]|[1-9][0-9])$")
_FOLDER = re.compile(r"^(?P<key>EX-[0-9]{3})(-[a-z0-9][a-z0-9-]*)?$")
_SKETCH = re.compile(r"^sketches/[a-z0-9][a-z0-9_-]*\.(png|jpg|jpeg|webp)$")
_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")


def exploration_path(relative: str) -> tuple[str, str | None] | None:
    """The folder and round of the project file ``relative``: ``(folder, None)`` for an ``exploration.toml``,
    ``(folder, NN)`` for a ``round-NN.toml``, whatever ``NN`` holds, and ``None`` for any other path."""
    parts = relative.split("/")
    if len(parts) != 3 or parts[0] != EXPLORATIONS_DIR:
        return None
    if parts[2] == EXPLORATION_FILE:
        return parts[1], None
    found = _ROUND_FILE.match(parts[2])
    return None if found is None else (parts[1], found["number"])


def is_exploration_file(relative: str) -> bool:
    return exploration_path(relative) is not None


def is_sketch_path(relative: str) -> bool:
    """Whether ``relative`` is where a concept's sketch can be, ``explorations/<folder>/sketches/<name>``, or a
    folder's ``sketches`` itself, which matters only when it is a link."""
    parts = relative.split("/")
    if len(parts) < 3 or parts[0] != EXPLORATIONS_DIR:
        return False
    rest = "/".join(parts[2:])
    return rest == SKETCHES_DIR or _SKETCH.match(rest) is not None


def folder_key(folder: str) -> str:
    """The key of the exploration in ``explorations/<folder>/``: its ``EX-nnn``, or the whole name when the name
    isn't ``EX-nnn-<slug>``."""
    found = _FOLDER.match(folder)
    return folder if found is None else found["key"]


def folder_named(folder: str) -> bool:
    """Whether ``folder`` is named as an exploration's folder is, ``EX-nnn`` or ``EX-nnn-<slug>``."""
    return _FOLDER.match(folder) is not None


def round_number(number: str) -> int | None:
    """The round a file name's ``NN`` gives, 1 to 99 in two digits, or ``None`` for any other ``NN``."""
    return int(number) if _ROUND_NUMBER.match(number) else None


def numbered_round(relative: str) -> tuple[str, int] | None:
    """The folder and round number of the project file ``relative`` when it is a ``round-NN.toml`` whose ``NN`` is
    a round number, else ``None``."""
    found = exploration_path(relative)
    number = None if found is None or found[1] is None else round_number(found[1])
    return None if found is None or number is None else (found[0], number)


def round_key(key: str, number: str) -> str:
    """The key of the round ``round-<number>.toml`` of the exploration ``key``: ``<key>/NN`` for a round named
    ``round-NN.toml``, and ``<key>/round-<number>`` for a misnamed one, so ``round-.toml`` or ``round-..toml``
    still gives a key that names a document, and the ``schema`` check, not the save, refuses it."""
    return f"{key}/{number}" if round_number(number) is not None else f"{key}/round-{number}"


def round_file(folder: str, number: str) -> str:
    return f"{EXPLORATIONS_DIR}/{folder}/round-{number}.toml"


def exploration_file(folder: str) -> str:
    return f"{EXPLORATIONS_DIR}/{folder}/{EXPLORATION_FILE}"


def sketch_names(document: Mapping[str, Any]) -> list[str]:
    """The sketch paths a round's document names, each once, in order; one the contract refuses names nothing."""
    concepts = document.get("concepts")
    found: list[str] = []
    for concept in concepts if isinstance(concepts, list) else ():
        sketch = concept.get("sketch") if isinstance(concept, Mapping) else None
        if isinstance(sketch, str) and _SKETCH.match(sketch) and sketch not in found:
            found.append(sketch)
    return found


def sketch_digests(
    folder: str, document: Mapping[str, Any], digest: Callable[[str], str | None]
) -> dict[str, str]:
    """The sha256 of each sketch a round of ``explorations/<folder>/`` names, by its path in the folder, as
    ``digest`` gives it by its project-relative path: ``None`` for one the capture doesn't hold."""
    digests: dict[str, str] = {}
    for sketch in sketch_names(document):
        found = digest(f"{EXPLORATIONS_DIR}/{folder}/{sketch}")
        if found is not None:
            digests[sketch] = found
    return digests


def round_reply(steps: Sequence[tuple[str, bool, bytes | None]]) -> ExplorationReply | None:
    """The reply of a write of ``steps``, each a project path, whether the write creates it, and the bytes it
    leaves there, ``None`` for none: the round of the highest number it writes, with every path of ``steps``
    sorted; ``None`` when it writes no round."""
    rounds: list[tuple[int, str, str, bool, bytes]] = []
    for path, created, data in steps:
        found = exploration_path(path)
        number = None if found is None or found[1] is None else round_number(found[1])
        if found is not None and number is not None and data is not None:
            rounds.append((number, found[0], path, created, data))
    if not rounds:
        return None
    number, folder, path, created, data = max(rounds)
    return ExplorationReply(
        exploration=folder_key(folder),
        path=path,
        round=number,
        created=created,
        written=sorted(path for path, _, _ in steps),
        sha256=hashlib.sha256(data).hexdigest(),
    )


def is_exploration_container(relative: str) -> bool:
    """Whether ``relative`` is ``explorations`` or one folder of it, whose files a loader would list: a link there
    is never listed through."""
    parts = relative.split("/")
    return parts[0] == EXPLORATIONS_DIR and len(parts) <= 2


SketchJudge = Callable[[str], "str | None"]
"""What the sketch at a project-relative path is: ``None`` for a PNG, JPEG or WebP of at most
:data:`SKETCH_CAP_BYTES` inside its folder, else the code that says why not."""


@dataclass(frozen=True)
class LoadedExploration:
    """One folder of ``explorations/``: its ``exploration.toml``, its rounds by the ``NN`` of their names in name
    order, and what each sketch a round names is, by its path in the folder, as a :data:`SketchJudge` found it."""

    folder: str
    file: Loaded[ExplorationFile]
    rounds: tuple[tuple[str, Loaded[RoundFile]], ...]
    sketches: Mapping[str, str | None]

    @property
    def key(self) -> str:
        return folder_key(self.folder)

    @property
    def scale(self) -> int:
        model = self.file.model
        return DEFAULT_SCALE if model is None or model.scale is None else model.scale


def load_exploration(root: Path, folder: str, names: Sequence[str], judge: SketchJudge) -> LoadedExploration:
    """The folder ``explorations/<folder>`` below ``root``, whose entries are ``names``, each sketch a round names
    judged by ``judge``. A missing ``exploration.toml`` is its loader's ``record.missing``."""
    rounds = tuple(
        (found["number"], load_toml(root, round_file(folder, found["number"]), ROUND))
        for name in sorted(names)
        if (found := _ROUND_FILE.match(name)) is not None
    )
    sketches: dict[str, str | None] = {}
    for _, loaded in rounds:
        for sketch in sketch_names(loaded.document or {}):
            if sketch not in sketches:
                sketches[sketch] = judge(f"{EXPLORATIONS_DIR}/{folder}/{sketch}")
    return LoadedExploration(folder, load_toml(root, exploration_file(folder), EXPLORATION), rounds, sketches)


def on_disk(root: Path) -> SketchJudge:
    """The judge of the sketches below the folder ``root``, each read with no link followed and dropped once
    judged."""

    def judge(path: str) -> str | None:
        try:
            with project_root(root) as fd:
                return _sketch_code(fd, path)
        except Unreadable:
            return SKETCH_MISSING

    return judge


def captured_sketch(
    path: str, links: frozenset[str], size: int | None, read: Callable[[], bytes]
) -> str | None:
    """What a captured sketch at ``path`` is: outside when it or a folder on its way is among the captured
    ``links``, missing when the capture holds no file there (``size`` ``None``), too large by its ``size``, before
    ``read`` gives a byte, and else judged by the bytes ``read`` gives."""
    parts = path.split("/")
    if any("/".join(parts[:depth]) in links for depth in range(1, len(parts) + 1)):
        return SKETCH_OUTSIDE
    if size is None:
        return SKETCH_MISSING
    if size > SKETCH_CAP_BYTES:
        return SKETCH_TOO_LARGE
    return None if is_image(read()) else SKETCH_TYPE


def _sketch_code(root: int, path: str) -> str | None:
    """Why the sketch at ``path`` isn't one, or ``None``: a link on the way or at the file is outside the folder."""
    try:
        entry = load(root, path, SKETCH_CAP_BYTES)
    except LinkedFolder:
        return SKETCH_OUTSIDE
    except TooLarge:
        return SKETCH_TOO_LARGE
    except Unreadable as refused:
        return SKETCH_OUTSIDE if _looped(refused) else SKETCH_MISSING
    except Moved:
        return SKETCH_MISSING
    if entry is None:
        return SKETCH_MISSING
    if entry.kind == "link":
        return SKETCH_OUTSIDE
    if entry.kind != "file" or not is_image(entry.data):
        return SKETCH_TYPE
    return None


def _looped(refused: Unreadable) -> bool:
    cause = refused.__cause__
    return isinstance(cause, OSError) and cause.errno == errno.ELOOP


def is_image(data: bytes) -> bool:
    """Whether ``data`` starts as a PNG, a JPEG or a WebP does."""
    if data.startswith(_SIGNATURES):
        return True
    return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def repeated(ids: Sequence[str]) -> list[int]:
    """The index of each id of ``ids`` that an earlier one already holds."""
    seen: set[str] = set()
    found: list[int] = []
    for index, each in enumerate(ids):
        if each in seen:
            found.append(index)
        seen.add(each)
    return found


@dataclass(frozen=True)
class Total:
    """A concept's weighted total, as a percentage, or ``None`` when it is incomplete: ``scored`` of the round's
    ``of`` criteria have a score. A round with no criteria has no total either, with ``of`` 0."""

    percent: float | None
    scored: int
    of: int


def concept_total(scores: Mapping[str, int], criteria: Sequence[tuple[str, int]], scale: int) -> Total:
    """The total of a concept with ``scores`` by criterion id, in a round whose ``criteria`` are ``(id, weight)``
    pairs, on a scale of 0 to ``scale``: the sum over criteria of weight × score ÷ scale, divided by the sum of the
    weights, as a percentage. One criterion without a score leaves it incomplete, never counted as 0, and so do
    criteria that hold an id twice, as one score can't stand for two of them."""
    scored = [criterion for criterion, _ in criteria if criterion in scores]
    if not criteria or len(scored) < len(criteria) or repeated([criterion for criterion, _ in criteria]):
        return Total(None, len(set(scored)), len(criteria))
    weighted = sum(weight * scores[criterion] for criterion, weight in criteria)
    weights = sum(weight for _, weight in criteria)
    return Total(100 * weighted / (scale * weights), len(criteria), len(criteria))


__all__ = [
    "DEFAULT_SCALE",
    "EXPLORATION",
    "EXPLORATIONS_DIR",
    "ROUND",
    "ROUND_CLOSED",
    "SKETCHES_DIR",
    "SKETCH_CAP_BYTES",
    "LoadedExploration",
    "SketchJudge",
    "Total",
    "captured_sketch",
    "concept_total",
    "exploration_path",
    "folder_key",
    "folder_named",
    "is_exploration_container",
    "is_exploration_file",
    "is_image",
    "is_sketch_path",
    "load_exploration",
    "numbered_round",
    "on_disk",
    "repeated",
    "round_key",
    "round_number",
    "round_reply",
    "sketch_digests",
    "sketch_names",
]
