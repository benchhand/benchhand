# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``version.list`` tool body (design-v8.7 §§3, 4; beads bhn-gp6tx.12, bhn-bpgpx).

It lists the project's saved versions (:func:`~benchhand_core.project.version_list.list_versions`) in semver order,
oldest first, each as ``version/list``'s ``VersionListEntry`` holds it: the facts of its manifest, with the first
line of its message in place of the message and a count of its bump's reasons in place of the reasons, so an entry
stays small. ``serve``'s ``/api/versions`` reads the same listing whole.

A long listing comes in pages, as ``record.list``'s does. Every call reads the whole listing, so the order is the
same on every page; ``cursor`` is the version of the last entry of the page before, and a page starts at the first
version after it in semver order, so a version saved or deleted between pages never moves another into a gap or a
repeat, and a cursor need not name a version still listed. ``limit`` counts the versions of a page; ``total`` is the
versions of the whole listing and ``next_cursor`` the version of the page's last entry, absent at the end. On the MCP
surface a page whose envelope wouldn't fit the reply's room (``CallState.reply``) is cut to its most entries that do,
with the warning ``version.list_paged`` and a ``version.list`` next action at ``next_cursor``, so no listing reaches
the chain's cut as a stand-in (the rc.11 walkthrough's 33 KB of six versions)."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import Any, Final

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.version.list_schema import VersionListInput

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.envelope.store import serialise_whole
from benchhand_core.middleware import CallState, Envelope, Surface
from benchhand_core.middleware.step import ReplyBound
from benchhand_core.project.version_list import LISTED_CAP, ListedVersions, semver_order
from benchhand_core.record.finding import warning

__all__ = ["PAGED", "list_page", "summary_of"]

TOOL: Final = "version.list"
PAGED: Final = "version.list_paged"
SUMMARY_MAX: Final = 200
"""The most characters of an entry's summary, as ``VersionListEntry`` holds it."""
_PAGED_MESSAGE = (
    "is past the result bound, so this page holds versions {first} to {last} of {total}; call version.list with "
    "cursor {cursor} to read on, and join the versions"
)
_PAGED_ACTION = "Call version.list with cursor set to next_cursor until it is absent, and join the versions."
_NEXT_REASON = "the next page of the listing"


def summary_of(message: str) -> str:
    """The first line of ``message`` that holds more than white space, at most :data:`SUMMARY_MAX` characters."""
    line = next((each.strip() for each in message.splitlines() if each.strip()), "") or "-"
    return line if len(line) <= SUMMARY_MAX else f"{line[: SUMMARY_MAX - 1]}…"


def _entry(listed: dict[str, Any]) -> dict[str, Any]:
    """``listed``, a ``ListedVersion``, as the small ``VersionListEntry``."""
    entry = {key: value for key, value in listed.items() if key not in ("message", "bump")}
    entry["summary"] = summary_of(str(listed["message"]))
    bump = listed.get("bump")
    if isinstance(bump, dict):
        entry["bump"] = {
            "suggested": bump["suggested"],
            "chosen": bump["chosen"],
            "reasons": len(bump.get("reasons") or ()),
        }
    return entry


@dataclass(frozen=True)
class _Listing:
    """The whole listing of one call: every entry in semver order, the version the next save follows and the
    warnings of the call."""

    entries: list[dict[str, Any]]
    previous: str | None
    findings: list[Finding]

    def envelope(self, first: int, end: int, *, paged: bool = False) -> Envelope:
        """The envelope of the entries from ``first`` to ``end``; ``paged`` adds the warning and the next action of a
        page the bound cut."""
        total = len(self.entries)
        cursor = self.entries[end - 1]["version"] if first < end < total else None
        findings = list(self.findings)
        actions: list[EnvelopeNextAction] = []
        if paged and cursor is not None:
            message = _PAGED_MESSAGE.format(first=first + 1, last=end, total=total, cursor=cursor)
            findings.append(warning(PAGED, ".", message, action=_PAGED_ACTION))
            actions.append(
                EnvelopeNextAction(
                    tool=TOOL, arguments={"cursor": cursor}, reason=_NEXT_REASON, needs_user=False
                )
            )
        payload: dict[str, Any] = {
            "versions": self.entries[first:end],
            "total": total,
            "previous": self.previous,
        }
        if cursor is not None:
            payload["next_cursor"] = cursor
        return build(
            ResultParts(status=EnvelopeStatus.ok, payload=payload, findings=findings, next_actions=actions)
        )


def _fitting_end(listing: _Listing, reply: ReplyBound, first: int, wanted: int) -> tuple[int, bool]:
    """The end of the page from ``first`` of at most ``wanted``: ``wanted`` when its envelope fits the reply's room,
    else the most entries that do, at least one, and whether the bound cut it. A page of one entry that doesn't fit
    is left to the chain's cut."""

    def fits(end: int, *, paged: bool) -> bool:
        return len(serialise_whole(listing.envelope(first, end, paged=paged))) <= reply.room()

    if fits(wanted, paged=False):
        return wanted, False
    low, high, best = first + 1, wanted - 1, first + 1
    while low <= high:  # the most entries that fit: a page grows with its end
        middle = (low + high) // 2
        if fits(middle, paged=True):
            best, low = middle, middle + 1
        else:
            high = middle - 1
    return best, True


def list_page(call: CallState, arguments: VersionListInput, listed: ListedVersions) -> Envelope:
    """The page of ``listed`` that ``arguments`` name, cut to the reply's room on the MCP surface."""
    listing = _Listing([_entry(each) for each in listed.versions], listed.previous, list(listed.findings))
    keys = [semver_order(each["version"]) for each in listing.entries]
    first = 0 if arguments.cursor is None else bisect_right(keys, semver_order(arguments.cursor))
    end = min(len(keys), first + (LISTED_CAP if arguments.limit is None else arguments.limit))
    paged = False
    reply = call.reply
    if reply is not None and call.context.surface is Surface.mcp and end > first:
        end, paged = _fitting_end(listing, reply, first, end)
    return listing.envelope(first, end, paged=paged)
