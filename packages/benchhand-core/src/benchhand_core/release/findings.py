# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The findings check of ``release.prepare`` (bead bhn-q0dy6): every reviewer finding a version's decisions record
has one disposition, and the user accepted the decision that holds it.

The critique records each reviewer finding's id in a decision's ``findings``, and the reconcile each finding's
disposition in a decision's ``dispositions`` (``project/decision`` 0.4.0). The check reads the decisions of the
version's tree, the ones the release ships, each with its status as a reader takes it
(:func:`~benchhand_core.project.decisions.read_status`): an approval that is missing or stale reads as ``proposed``,
and an approval's digest covers the decision's ``dispositions``, so it is bound to each one it holds. A decision that
reads ``rejected``, or that a decision reading ``accepted`` names in ``supersedes``, records nothing: a proposed
supersession removes nothing.

- A finding is answered only by a disposition, ``resolved``, ``declined`` or ``accepted_risk``, whose own decision
  reads ``accepted``: the user's words are in its ``[approval]``. A proposed disposition answers nothing, and no
  other decision's acceptance stands in for it.
- Two dispositions of one finding that differ, in any decisions that record, leave it open, whichever of them the
  user accepted: the user's answer is ambiguous until one is superseded or removed.

:func:`open_findings` gives ``release.findings_open`` listing each finding that isn't answered, or None. A decision
file that doesn't load and holds ``findings`` or ``dispositions`` is listed too, since what it records can't be
read; one that holds neither is none of this check's business. The approval records the user's attestation as
``record.approve_decision`` takes it; it is not a security control (ADR-0026 decision 1)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import pygit2
from benchhand_contracts import Finding

from benchhand_core.project.committed import read_blob
from benchhand_core.project.decisions import read_status
from benchhand_core.project.load import DECISIONS_DIR, parse_decision
from benchhand_core.project.read import Refused, decode
from benchhand_core.record.finding import error

__all__ = ["FINDINGS_OPEN", "LISTED_MAX", "open_findings"]

FINDINGS_OPEN = "release.findings_open"
LISTED_MAX = 20
"""The most open findings the refusal names; it counts the rest."""
_ACCEPTED = "accepted"
_SAID = {"resolved": "resolved", "declined": "declined", "accepted_risk": "accepted as a risk"}
_RECORDED_KEYS = ("findings", "dispositions")


@dataclass(frozen=True)
class _Decision:
    identifier: str
    status: str
    supersedes: tuple[str, ...]
    findings: tuple[str, ...]
    dispositions: tuple[Mapping[str, Any], ...]


@dataclass
class _Read:
    decisions: list[_Decision] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)


def _names(tree: pygit2.Tree) -> Iterator[str]:
    try:
        folder = tree[DECISIONS_DIR]
    except (KeyError, ValueError):
        return
    if isinstance(folder, pygit2.Tree):
        yield from sorted(
            str(entry.name)
            for entry in folder
            if str(entry.name).startswith("DR-") and str(entry.name).endswith(".md")
        )


def _read(tree: pygit2.Tree) -> _Read:
    read = _Read()
    for name in _names(tree):
        path = f"{DECISIONS_DIR}/{name}"
        data = read_blob(tree, path)
        text = None if isinstance(data, Refused) else decode(path, data)
        if not isinstance(text, str):
            continue  # no front matter to read a list from; the save checks name the file
        loaded = parse_decision(path, text)
        document = loaded.document or {}
        if loaded.model is None:
            if any(key in document for key in _RECORDED_KEYS):
                read.unreadable.append(path)
            continue
        model = loaded.model
        status, _ = read_status(document, loaded.body or "")
        read.decisions.append(
            _Decision(
                model.id,
                status,
                tuple(model.supersedes or ()),
                tuple(model.findings or ()),
                tuple(each.model_dump(mode="json", exclude_none=True) for each in model.dispositions or ()),
            )
        )
    return read


def _recording(decisions: Sequence[_Decision]) -> dict[str, _Decision]:
    """The decisions that record, by id: not rejected, and named in no ``supersedes`` of an accepted one."""
    standing = [each for each in decisions if each.status != "rejected"]
    superseded = {old for each in standing if each.status == _ACCEPTED for old in each.supersedes}
    return {each.identifier: each for each in standing if each.identifier not in superseded}


def _held(given: Sequence[tuple[_Decision, str]]) -> str:
    return ", ".join(f"{_SAID[kind]} in {own.identifier}" for own, kind in given)


def _problem(finding: str, where: str, given: Sequence[tuple[_Decision, str]]) -> str | None:
    """What keeps ``finding`` open with the dispositions ``given``, or None when the user accepted its one answer."""
    if not given:
        return f"{finding}{where} has no disposition"
    if len({kind for _, kind in given}) > 1:
        return f"{finding}{where} has dispositions that differ: {_held(given)}"
    if any(own.status == _ACCEPTED for own, _ in given):
        return None
    return f"{finding}{where} is {_held(given)}, which the user hasn't accepted"


def _problems(recording: Mapping[str, _Decision]) -> list[str]:
    recorded: dict[str, str] = {}
    answers: dict[str, list[tuple[_Decision, str]]] = defaultdict(list)
    for decision in sorted(recording.values(), key=lambda each: each.identifier):
        for finding in decision.findings:
            recorded.setdefault(finding, decision.identifier)
        for disposition in decision.dispositions:
            answers[str(disposition["finding"])].append((decision, str(disposition["disposition"])))
    problems: list[str] = []
    for finding in sorted(recorded.keys() | answers.keys()):
        where = f" ({recorded[finding]})" if finding in recorded else ""
        if (problem := _problem(finding, where, answers.get(finding, []))) is not None:
            problems.append(problem)
    return problems


def open_findings(tree: pygit2.Tree, version: str) -> Finding | None:
    """``release.findings_open`` for the decisions of the version ``version``'s ``tree``, or None."""
    read = _read(tree)
    problems = [f"{path} doesn't load, so its findings can't be checked" for path in read.unreadable]
    problems += _problems(_recording(read.decisions))
    if not problems:
        return None
    shown = "; ".join(problems[:LISTED_MAX])
    rest = len(problems) - LISTED_MAX
    more = f"; and {rest:,} more" if rest > 0 else ""
    message = (
        f"{version}: {len(problems):,} reviewer finding{'' if len(problems) == 1 else 's'} of its decisions "
        f"{'is' if len(problems) == 1 else 'are'} open: {shown}{more}"
    )
    action = (
        "release.approve refuses this version until then. Record one disposition for each finding with record.write_decision (dispositions: resolved, declined or "
        "accepted_risk), and supersede a decision whose disposition differs. Show the user each decision that "
        "holds one with record.read, ask them, and record their answer with record.approve_decision, then save "
        "and build the version again"
    )
    return error(FINDINGS_OPEN, DECISIONS_DIR, message[:4000], subject=version, action=action)
