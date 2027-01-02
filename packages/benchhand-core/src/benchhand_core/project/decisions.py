# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Decision files on the v8 layout: their names, their bytes, the digest an approval binds and the status a reader
takes from them (design-v8.7 §§1, 2, 5 Decisions; O18; bead bhn-gp6tx.13) [INV-1, C-13].

- **Names.** A decision is ``decisions/DR-nnn-<slug>.md``. Its number is the one its file name carries; the next one
  is one past the highest that any name in ``decisions/`` carries, from DR-001 to DR-999.
- **Bytes.** TOML front matter between ``+++`` lines, in the fixed key order of :data:`KEYS`, then the Markdown
  body as given. :func:`render` writes what :func:`~benchhand_core.project.load.parse_decision` reads back.
- **The digest** (:func:`decision_digest`) is the sha256 of the RFC 8785 bytes of the decision's entity, as
  derivation builds it (:func:`~benchhand_core.project.entity_documents.envelope`), without ``status`` and
  ``approval``: it covers the title, date, ``supersedes``, ``affects``, ``findings``, ``dispositions``, ``review``
  and body the user read.
- **The status a reader takes** (:func:`read_status`). An ``accepted`` or ``rejected`` decision counts only when
  its front matter keeps its contract, ``[approval]`` included, and that approval names the file's digest and
  status; otherwise it reads as ``proposed``, with ``decision.approval_missing`` (no approval, or one its contract
  refuses, such as one without ``by`` or with the channel ``auto``) or ``decision.approval_stale``. Any other value
  of ``status``, a hand-typed list included, reads as ``proposed`` too. A hand edit can't make a decision accepted.
- **The folder** is listed through a descriptor opened with no link followed (:func:`decision_names`): a
  ``decisions/`` that is a link or not a folder raises
  :class:`~benchhand_core.project.slots.PathOutsideError`, so no write numbers or reads a decision outside the
  project."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomlkit
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.project.decision_schema import ProjectDecisionStatus
from benchhand_contracts.models.store.result_schema import DecisionReply

from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.project.entity_documents import envelope
from benchhand_core.project.load import DECISION, DECISIONS_DIR, parse_decision
from benchhand_core.project.read import decode
from benchhand_core.project.slots import contained
from benchhand_core.record.finding import error, warning

__all__ = [
    "APPROVAL_MISSING",
    "APPROVAL_STALE",
    "APPROVED",
    "ID_CHANGED",
    "KEYS",
    "MAX_NUMBER",
    "PROPOSED",
    "Current",
    "decision_digest",
    "decision_file",
    "decision_id",
    "decision_names",
    "named",
    "next_number",
    "parsed",
    "read_status",
    "render",
    "reply_of",
    "slug_of_name",
    "status_finding",
]

APPROVAL_MISSING = "decision.approval_missing"
APPROVAL_STALE = "decision.approval_stale"
ID_CHANGED = "decision.id_changed"
PROPOSED = "proposed"
APPROVED = frozenset({"accepted", "rejected"})
MAX_NUMBER = 999
KEYS = (
    "id",
    "title",
    "status",
    "date",
    "supersedes",
    "affects",
    "findings",
    "dispositions",
    "review",
    "approval",
)
"""The front matter's keys in the order a write puts them; ``approval`` is a table, so it comes last."""

_NUMBERED = re.compile(r"\ADR-(?P<number>[0-9]{3})(?![0-9])")
_FILE = re.compile(r"\ADR-[0-9]{3}-(?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*)\.md\Z")
_UNCOUNTED = frozenset({"status", "approval"})


def decision_id(number: int) -> str:
    """``DR-nnn`` for ``number``."""
    return f"DR-{number:03d}"


def decision_file(identifier: str, slug: str) -> str:
    """The project path of the decision ``identifier`` named by ``slug``."""
    return f"{DECISIONS_DIR}/{identifier}-{slug}.md"


def slug_of_name(name: str) -> str | None:
    """The slug of a decision file's name ``DR-nnn-<slug>.md``, or None for a name of another shape."""
    found = _FILE.match(name)
    return None if found is None else found["slug"]


def decision_names(folder: Path) -> list[str]:
    """The name of each entry of the project's ``decisions/`` folder, sorted; none when it is missing. The folder
    is opened with no link followed: ``PathOutsideError`` when it is a link or not a folder."""
    with contained(folder, (DECISIONS_DIR,), DECISIONS_DIR) as fd:
        return [] if fd is None else sorted(os.listdir(fd))


