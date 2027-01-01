# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.list`` tool body (bead bhn-gwdn1, from bhn-ph5oq F7): the files of the open project's record, each
with the sha256 of its bytes, so a host that has only MCP tools learns what ``record.read`` can read.

The record is what a ``version.save`` of the project would capture now, and the list takes it from the save's own
walk (:func:`~benchhand_core.project.capture.source_inventory`), never a walk of its own: the source rules of the
live ``benchhand.toml``, of ``<W>/head``'s and of the commit ``HEAD`` names
(:func:`~benchhand_core.project.version_diff.save_history`), the repository's ignore rules over the glob matches, a
named path kept whatever they say, each sketch a round names, the ``.gitignore`` a named save writes, and no
``.git/``, ``.benchhand/``, ``exports/``, nested repository or junk. The walk and every read go through one
descriptor of the project folder with no link followed, as the save's do. Nothing is written, no blob is staged and
no lock is taken.

A file is listed with the sha256 of its bytes, so no text decoding of ``record.read`` applies: the digest is what
``record.edit`` takes as ``start`` for a file it edits, and what changes when any file does. A binary asset is listed
but not read. A source file the list can't digest (a link, which a save keeps as its target, a file that isn't a
regular file or a folder where the record keeps a file, both of which a save refuses, one past the save's limit for
it, one the system won't read, one below a link) and a folder the
walk can't list are left out, each named by a warning, which names a file name the contract's paths can't hold (a
backslash) by its ``subject``. The call lists at most :data:`MOST_FILES` files, the first in
path order, looks at no more than :data:`MOST_ENTRIES` folder entries and :data:`MOST_PLANS` entries of
``.benchhand/tmp/`` (it asks for one entry past the bound and no more, both times it checks for a write a kill left,
before the walk and after it) and reads no more than :data:`MOST_BYTES`
bytes; ``record.list_capped`` names each bound it reached. The payload's ``inventory_complete`` is true only when no
file or folder was left out, no bound was reached and no write is unfinished in the worktree, before the walk or
after it (``record.write_pending``, or ``write.interrupted`` for a write plan): a kill, or a write that still runs,
can hold a source file aside. Its ``complete`` keeps its meaning, that ``files`` holds every file of the record, so
it is true only for a page that is the whole listing (no ``cursor``, no ``next_cursor``, no file left out of it) of a
complete inventory. The list reads those records only, and settles none. Each file of the page is reported through
the call's ``ToolReport``, so the stamp names the bytes the digests describe (spec 011, FR-051).

A long listing comes in pages (bead bhn-1xgs0). Every call takes the whole walk, whose files are in path order, so the
order is the same on every page; ``cursor`` is the path of the last file of the page before, and a page starts at the
first file whose path is after it, so a file added or removed between pages never moves another into a gap or a
repeat. ``limit`` counts the files of a page; ``total`` is the files of the inventory, which holds at most
:data:`MOST_FILES`, and ``next_cursor`` the exclusive scan boundary, the path of the last entry the page scanned,
absent at the end: a file the page left out at the stamp (``record.path_refused``) is counted by ``total`` and may be
that boundary. On the MCP surface a page whose envelope wouldn't fit the reply's room (``CallState.reply``) is cut to
its most files that do, with the warning ``record.list_paged`` and a ``record.list`` next action at ``next_cursor``,
so no list reaches the chain's cut as a stand-in. The stamp holds one input for each file it names, and is part of
that room, so only the files a page holds are reported. The page is sized as it is sent: with its warnings, which
are bounded (:data:`MOST_WARNINGS` and a share of the room), and with the files the stamp leaves out. A page that
can't fit even one file is an error with no page and no cursor, never a continuation for a reply nobody can read."""

from __future__ import annotations

