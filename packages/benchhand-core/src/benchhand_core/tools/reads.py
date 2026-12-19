# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The input report of spec 007's tools (FR-045; spec 011, FR-051, FR-065): every file a body read, told to the
call's ``ToolReport`` so the chain stamps it.

``reporting`` watches the bounded reads of ``storage.inside`` while a library call runs, then reports each project
file by its project-relative path with the sha256 of the bytes that were read, as ``record.read`` does. A packaged
file, the loaded flow and the shipped service-class table, is reported by ``report_packaged`` under the ``package``
root. Neither opens a file for the stamp's sake beyond the digest of a packaged file. A file that lies outside its
root is refused by the report and kept as its refusal, so the call is left unstamped; a file removed after its read
leaves the call unstamped too."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from importlib.resources.abc import Traversable
from pathlib import Path

from benchhand_core.middleware import CallState, InputOutsideRoots, NamedRoot
from benchhand_core.storage.observed import observing

__all__ = ["report_packaged", "reporting"]

_GONE = "an input file was removed after it was read"
_NOT_A_FILE = "a packaged input isn't a file of the installed package"


@contextmanager
def reporting(call: CallState) -> Iterator[None]:
    """Report each project file the block read through ``storage.inside``, once the block ends, even when it
    raises: a path with each distinct sha256 the block read, in path order."""
    seen: dict[Path, set[str]] = {}

    def observe(path: Path, sha256: str) -> None:
        seen.setdefault(Path(os.path.abspath(path)), set()).add(sha256)

    try:
        with observing(observe):
            yield
    finally:
        root = call.context.project_root
        if root is not None:
            _report_project(call, root.resolve(), seen)


def _report_project(call: CallState, root: Path, seen: dict[Path, set[str]]) -> None:
    for path in sorted(seen):
        shown = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.as_posix()
        for sha256 in sorted(seen[path]):
            _report(call, None, shown, sha256)


def report_packaged(call: CallState, resources: Iterable[Traversable]) -> None:
    """Report each packaged file in ``resources`` under the ``package`` root, by its path below it, with the sha256
    of its bytes as they stand. One that lies outside the call's package root, or where the call has none, is
    refused by the report."""
    package = call.context.package_root
    base = None if package is None else package.resolve()
    for resource in resources:
        path = Path(str(resource)).resolve()
        try:
            data = path.read_bytes()
        except OSError:
            call.report.unstampable = _NOT_A_FILE
            continue
        shown = path.relative_to(base).as_posix() if base and path.is_relative_to(base) else path.as_posix()
        _report(call, NamedRoot.package, shown, hashlib.sha256(data).hexdigest())


def _report(call: CallState, root: NamedRoot | None, path: str, sha256: str) -> None:
    try:
        call.report.pre_read_input(root, path, sha256=sha256)
    except InputOutsideRoots:
        return  # kept as the report's refusal
    except FileNotFoundError:
        call.report.unstampable = _GONE
