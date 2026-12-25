# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The exploration writes of ``record.write_exploration`` (proposal "Exploration history on the Design page",
2026-12-24, §1 How the agent writes it; bead bhn-bn3w.9.28, M6.10b) [C-17].

Every write runs as a decision write does (:func:`~benchhand_core.project.decision_write.settled_run`): under the
project's store lock, once every one-path write a kill left is settled and a pending save is settled. Then a stored
result of the call's ``op_id`` is returned and nothing is written, and while a write plan is interrupted nothing
is written (``write.interrupted``).

- **Create** numbers the exploration one past the highest ``EX-nnn`` folder of ``explorations/``; past EX-999 it is
  ``exploration.numbers_exhausted``. After the pause point ``exploration.numbered`` it writes
  ``explorations/EX-nnn-<slug>/exploration.toml`` by the one-path write with start ``absent``, the number in its
  ``plan.json`` and the reply beside it, and checks right before the install that no folder took the number
  meanwhile (``exploration.id_taken``). A kill after the install leaves the plan, and the recovery stores the reply
  it holds (:func:`~benchhand_core.project.decision_write.decision_recovery`), so a retry returns the first number
  and a later create never gives it again, as C-17 has it for decisions.
- **Add round** writes ``round-NN.toml``, one past the highest round, dated today. Every concept the previous round
  left ``open`` takes the fate the call gives it (``exploration.fate_missing`` for one it doesn't,
  ``exploration.fate_unknown`` for a fate naming no open concept), so no earlier round stays open. The new round,
  the previous round and each imported sketch are one write plan, ``exploration.round``, run as a loop back is:
  draft D, T a draft of D's tree with the files changed, the intent, the paths, the result, and ``<W>/head``
  moved from D to T. ``--resume`` and ``--abort`` finish a killed one.
- **Update round** replaces the content of the latest round from the caller's ``sha256``, keeping its number and
  date. An earlier round is history: ``exploration.round_closed``, and nothing is written. It is a one-path write of
  the round file, or the write plan when it imports a sketch too.
- **Sketches.** A sketch import reads the project file it names with no link followed on the way or at the file
  (``exploration.sketch_outside``), at most :data:`~benchhand_core.project.explorations.SKETCH_CAP_BYTES` of it
  (``exploration.sketch_too_large``), and judges it by its first bytes, a PNG, JPEG or WebP
  (``exploration.sketch_type``). It goes to ``sketches/<concept>.<ext>``, or ``sketches/<concept>-rNN.<ext>`` when
  that name is taken, create-only, and the round names it. A name too long to stage, past 255 bytes with its
  staged suffix, is ``exploration.sketch_name`` before anything is written.