import copy
from bisect import bisect_right
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pydantic
from benchhand_contracts import ContractRefusal, Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.record.list_schema import RecordListedFile, RecordListInput, RecordListPayload

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.store import serialise_whole
from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.middleware import CallState, Envelope, InputOutsideRoots, Surface, ToolBody, stampable
from benchhand_core.middleware.step import ReplyBound, ToolReport
from benchhand_core.project.capture import (
    InventoryBounds,
    LeftOut,
    SourceInventory,
    Widened,
    source_inventory,
)
from benchhand_core.project.onepath import TooManyEntries, pending_paths
from benchhand_core.project.open import Opened, handle_site, inspect_project
from benchhand_core.project.pending_save import read_pending
from benchhand_core.project.plan import interrupted
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.read import too_large_message
from benchhand_core.project.version_diff import save_history
from benchhand_core.project.version_tree import GITIGNORE
from benchhand_core.record.finding import Severity, error, warning

__all__ = [
    "LIST_CAPPED",
    "MOST_BYTES",
    "MOST_ENTRIES",
    "MOST_FILES",
    "MOST_PLANS",
    "MOST_WARNINGS",
    "TOOL",
    "record_list_body",
]

TOOL = "record.list"
LIST_CAPPED = "record.list_capped"
MOST_FILES: Final = 2000
"""The most files the call lists, which its contract's ``files`` holds: the first in path order."""
MOST_BYTES: Final = 1024 * 1024 * 1024
"""The most bytes the call reads to digest the files, all of them together."""
MOST_ENTRIES: Final = 100_000
"""The most folder entries the walk looks at, so a folder of a million files is never walked to its end."""
MOST_PLANS: Final = 10_000
"""The most entries the call looks at in ``.benchhand/tmp/`` for a write a kill left."""
MOST_WARNINGS: Final = 50
"""The most warnings of one reply, those of the inventory and of the files the stamp left out together; the rest are
counted by one ``record.list_capped``."""
_WARNING_SHARE: Final = 4
"""The reply's room divided by this is the most bytes its warnings take on the MCP surface."""
_PAGED = "record.list_paged"
_UNFIT = "record.list_unfit"
_NOT_LISTED = "record.path_refused"
_UNREADABLE = "record.unreadable"
_NO_PROJECT = "the call names no project, so there is no record to list"
_PENDING = "record.write_pending"
_PENDING_SAVE = (
    "a named save of this worktree hasn't finished: a kill left its record, <W>/pending-save, or it still runs, and "
    "it may hold a source file such as .gitignore aside or have written only some of its files, so the files listed "
    "may not be the record's; the next open or mutator of the project finishes it"
)
_PAGED_MESSAGE = (
    "is past the result bound, so this page holds files {first} to {last} of {total}; call record.list with "
    "cursor {cursor} to read on, and join the files"
)
_UNFIT_MESSAGE = (
    "the warnings and the cursor of the page leave no room in the result bound for even one file, so no page is "
    "returned and there is no cursor; settle what the warnings name, then call again"
)
_PAGED_ACTION = "Call record.list with cursor set to next_cursor until it is absent, and join the files."
_NEXT_REASON = "the next page of the listing"
_EDITS_UNREAD = (
    "the one-path writes a kill may have left in .benchhand/tmp/ can't be read, so the files listed may not be the "
    "record's"
)


def _site(root: Path) -> PlanSite | Finding:
    """The site of the project open in ``root``, as its repository names it now."""
    opened = inspect_project(root)
    return handle_site(opened) if isinstance(opened, Opened) else opened.finding


def _about(code: str, path: str, message: str) -> Finding:
    """The warning ``code`` about ``path``; about its ``subject`` alone when the contract's project path can't hold
    the name, such as a POSIX file name with a backslash, which the walk still finds."""
    try:
        return warning(code, path, message)
    except ContractRefusal:
        return Finding(code=code, severity=Severity.warning, subject=path, message=message)


def _left_out(path: str, reason: str) -> Finding:
    return _about(_NOT_LISTED, path, f"{path} {reason}, so it isn't listed")


def _unreadable(path: str, what: str, reason: str) -> Finding:
    return _about(_UNREADABLE, path, f"{path} can't be read: {reason or 'refused'}, so {what} isn't listed")


