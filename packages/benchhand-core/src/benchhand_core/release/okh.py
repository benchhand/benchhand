# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release's ``okh.toml``: a partial Open Know-How export, derived from the release manifest and the version's
``[project]`` table (design-v8.8 §M6.6; bead bhn-bn3w.9.19, M6.6b).

The file is **not** an OKH-LOSH manifest a recipient can submit. The upstream schema requires ``name``, ``repo``,
``license``, ``licensor`` and ``function`` (OpenKnowHow ``src/schema/okh.schema.json``, OKH 2.4), and a Benchhand
release record holds ``repo``, ``license`` and ``function`` nowhere: the ``[project]`` table has no such field, and a
live git remote or a guessed licence isn't a source. So the file says so itself, in a top comment and a
``[benchhand]`` table that names the required fields it lacks and the ``manifest.json`` it derives from; and
``version.verify`` checks it as an integrity check (the issued bytes are the ones the approval derives), never as a
conformance check against OKH.

:func:`okh_bytes` gives the file's exact bytes from two things only: the verified ``manifest.json`` of the release
(its version, the approval's date and the entries it lists) and the ``[project]`` table of the version's
``benchhand.toml``, whose bytes the version's manifest holds by sha256. ``release.approve`` stores the bytes beside
``manifest.json`` in the pending commit, ``release.compose`` copies them into the zip, and ``version.verify`` derives
them again from the zip's own ``manifest.json`` and the version's tree. So a later day's compose, and a clock, change
nothing: ``release_date`` is the approval's date.

A field that is unknown, or a value the contract refuses, is left out and never given a placeholder (spec 005,
FR-024), and no identity is invented: ``name`` is the title, else the project folder's name, else absent, and
``organization`` is never written, since OKH means the licensor's or contributors' organisation by it and the project
record names neither (a ``maker`` makes the product, which isn't the same)."""

from __future__ import annotations

import re
import textwrap
import tomllib
from typing import Any

import pygit2
import tomlkit
from benchhand_contracts.models.config.benchhand_schema import ProjectSettings
from benchhand_contracts.models.store.release_manifest_schema import ReleaseManifest
from pydantic import ValidationError

from benchhand_core.freecad.document_input import project_name
from benchhand_core.project.committed import read_blob
from benchhand_core.project.identity import Identity, Known, read_identity
from benchhand_core.project.read import Refused

__all__ = ["OKH_FILE", "OKH_VERSION", "okh_bytes", "project_settings"]

OKH_FILE = "okh.toml"
OKH_VERSION = "2.4"
MANIFEST_FILE = "manifest.json"
_CONFIG = "benchhand.toml"
_ABSENT = "record.missing"
_TEXT = re.compile(r"[^\x00-\x1f\x7f]{1,400}")
_README = "index.html"
_BOM = "bom.csv"
_REQUIRED = ("name", "repo", "license", "licensor", "function")
"""The fields OKH 2.4's schema requires besides ``okhv``, in the order the file lists the missing ones."""
_NOTICE = (
    "A partial Benchhand export, not a complete OKH-LOSH manifest: it holds only the fields a Benchhand release "
    "record knows, so it can't be submitted as it stands. [benchhand].missing lists the fields OKH requires that "
    "this file lacks. version.verify checks that these bytes are the ones the approved release derives; that is an "
    "integrity check, not a conformance check against OKH."
)


def project_settings(tree: pygit2.Tree) -> ProjectSettings | None:
    """The ``[project]`` table of the ``benchhand.toml`` in ``tree``, the version's tree of its project folder; None
    when the file, or the table, isn't there. Raises ``ValueError`` for a file that is a link or a folder, is empty or
    past the project TOML limit, isn't TOML, or has a table the contract refuses, since a save wrote none of those."""
    data = read_blob(tree, _CONFIG)
    if isinstance(data, Refused):
        if data.finding.code == _ABSENT:
            return None
        raise ValueError(data.finding.message)
    try:
        table = tomllib.loads(data.decode("utf-8")).get("project")
        return None if table is None else ProjectSettings.model_validate(table)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, ValidationError) as unreadable:
        raise ValueError(f"the [project] table of {_CONFIG} can't be read: {unreadable}") from None


def _text(value: str | None) -> str | None:
    """``value`` when the okh contract takes it as one line of text, else None."""
    return value if value is not None and _TEXT.fullmatch(value) else None


def _known(field: Any) -> str | None:
    return _text(field.value) if isinstance(field, Known) else None


def _document(manifest: ReleaseManifest, identity: Identity) -> dict[str, Any]:
    """The known fields of the okh contract's top level."""
    listed = {entry.path for entry in manifest.entries}
    found: dict[str, Any] = {
        "okhv": OKH_VERSION,
        "name": _known(identity.title) or _text(project_name(manifest.manifest.project)),
        "version": manifest.version,
        "release_date": manifest.approval.at[:10],
        "licensor": _known(identity.licensor),
        "readme": _README if _README in listed else None,
        "bom": _BOM if _BOM in listed else None,
    }
    return {key: value for key, value in found.items() if value is not None}


def okh_bytes(manifest: ReleaseManifest, settings: ProjectSettings | None) -> bytes:
    """The ``okh.toml`` bytes of the release ``manifest`` and the version's ``[project]`` table ``settings`` (None
    without one): a comment that says the file is partial, each known field of the module's document, one
    ``key = "value"`` line each, in the contract's order, and the ``[benchhand]`` table that names what it lacks."""
    found = _document(manifest, read_identity(settings))
    document = tomlkit.document()
    for line in textwrap.wrap(_NOTICE, 100):
        document.add(tomlkit.comment(line))
    document.add(tomlkit.nl())
    for key, value in found.items():
        document.add(key, value)
    partial = tomlkit.table()
    partial.add("partial", True)
    partial.add("source", MANIFEST_FILE)
    partial.add("missing", [field for field in _REQUIRED if field not in found])
    document.add("benchhand", partial)
    return tomlkit.dumps(document).encode("utf-8")
