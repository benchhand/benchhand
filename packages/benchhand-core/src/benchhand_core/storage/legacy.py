# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Read the prototype record root `hw/` where it lies (spec 003, FR-002, FR-005, FR-063, research R13).

`legacy_tree` reads `hw/` only when the layout names it, that is with `legacy_record`, the value of the
`record-migration` flag the edge decided. With the flag off it gives None and reads nothing under `hw/`. Every
read resolves its path with `inside` under the resolved `hw/` and reads regular files only, with
`read_regular` or `sha256_regular`. A link whose target stays inside `hw/` is followed (ADR-0026). A path that
resolves outside `hw/`, a malformed path, and anything but a regular file or a folder are refused with
`LegacyPathRefusedError`, which carries the `storage.path_refused` finding. Nothing here writes under `hw/`.

Paths are project-relative, `hw/...`, as the evidence reader names them.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.storage.inside import (
    NotRegularFileError,
    PathOutsideRootError,
    inside,
    read_regular,
    sha256_regular,
)
from benchhand_core.storage.layout import ProjectLayout

type EntryKind = Literal["file", "folder"]

PATH_REFUSED = "storage.path_refused"  # spec 003, FR-063

_LEGACY = "hw"
_SUBJECT = "project storage path"
_PROJECT_PATH = (
    "https://benchhand.github.io/benchhand/contracts/common/finding.schema.json#/$defs/ProjectPath"
)
_BAD_PATH = "is not a relative POSIX path with no empty, '.', '..' or absolute part, no backslash and no NUL"
_OUTSIDE = "resolves outside hw/"
_HW_OUTSIDE = "resolves outside the project"
_NOT_REGULAR = "is not a regular file or folder"


def _refusal(why: str, rel: str | None) -> Finding:
    """The `storage.path_refused` finding for `rel`, which it names only when `rel` is a valid project path."""
    fields: dict[str, object] = {
        "code": PATH_REFUSED,
        "severity": Severity.error,
        "subject": _SUBJECT,
        "message": f"A storage path {why}, so it wasn't used.",
    }
    if rel is not None and not violations(_PROJECT_PATH, rel):
        fields["path"] = rel
    return Finding.model_validate(fields)


class LegacyPathRefusedError(OSError):
    """A path under `hw/` that is refused: it resolves outside `hw/`, is malformed, or is neither a regular file
    nor a folder."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def _well_formed(inner: str) -> bool:
    """Whether `inner` is a relative POSIX path with no empty, `.` or `..` part, no backslash and no NUL (FR-063),
    so it is never normalised into another path."""
    if not inner or inner.startswith("/") or "\0" in inner or "\\" in inner:
        return False
    return all(part not in ("", ".", "..") for part in inner.split("/"))


class LegacyTree:
    """The folder `hw/` at `root`, resolved, or an absent one (`root` None), from which every read finds nothing.
    `unopened` keeps why a `hw/` that exists could not be opened, for a caller that must not read it as absent."""

    def __init__(
        self, root: Path | None, refused: Finding | None = None, unopened: OSError | None = None
    ) -> None:
        self._root = root
        self._refused = refused  # `hw/` itself was refused: every read raises it
        self.unopened = unopened

    def _path(self, rel: str) -> Path:
        """`rel`, a path under `hw/` or `hw` itself, resolved inside `hw/`; a path elsewhere is a programming
        error."""
        top, _, inner = rel.partition("/")
        if top != _LEGACY:
            raise ValueError(f"{rel} does not lie under hw/")
        if self._refused is not None:
            raise LegacyPathRefusedError(self._refused)
        if self._root is None:
            raise FileNotFoundError("the project has no hw/ folder")
        if not inner:
            return self._root
        if not _well_formed(inner):
            raise LegacyPathRefusedError(_refusal(_BAD_PATH, None))
        try:
            return inside(self._root, inner)
        except PathOutsideRootError:
            raise LegacyPathRefusedError(_refusal(_OUTSIDE, rel)) from None

    def read(self, rel: str, cap: int) -> bytes:
        """The bytes of the regular file `rel`, at most `cap` of them; past it, `FileOverCapError`."""
        try:
            return read_regular(self._path(rel), cap)
        except (NotRegularFileError, NotADirectoryError):
            raise LegacyPathRefusedError(_refusal(_NOT_REGULAR, rel)) from None

    def sha256(self, rel: str) -> str:
        """The sha256 of the regular file `rel`, streamed."""
        try:
            return sha256_regular(self._path(rel))
        except (NotRegularFileError, NotADirectoryError):
            raise LegacyPathRefusedError(_refusal(_NOT_REGULAR, rel)) from None

    def kind(self, rel: str) -> EntryKind | None:
        """Whether `rel` is a regular file or a folder, None when it is absent."""
        try:
            mode = os.stat(self._path(rel)).st_mode
        except FileNotFoundError:
            return None
        except NotADirectoryError:  # a file stands where a folder on the path should be
            raise LegacyPathRefusedError(_refusal(_NOT_REGULAR, rel)) from None
        if stat.S_ISDIR(mode):
            return "folder"
        if stat.S_ISREG(mode):
            return "file"
        raise LegacyPathRefusedError(_refusal(_NOT_REGULAR, rel))

    def names(self, rel: str) -> list[str]:
        """The entry names of the folder `rel`, in name order; `FileNotFoundError` when it is absent."""
        try:
            return sorted(os.listdir(self._path(rel)))
        except NotADirectoryError:  # `rel`, or a folder above it, is a file
            raise LegacyPathRefusedError(_refusal(_NOT_REGULAR, rel)) from None


@contextmanager
def legacy_tree(layout: ProjectLayout) -> Iterator[LegacyTree | None]:
    """The prototype record `hw/` of `layout`, for the block; None with `legacy_record` off, and then nothing
    under `hw/` is read. A project with no `hw/`, or whose `hw/` can't be opened, reads as empty; the tree's
    `unopened` tells the second apart. A `hw/` that resolves outside the project, or isn't a folder, is
    refused on every read."""
    if layout.legacy_root is None:
        yield None
        return
    try:
        root = inside(layout.root, _LEGACY)
    except PathOutsideRootError:
        yield LegacyTree(None, refused=_refusal(_HW_OUTSIDE, _LEGACY))
        return
    except OSError as failure:
        yield LegacyTree(None, unopened=failure)
        return
    try:
        os.close(os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC))
    except FileNotFoundError:
        yield LegacyTree(None)
        return
    except NotADirectoryError:
        yield LegacyTree(None, refused=_refusal(_NOT_REGULAR, _LEGACY))
        return
    except OSError as failure:
        yield LegacyTree(None, unopened=failure)
        return
    yield LegacyTree(root)
