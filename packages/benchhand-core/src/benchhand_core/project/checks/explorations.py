# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The save checks of explorations, inside ``schema`` and ``references`` (proposal "Exploration history on the
Design page", 2026-12-24, §1 Checks; bead bhn-bn3w.9.27, M6.10a). Each finding names the file, and a concept's
names the concept, with a pointer to it. No check here credits anything: an exploration is never a release gate.

- ``schema``: neither ``explorations`` nor a folder of it is a link (``exploration.folder_linked``); the folder is
  ``EX-nnn-<slug>`` with the id its ``exploration.toml`` holds (``exploration.folder_name``); each round's ``round``,
  as its contract reads it, equals its file name's ``NN``, and the rounds run from 1 with no number skipped
  (``exploration.round_number``); no round holds a criterion id or a concept id twice (``exploration.duplicate_id``);
  no score is above the exploration's ``scale`` (``exploration.score_range``). The contract failures are the
  loaders', as for every project file.
- ``references``: what a round names exists, in order. A round's date never comes before the previous one's; its
  ``decision`` and its criteria's ``requirement`` exist; a score names a criterion of the round; ``into`` names a
  concept of the round or the next numbered one, and ``from`` one of the round or an earlier one; a sketch is a PNG, JPEG or WebP
  of at most 2 MiB inside the folder; ``chosen`` needs the round's decision. A ``carried`` concept that the next
  numbered round doesn't hold, an earlier round that still holds an ``open`` one, and a ``chosen`` one whose decision isn't
  accepted with a valid approval are warnings. An exploration with a file that breaks its contract, a misnamed
  round, a round whose ``round`` isn't its file name's or an id held twice isn't judged here, nor is a folder that is a link: each is ``unknown`` with
  ``references.input_invalid``, never a pass over a round that wasn't read."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from benchhand_contracts.models.project.exploration_round_schema import (
    ProjectConceptStatus,
    ProjectRoundConcept,
    RoundFile,
)

from benchhand_core.project.checks.loaded import LoadedProject
from benchhand_core.project.checks.status import FAIL, UNKNOWN, WARN, Issue, issue
from benchhand_core.project.decisions import read_status
from benchhand_core.project.explorations import (
    SKETCH_MISSING,
    SKETCH_OUTSIDE,
    SKETCH_TOO_LARGE,
    SKETCH_TYPE,
    LoadedExploration,
    exploration_file,
    folder_key,
    folder_named,
    repeated,
    round_key,
    round_number,
)
from benchhand_core.project.load import Loaded
from benchhand_core.record.finding import pointer

_ACCEPTED = "accepted"


def exploration_schema_issues(project: LoadedProject) -> Iterator[Issue]:
    """What the ``schema`` check finds in the explorations of ``project``, past their contract failures."""
    for path in project.linked:
        message = (
            f"{path} is a link, so what it holds isn't read through it; replace the link with the folder"
        )
        yield issue(FAIL, "exploration.folder_linked", path, message, subject=path)
    for exploration in project.explorations:
        yield from _folder_issues(exploration)
        yield from _numbering_issues(exploration)
        yield from _duplicate_issues(exploration)
        yield from _score_range_issues(exploration)


def _folder_issues(exploration: LoadedExploration) -> Iterator[Issue]:
    path, folder = exploration_file(exploration.folder), exploration.folder
    model = exploration.file.model
    if not folder_named(folder):
        message = (
            f"explorations/{folder} isn't named EX-nnn-<slug>, so its exploration has no id to be found by"
        )
        yield issue(FAIL, "exploration.folder_name", path, message, subject=folder)
    elif model is not None and model.id != folder_key(folder):
        message = f"{path} holds the id {model.id}, and its folder's name starts with {folder_key(folder)}"
        yield issue(FAIL, "exploration.folder_name", path, message, pointer=pointer("id"), subject=model.id)