Every file written is judged by its contract before anything is written, so a call never leaves a file its loader
refuses, and the exploration as the call would leave it by the save's exploration checks
(:mod:`~benchhand_core.project.exploration_judge`), so it never leaves a file of it they fail. Right before the
intent and the first install the save's exploration checks judge it again, so an edit since, such as of
``exploration.toml``'s scale, is seen, and the exploration's rounds are read again: a round an editor added after the one an update replaces is
``exploration.round_closed``, and any other change, the previous round's included, is ``write.conflict``. A round
file that isn't UTF-8 is refused, never rewritten. ``explorations/`` or a folder of it that is a link is ``exploration.folder_linked``, as the save's check
calls it, and nothing is read or written through it. No write removes a file."""

from __future__ import annotations

import datetime
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import PurePosixPath
from typing import Any

import pygit2
import tomlkit
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.record.write_exploration_schema import (
    RecordWriteExplorationFate,
    RecordWriteExplorationRound,
    RecordWriteExplorationSketch,
)
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_contracts.models.store.result_schema import (
    ExplorationReply,
    Kind,
    PlanReply,
    UndeterminedExplorationReply,
)

from benchhand_core.project.decision_links import slug_words
from benchhand_core.project.decision_rename import draft_with_steps
from benchhand_core.project.decision_write import (
    RECORD_INVALID,
    DecisionSite,
    Written,
    reply_too_large,
    settled_run,
    store_reply,
)
from benchhand_core.project.drafts import take_draft_held
from benchhand_core.project.exploration_judge import candidate_refusal
from benchhand_core.project.explorations import (
    EXPLORATION,
    EXPLORATIONS_DIR,
    ROUND,
    SKETCH_CAP_BYTES,
    SKETCH_MISSING,
    SKETCH_OUTSIDE,
    SKETCH_TOO_LARGE,
    SKETCH_TYPE,
    SKETCHES_DIR,
    exploration_file,
    folder_key,
    folder_named,
    is_image,
    round_file,
    round_number,
)
from benchhand_core.project.load import judge
from benchhand_core.project.onepath import OnePathWrite, conflict, sha256_of, write_one_path
from benchhand_core.project.pause import pause
from benchhand_core.project.plan import Plan, PlanStep, Replayed, begin_held, interrupted
from benchhand_core.project.plan import stored_reply as finished_reply
from benchhand_core.project.plan_records import read_result
from benchhand_core.project.read import TOML_CAP_BYTES, decode, too_large_finding
from benchhand_core.project.restore import process_umask
from benchhand_core.project.slots import PathOutsideError, contained, observe_below
from benchhand_core.project.source_read import LinkedFolder, Moved, TooLarge, Unreadable, load, project_root
from benchhand_core.record.finding import error

__all__ = [
    "FATE_MISSING",
    "FATE_UNKNOWN",
    "FOLDER_LINKED",
    "ID_TAKEN",
    "NUMBERS_EXHAUSTED",
    "OUTCOME_UNKNOWN",
    "REFERENCE",
    "ROUNDS_EXHAUSTED",
    "ROUND_CLOSED",
    "NewExploration",
    "NewRound",
    "RoundChange",
    "add_round",
    "create_exploration",
    "update_round",
]

REFERENCE = "exploration.reference"
ROUND_CLOSED = "exploration.round_closed"
NUMBERS_EXHAUSTED = "exploration.numbers_exhausted"
ROUNDS_EXHAUSTED = "exploration.rounds_exhausted"
ID_TAKEN = "exploration.id_taken"
FATE_MISSING = "exploration.fate_missing"
FATE_UNKNOWN = "exploration.fate_unknown"
SKETCH_CONCEPT = "exploration.sketch_concept"
SKETCH_NAME = "exploration.sketch_name"
OUTCOME_UNKNOWN = "exploration.outcome_unknown"
FOLDER_LINKED = "exploration.folder_linked"
FOLDER_NAME = "exploration.folder_name"
ROUND_NUMBER = "exploration.round_number"

MAX_NUMBER = 999
MAX_ROUND = 99
_ADDED_MODE = 0o644
_EXTENSIONS = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"))
_NAME_MAX = 255
"""The longest file name in bytes the file systems benchhand runs on take."""
_STAGED = len(".x.0123456789abcdef.tmp") - 1
"""The bytes the staged name of a file the write plan installs adds to its name, ``.<name>.<16 hex>.tmp``
(:func:`~benchhand_core.storage.atomic.write_new_at`); the plan keeps a link install's second name under its own
folder by the file's own name (:func:`~benchhand_core.project.slots.retained_goal`), so none longer is made."""
_ROUND_KEYS = ("round", "title", "date", "stage", "decision", "summary", "criteria", "concepts")
_NOT_A_ROUND_PLAN = "the stored reply of this op_id is no exploration write's; name a new op_id"


@dataclass(frozen=True)
class NewExploration:
    op_id: str
    title: str
    question: str | None = None
    scale: int | None = None


@dataclass(frozen=True)
class NewRound:
    """The next round of ``exploration``, dated ``today``, with the fates of the previous round's open concepts."""

    op_id: str
    exploration: str
    round: RecordWriteExplorationRound
    today: datetime.date
    fates: Sequence[RecordWriteExplorationFate] = ()
    sketches: Sequence[RecordWriteExplorationSketch] = ()


@dataclass(frozen=True)
class RoundChange:
    """New content for round ``number`` of ``exploration``, from the bytes whose sha256 is ``sha256``."""

    op_id: str
    exploration: str
    number: int
    sha256: str
    round: RecordWriteExplorationRound
    sketches: Sequence[RecordWriteExplorationSketch] = ()


