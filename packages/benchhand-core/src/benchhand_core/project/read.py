# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Read one project file as text, under the 4 MiB cap and inside the project folder (design-v8.4 §1, Formats;
ADR-0026 cuts 2 and 8; bead bhn-yxm1r.4).

Every way a read can go wrong gives a finding, never an exception, so a loader's caller can record it and go on:

- ``record.missing``: no file there, or a link that leads nowhere;
- ``record.empty``: the file has no bytes. benchhand never writes one, so it was emptied or never written; a file of
  only blank lines or comments is an empty document, not this;
- ``record.path_refused``: the path resolves outside the project folder through a link, or names a folder or
  another file that isn't a regular one (a FIFO is refused before it is opened, so it can't hang the read);
- ``record.too_large``: the file is past ``TOML_CAP_BYTES``, and no byte of it is read;
- ``record.unreadable``: the operating system refused the read (a permission, a link loop);
- ``save.invalid``: the bytes aren't UTF-8, so the file can't be TOML.

A finding names the file, never what it holds. A link that resolves inside the project folder is followed
(ADR-0026)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from benchhand_contracts import Finding
from benchhand_contracts.models.record.read_schema import RecordReadPayload

from benchhand_core.project.toml import SAVE_INVALID
from benchhand_core.record.finding import error
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
)

TOML_CAP_BYTES: Final = next(
    int(each.le)
    for each in RecordReadPayload.model_fields["total_size"].metadata
    if getattr(each, "le", None) is not None
)
"""The most bytes of one project TOML file or decision, read before anything is parsed (ADR-0026 cut 8). It is the
maximum the contract gives ``record.read``'s ``total_size``, ``offset``, ``length`` and ``next_offset``
(``contracts/record/read.tsp``, ``projectFileBytes``), so the reader can't accept a file whose size the wire can't
carry, and one declared limit moves both."""


@dataclass(frozen=True)
class Refused:
    """A read that gave a finding. ``size`` is, for ``record.too_large``, what the file is: its size before a byte
    of it was read, or the bytes read of a file that grew past the cap. A caller with a smaller budget than the
    cap of one file tells from it whether the file or the budget was past, without reading the file again."""

    finding: Finding
    size: int | None = None


def read_text(root: Path, relative: str, *, cap: int = TOML_CAP_BYTES) -> str | Finding:
    """The text of the project file ``relative`` below ``root``, or the finding that says why it can't be read.
    ``cap`` is the most bytes it reads, ``TOML_CAP_BYTES`` unless a caller holds a smaller budget.

    ``relative`` is a project path as the finding contract defines it: ``/`` separators, no leading ``/`` and no
    backslash."""
    data = read_bytes(root, relative, cap=cap)
    if isinstance(data, Refused):
        return data.finding
    return decode(relative, data)


def read_bytes(root: Path, relative: str, *, cap: int = TOML_CAP_BYTES) -> bytes | Refused:
    """The bytes of the project file ``relative`` below ``root``, not yet decoded, or the refusal. A caller that
    keeps a budget debits the bytes before it decodes them, so a file that isn't UTF-8 counts too."""
    try:
        file = inside(root, relative)
    except PathOutsideRootError:
        return Refused(
            error(
                "record.path_refused",
                relative,
                f"{relative} resolves outside the project folder, so it isn't read",
            )
        )
    except OSError as refusal:
        return _unreadable(relative, refusal)
    return read_resolved(file, relative, cap=cap)


def read_resolved(file: Path, relative: str, *, cap: int = TOML_CAP_BYTES) -> bytes | Refused:
    """The bytes of ``file``, which a caller already resolved below the project folder from ``relative``, or the
    refusal; its findings name ``relative``. A caller that has checked ``file`` reads that same path, so the check
    and the read can't see two targets if a link changes between two resolutions."""
    try:
        data = read_regular(file, cap)
    except FileNotFoundError:
        return Refused(missing_finding(relative))
    except FileOverCapError as refusal:
        return Refused(too_large_finding(relative, cap), refusal.size)
    except NotRegularFileError:
        message = f"{relative} isn't a regular file: a folder or another special file has its name"
        return Refused(error("record.path_refused", relative, message))
    except OSError as refusal:
        return _unreadable(relative, refusal)
    if not data:
        return Refused(empty_finding(relative))
    return data


def _unreadable(relative: str, refusal: OSError) -> Refused:
    """``record.unreadable`` for ``relative``: the operating system refused the read."""
    message = f"{relative} can't be read: {refusal.strerror or 'refused'}"
    return Refused(error("record.unreadable", relative, message))


def missing_finding(relative: str) -> Finding:
    """``record.missing`` for the project file ``relative``: there is no file there."""
    return error("record.missing", relative, f"{relative} doesn't exist")


def empty_finding(relative: str) -> Finding:
    """``record.empty`` for the project file ``relative``: it has no bytes."""
    return error("record.empty", relative, f"{relative} has no content: it was emptied or never written")


def too_large_finding(relative: str, cap: int = TOML_CAP_BYTES) -> Finding:
    """``record.too_large`` for the project file ``relative``: it is past ``cap`` bytes."""
    return error("record.too_large", relative, too_large_message(relative, cap))


def too_large_message(relative: str, cap: int = TOML_CAP_BYTES) -> str:
    """What ``record.too_large`` says of the project file ``relative``."""
    return f"{relative} is past the limit of {cap:,} bytes for a project file"


def decode(relative: str, data: bytes) -> str | Finding:
    """``data`` as UTF-8 text, or a ``save.invalid`` finding at the first byte that isn't UTF-8, by TOML's
    line (LF or CRLF) and the column in bytes."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as refusal:
        before = data[: refusal.start]
        line = before.count(b"\n") + 1
        column = refusal.start - before.rfind(b"\n")
        return error(
            SAVE_INVALID,
            relative,
            f"{relative} isn't UTF-8 text, so it can't be TOML",
            line=line,
            column=column,
        )