def _named(left: LeftOut) -> Finding:
    """The warning that names the source path or folder ``left``, which the list leaves out."""
    if left.why == "too_large":
        return _about("record.too_large", left.path, too_large_message(left.path, left.cap))
    if left.why == "unreadable":
        return _unreadable(left.path, "it", left.detail)
    if left.why == "unreadable_folder":
        return _unreadable(left.path, "none of its files", left.detail)
    if left.why == "linked_folder":
        return _left_out(left.path, f"lies below {left.detail}, which is a link")
    if left.why == "link":
        return _left_out(left.path, "is a link, which a save keeps as its target")
    if left.detail:
        return _left_out(left.path, f"is {left.detail}, where the record keeps a file")
    return _left_out(left.path, "isn't a regular file")


def _listed(path: str, digest: str) -> RecordListedFile | Finding:
    """The entry of ``path``, or the warning when the contract or the provenance stamp can't name the path."""
    try:
        entry = RecordListedFile(path=path, sha256=digest)
    except pydantic.ValidationError:
        return _left_out(path, "has a name the record's paths can't hold")
    if not stampable(None, path):
        return _left_out(path, "has a name the provenance stamp can't hold")
    return entry


def _reported(report: ToolReport, entry: RecordListedFile) -> Finding | None:
    """Report the read of ``entry`` to the stamp's ``report``; the warning that leaves it out when it can't be."""
    try:
        report.pre_read_input(None, entry.path, sha256=entry.sha256)
    except FileNotFoundError:
        return _left_out(entry.path, "was removed after it was read")
    except InputOutsideRoots:
        return _left_out(entry.path, "lies outside the project folder")
    return None


def _entries(digests: Mapping[str, str]) -> tuple[list[RecordListedFile], list[Finding]]:
    """The entries of ``digests`` in path order, and the warnings of those the contract or the stamp can't name."""
    files: list[RecordListedFile] = []
    findings: list[Finding] = []
    for path, digest in sorted(digests.items()):
        entry = _listed(path, digest)
        if isinstance(entry, Finding):
            findings.append(entry)
        else:
            files.append(entry)
    return files, findings


def _capped(message: str) -> Finding:
    return warning(LIST_CAPPED, ".", message)


def _bounds(found: SourceInventory) -> list[Finding]:
    """The ``record.list_capped`` warnings for each bound the call reached."""
    findings: list[Finding] = []
    if found.over:
        findings.append(
            _capped(f"the record holds more than {MOST_FILES:,} files; {found.over:,} more were left out")
        )
    if found.entries_stopped:
        findings.append(
            _capped(f"the walk stopped after {MOST_ENTRIES:,} folder entries, so more files may be left out")
        )
    if found.bytes_stopped:
        findings.append(
            _capped(f"the files read passed {MOST_BYTES:,} bytes together, so later files are left out")
        )
    return findings


def _error(finding: Finding) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _unfinished(site: PlanSite) -> list[Finding]:
    """A warning for each kind of write that hasn't finished in the site's worktree, each read by the module that
    writes its record and none settled: a write plan's ``<W>/intent`` (``write.interrupted``), a named save's
    ``<W>/pending-save``, and the ``plan.json`` of a one-path write, such as a ``record.edit`` or a decision write,
    in ``.benchhand/tmp/write-*/``. Each may hold a source file aside, or have written some of its files, whether a
    kill left it or it still runs, so the walk may not see the record. A record that can't be read counts too."""
    findings: list[Finding] = []
    planned = interrupted(site)
    if planned is not None:
        findings.append(planned)
    saving = read_pending(site)
    if isinstance(saving, Finding):
        findings.append(saving)
    elif saving is not None:
        findings.append(warning(_PENDING, ".", _PENDING_SAVE))
    try:
        edits = len(pending_paths(site.folder, most=MOST_PLANS))
    except TooManyEntries as many:
        findings.append(_capped(f"{_EDITS_UNREAD}: .benchhand/tmp/ holds {many}"))
    except OSError as failed:
        findings.append(warning(_PENDING, ".", f"{_EDITS_UNREAD}: {failed.strerror or 'refused'}"))
    else:
        if edits:
            findings.append(warning(_PENDING, ".", _pending_edits(edits)))
    return [finding.model_copy(update={"severity": Severity.warning}) for finding in findings]