def _refused(*findings: Finding) -> Written:
    return Written(None, tuple(findings))


# --- the stored reply --------------------------------------------------------------------------------------------


def _stored(call: DecisionSite, op_id: str) -> Written | None:
    """The stored reply of ``op_id``: a one-path write's, or a round plan's as it finished; the refusal while a
    write plan is interrupted; None to go on."""
    stored = read_result(call.site, op_id)
    if isinstance(stored, Finding):
        return _refused(stored)
    if stored is None:
        pending = interrupted(call.site)
        return None if pending is None else _refused(pending.model_copy(update={"severity": Severity.error}))
    if isinstance(stored.reply, ExplorationReply):
        return Written(stored.reply)
    if isinstance(stored.reply, UndeterminedExplorationReply):
        return _refused(_outcome_unknown(op_id, stored.reply))
    if stored.kind is Kind.exploration and isinstance(stored.reply, PlanReply):
        return _answer(finished_reply(call.site, stored))
    return _refused(error(RECORD_INVALID, EXPLORATIONS_DIR, _NOT_A_ROUND_PLAN))


def _outcome_unknown(op_id: str, reply: UndeterminedExplorationReply) -> Finding:
    kept = ", ".join(reply.kept) or "no file"
    message = (
        f"a kill interrupted op_id {op_id}'s write of {reply.exploration} as it linked {reply.path}, and that file "
        f"was saved over or removed since, so whether the write was installed can't be told; its bytes are kept in "
        f"{kept}. Check explorations/ against them, then call again with a new op_id"
    )
    return error(OUTCOME_UNKNOWN, reply.path, message)


def _answer(replayed: Replayed | Finding) -> Written:
    """A round plan's outcome: its reply once it finished on resume, else its findings."""
    if isinstance(replayed, Finding):
        return _refused(replayed.model_copy(update={"severity": Severity.error}))
    if replayed.finished and replayed.exploration is not None:
        return Written(replayed.exploration, replayed.findings)
    if replayed.finished:
        message = (
            "the write plan of this op_id was aborted, so nothing it planned is written; name a new op_id"
        )
        return _refused(error(RECORD_INVALID, EXPLORATIONS_DIR, message), *replayed.findings)
    return _refused(*replayed.findings)


# --- reading -----------------------------------------------------------------------------------------------------


def _names(call: DecisionSite, parts: tuple[str, ...]) -> list[str] | Finding:
    """The sorted names in the folder ``parts`` below the project, none when it is missing, opened with no link
    followed: ``exploration.folder_linked`` for a link on the way or at it."""
    path = "/".join(parts)
    try:
        with contained(call.folder, parts, path) as fd:
            return [] if fd is None else sorted(os.listdir(fd))
    except PathOutsideError:
        message = f"{path} is a link or not a folder, so nothing is read or written through it"
        return error(FOLDER_LINKED, path, message)


@dataclass(frozen=True)
class _Folder:
    """One exploration's folder: its name and its round numbers, sorted."""

    name: str
    rounds: tuple[int, ...]

    def round_path(self, number: int) -> str:
        return round_file(self.name, f"{number:02d}")


def _folder(call: DecisionSite, exploration: str) -> _Folder | Finding:
    """The folder of ``exploration`` and its rounds; ``exploration.reference`` when no folder or more than one
    holds it, and ``exploration.round_number`` for a round whose name holds no number, so no number is guessed."""
    names = _names(call, (EXPLORATIONS_DIR,))
    if isinstance(names, Finding):
        return names
    held = [name for name in names if folder_named(name) and folder_key(name) == exploration]
    if len(held) != 1:
        listed = ", ".join(held) or "no folder"
        return error(
            REFERENCE, EXPLORATIONS_DIR, f"{exploration} is held by {listed} of explorations/; keep one"
        )
    entries = _names(call, (EXPLORATIONS_DIR, held[0]))
    if isinstance(entries, Finding):
        return entries
    rounds: list[int] = []
    for entry in entries:
        if entry.startswith("round-") and entry.endswith(".toml"):
            number = round_number(entry[len("round-") : -len(".toml")])
            if number is None:
                path = f"{EXPLORATIONS_DIR}/{held[0]}/{entry}"
                return error(
                    ROUND_NUMBER, path, f"{path} isn't named round-NN.toml, so no round can follow it"
                )
            rounds.append(number)
    return _Folder(held[0], tuple(sorted(rounds)))