def named(names: list[str], identifier: str) -> list[str]:
    """The names that carry the number of ``identifier``, under any slug."""
    return [
        name
        for name in names
        if (found := _NUMBERED.match(name)) and decision_id(int(found[1])) == identifier
    ]


def next_number(names: list[str]) -> int:
    """One past the highest DR number any of ``names`` carries, 1 for none; it can be past :data:`MAX_NUMBER`."""
    numbers = [int(found["number"]) for name in names if (found := _NUMBERED.match(name))]
    return max(numbers, default=0) + 1


def render(document: Mapping[str, Any], body: str) -> bytes:
    """The bytes of a decision file: ``document`` as TOML front matter in :data:`KEYS` order, then ``body``."""
    ordered = {key: document[key] for key in KEYS if key in document}
    return f"+++\n{tomlkit.dumps(ordered)}+++\n{body}".encode()


def decision_digest(document: Mapping[str, Any], body: str) -> str:
    """The digest of a decision's content that an approval binds: its entity without ``status`` and ``approval``."""
    entity = envelope("decision", document["id"], dict(document), body=body)
    return canonical_sha256({key: value for key, value in entity.items() if key not in _UNCOUNTED})


def read_status(document: Mapping[str, Any], body: str) -> tuple[str, str | None]:
    """The status a reader takes from a decision, and the code that says why an ``accepted`` or ``rejected`` file
    reads as ``proposed``: it has no ``[approval]``, or its front matter breaks its contract, approval included
    (``decision.approval_missing``), or its approval names another status or digest (``decision.approval_stale``).
    A status that is no string, or none of the three, reads as ``proposed`` with no code: the schema check reports
    it. ``document`` may be any front matter a file holds, valid or not."""
    status = document.get("status")
    if not isinstance(status, str) or status not in APPROVED:
        return PROPOSED, None
    approval = document.get("approval")
    if not isinstance(approval, Mapping) or violations(DECISION.schema_id, dict(document)):
        return PROPOSED, APPROVAL_MISSING
    if approval.get("status") != status or approval.get("decision_sha256") != decision_digest(document, body):
        return PROPOSED, APPROVAL_STALE
    return status, None


def status_finding(path: str, document: Mapping[str, Any], body: str) -> Finding | None:
    """The warning of a decision whose file says ``accepted`` or ``rejected`` and that reads as ``proposed``."""
    _, code = read_status(document, body)
    if code is None:
        return None
    identifier = document.get("id")
    subject = identifier if isinstance(identifier, str) else None
    again = "so it reads as proposed; the user approves it again through record.approve_decision"
    if code == APPROVAL_MISSING:
        message = (
            f"{path} says {document.get('status')} but has no [approval] of the user's that its contract accepts, "
            f"{again}"
        )
        return warning("decision.approval_missing", path, message, subject=subject)
    message = (
        f"{path} says {document.get('status')} but was edited after the user's approval, or its status differs "
        f"from the approved one, {again}"
    )
    return warning("decision.approval_stale", path, message, subject=subject)


@dataclass(frozen=True)
class Current:
    """A decision as one file's bytes hold it: its path, slug, bytes, front matter and body."""

    path: str
    slug: str
    data: bytes
    document: dict[str, Any]
    body: str


def parsed(path: str, slug: str, data: bytes, identifier: str) -> Current | Finding:
    """The decision ``identifier`` that ``data``, the bytes of ``path``, hold: the loader's refusal of bytes that
    break the decision contract, and ``decision.id_changed`` for front matter naming another id."""
    text = decode(path, data)
    if isinstance(text, Finding):
        return text
    loaded = parse_decision(path, text)
    if loaded.model is None or loaded.document is None:
        return loaded.findings[0]
    if loaded.document.get("id") != identifier:
        message = f"{path}'s front matter names another id than {identifier}; a decision's id never changes"
        return error(ID_CHANGED, path, message, pointer="/id")
    return Current(path, slug, data, loaded.document, loaded.body or "")


def reply_of(current: Current, *, created: bool, rewritten: Sequence[str] = ()) -> DecisionReply:
    """The reply of a write that left ``current`` at its path: its status as a reader takes it
    (:func:`read_status`), so a reply never says ``accepted`` for an approval that doesn't bind the file."""
    document = current.document
    return DecisionReply(
        decision=document["id"],
        path=current.path,
        title=document["title"],
        status=ProjectDecisionStatus(read_status(document, current.body)[0]),
        created=created,
        rewritten=sorted(rewritten),
        sha256=hashlib.sha256(current.data).hexdigest(),
        decision_sha256=decision_digest(document, current.body),
    )
