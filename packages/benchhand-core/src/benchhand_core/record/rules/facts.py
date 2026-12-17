# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The checks a part's facts need that the schema cannot state, on every fact of every part (ported from
prototype #333's `test_existing_dimensions_are_checked_like_any_fact`).

A fact is a mapping whose `status` is known, unknown or not_applicable. This rule finds each one anywhere in a
part.yaml, so a new fact field is checked with no change here, and gives three findings, each an error:

- `intent.number`: a known fact's quantity is an interval whose lower bound is above its upper (the reader
  already refuses a number that isn't finite, as `record.schema`);
- `intent.reference`: a known fact's `assumption`, or an unknown fact's `question`, is not declared in
  requirements.yaml;
- `intent.source_artifact`: a known fact's source names an `artifact` that is missing or isn't a readable file,
  resolves outside the record, or whose bytes differ from the source's `sha256`.

A finding names the part by its part number and the fact by its JSON Pointer; it never quotes record text
(FR-040). When requirements.yaml doesn't read, the references can't resolve: the check reports itself skipped and
leaves requirements.yaml's own findings to say why.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, TypeGuard

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, info, pointer
from benchhand_core.record.model import Part, Requirements, as_json
from benchhand_core.storage.inside import PathOutsideRootError, inside, sha256_regular

NUMBER = "intent.number"
REFERENCE = "intent.reference"
SOURCE_ARTIFACT = "intent.source_artifact"
CHECK_SKIPPED = "record.check_skipped"

_STATUSES = frozenset({"known", "unknown", "not_applicable"})

Trail = tuple[str | int, ...]
Declared = tuple[frozenset[str], frozenset[str]]
"""(the assumption ids, the open-question ids) that requirements.yaml declares."""


def _facts(node: Any, where: Trail = ()) -> Iterator[tuple[Trail, dict[str, Any]]]:
    """Each fact under `node` with its path, outermost first; a fact's own value is never searched."""
    pending: list[tuple[Trail, Any]] = [(where, node)]
    while pending:
        here, current = pending.pop()
        if isinstance(current, dict) and current.get("status") in _STATUSES:
            yield here, current
        elif isinstance(current, dict):
            pending.extend(((*here, key), child) for key, child in reversed(list(current.items())))
        elif isinstance(current, list):
            pending.extend(((*here, index), child) for index, child in reversed(list(enumerate(current))))


def _number(value: Any) -> TypeGuard[float]:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _quantity_problem(value: Any) -> str | None:
    """What is wrong with a quantity, or None. A value that isn't an interval of numbers is the schema's to judge."""
    if not isinstance(value, dict):
        return None
    lower, upper = value.get("lower"), value.get("upper")
    if _number(lower) and _number(upper) and lower > upper:
        return "is an interval whose lower bound is above its upper"
    return None


def _declared(requirements: Requirements) -> Declared:
    document = as_json(requirements)
    assumptions = frozenset(item["id"] for item in document.get("assumptions") or [])
    questions = frozenset(item["id"] for item in document.get("open_questions") or [])
    return assumptions, questions


class _Artifacts:
    """Whether each cited artifact is in the record with the bytes its source names; each file is hashed once."""

    def __init__(self, base: Path) -> None:
        self._base = base
        self._digests: dict[str, str | None] = {}

    def problem(self, artifact: str, sha256: Any) -> str | None:
        if artifact not in self._digests:
            self._digests[artifact] = self._digest(artifact)
        digest = self._digests[artifact]
        if digest is None:
            return "is missing, isn't a readable file or resolves outside the record"
        return None if digest == sha256 else "has bytes that differ from the source's sha256"

    def _digest(self, artifact: str) -> str | None:
        try:
            return sha256_regular(inside(self._base, artifact))
        except (PathOutsideRootError, OSError, ValueError):  # ValueError: a NUL in the path
            return None


def _number_findings(pn: str, where: Trail, fact: dict[str, Any]) -> list[Finding]:
    problem = _quantity_problem(fact.get("value"))
    if problem is None:
        return []
    message = f"{pn}: a fact's quantity {problem}"
    return [error(NUMBER, documents.part(pn).path, message, pointer=pointer(*where, "value"), subject=pn)]


def _reference_findings(pn: str, where: Trail, fact: dict[str, Any], declared: Declared) -> list[Finding]:
    assumptions, questions = declared
    field, known = ("assumption", assumptions) if fact["status"] == "known" else ("question", questions)
    cited = fact.get(field)
    if cited is None or cited in known:
        return []
    message = f"{pn}: a fact's {field} isn't declared in {documents.REQUIREMENTS.path}"
    return [error(REFERENCE, documents.part(pn).path, message, pointer=pointer(*where, field), subject=pn)]


def _artifact_findings(pn: str, where: Trail, fact: dict[str, Any], artifacts: _Artifacts) -> list[Finding]:
    findings: list[Finding] = []
    sources = fact.get("sources") if fact["status"] == "known" else None
    for index, source in enumerate(sources if isinstance(sources, list) else []):
        artifact = source.get("artifact") if isinstance(source, dict) else None
        if not isinstance(artifact, str):
            continue
        problem = artifacts.problem(artifact, source.get("sha256"))
        if problem is not None:
            message = f"{pn}: the artifact of a fact's source {problem}"
            at = pointer(*where, "sources", index, "artifact")
            findings.append(error(SOURCE_ARTIFACT, documents.part(pn).path, message, pointer=at, subject=pn))
    return findings


def _part_findings(
    pn: str, part: Part, declared: Declared | None, artifacts: _Artifacts
) -> tuple[list[Finding], bool]:
    """The findings on one part's facts, and whether a reference was left unresolved for want of requirements."""
    findings: list[Finding] = []
    unresolved = False
    for where, fact in _facts(as_json(part)):
        findings.extend(_number_findings(pn, where, fact))
        findings.extend(_artifact_findings(pn, where, fact, artifacts))
        if declared is not None:
            findings.extend(_reference_findings(pn, where, fact, declared))
        elif fact.get("assumption") is not None or fact.get("question") is not None:
            unresolved = True
    return findings, unresolved


def check(base: Path, parts: dict[str, Part], requirements: Requirements | None) -> list[Finding]:
    """The findings on every fact of `parts`; `base` is the record folder the artifacts are relative to (design/,
    or hw/ for a prototype record), and `requirements` is None when requirements.yaml doesn't read."""
    declared = None if requirements is None else _declared(requirements)
    artifacts = _Artifacts(base)
    findings: list[Finding] = []
    skipped = False
    for pn, part in sorted(parts.items()):
        found, unresolved = _part_findings(pn, part, declared, artifacts)
        findings.extend(found)
        skipped = skipped or unresolved
    if skipped:
        message = f"fact reference check skipped: {documents.REQUIREMENTS.path} doesn't read, so no reference resolves"
        findings.append(info(CHECK_SKIPPED, documents.REQUIREMENTS.path, message))
    return findings