def _read(call: DecisionSite, path: str, cap: int = TOML_CAP_BYTES) -> bytes | Finding:
    """The bytes of the project file ``path``, read with no link followed; a link, a folder on the way that is
    one, or no regular file there is ``write.conflict``, as an editor's change since the listing is."""
    try:
        with project_root(call.folder) as fd:
            entry = load(fd, path, cap)
    except TooLarge:
        return too_large_finding(path)
    except (LinkedFolder, Unreadable, Moved):
        return conflict(path, ())
    if entry is None or entry.kind != "file" or not entry.steady:
        return conflict(path, ())
    return entry.data


def _parsed_round(path: str, data: bytes) -> tomlkit.TOMLDocument | Finding:
    """The round file ``path`` as its contract judges it, kept as a document whose edits keep its comments; bytes
    that aren't UTF-8 are the loader's ``save.invalid``, so no byte of the user's is rewritten."""
    text = decode(path, data)
    if isinstance(text, Finding):
        return text
    judged = judge(path, text, ROUND)
    if judged.model is None:
        return judged.findings[0]
    return tomlkit.parse(text)


# --- rendering ---------------------------------------------------------------------------------------------------


def _rendered(path: str, document: Mapping[str, Any], kind: Any) -> bytes | Finding:
    """``document`` as the TOML bytes of ``path``, judged by ``kind``'s contract and within its readers' cap,
    before anything is written."""
    text = tomlkit.dumps(document)
    data = text.encode()
    if len(data) > TOML_CAP_BYTES:
        return too_large_finding(path)
    judged = judge(path, text, kind)
    if judged.model is None:
        return judged.findings[0]
    return data


def _round_document(number: int, date: str, content: RecordWriteExplorationRound) -> dict[str, Any]:
    given = content.model_dump(mode="json", by_alias=True, exclude_none=True)
    document = {"round": number, "date": date, **given}
    return {key: document[key] for key in _ROUND_KEYS if key in document}


# --- create ------------------------------------------------------------------------------------------------------


def create_exploration(call: DecisionSite, new: NewExploration) -> Written:
    """Write ``new`` as the next exploration."""
    return settled_run(call, lambda: _stored(call, new.op_id) or _create(call, new))


def _numbers(names: Sequence[str]) -> list[int]:
    return [int(folder_key(name)[3:]) for name in names if folder_named(name)]


def _create(call: DecisionSite, new: NewExploration) -> Written:
    names = _names(call, (EXPLORATIONS_DIR,))
    if isinstance(names, Finding):
        return _refused(names)
    number = max(_numbers(names), default=0) + 1
    if number > MAX_NUMBER:
        return _refused(
            error(NUMBERS_EXHAUSTED, EXPLORATIONS_DIR, "explorations/ holds EX-999, so no number is left")
        )
    slug = slug_words(new.title)
    if not slug:
        message = "the title has no ASCII letter or digit a folder name can take"
        return _refused(error(FOLDER_NAME, EXPLORATIONS_DIR, message, pointer="/title"))
    identifier = f"EX-{number:03d}"
    path = exploration_file(f"{identifier}-{slug}")
    document = {"id": identifier, "title": new.title, "question": new.question, "scale": new.scale}
    data = _rendered(path, {key: value for key, value in document.items() if value is not None}, EXPLORATION)
    if isinstance(data, Finding):
        return _refused(data)
    pause("exploration.numbered")
    reply = ExplorationReply(
        exploration=identifier, path=path, created=True, written=[path], sha256=sha256_of(data)
    )
    write = OnePathWrite(
        path,
        None,
        data,
        op_id=new.op_id,
        allocated=identifier,
        limit=TOML_CAP_BYTES,
        recheck=lambda: _taken(call, identifier, path),
    )
    return _installed(call, write, reply)


