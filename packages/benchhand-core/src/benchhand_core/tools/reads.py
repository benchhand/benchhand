# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The input report of spec 007's tools (FR-045; spec 011, FR-051, FR-065): every file a body read, told to the
call's ``ToolReport`` so the chain stamps it.

``reporting`` watches the reads while a library call runs, then reports each file with the sha256 of the bytes that
were read, as ``record.read`` does: a project file the bounded readers of ``storage.inside`` read, by its
project-relative path, and a packaged file, the loaded flow and the shipped service-class table, under the
``package`` root by its path below it, as its loader told it before parsing (``storage.observed.note_packaged``).
No file is opened for the stamp's sake. A file that lies outside its root is refused by the report and kept as its
refusal, so the call is left unstamped; a file removed after its read leaves the call unstamped too."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from benchhand_core.middleware import CallState, InputOutsideRoots, NamedRoot
from benchhand_core.storage.observed import Observer, observing, observing_packaged

__all__ = ["reporting"]

_GONE = "an input file was removed after it was read"

_Seen = dict[Path, set[str]]


def _collector(seen: _Seen) -> Observer:
    def observe(path: Path, sha256: str) -> None:
        seen.setdefault(Path(os.path.abspath(path)), set()).add(sha256)

    return observe


@contextmanager
def reporting(call: CallState) -> Iterator[None]:
    """Report each file the block read, once the block ends, even when it raises: a path with each distinct sha256
    the block read, in path order, the project's files first."""
    project: _Seen = {}
    packaged: _Seen = {}
    try:
        with observing(_collector(project)), observing_packaged(_collector(packaged)):
            yield
    finally:
        root = call.context.project_root
        if root is not None:
            _report_all(call, None, root.resolve(), project)
        package = call.context.package_root
        _report_all(call, NamedRoot.package, None if package is None else package.resolve(), packaged)


def _report_all(call: CallState, named: NamedRoot | None, base: Path | None, seen: _Seen) -> None:
    """Report each of `seen` under `named` by its path below `base`; one outside `base`, or with no `base`, by its
    path as it is, which the report refuses."""
    for path in sorted(seen):
        real = path.resolve() if named is not None else path
        shown = real.relative_to(base).as_posix() if base and real.is_relative_to(base) else real.as_posix()
        for sha256 in sorted(seen[path]):
            _report(call, named, shown, sha256)


def _report(call: CallState, root: NamedRoot | None, path: str, sha256: str) -> None:
    try:
        call.report.pre_read_input(root, path, sha256=sha256)
    except InputOutsideRoots:
        return  # kept as the report's refusal
    except FileNotFoundError:
        call.report.unstampable = _GONE
