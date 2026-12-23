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
  ``approval``: it covers the title, date, ``supersedes``, ``affects`` and body the user read.
- **The status a reader takes** (:func:`read_status`). An ``accepted`` or ``rejected`` decision counts only with an
  ``[approval]`` that names the file's digest and status; otherwise it reads as ``proposed``, with
  ``decision.approval_missing`` or ``decision.approval_stale``. A hand edit can't make a decision accepted."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import tomlkit
from benchhand_contracts import Finding

from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.project.entity_documents import envelope
from benchhand_core.project.load import DECISIONS_DIR
from benchhand_core.record.finding import warning

__all__ = [
    "APPROVAL_MISSING",
    "APPROVAL_STALE",
    "APPROVED",
    "KEYS",
    "MAX_NUMBER",
    "PROPOSED",
    "decision_digest",
    "decision_file",
    "decision_id",
    "decision_names",
    "named",
    "next_number",
    "read_status",
    "render",
    "slug_of_name",
    "status_finding",
]

APPROVAL_MISSING = "decision.approval_missing"
APPROVAL_STALE = "decision.approval_stale"
PROPOSED = "proposed"
APPROVED = frozenset({"accepted", "rejected"})
MAX_NUMBER = 999
KEYS = ("id", "title", "status", "date", "supersedes", "affects", "approval")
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
    """The name of each entry of the project's ``decisions/`` folder, sorted; none when it is missing."""
    try:
        return sorted(os.listdir(folder / DECISIONS_DIR))
    except (FileNotFoundError, NotADirectoryError):
        return []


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
    """The status a reader takes from a decision, and the code that says why it differs from the file's: an
    ``accepted`` or ``rejected`` status with no ``[approval]``, or one that names another status or digest, reads as
    ``proposed``."""
    status = document.get("status")
    if status not in APPROVED:
        return str(status), None
    approval = document.get("approval")
    if not isinstance(approval, Mapping):
        return PROPOSED, APPROVAL_MISSING
    if approval.get("status") != status or approval.get("decision_sha256") != decision_digest(document, body):
        return PROPOSED, APPROVAL_STALE
    return str(status), None


def status_finding(path: str, document: Mapping[str, Any], body: str) -> Finding | None:
    """The warning of a decision whose file says ``accepted`` or ``rejected`` and that reads as ``proposed``."""
    _, code = read_status(document, body)
    if code is None:
        return None
    identifier = document.get("id")
    subject = identifier if isinstance(identifier, str) else None
    again = "so it reads as proposed; the user approves it again through record.approve_decision"
    if code == APPROVAL_MISSING:
        message = f"{path} says {document.get('status')} but has no [approval] of the user's, {again}"
        return warning("decision.approval_missing", path, message, subject=subject)
    message = (
        f"{path} says {document.get('status')} but was edited after the user's approval, or its status differs "
        f"from the approved one, {again}"
    )
    return warning("decision.approval_stale", path, message, subject=subject)