def _taken(call: DecisionSite, identifier: str, path: str) -> Finding | None:
    """The check right before the install: ``exploration.id_taken`` for a folder that took the number meanwhile."""
    names = _names(call, (EXPLORATIONS_DIR,))
    if isinstance(names, Finding):
        return names
    if any(folder_named(name) and folder_key(name) == identifier for name in names):
        message = (
            f"a folder took {identifier} after it was given to {path}, so nothing was installed; call again"
        )
        return error(ID_TAKEN, EXPLORATIONS_DIR, message)
    return None


def _installed(call: DecisionSite, write: OnePathWrite, reply: ExplorationReply) -> Written:
    """Run the one-path write with ``reply`` in its ``plan.json``, and store the reply under ``op_id`` before the
    ``plan.json`` goes [C-17]."""
    op_id = write.op_id or ""
    if (large := reply_too_large(op_id, reply)) is not None:
        return _refused(large)

    def finish(plan_id: str) -> Finding | None:
        pause("exploration.installed")
        return store_reply(call.site, op_id, plan_id, reply)

    result = write_one_path(call.folder, replace(write, finish=finish, reply=reply))
    if not result.written:
        return _refused(*(result.findings or (conflict(write.path, ()),)))
    return Written(reply, result.findings)


# --- sketches ----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Sketch:
    """An imported sketch: the concept, its path in the project and its bytes."""

    concept: str
    path: str
    data: bytes


def _extension(data: bytes) -> str:
    return next((name for signature, name in _EXTENSIONS if data.startswith(signature)), "webp")


def _source(call: DecisionSite, source: str) -> bytes | Finding:
    """The bytes of the image ``source`` names, read with no link followed, judged by size and by its bytes."""
    try:
        with project_root(call.folder) as fd:
            entry = load(fd, source, SKETCH_CAP_BYTES)
    except LinkedFolder:
        return error(SKETCH_OUTSIDE, source, f"a folder on the way to {source} is a link, so it isn't read")
    except TooLarge:
        return error(SKETCH_TOO_LARGE, source, f"{source} is over 2 MiB, the most a sketch holds")
    except (Unreadable, Moved):
        return error(SKETCH_MISSING, source, f"{source} can't be read as a file of the project")
    if entry is None:
        return error(SKETCH_MISSING, source, f"no file is at {source}")
    if entry.kind == "link":
        return error(SKETCH_OUTSIDE, source, f"{source} is a link, so it isn't read")
    if entry.kind != "file" or not entry.steady or not is_image(entry.data):
        return error(SKETCH_TYPE, source, f"{source} isn't a PNG, JPEG or WebP by its bytes")
    return entry.data


def _sketches(
    call: DecisionSite,
    folder: _Folder,
    number: int,
    imports: Sequence[RecordWriteExplorationSketch],
    ids: set[str],
) -> list[_Sketch] | Finding:
    """Each import read and named in ``sketches/``: ``exploration.sketch_concept`` for a concept the round lacks or
    names twice; a name the folder or an earlier import of the call holds takes the round suffix, then a count."""
    taken = _names(call, (EXPLORATIONS_DIR, folder.name, SKETCHES_DIR))
    if isinstance(taken, Finding):
        return taken
    found: list[_Sketch] = []
    for index, each in enumerate(imports):
        if each.concept not in ids or any(sketch.concept == each.concept for sketch in found):
            message = f"{each.concept} is no concept of the round, or it is given two sketches"
            return error(SKETCH_CONCEPT, EXPLORATIONS_DIR, message, pointer=f"/sketches/{index}/concept")
        data = _source(call, each.from_)
        if isinstance(data, Finding):
            return data
        name = _free_name(each.concept, number, _extension(data), taken)
        if len(name.encode()) + _STAGED > _NAME_MAX:
            message = f"{each.concept} makes the sketch name {name}, too long a file name to stage; name a shorter concept"
            return error(SKETCH_NAME, EXPLORATIONS_DIR, message, pointer=f"/sketches/{index}/concept")
        taken.append(name)  # no later import of the call takes it
        found.append(_Sketch(each.concept, f"{EXPLORATIONS_DIR}/{folder.name}/{SKETCHES_DIR}/{name}", data))
    return found