def _numbering_issues(exploration: LoadedExploration) -> Iterator[Issue]:
    """Each round file whose name isn't ``round-NN.toml``, whose ``round`` isn't its ``NN``, or that follows a
    number no file holds. The ``round`` is the one the contract reads, so ``3.0`` is round 3, as the schema has it."""
    expected = 1
    for number, loaded in exploration.rounds:
        key = round_key(exploration.key, number)
        found = round_number(number)
        if found is None:
            message = f"{loaded.path} isn't named round-NN.toml with NN from 01 to 99"
            yield issue(FAIL, "exploration.round_number", loaded.path, message, subject=key)
            continue
        held = None if loaded.model is None else loaded.model.round
        if held is not None and held != found:
            message = f"{loaded.path} says round {held}, and its file name says round {found}"
            yield issue(
                FAIL, "exploration.round_number", loaded.path, message, pointer=pointer("round"), subject=key
            )
        if found != expected:
            message = (
                f"{loaded.path} is round {found}, and no file holds round {expected}, so a number is skipped"
            )
            yield issue(FAIL, "exploration.round_number", loaded.path, message, subject=key)
        expected = found + 1


def _duplicate_issues(exploration: LoadedExploration) -> Iterator[Issue]:
    """Each criterion or concept of a round whose id an earlier one of the round holds."""
    for number, loaded in exploration.rounds:
        model, key = loaded.model, round_key(exploration.key, number)
        if model is None:
            continue
        for field, what, ids in (
            ("criteria", "criterion", [criterion.id for criterion in model.criteria or ()]),
            ("concepts", "concept", [concept.id for concept in model.concepts]),
        ):
            for index in repeated(ids):
                message = (
                    f"{loaded.path} holds the {what} id {ids[index]} twice, so a name of it is ambiguous"
                )
                at = pointer(field, index, "id")
                yield issue(FAIL, "exploration.duplicate_id", loaded.path, message, pointer=at, subject=key)


def _score_range_issues(exploration: LoadedExploration) -> Iterator[Issue]:
    scale = exploration.scale
    for number, loaded in exploration.rounds:
        for index, concept in enumerate(loaded.model.concepts if loaded.model is not None else ()):
            for criterion, score in (concept.scores or {}).items():
                if score.root > scale:
                    message = (
                        f"{loaded.path} gives concept {concept.id} the score {score.root} for {criterion}, above "
                        f"the exploration's scale of 0 to {scale}"
                    )
                    at = pointer("concepts", index, "scores", criterion)
                    key = round_key(exploration.key, number)
                    yield issue(
                        FAIL, "exploration.score_range", loaded.path, message, pointer=at, subject=key
                    )


@dataclass(frozen=True)
class _Names:
    """What a round may name in other files: the decisions by id, each with the status it reads as, and the
    requirement ids; either is ``None`` when a file it comes from wasn't read, so a name isn't judged missing."""

    decisions: Mapping[str, str] | None
    requirements: frozenset[str] | None


@dataclass(frozen=True)
class _Round:
    path: str
    key: str
    number: int
    model: RoundFile

    @property
    def ids(self) -> frozenset[str]:
        return frozenset(concept.id for concept in self.model.concepts)


@dataclass(frozen=True)
class _Place:
    """One round in its exploration: the rounds in order, and where it stands among them."""

    rounds: tuple[_Round, ...]
    index: int
    names: _Names
    sketches: Mapping[str, str | None]

    @property
    def this(self) -> _Round:
        return self.rounds[self.index]

    @property
    def next(self) -> _Round | None:
        """The round numbered one past this, never a later one past a skipped number."""
        after = self.rounds[self.index + 1] if self.index + 1 < len(self.rounds) else None
        return after if after is not None and after.number == self.this.number + 1 else None

    @property
    def later(self) -> bool:
        return self.index + 1 < len(self.rounds)

    @property
    def earlier(self) -> frozenset[str]:
        return frozenset().union(*(each.ids for each in self.rounds[: self.index]))


def exploration_references_issues(project: LoadedProject) -> Iterator[Issue]:
    """What the ``references`` check finds in the explorations of ``project``."""
    names = _names(project)
    for path in project.linked:
        message = (
            f"{path} is a link, so the explorations it holds aren't read and what they name isn't checked"
        )
        yield issue(UNKNOWN, "references.input_invalid", path, message, subject=path)
    for exploration in project.explorations:
        rounds = _read_rounds(exploration)
        if rounds is None:
            yield from _unread(exploration)
            continue
        for index in range(len(rounds)):
            yield from _round_issues(_Place(rounds, index, names, exploration.sketches))


