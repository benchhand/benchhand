# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Sealed history read through an in-memory upgrade.

Migrate never rewrites `hw/versions/**` or `hw/checks/**` (docs/contract/record-migration.md), so a migrated
project keeps the packets and snapshots of its built versions at the prototype's record_version. The evidence
reader upgrades what it reads here, after it has checked the seal on the bytes on disk, and never writes the
result back: a digest states the bytes on disk.

A snapshot document is upgraded by migrate's own rules (`rules.rewrite`), run on the document under the
`hw/` path it had in the project it was copied from. A fit's `limits_mm`, which the rules refuse in the project
until a person moves the limits into the fit's note (`migrate.fit_limits_mm`), can't be edited in sealed history, so
the read makes that hand edit itself first: the fit is read with the note `hand_edits.limits_note` gives, the note
the finding's action names (px53.3 G3). A limits_mm that note can't carry is left, and the rule refuses it. A
document the rules refuse raises UpgradeError with the refusing findings, which name each upgrade gap.

A packet differs from its record version 3 form in `record_version` only: no rule names a packet, because a rule
edits a file in the project, so the one change is made here, on the parsed document.
"""

from __future__ import annotations

from typing import Any

import yaml

from benchhand_core.record.documents import LEGACY
from benchhand_core.record.errors import RECORD_VERSION, SOURCE_VERSIONS
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.formats import FormatError, parse_yaml
from benchhand_core.record.migrate.hand_edits import fits, limits_note
from benchhand_core.record.migrate.rules import rewrite

_INTERFACES = "interfaces.yaml"


class UpgradeError(Exception):
    """A sealed document the migrate rules cannot upgrade. `gaps` are the rules' error findings that refused it,
    each at its pointer in the document; none when a rule could not read it."""

    def __init__(self, message: str, gaps: tuple[Finding, ...] = ()) -> None:
        super().__init__(message)
        self.gaps = gaps


def source_version(data: Any) -> int | None:
    """The record_version of a document when it is one the migration converts (the prototype's), else None."""
    found = data.get("record_version") if isinstance(data, dict) else None
    if isinstance(found, bool) or found not in SOURCE_VERSIONS:
        return None
    return found


def snapshot_is_source_form(product_text: str) -> bool:
    """Whether a snapshot's product.yaml says the snapshot was built at a record version the migration converts."""
    try:
        return source_version(parse_yaml(product_text)) is not None
    except FormatError:
        return False


def _folded_fit(fit: dict[str, Any]) -> dict[str, Any] | None:
    """A copy of `fit` with its limits_mm moved into its note, as the hand edit of `migrate.fit_limits_mm` does;
    None when it has no limits_mm the note can carry."""
    note = limits_note(fit) if "limits_mm" in fit else None
    if note is None:
        return None
    return {**{key: value for key, value in fit.items() if key != "limits_mm"}, "note": note}


def _folded_interface(interface: Any) -> dict[str, Any] | None:
    """A copy of `interface` whose `limits` is a copy with each fit `_folded_fit` changes; None when it changes none.
    The parsed mappings are never changed: a YAML alias can make an extension field the same mapping as a fit, and
    the extension keeps what it held."""
    folded = {name: new for name, fit in fits(interface) if (new := _folded_fit(fit)) is not None}
    if not folded:
        return None
    return {**interface, "limits": {**interface["limits"], **folded}}


def fold_fit_limits(text: str) -> str:
    """The text of a sealed interfaces.yaml with each fit's limits_mm moved into its note (`limits_note`); the text
    as it is when no fit has one that the note can carry. Only the fit fields of `limits` are fits (`fits`): an
    extension field is read as the snapshot holds it, even when it aliases a fit, and the record's own check of the
    snapshot decides whether it reads. FormatError when it isn't YAML. Only a read uses it: the result is parsed,
    never written."""
    data = parse_yaml(text)
    interfaces = data.get("interfaces") if isinstance(data, dict) else None
    if not isinstance(interfaces, list):
        return text
    folded = [_folded_interface(entry) if isinstance(entry, dict) else None for entry in interfaces]
    if all(entry is None for entry in folded):
        return text
    rebuilt = [old if new is None else new for old, new in zip(interfaces, folded, strict=True)]
    return yaml.safe_dump({**data, "interfaces": rebuilt}, sort_keys=False, allow_unicode=True, width=1 << 30)


def _hand_edited(relative: str, text: str) -> str:
    if relative != _INTERFACES:
        return text
    try:
        return fold_fit_limits(text)
    except FormatError:
        return text  # the rules report it


def upgrade_snapshot_document(relative: str, text: str) -> str:
    """The text of the snapshot document at `relative` (a path inside the snapshot, such as `product.yaml`),
    upgraded by every migrate rule that names `hw/<relative>`, after the hand edits a sealed document can't be given
    (`fold_fit_limits`). UpgradeError when a rule cannot read it or refuses it."""
    path = f"{LEGACY}/{relative}"
    rewritten = rewrite(path, _hand_edited(relative, text))
    if rewritten.unreadable is not None:
        raise UpgradeError(f"cannot upgrade {relative}: {rewritten.unreadable}")
    gaps = tuple(finding for finding in rewritten.findings if finding.severity == Severity.error)
    if gaps:
        first = gaps[0]
        where = first.pointer or "/"
        raise UpgradeError(f"cannot upgrade {relative} at {where}: {first.code}: {first.message}", gaps)
    return rewritten.text


def upgrade_packet(data: Any) -> Any:
    """A packet at a record version the migration converts, as record version 3: a copy with the new
    record_version. Any other document is returned as it is."""
    if source_version(data) is None:
        return data
    return {**data, "record_version": RECORD_VERSION}