def _free_name(concept: str, number: int, extension: str, taken: Sequence[str]) -> str:
    """The first of ``<concept>``, ``<concept>-rNN`` and ``<concept>-rNN-<n>``, with ``extension``, that neither the
    folder nor an earlier import of the call holds."""
    names = (f"{concept}", f"{concept}-r{number:02d}")
    for stem in (*names, *(f"{names[1]}-{count}" for count in range(2, len(taken) + 3))):
        if f"{stem}.{extension}" not in taken:
            return f"{stem}.{extension}"
    raise AssertionError("one of more names than are taken is free")


def _named(document: dict[str, Any], sketches: Sequence[_Sketch], folder: _Folder) -> dict[str, Any]:
    """``document`` with each imported sketch named by its concept, relative to the exploration's folder."""
    prefix = f"{EXPLORATIONS_DIR}/{folder.name}/"
    paths = {sketch.concept: sketch.path.removeprefix(prefix) for sketch in sketches}
    for concept in document["concepts"]:
        if concept["id"] in paths:
            concept["sketch"] = paths[concept["id"]]
    return document


# --- add_round ---------------------------------------------------------------------------------------------------


def add_round(call: DecisionSite, new: NewRound) -> Written:
    """Write the next round of ``new.exploration`` and the fates of the previous round's open concepts."""
    return settled_run(call, lambda: _stored(call, new.op_id) or _add_round(call, new))


@dataclass(frozen=True)
class _File:
    """A file the plan writes: its path, the bytes it holds now, None for none, and the bytes it gets; one the plan
    only read, ``written`` false, keeps its bytes and is checked unchanged right before the first install."""

    path: str
    start: bytes | None
    goal: bytes
    written: bool = True


def _add_round(call: DecisionSite, new: NewRound) -> Written:
    folder = _folder(call, new.exploration)
    if isinstance(folder, Finding):
        return _refused(folder)
    latest = folder.rounds[-1] if folder.rounds else 0
    if latest >= MAX_ROUND:
        return _refused(
            error(ROUNDS_EXHAUSTED, exploration_file(folder.name), "the exploration holds round 99")
        )
    previous = _fated(call, folder, latest, new.fates)
    if isinstance(previous, Finding):
        return _refused(previous)
    number = latest + 1
    document = _round_document(number, new.today.isoformat(), new.round)
    ids = {concept["id"] for concept in document["concepts"]}
    sketches = _sketches(call, folder, number, new.sketches, ids)
    if isinstance(sketches, Finding):
        return _refused(sketches)
    path = folder.round_path(number)
    data = _rendered(path, _named(document, sketches, folder), ROUND)
    if isinstance(data, Finding):
        return _refused(data)
    files = [
        *(_File(sketch.path, None, sketch.data) for sketch in sketches),
        _File(path, None, data),
        *previous,
    ]
    if (refused := _judged(call, folder, files)) is not None:
        return _refused(refused)
    return _planned(
        call, new.op_id, files, partial(_rechecked, call, (new.exploration, folder, number), files)
    )


def _fated(
    call: DecisionSite, folder: _Folder, latest: int, fates: Sequence[RecordWriteExplorationFate]
) -> list[_File] | Finding:
    """The previous round with the fate the call gives each concept it left open, as the one file the plan
    rewrites; none when it left none open and the call gives no fate."""
    if not latest:
        return _fate_unknown(fates[0].id, 0) if fates else []
    path = folder.round_path(latest)
    data = _read(call, path)
    if isinstance(data, Finding):
        return data
    document = _parsed_round(path, data)
    if isinstance(document, Finding):
        return document
    concepts = document["concepts"]
    open_ids = [concept["id"] for concept in concepts if concept["status"] == "open"]
    given: dict[str, RecordWriteExplorationFate] = {}
    for index, fate in enumerate(fates):
        if fate.id not in open_ids or fate.id in given:
            return _fate_unknown(fate.id, index)
        given[fate.id] = fate
    if missing := [identifier for identifier in open_ids if identifier not in given]:
        message = f"round {latest} leaves {', '.join(missing)} open; give each a fate, so no earlier round stays open"
        return error(FATE_MISSING, path, message, pointer="/fates")
    if not fates:
        return [_File(path, data, data, written=False)]  # the round the new one follows, checked unchanged
    for concept in concepts:
        if concept["id"] in given:
            _set_fate(concept, given[concept["id"]])
    goal = _rendered(path, document, ROUND)
    return goal if isinstance(goal, Finding) else [_File(path, data, goal)]