def _read_rounds(exploration: LoadedExploration) -> tuple[_Round, ...] | None:
    """The rounds in order, or ``None`` when a file of the exploration breaks its contract, a round's file name
    gives no number or another than its ``round``, or a round holds an id twice, so the order or the concepts the
    names depend on aren't known."""
    if exploration.file.model is None or any(
        _unread_round(number, loaded) for number, loaded in exploration.rounds
    ):
        return None
    numbered = sorted(
        (found, _Round(loaded.path, round_key(exploration.key, number), found, loaded.model))
        for number, loaded in exploration.rounds
        if loaded.model is not None and (found := round_number(number)) is not None
    )
    return tuple(each for _, each in numbered)


def _unread_round(number: str, loaded: Loaded[RoundFile]) -> bool:
    model = loaded.model
    if model is None or round_number(number) is None or model.round != round_number(number):
        return True
    criteria = [criterion.id for criterion in model.criteria or ()]
    return bool(repeated(criteria) or repeated([concept.id for concept in model.concepts]))


def _unread(exploration: LoadedExploration) -> Iterator[Issue]:
    if exploration.file.model is None:
        yield _input_invalid(exploration.file.path)
    for number, loaded in exploration.rounds:
        if _unread_round(number, loaded):
            yield _input_invalid(loaded.path)


def _input_invalid(path: str) -> Issue:
    message = (
        f"{path} breaks its contract, isn't named round-NN.toml, says another round than its name or holds an id "
        "twice, so what its exploration names isn't checked"
    )
    return issue(UNKNOWN, "references.input_invalid", path, message, subject=path)


def _names(project: LoadedProject) -> _Names:
    decisions: dict[str, str] | None = {}
    for loaded in project.decisions:
        document = loaded.document
        if document is None or "decisions" in project.unlisted:
            decisions = None
            break
        identifier = document.get("id")
        if isinstance(identifier, str):
            decisions[identifier] = read_status(document, loaded.body or "")[0]
    model = project.requirements.model
    return _Names(decisions, None if model is None else frozenset(model.root))


def _round_issues(place: _Place) -> Iterator[Issue]:
    this, previous = place.this, place.rounds[place.index - 1] if place.index else None
    if previous is not None and this.model.date < previous.model.date:
        message = f"{this.path} is dated {this.model.date}, before round {previous.model.round}'s {previous.model.date}"
        yield issue(
            FAIL, "exploration.date_order", this.path, message, pointer=pointer("date"), subject=this.key
        )
    yield from _decision_issues(place)
    yield from _requirement_issues(place)
    for index, concept in enumerate(this.model.concepts):
        yield from _concept_issues(place, index, concept)
        yield from _fate_issues(place, index, concept)


def _decision_issues(place: _Place) -> Iterator[Issue]:
    this, decisions = place.this, place.names.decisions
    decision = this.model.decision
    if decision is None:
        return
    if decisions is None:
        message = (
            f"{this.path} names {decision}, and a decision file wasn't read, so whether it exists isn't known"
        )
        yield issue(UNKNOWN, "exploration.decision_missing", this.path, message, subject=this.key)
    elif decision not in decisions:
        message = f"{this.path} says it fed {decision}, which no file of decisions/ holds"
        yield issue(
            FAIL,
            "exploration.decision_missing",
            this.path,
            message,
            pointer=pointer("decision"),
            subject=this.key,
        )


def _requirement_issues(place: _Place) -> Iterator[Issue]:
    this, requirements = place.this, place.names.requirements
    for index, criterion in enumerate(this.model.criteria or ()):
        if criterion.requirement is None or (
            requirements is not None and criterion.requirement in requirements
        ):
            continue
        at = pointer("criteria", index, "requirement")
        if requirements is None:
            message = f"{this.path} names {criterion.requirement}, and requirements.toml wasn't read"
            yield issue(
                UNKNOWN, "exploration.requirement_missing", this.path, message, pointer=at, subject=this.key
            )
        else:
            message = f"criterion {criterion.id} of {this.path} names {criterion.requirement}, which requirements.toml doesn't hold"
            yield issue(
                FAIL, "exploration.requirement_missing", this.path, message, pointer=at, subject=this.key
            )