def _pending_edits(count: int) -> str:
    writes = (
        "a one-path write of this folder, such as a record.edit, hasn't"
        if count == 1
        else f"{count} one-path writes of this folder, such as a record.edit, haven't"
    )
    return (
        f"{writes} finished: a kill left the plan in .benchhand/tmp/, or the write still runs, and a file may be in "
        "a recovery slot, so the files listed may not be the record's; the next open of the project finishes each "
        "or puts the file back"
    )


def _distinct(findings: list[Finding]) -> list[Finding]:
    """``findings`` without a repeat of an earlier one's code and message, in order."""
    seen: set[tuple[str, str]] = set()
    kept: list[Finding] = []
    for finding in findings:
        if (finding.code, finding.message) not in seen:
            seen.add((finding.code, finding.message))
            kept.append(finding)
    return kept


def _bounded(findings: list[Finding], budget: int | None) -> list[Finding]:
    """The first of ``findings`` that are at most :data:`MOST_WARNINGS` and, when ``budget`` is set, take at most that
    many bytes, and one ``record.list_capped`` that counts the rest. Each finding of the inventory or of a file the
    stamp left out marks the listing as not whole, so what the reply leaves out loses no such signal."""
    kept: list[Finding] = []
    used = 0
    for finding in findings:
        used += len(finding.model_dump_json())
        if len(kept) == MOST_WARNINGS or (budget is not None and used > budget):
            break
        kept.append(finding)
    if len(kept) < len(findings):
        kept.append(
            _capped(f"{len(findings) - len(kept):,} more warnings of this listing are left out of the reply")
        )
    return kept


@dataclass(frozen=True)
class _Listing:
    """The whole listing of one call: every entry in path order, the warnings of the call and whether its inventory
    holds every file a save would capture."""

    entries: list[RecordListedFile]
    findings: list[Finding]
    inventory_complete: bool
    budget: int | None = None
    """The most bytes of the reply's warnings; None when the reply is not bound."""

    def envelope(
        self,
        report: ToolReport,
        first: int,
        end: int,
        *,
        paged: bool = False,
        boundary: str | None = None,
    ) -> Envelope:
        """The envelope of the entries from ``first`` to ``end``: each is reported to ``report``, and one it can't
        hold is named by a warning and left out of ``files``, though ``total`` counts it and ``next_cursor`` may be
        its path. ``paged`` adds the warning and next action of a page the bound cut; ``boundary`` stands in for the
        path of the cursor, so the page's least size can be measured."""
        total = len(self.entries)
        files: list[RecordListedFile] = []
        left_out: list[Finding] = []
        for entry in self.entries[first:end]:
            refused = _reported(report, entry)
            if refused is None:
                files.append(entry)
            else:
                left_out.append(refused)
        last = self.entries[end - 1].path if end > first else None
        cursor = last if end < total else None
        if cursor is not None and boundary is not None:
            cursor = boundary
        findings = _bounded([*self.findings, *left_out], self.budget)
        actions: list[EnvelopeNextAction] = []
        if paged and cursor is not None:
            message = _PAGED_MESSAGE.format(first=first + 1, last=end, total=total, cursor=cursor)
            findings.append(warning(_PAGED, ".", message, action=_PAGED_ACTION))
            actions.append(
                EnvelopeNextAction(
                    tool=TOOL, arguments={"cursor": cursor}, reason=_NEXT_REASON, needs_user=False
                )
            )
        payload = RecordListPayload(
            files=files,
            total=total,
            next_cursor=cursor,
            complete=self.inventory_complete and first == 0 and end == total and not left_out,
            inventory_complete=self.inventory_complete,
        )
        return build(
            ResultParts(
                status=EnvelopeStatus.ok,
                payload=payload.model_dump(mode="json", exclude_none=True),
                findings=findings,
                next_actions=actions,
            )
        )