def _fate_unknown(identifier: str, index: int) -> Finding:
    message = f"{identifier} is no concept the previous round left open, or it is given two fates"
    return error(FATE_UNKNOWN, EXPLORATIONS_DIR, message, pointer=f"/fates/{index}/id")


def _set_fate(concept: Any, fate: RecordWriteExplorationFate) -> None:
    concept["status"] = fate.status.value
    for key, value in (("reason", fate.reason), ("into", fate.into)):
        if value is not None:
            concept[key] = value
        elif key in concept:
            del concept[key]


# --- update_round ------------------------------------------------------------------------------------------------


def update_round(call: DecisionSite, change: RoundChange) -> Written:
    """Replace the content of the latest round of ``change.exploration``."""
    return settled_run(call, lambda: _stored(call, change.op_id) or _update_round(call, change))


def _update_round(call: DecisionSite, change: RoundChange) -> Written:
    folder = _folder(call, change.exploration)
    if isinstance(folder, Finding):
        return _refused(folder)
    planned = _updated(call, folder, change)
    if isinstance(planned, Finding):
        return _refused(planned)
    files, sketches = planned
    if (refused := _judged(call, folder, files)) is not None:
        return _refused(refused)
    history = partial(_rechecked, call, (change.exploration, folder, change.number), files)
    if sketches:
        return _planned(call, change.op_id, files, history)
    goal = files[-1].goal
    path = folder.round_path(change.number)
    reply = ExplorationReply(
        exploration=change.exploration,
        path=path,
        round=change.number,
        created=False,
        written=[path],
        sha256=sha256_of(goal),
    )
    write = OnePathWrite(
        path, change.sha256, goal, op_id=change.op_id, limit=TOML_CAP_BYTES, existing=True, recheck=history
    )
    return _installed(call, write, reply)


def _updated(
    call: DecisionSite, folder: _Folder, change: RoundChange
) -> tuple[list[_File], list[_Sketch]] | Finding:
    """The files an update of the latest round writes, its sketches first and the round last, and the sketches;
    ``exploration.round_closed`` for an earlier round, which is history."""
    path = folder.round_path(change.number)
    if change.number not in folder.rounds:
        return error(REFERENCE, path, f"{change.exploration} has no round {change.number}")
    if change.number != folder.rounds[-1]:
        return _closed(change.exploration, change.number, folder.rounds[-1], path)
    data = _read(call, path)
    if isinstance(data, Finding):
        return data
    if sha256_of(data) != change.sha256:
        return conflict(path, ())
    current = _parsed_round(path, data)
    if isinstance(current, Finding):
        return current
    document = _round_document(change.number, str(current["date"]), change.round)
    ids = {concept["id"] for concept in document["concepts"]}
    sketches = _sketches(call, folder, change.number, change.sketches, ids)
    if isinstance(sketches, Finding):
        return sketches
    goal = _rendered(path, _named(document, sketches, folder), ROUND)
    if isinstance(goal, Finding):
        return goal
    return [
        *(_File(sketch.path, None, sketch.data) for sketch in sketches),
        _File(path, data, goal),
    ], sketches


def _closed(exploration: str, number: int, latest: int, path: str) -> Finding:
    message = (
        f"round {number} of {exploration} is history, since round {latest} follows it; only the latest round is "
        "updated, so nothing was written"
    )
    return error(ROUND_CLOSED, path, message, pointer="/number")


def _history(call: DecisionSite, exploration: str, folder: _Folder, number: int) -> Finding | None:
    """The check right before the install: the exploration's folder and its rounds are still the ones the call
    read. A round an editor added after round ``number`` makes it history, ``exploration.round_closed``; any other
    change is ``write.conflict``, and nothing is written."""
    again = _folder(call, exploration)
    if isinstance(again, Finding):
        return again
    if (again.name, again.rounds) == (folder.name, folder.rounds):
        return None
    if again.name == folder.name and again.rounds and again.rounds[-1] > number:
        return _closed(exploration, number, again.rounds[-1], folder.round_path(number))
    return conflict(folder.round_path(number), ())


