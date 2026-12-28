# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release's ``okh.toml``: its Open Know-How metadata, derived from the release manifest and the version's
``[project]`` table (design-v8.8 §M6.6; bead bhn-bn3w.9.19, M6.6b).

:func:`okh_bytes` gives the file's exact bytes from two things only: the verified ``manifest.json`` of the release
(its version, the approval's date and the entries it lists) and the ``[project]`` table of the version's
``benchhand.toml``, whose bytes the version's manifest holds by sha256. ``release.approve`` stores the bytes beside
``manifest.json`` in the pending commit, ``release.compose`` copies them into the zip, and ``version.verify`` derives
them again from the zip's own ``manifest.json`` and the version's tree. So a later day's compose, and a clock, change
nothing: ``release_date`` is the approval's date.

The file holds the fields of :class:`~benchhand_contracts.models.store.okh_schema.OkhManifest` that the two sources
know. A field that is unknown, a blank ``maker`` among them, or a value the contract refuses, is left out and never
given a placeholder (spec 005, FR-024). ``name`` always has a value: the title, else the project folder's name, else
``project``, as the zip is named."""

from __future__ import annotations

import re
import tomllib
from typing import Any

import pygit2
import tomlkit
from benchhand_contracts.models.config.benchhand_schema import ProjectSettings
from benchhand_contracts.models.store.release_manifest_schema import ReleaseManifest
from pydantic import ValidationError

from benchhand_core.freecad.document_input import project_name
from benchhand_core.project.identity import Identity, Known, read_identity

__all__ = ["OKH_FILE", "OKH_VERSION", "okh_bytes", "project_settings"]

OKH_FILE = "okh.toml"
OKH_VERSION = "2.4"
_CONFIG = "benchhand.toml"
_UNNAMED = "project"
_TEXT = re.compile(r"[^\x00-\x1f\x7f]{1,400}")
_README = "index.html"
_BOM = "bom.csv"


def project_settings(tree: pygit2.Tree) -> ProjectSettings | None:
    """The ``[project]`` table of the ``benchhand.toml`` in ``tree``, the version's tree of its project folder; None
    when the file, or the table, isn't there. Raises ``ValueError`` for a file that isn't TOML, or a table the
    contract refuses, since a save wrote neither."""
    try:
        entry = tree[_CONFIG]
    except KeyError:
        return None
    if not isinstance(entry, pygit2.Blob):
        raise ValueError(f"{_CONFIG} isn't a file in the version's tree")
    try:
        table = tomllib.loads(entry.data.decode("utf-8")).get("project")
        return None if table is None else ProjectSettings.model_validate(table)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError, ValidationError) as unreadable:
        raise ValueError(f"the [project] table of {_CONFIG} can't be read: {unreadable}") from None


def _text(value: str | None) -> str | None:
    """``value`` when the okh contract takes it as one line of text, else None."""
    return value if value is not None and _TEXT.fullmatch(value) else None


def _known(field: Any) -> str | None:
    return _text(field.value) if isinstance(field, Known) else None


def _document(manifest: ReleaseManifest, identity: Identity) -> dict[str, Any]:
    listed = {entry.path for entry in manifest.entries}
    found: dict[str, Any] = {
        "okhv": OKH_VERSION,
        "name": _known(identity.title) or _text(project_name(manifest.manifest.project)) or _UNNAMED,
        "version": manifest.version,
        "release_date": manifest.approval.at[:10],
        "licensor": _known(identity.licensor),
        "organization": _known(identity.maker),
        "readme": _README if _README in listed else None,
        "bom": _BOM if _BOM in listed else None,
    }
    return {key: value for key, value in found.items() if value is not None}


def okh_bytes(manifest: ReleaseManifest, settings: ProjectSettings | None) -> bytes:
    """The ``okh.toml`` bytes of the release ``manifest`` and the version's ``[project]`` table ``settings`` (None
    without one): each known field of the module's document, one ``key = "value"`` line each, in the contract's
    order."""
    document = _document(manifest, read_identity(settings))
    return tomlkit.dumps(document).encode("utf-8")