@contextmanager
def _trial(call: CallState) -> Iterator[ToolReport]:
    """Run with a copy of the call's report, which the body may report to, so the room the reply leaves is measured
    with the inputs the page would add."""
    real = call.report
    trial: ToolReport = copy.deepcopy(real)
    call.report = trial
    try:
        yield trial
    finally:
        call.report = real


@dataclass(frozen=True)
class _Fitting:
    """The cut of the pages of one listing that start at entry ``first``, to the room ``reply`` leaves."""

    call: CallState
    listing: _Listing
    reply: ReplyBound
    first: int

    def fits(self, end: int, *, paged: bool, boundary: str | None = None) -> bool:
        """Whether the page from ``first`` to ``end``, stamped, fits the reply's room."""
        with _trial(self.call) as report:
            page = self.listing.envelope(report, self.first, end, paged=paged, boundary=boundary)
            return len(serialise_whole(page)) <= self.reply.room()

    def end(self, wanted: int) -> tuple[int, bool] | None:
        """The end of the page of at most ``wanted``: ``wanted`` when its envelope fits, else the largest end whose
        page does, and whether the bound cut it; None when not even one file fits.

        The size of a page isn't assumed to grow with its end, because a page's cursor is the path of its last file,
        and a longer path can make a smaller page cost more. What does grow with it is the page with a cursor of one
        character: it holds each file before and each warning, and none of the cursor's own bytes. So no end past the
        last that fits with that stand-in can fit with its own cursor, and the search for the largest end that does
        starts there and goes down, one end at a time."""
        if self.fits(wanted, paged=False):
            return wanted, False
        low, high, ceiling = self.first + 1, wanted - 1, None
        while low <= high:
            middle = (low + high) // 2
            if self.fits(middle, paged=True, boundary="a"):
                ceiling, low = middle, middle + 1
            else:
                high = middle - 1
        if ceiling is None:
            return None
        for end in range(ceiling, self.first, -1):
            if self.fits(end, paged=True):
                return end, True
        return None


def _page(call: CallState, listing: _Listing, cursor: str | None, limit: int | None) -> Envelope:
    """The page the cursor and limit name, cut to the reply's room on the MCP surface, its files reported."""
    paths = [entry.path for entry in listing.entries]
    first = 0 if cursor is None else bisect_right(paths, cursor)
    end = min(len(paths), first + (MOST_FILES if limit is None else limit))
    paged = False
    reply = call.reply
    if reply is not None and call.context.surface is Surface.mcp and end > first:
        fitted = _Fitting(call, listing, reply, first).end(end)
        if fitted is None:
            return _error(error(_UNFIT, ".", _UNFIT_MESSAGE))
        end, paged = fitted
    return listing.envelope(call.report, first, end, paged=paged)


def _list(call: CallState, site: PlanSite, arguments: RecordListInput) -> Envelope:
    unsettled = _unfinished(site)
    bounds = InventoryBounds(files=MOST_FILES, bytes=MOST_BYTES, entries=MOST_ENTRIES)
    widened = Widened((GITIGNORE,), save_history(site))
    found = source_inventory(site.store.repo, site.folder, site.project_path, widened, bounds)
    if isinstance(found, Finding):
        return _error(found)
    entries, unnamed = _entries(found.files)
    unsettled = _distinct([*unsettled, *_unfinished(site)])  # and a write that began during the walk
    findings = [*(_named(left) for left in found.left_out), *unnamed, *_bounds(found), *unsettled]
    complete = found.complete and not unnamed and not unsettled
    reply = call.reply
    bound = reply is not None and call.context.surface is Surface.mcp
    budget = reply.budget // _WARNING_SHARE if bound and reply is not None else None
    return _page(call, _Listing(entries, findings, complete, budget), arguments.cursor, arguments.limit)


def record_list_body() -> ToolBody:
    """The body of ``record.list``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, RecordListInput):
            raise TypeError("record.list runs only on its validated arguments")
        root = call.context.project_root
        if root is None:
            return _error(error(NO_PROJECT, ".", _NO_PROJECT))
        site = _site(root)
        return _error(site) if isinstance(site, Finding) else _list(call, site, arguments)

    return body