def _rechecked(call: DecisionSite, read: tuple[str, _Folder, int], files: Sequence[_File]) -> Finding | None:
    """The check right before the install of ``files``: the exploration's rounds as the call read them,
    ``read`` its id, folder and the round it writes (:func:`_history`), then the save's exploration checks again
    over the exploration as it is then (:func:`_judged`), so an edit since the call judged it, of
    ``exploration.toml``'s scale, a decision or a requirement, refuses the write too (bead bhn-5trm5)."""
    exploration, folder, number = read
    return _history(call, exploration, folder, number) or _judged(call, folder, files)


def _judged(call: DecisionSite, folder: _Folder, files: Sequence[_File]) -> Finding | None:
    """The refusal of the save's exploration checks over the exploration as ``files`` would leave it
    (:func:`~benchhand_core.project.exploration_judge.candidate_refusal`), before anything is written."""
    entries = _names(call, (EXPLORATIONS_DIR, folder.name))
    if isinstance(entries, Finding):
        return entries
    written = {file.path: file.goal for file in files if file.written}
    return candidate_refusal(call.folder, folder.name, entries, written)


# --- the write plan ----------------------------------------------------------------------------------------------


def _planned(
    call: DecisionSite, op_id: str, files: Sequence[_File], history: Callable[[], Finding | None]
) -> Written:
    """Draft D, check that D holds each file as this call read it, make T, and run the plan
    ``exploration.round``: each new file created, each other one replaced."""
    drafted = take_draft_held(call.site.store, call.opened)
    if isinstance(drafted, Finding):
        return _refused(drafted)
    repo = call.site.store.repo
    d = repo[drafted.head].peel(pygit2.Commit)
    steps: list[PlanStep] = []
    blobs: list[pygit2.Oid] = []
    for file in (each for each in files if each.written):
        step = _step(call, repo, d, drafted.captured, file)
        if isinstance(step, Finding):
            return _refused(step)
        steps.append(step)
        if step.target is not None:
            blobs.append(step.target)
    t, trees = draft_with_steps(repo, d, call.site.project_path, steps)
    plan = Plan(
        PlanKind.exploration_round,
        op_id,
        d.id,
        t,
        steps,
        written=[t, *trees, *blobs],
        recheck=lambda: _changed(call, files) or history(),
    )
    return _answer(begin_held(call.site, plan))


def _step(
    call: DecisionSite, repo: pygit2.Repository, d: pygit2.Commit, captured: Any, file: _File
) -> PlanStep | Finding:
    """The plan's step for ``file``: a new one from absent, or one D holds with the bytes this call read."""
    target = repo.create_blob(file.goal)
    if file.start is None:
        return PlanStep(file.path, None, target, None, _ADDED_MODE & ~process_umask())
    held = _held(d, call.site.project_path, file.path)
    if held is None or sha256_of(repo[held].peel(pygit2.Blob).data) != sha256_of(file.start):
        return conflict(file.path, ())
    entry = None if captured is None else captured.files.get(_prefixed(call, file.path))
    mode = entry.permissions if entry is not None and entry.permissions is not None else _ADDED_MODE
    return PlanStep(file.path, held, target, mode, mode)


def _changed(call: DecisionSite, files: Sequence[_File]) -> Finding | None:
    """The check right before the plan's intent and its first install: each file still holds what this call read,
    and each new one's name is still free."""
    for file in files:
        limit = max(len(file.goal), len(file.start or b"")) + 1
        seen = observe_below(call.folder, file.path, limit).sha256
        if seen != (None if file.start is None else sha256_of(file.start)):
            return conflict(file.path, ())
    return None


def _prefixed(call: DecisionSite, path: str) -> str:
    return (PurePosixPath(call.site.project_path) / path).as_posix()


def _held(d: pygit2.Commit, project_path: str, path: str) -> pygit2.Oid | None:
    """The blob D holds at ``path``, or None when D holds no file there."""
    try:
        entry = d.tree[(PurePosixPath(project_path) / path).as_posix()]
    except KeyError:
        return None
    return (
        entry.id
        if entry.filemode in (pygit2.enums.FileMode.BLOB, pygit2.enums.FileMode.BLOB_EXECUTABLE)
        else None
    )