def _concept_issues(place: _Place, index: int, concept: ProjectRoundConcept) -> Iterator[Issue]:
    """What a concept names: its scores' criteria, the concepts it grows out of, and its sketch."""
    this = place.this
    criteria = {criterion.id for criterion in this.model.criteria or ()}
    for criterion in concept.scores or {}:
        if criterion not in criteria:
            message = f"{this.path} scores concept {concept.id} for {criterion}, which isn't a criterion of the round"
            at = pointer("concepts", index, "scores", criterion)
            yield issue(FAIL, "exploration.score_criterion", this.path, message, pointer=at, subject=this.key)
    known = place.earlier | (this.ids - {concept.id})
    for source in concept.from_ or ():
        if source not in known:
            message = f"concept {concept.id} of {this.path} grows from {source}, which no concept of this or an earlier round is"
            at = pointer("concepts", index, "from")
            yield issue(FAIL, "exploration.from_missing", this.path, message, pointer=at, subject=this.key)
    why = None if concept.sketch is None else place.sketches.get(concept.sketch)
    if why is not None:
        message = f"the sketch {concept.sketch} of concept {concept.id} in {this.path} {_SKETCH_WHY[why]}"
        yield _sketch_issue(why, this, message, pointer("concepts", index, "sketch"))


_SKETCH_WHY = {
    SKETCH_MISSING: "isn't in the exploration's folder, or can't be read",
    SKETCH_OUTSIDE: "is a link, or lies below one, so it may lead outside the exploration's folder",
    SKETCH_TYPE: "isn't a PNG, JPEG or WebP image by its bytes",
    SKETCH_TOO_LARGE: "is past the limit of 2 MiB for one sketch",
}


def _sketch_issue(found: str, this: _Round, message: str, at: str) -> Issue:
    """The ``fail`` of a sketch, each code written where it is emitted, as the code registry reads them."""
    if found == SKETCH_OUTSIDE:
        return issue(FAIL, SKETCH_OUTSIDE, this.path, message, pointer=at, subject=this.key)
    if found == SKETCH_TYPE:
        return issue(FAIL, SKETCH_TYPE, this.path, message, pointer=at, subject=this.key)
    if found == SKETCH_TOO_LARGE:
        return issue(FAIL, SKETCH_TOO_LARGE, this.path, message, pointer=at, subject=this.key)
    return issue(FAIL, SKETCH_MISSING, this.path, message, pointer=at, subject=this.key)


def _fate_issues(place: _Place, index: int, concept: ProjectRoundConcept) -> Iterator[Issue]:
    """What a concept's status needs: a merge target, the next round for a carry, a later round closing an open
    concept, and a decision for a chosen one."""
    this, after = place.this, place.next
    at, status = pointer("concepts", index, "status"), concept.status
    if status is ProjectConceptStatus.merged and concept.into not in this.ids | (
        after.ids if after else frozenset()
    ):
        message = f"concept {concept.id} of {this.path} merged into {concept.into}, which no concept of this round or the next numbered one is"
        yield issue(
            FAIL,
            "exploration.merge_target",
            this.path,
            message,
            pointer=pointer("concepts", index, "into"),
            subject=this.key,
        )
    if status is ProjectConceptStatus.carried and not _carried(concept.id, after):
        message = f"concept {concept.id} of {this.path} is carried, and the next numbered round holds no concept {concept.id} nor one from it"
        yield issue(WARN, "exploration.carry_missing", this.path, message, pointer=at, subject=this.key)
    if status is ProjectConceptStatus.open and place.later:
        message = f"concept {concept.id} of {this.path} is still open, though a later round exists"
        yield issue(WARN, "exploration.round_open", this.path, message, pointer=at, subject=this.key)
    if status is ProjectConceptStatus.chosen:
        yield from _chosen_issues(place, at, concept)


def _carried(concept: str, after: _Round | None) -> bool:
    if after is None:
        return False
    return concept in after.ids or any(concept in (each.from_ or ()) for each in after.model.concepts)


def _chosen_issues(place: _Place, at: str, concept: ProjectRoundConcept) -> Iterator[Issue]:
    this, decisions = place.this, place.names.decisions
    decision = this.model.decision
    if decision is None:
        message = (
            f"concept {concept.id} of {this.path} is chosen, and the round names no decision that chose it"
        )
        yield issue(
            FAIL, "exploration.chosen_without_decision", this.path, message, pointer=at, subject=this.key
        )
        return
    status = None if decisions is None else decisions.get(decision)
    if status is not None and status != _ACCEPTED:
        message = (
            f"concept {concept.id} of {this.path} is chosen, and {decision} reads as {status}, not accepted with the "
            "user's approval, so it reads as recommended"
        )
        yield issue(WARN, "exploration.choice_unapproved", this.path, message, pointer=at, subject=this.key)
