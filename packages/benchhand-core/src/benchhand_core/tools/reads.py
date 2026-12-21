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

from benchhand_core.middleware import CallState, InputOutsideRoots, NamedRoot, ToolReport, stampable
from benchhand_core.middleware.containment import named_path
from benchhand_core.storage.observed import Observer, also_observing_packaged, observing, observing_packaged

__all__ = ["Reads", "reporting", "reporting_packaged"]

_GONE = "an input file was removed after it was read"

_Seen = dict[Path, set[str]]


def _collector(seen: _Seen) -> Observer:
    def observe(path: Path, sha256: str) -> None:
        seen.setdefault(Path(os.path.abspath(path)), set()).add(sha256)

    return observe


class Reads:
    """The files a block of a body read, kept until the body decides to report them: a project file the bounded
    readers of ``storage.inside`` read, and a packaged file its loader told ``note_packaged``. ``report`` tells the
    call's ``ToolReport`` each one, once."""

    def __init__(self, report: ToolReport) -> None:
        self._report = report
        self._project: _Seen = {}
        self._packaged: _Seen = {}

    @contextmanager
    def watching(self) -> Iterator[None]:
        """Keep each file the calls inside the block read."""
        with observing(_collector(self._project)), observing_packaged(_collector(self._packaged)):
            yield

    def unstampable(self) -> list[str]:
        """The contained name of each project file kept that a provenance stamp can't name (``stampable``), sorted:
        a body that credits what it read refuses such a read rather than give a stamp that leaves it out."""
        root = self._report.context.project_root
        if root is None:
            return []
        top = root.resolve()
        names = {path.relative_to(top).as_posix() for path in self._project if path.is_relative_to(top)}
        return sorted(name for name in names if not stampable(None, name))

    def report(self) -> None:
        """Report each file kept, a path with each distinct sha256 read, in path order, the project's files first.
        A second call reports nothing more."""
        root = self._report.context.project_root
        if root is not None:
            _report_all(self._report, None, root.resolve(), self._project)
        _report_all(self._report, NamedRoot.package, _package_bases(self._report), self._packaged)
        self._project, self._packaged = {}, {}


@contextmanager
def reporting(call: CallState) -> Iterator[None]:
    """Report each file the block read, once the block ends, even when it raises."""
    reads = Reads(call.report)
    try:
        with reads.watching():
            yield
    finally:
        reads.report()


@contextmanager
def reporting_packaged(report: ToolReport) -> Iterator[None]:
    """Report each packaged file the block loads to `report` once the block ends, even when it raises. The observer
    the block finds installed, the call's own, is told of each load too, so the call's report names it as well."""
    packaged: _Seen = {}
    try:
        with also_observing_packaged(_collector(packaged)):
            yield
    finally:
        _report_all(report, NamedRoot.package, _package_bases(report), packaged)


def _package_bases(report: ToolReport) -> tuple[Path, ...]:
    """The folders of the call's ``package`` root, resolved."""
    return tuple(folder.resolve() for folder in report.context.package_roots)


def _report_all(
    report: ToolReport, named: NamedRoot | None, bases: Path | tuple[Path, ...], seen: _Seen
) -> None:
    """Report each of `seen` under `named` by its path below the first of `bases` that holds it; one outside every
    base, or with none, by its path as it is, which the report refuses."""
    folders = (bases,) if isinstance(bases, Path) else bases
    for path in sorted(seen):
        real = path.resolve() if named is not None else path
        shown = next(
            (named_path(named, base, real) for base in folders if real.is_relative_to(base)), real.as_posix()
        )
        for sha256 in sorted(seen[path]):
            _report(report, named, shown, sha256)


def _report(report: ToolReport, root: NamedRoot | None, path: str, sha256: str) -> None:
    try:
        report.pre_read_input(root, path, sha256=sha256)
    except InputOutsideRoots:
        return  # kept as the report's refusal
    except FileNotFoundError:
        report.unstampable = _GONE
