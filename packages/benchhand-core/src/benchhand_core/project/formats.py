# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The format dispatch rule of the records benchhand acts on during Open or a replay (design-v8.7 §3; bead
bhn-gp6tx.1) [C-40].

Every such record (``plan.json``, ``intent.json``, ``save.json``, slot and check records, ``approval.json``,
``entry.json`` and a pin) names its format and version in one field, such as ``"format": "benchhand.intent/1"``.
Its reader goes through :func:`dispatch` before it reads anything else of the record: a format this binary has a
reader for is read by that reader, and any other, a missing or malformed one included, is ``store.format_unknown``,
naming the record and the version it declares. The refusal comes before the reader runs, so no file, ref or lock
changes. A newer binary keeps a reader for every v1 format."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

__all__ = ["FORMAT_FIELD", "FORMAT_UNKNOWN", "dispatch"]

FORMAT_UNKNOWN = "store.format_unknown"
FORMAT_FIELD = "format"


def dispatch[Read](
    record: str,
    document: object,
    readers: Mapping[str, Callable[[Mapping[str, Any]], Read]],
    *,
    field: str = FORMAT_FIELD,
) -> Read | Finding:
    """Read ``document``, the parsed record named ``record``, with the reader of the format it declares in
    ``field``, and return what that reader returns. ``readers`` maps each format this binary reads, such as
    ``benchhand.intent/1``, to its reader. A document that isn't an object, declares no format, or declares one
    with no reader gives ``store.format_unknown``, and no reader runs."""
    declared = document.get(field) if isinstance(document, Mapping) else None
    reader = readers.get(declared) if isinstance(declared, str) else None
    if reader is None or not isinstance(document, Mapping):
        return _unknown(record, declared)
    return reader(document)


def _unknown(record: str, declared: object) -> Finding:
    version = repr(declared) if declared is not None else "none"
    message = (
        f"{record} declares the format {version}, which this version of benchhand doesn't read, so nothing was "
        "changed; open it with the benchhand that wrote it, or a newer one"
    )
    return Finding(code=FORMAT_UNKNOWN, severity=Severity.error, subject=record, message=message)
