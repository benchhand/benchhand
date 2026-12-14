# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The cut (spec 008, FR-036 to FR-039, FR-041, FR-049, FR-053; research R9 to R11; data-model.md, "The life of one
result").

``bound(envelope, context, budget)`` is the one cut. Spec 011's chain calls it on the ``mcp`` surface after the outbound
provenance step and before the outbound audit, policy and validation steps, with the bound less the chain's reserve
as the ``budget``. On any other surface nothing is cut and the envelope comes back as it is: the command line prints
the whole result, and the chain refreshes its guidance itself (FR-036, FR-037).

On the MCP surface it re-derives the order and the guidance through ``refresh_guidance()``, whether the result is cut
or not. A result that fits the budget comes back whole. One over it is saved whole through the result store, and
then comes back as one of two outcomes (``Bounded.fit``):

- ``Fit.cut``: the part shown. It keeps status, verdict, ``warm``, reason, guidance, next actions, job, artifacts and
  provenance whole, and the payload's unmarked fields. It keeps the longest prefix of the ordered findings, then, once
  every finding is shown, of each payload list its contract marks ``x-bounded``. It adds ``truncated``, the
  ``result.retrieve`` next action and a sentence of guidance with the findings it shows and the errors it leaves out.
  An ``ok``, ``refused`` or ``pending`` result whose first finding doesn't fit shows none, and its guidance still
  names that finding (FR-041);
- ``Fit.does_not_fit``: the parts kept whole don't fit the budget, or an ``error`` result's first finding doesn't fit
  beside them. The whole is saved and its handle issued; ``Bounded.envelope`` is the refreshed whole and
  ``Bounded.truncated`` says what a fallback leaves out. Spec 011's chain sends its own fallback (its FR-063;
  FR-053 here) with ``chain.result.over_bound``. This module has no code for that case.

``next_part`` slices a saved whole for the retrieve call, by the same rules, and gives an item that no part can hold a
stand-in finding, ``envelope.part_unshowable`` (FR-049).

Sizes are the bytes of compact UTF-8 JSON. The stand-in's message gives the size of an item in RFC 8785 bytes."""

from __future__ import annotations

import bisect
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from operator import attrgetter
from typing import Any

from benchhand_contracts import Envelope
from benchhand_contracts.models.common.finding_schema import Finding as GeneratedFinding
from benchhand_contracts.models.envelope.envelope_schema import (
    EnvelopeLeftOut,
    EnvelopeLeftOutFindings,
    EnvelopeNextAction,
    EnvelopeStatus,
    EnvelopeTruncation,
)
from pydantic_core import to_json, to_jsonable_python

from benchhand_core.envelope.builder import refresh_guidance
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from benchhand_core.envelope.marks import Path, marked_lists
from benchhand_core.envelope.store import Cursor, ResultStore, RetrieveHandle, serialise_whole
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.middleware.step import CallContext, JsonObject, Surface
from benchhand_core.record.finding import Finding, Severity

RETRIEVE_TOOL = "result.retrieve"
"""The call that returns the next part of a cut result (FR-039)."""

PART_UNSHOWABLE = "envelope.part_unshowable"
"""The code of the stand-in for an item no part can hold (FR-049)."""

_RETRIEVE_REASON = "the result was cut short; the next part holds the findings and payload left out"
_CUT_SENTENCE = (
    "This part shows {shown} of {total} and leaves out {errors}. Call {tool} with the handle in the next "
    "actions for the rest."
)
_UNSHOWABLE = (
    "The item at {pointer} is {size} bytes in RFC 8785 form, more than one part holds, so no part shows it. "
    "The command line prints it whole: run the original call again there."
)
_FRAME_UNSHOWABLE = (
    "The item at {pointer} is {size} bytes in RFC 8785 form, and the payload fields every part repeats beside it "
    "are {frame} bytes, more than one part holds, so no part shows it. The command line prints it whole: run the "
    "original call again there."
)

_lock = threading.Lock()
_process_store: ResultStore | None = None


def process_store() -> ResultStore:
    """The one store of this server process, made on first use with the contract's default limits. A caller that holds the effective ``envelope.store_*`` limits from spec 009's
    registry passes its own store to ``bound`` instead."""
    global _process_store  # noqa: PLW0603 - one store per server process (research R12)
    with _lock:
        if _process_store is None:
            _process_store = ResultStore()
        return _process_store


class Fit(StrEnum):
    """What ``bound`` did with a result."""

    whole = "whole"
    """It fits the budget, or the call isn't on the MCP surface: nothing was cut or saved."""
    cut = "cut"
    """The part shown is in ``Bounded.envelope``; the whole is saved."""
    does_not_fit = "does_not_fit"
    """The parts kept whole don't fit, or an ``error`` result's first finding doesn't: send spec 011's fallback."""


@dataclass(frozen=True)
class Bounded:
    """The outcome of ``bound``."""

    fit: Fit
    envelope: Envelope
    """The result to send for ``whole`` and ``cut``. For ``does_not_fit``, the refreshed whole, which the chain
    saves nothing of and doesn't send: it builds its fallback from this and ``truncated``."""
    handle: RetrieveHandle | None = None
    """The handle of the saved whole, for ``cut`` and ``does_not_fit``."""
    truncated: EnvelopeTruncation | None = None
    """What the part shown leaves out, for ``cut``; everything the fallback leaves out, for ``does_not_fit``."""
    position: int = 0
    """Where the part shown ends, in the flat order of ``next_part``: the findings, then each marked list's items.
    A ``cut`` result's first retrieved part starts here."""


@dataclass(frozen=True)
class Part:
    """One part of a saved whole, as ``next_part`` slices it."""

    findings: tuple[GeneratedFinding, ...]
    """The findings the part shows, with a stand-in in place of one it can't hold."""
    payload: Any
    """The payload slice: the unmarked fields whole and each marked list's slice; None when the part holds none."""
    lossy: bool
    """The part holds a stand-in (FR-049)."""
    position: int
    """Where the next part starts."""
    payload_shown: bool
    """The payload's unmarked fields have been shown, or each named by a stand-in."""
    fields_named: int
    """How many of the unmarked fields of a payload no part can hold have been named by stand-ins, so far."""
    done: bool
    """Nothing of the whole remains."""

    @property
    def cursor(self) -> Cursor:
        """Where the next part starts."""
        return Cursor(
            position=self.position, payload_shown=self.payload_shown, fields_named=self.fields_named
        )


def bound(  # noqa: PLR0913 - the call's own facts, each keyword-only: store, tool and arguments
    envelope: Envelope,
    context: CallContext,
    budget: int,
    *,
    store: ResultStore | None = None,
    tool: str | None = None,
    arguments: JsonObject | None = None,
) -> Bounded:
    """The envelope as the MCP surface sends it, cut to ``budget`` bytes when it is over (see the module's
    docstring). ``store`` is the process's store unless a caller passes one. ``tool`` is the name of the tool whose
    result this is, saved with the whole so that a result with no provenance stamp can still be retrieved
    (FR-045); it defaults to the stamp's. ``arguments`` are the call's own, which the store keeps for a ``read`` tool
    so that an expired handle can offer the call again (FR-040); None keeps none. Raises ``ValueError`` when the
    builder refuses the envelope, as ``refresh_guidance`` does."""
    if context.surface is not Surface.mcp:
        return Bounded(Fit.whole, envelope)
    refreshed = refresh_guidance(envelope)
    data = serialise_whole(refreshed)
    if len(data) <= budget:
        return Bounded(Fit.whole, refreshed)
    held = process_store() if store is None else store
    handle = held.save(
        context, refreshed, serialised=data, tool=tool or tool_of(refreshed), arguments=arguments
    )
    result = _cut(_Whole(refreshed), handle, budget)
    held.set_cursor(context, handle, _start(result))
    return result


def saves(envelope: Envelope, context: CallContext, budget: int) -> bool:
    """Whether ``bound`` cuts ``envelope`` to ``budget``, and so saves it whole: it comes through the MCP surface and,
    refreshed, is over ``budget``. Raises ``ValueError`` when the builder refuses it, as ``bound`` does."""
    if context.surface is not Surface.mcp:
        return False
    return len(serialise_whole(refresh_guidance(envelope))) > budget


def tool_of(whole: Envelope) -> str | None:
    """The name of the tool whose result ``whole`` is, from its provenance stamp, or None when it has none."""
    name = getattr(whole.provenance, "tool", None)
    return None if name is None else str(name)


def _start(result: Bounded) -> Cursor:
    """Where the first retrieved part starts: past the part shown, with the payload's unmarked fields shown; or,
    after a fallback, at the saved metadata, before any finding (FR-054)."""
    if result.fit is Fit.cut:
        return Cursor(position=result.position, payload_shown=True)
    return Cursor(metadata=(0, 0))


# --- the saved whole -------------------------------------------------------------------------------------------


def _json_size(value: Any) -> int:
    return len(to_json(value))


def canonical_size(value: Any) -> int:
    try:
        return len(canonical_json(value))
    except (ValueError, TypeError):  # outside I-JSON: the compact size is all there is
        return _json_size(value)


def _wire(model: Any) -> Any:
    return model.model_dump(mode="json", by_alias=True, exclude_unset=True)


def _at(payload: Any, path: Path) -> Any:
    for name in path:
        if not isinstance(payload, dict) or name not in payload:
            return None
        payload = payload[name]
    return payload


def _replaced(payload: dict[str, Any], path: Path, value: Any) -> dict[str, Any]:
    """A copy of ``payload`` with the value at ``path`` replaced; only the objects along the path are copied."""
    copy = dict(payload)
    copy[path[0]] = value if len(path) == 1 else _replaced(payload[path[0]], path[1:], value)
    return copy


def _payload_contract(envelope: Envelope) -> str | None:
    contracts = getattr(envelope.provenance, "contracts", None)
    found = getattr(getattr(contracts, "payload", None), "id", None)
    return None if found is None else str(found)


def _pointer(*parts: str | int) -> str:
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


class _Whole:
    """A saved whole with its payload as plain JSON and its marked lists found."""

    def __init__(self, envelope: Envelope) -> None:
        self.envelope = envelope
        self.findings: list[GeneratedFinding] = list(envelope.findings)
        payload = None if envelope.payload is None else to_jsonable_python(envelope.payload)
        self.payload: Any = payload
        found = marked_lists(_payload_contract(envelope)) if isinstance(payload, dict) else ()
        self.paths: tuple[Path, ...] = tuple(path for path in found if isinstance(_at(payload, path), list))
        self.lists: list[list[Any]] = [_at(payload, path) for path in self.paths]
        self.starts: list[int] = []
        total = len(self.findings)
        for items in self.lists:
            self.starts.append(total)
            total += len(items)
        self.total = total

    def sliced(self, slices: Sequence[Sequence[Any]]) -> Any:
        """The payload with each marked list replaced by its slice."""
        payload = self.payload
        for path, items in zip(self.paths, slices, strict=True):
            payload = _replaced(payload, path, list(items))
        return payload

    def frame(self) -> Any:
        """The payload with every marked list empty: its unmarked fields, whole."""
        return self.sliced([[] for _ in self.paths])

    def locate(self, position: int) -> tuple[int, int]:
        """The marked list and the item in it at a flat ``position`` past the findings."""
        index = bisect.bisect_right(self.starts, position) - 1
        return index, position - self.starts[index]


# --- the first part --------------------------------------------------------------------------------------------


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def _severities(findings: Iterable[GeneratedFinding]) -> Counter[Severity]:
    return Counter(map(attrgetter("severity"), findings))


def _left_out(counts: Counter[Severity]) -> EnvelopeLeftOutFindings:
    return EnvelopeLeftOutFindings(
        error=counts[Severity.error], warning=counts[Severity.warning], info=counts[Severity.info]
    )


def _cut_guidance(guidance: str | None, shown: int, total: int, errors: int) -> str:
    sentence = _CUT_SENTENCE.format(
        shown=shown,
        total=_count(total, "finding"),
        errors=_count(errors, "error") if errors else "no errors",
        tool=RETRIEVE_TOOL,
    )
    return sentence if guidance is None else f"{guidance} {sentence}"


def retrieve_action(handle: RetrieveHandle) -> EnvelopeNextAction:
    return EnvelopeNextAction(
        tool=RETRIEVE_TOOL, arguments={"handle": handle}, reason=_RETRIEVE_REASON, needs_user=False
    )


def left_out_after(whole: Envelope, cursor: Cursor) -> EnvelopeLeftOut:
    """What a part that ends at ``cursor`` leaves out of the saved ``whole``: the findings from the cursor's position
    by severity, and the bytes of the payload items from it, and of the unmarked fields when no part showed them."""
    saved = _Whole(whole)
    findings = _left_out(_severities(saved.findings[cursor.position :]))
    payload_bytes = 0 if saved.payload is None or cursor.payload_shown else _json_size(saved.frame())
    for start, items in zip(saved.starts, saved.lists, strict=True):
        payload_bytes += sum(_json_size(item) for item in items[max(cursor.position - start, 0) :])
    return EnvelopeLeftOut(findings=findings, payload_bytes=payload_bytes)


def _prefix(items: Sequence[Any], room: int, size_of: Callable[[Any], int]) -> tuple[int, int]:
    """How many leading ``items`` fit ``room`` bytes (each counts a comma too), and the bytes they take."""
    taken = used = 0
    for item in items:
        size = size_of(item) + 1
        if used + size > room:
            break
        used += size
        taken += 1
    return taken, used


def _finding_size(finding: GeneratedFinding) -> int:
    return _json_size(_wire(finding))


class _FirstPart:
    """The cut of one saved whole to a budget: the part shown, or why there is none."""

    def __init__(self, whole: _Whole, handle: RetrieveHandle, budget: int) -> None:
        self.whole = whole
        self.handle = handle
        self.budget = budget
        envelope = whole.envelope
        self.counts = _severities(whole.findings)
        self.everything = _left_out(self.counts)
        self.payload_bytes = 0 if whole.payload is None else _json_size(whole.payload)
        worst = self._truncated(self.everything, self.payload_bytes)
        # The kept parts, with the numbers the guidance and ``truncated`` can hold at most: no cut part is larger.
        self.kept: dict[str, Any] = {name: getattr(envelope, name) for name in envelope.model_fields_set}
        self.kept |= {
            "findings": [],
            "next_actions": [*envelope.next_actions, retrieve_action(handle)],
            "truncated": worst,
            "guidance": _cut_guidance(
                envelope.guidance, len(whole.findings), len(whole.findings), self.everything.error
            ),
        }
        if whole.payload is not None:
            self.kept["payload"] = whole.frame()
        self.worst = Bounded(Fit.does_not_fit, envelope, handle=handle, truncated=worst)
        self.sizes: list[int] = []
        """The sizes of the leading findings, as far as a candidate has needed them."""

    def _truncated(self, findings: EnvelopeLeftOutFindings, payload_bytes: int) -> EnvelopeTruncation:
        left_out = EnvelopeLeftOut(findings=findings, payload_bytes=payload_bytes)
        return EnvelopeTruncation(left_out=left_out, handle=self.handle)

    def run(self) -> Bounded:
        """The part shown, or the does-not-fit outcome.

        The kept parts sized with the largest numbers give an estimate of how many findings fit. The numbers the
        part shows can be a few bytes shorter or longer than those, so the actual part is sized from there: one
        fewer finding while it doesn't fit, one more while it does. The part chosen is then measured whole."""
        whole = self.whole
        room = self.budget - _json_size(_wire(whole.envelope.model_copy(update=self.kept)))
        shown, _ = _prefix(whole.findings, room + 1, _finding_size)  # the first finding needs no comma
        best = self.candidate(shown)
        while best is None and shown > 0:
            shown -= 1
            best = self.candidate(shown)
        while best is not None and shown < len(whole.findings) and (more := self.candidate(shown + 1)):
            best, shown = more, shown + 1
        best = self.verified(best, shown)
        if best is None or (not best.envelope.findings and whole.envelope.status is EnvelopeStatus.error):
            return self.worst
        return best

    def verified(self, best: Bounded | None, shown: int) -> Bounded | None:
        """``best``, measured whole; while it breaks the budget, the part with one finding fewer."""
        while best is not None and _json_size(best.envelope.to_wire()) > self.budget:
            shown -= 1
            best = self.candidate(shown) if shown >= 0 else None
        return best

    def candidate(self, shown: int) -> Bounded | None:
        """The part with the first ``shown`` findings, and, once every finding is shown, the prefix of each marked
        list that fits beside them; None when even the part without list items breaks the budget."""
        whole = self.whole
        bare, size = self.shown(shown, [[] for _ in whole.lists])
        if size > self.budget:
            return None
        if shown < len(whole.findings) or not any(whole.lists):
            return bare
        fuller, fuller_size = self.shown(shown, _shown_lists(whole, self.budget - size))
        return fuller if fuller_size <= self.budget else bare

    def findings_bytes(self, shown: int) -> int:
        """The bytes the first ``shown`` findings add to an empty findings list, commas included."""
        sizes = self.sizes
        while len(sizes) < shown:
            sizes.append(_finding_size(self.whole.findings[len(sizes)]))
        return sum(sizes[:shown]) + max(shown - 1, 0)

    def shown(self, shown: int, slices: list[list[Any]]) -> tuple[Bounded, int]:
        """The cut envelope with ``shown`` findings and ``slices``, and its size: the part's own with no finding,
        measured, and the findings' bytes, so a candidate doesn't write every finding again."""
        whole = self.whole
        findings = whole.findings
        left = _left_out(self.counts - _severities(findings[:shown]))
        payload = None if whole.payload is None else whole.sliced(slices)
        left_bytes = 0 if payload is None else max(0, self.payload_bytes - _json_size(payload))
        truncated = self._truncated(left, left_bytes)
        fields = self.kept | {
            "truncated": truncated,
            "guidance": _cut_guidance(whole.envelope.guidance, shown, len(findings), left.error),
        }
        if payload is not None:
            fields["payload"] = payload
        # Not ``Envelope(**fields)``: it checks every finding against the schema again, which costs about 0.4 ms each,
        # and the parts are the whole's own, checked when it was built. Spec 011's outbound validation checks the cut.
        bare = whole.envelope.model_copy(update=fields)
        size = _json_size(bare.to_wire()) + self.findings_bytes(shown)
        part = bare.model_copy(update={"findings": findings[:shown]})
        position = shown if shown < len(findings) else len(findings) + sum(len(items) for items in slices)
        return Bounded(Fit.cut, part, handle=self.handle, truncated=truncated, position=position), size


def _shown_lists(whole: _Whole, room: int) -> list[list[Any]]:
    """The prefix of each marked list that fits ``room``, each list only once every earlier one is whole."""
    slices: list[list[Any]] = []
    complete = True
    for items in whole.lists:
        taken, used = _prefix(items, room, _json_size) if complete else (0, 0)
        slices.append(items[:taken])
        room -= used
        complete = complete and taken == len(items)
    return slices


def _cut(whole: _Whole, handle: RetrieveHandle, budget: int) -> Bounded:
    """The part of ``whole`` shown within ``budget``, or the does-not-fit outcome."""
    return _FirstPart(whole, handle, budget).run()


# --- the retrieved parts ---------------------------------------------------------------------------------------


def standin(
    pointer: str, size: int, severity: Severity, frame: int | None = None, note: str = ""
) -> GeneratedFinding:
    """The stand-in finding for the item at ``pointer`` into the saved whole, ``size`` RFC 8785 bytes long, with
    ``note`` added to its message (FR-049)."""
    template = _UNSHOWABLE if frame is None else _FRAME_UNSHOWABLE
    return Finding.model_validate(
        {
            "code": PART_UNSHOWABLE,
            "severity": severity,
            "subject": pointer,
            "message": template.format(pointer=pointer, size=size, frame=frame) + note,
            "synthetic": True,
        }
    )


def standin_cost(finding: GeneratedFinding) -> int:
    """The bytes a stand-in adds to a part's findings, its comma included."""
    return _json_size(_wire(finding)) + 1


class _PartCut:
    """The state of one retrieved part while ``next_part`` fills it.

    ``taken`` says the part holds a finding, a list item or a stand-in, so an item that doesn't fit beside them
    waits for the next part. The payload's frame (its unmarked fields, with every marked list empty) is not such
    an item: an item that doesn't fit beside the frame alone gets a stand-in, and when the stand-in doesn't fit
    beside the frame either, the part drops the frame and shows the stand-in alone. A frame larger than an empty
    part (``frame_bytes``) never shows: each unmarked field and each marked list item gets a stand-in, so no part
    advances past data it neither shows nor names (FR-039, FR-049)."""

    def __init__(self, whole: _Whole, cursor: Cursor, budget: int, used: int) -> None:
        self.whole = whole
        self.position = cursor.position
        self.fields_named = cursor.fields_named
        self.budget = budget
        self.shown_before = cursor.payload_shown
        self.payload_shown = cursor.payload_shown
        self.used = used
        self.taken = used > 0
        self.blocked = False
        self.lossy = False
        self.findings: list[GeneratedFinding] = []
        self.slices: list[list[Any]] = [[] for _ in whole.lists]
        self.frame_in = False
        self.frame_size = 0
        self.frame_bytes: int | None = None
        """The frame's size when it is larger than an empty part, else None."""

    def fills(self, size: int) -> bool:
        """Whether ``size`` more bytes fit."""
        return self.used + size <= self.budget

    def add(self, standins: Sequence[GeneratedFinding]) -> bool:
        """Show ``standins`` unless they don't fit beside what the part holds, which blocks the part. An empty part
        shows them whatever their size, so the part advances (FR-049)."""
        cost = sum(map(standin_cost, standins))
        if self.taken and not self.fills(cost):
            self.blocked = True
            return False
        self.findings += standins
        self.used += cost
        self.taken = self.lossy = True
        return True

    def add_standin(self, pointer: str, item: Any, severity: Severity) -> bool:
        """Show the stand-in for ``item``, the JSON value at ``pointer``, as ``add`` does."""
        return self.add([standin(pointer, canonical_size(item), severity, self.frame_bytes)])

    def take_findings(self) -> None:
        whole = self.whole
        while not self.blocked and self.position < len(whole.findings):
            finding = whole.findings[self.position]
            size = _json_size(_wire(finding)) + 1
            if self.fills(size):
                self.findings.append(finding)
                self.used += size
                self.taken = True
            elif self.taken:
                self.blocked = True
                return
            else:
                self.add_standin(_pointer("findings", self.position), _wire(finding), finding.severity)
            self.position += 1

    def take_frame(self) -> None:
        whole = self.whole
        if self.blocked or self.position < len(whole.findings) or whole.payload is None:
            return
        if self.payload_shown and self.position >= whole.total:
            return
        size = _json_size(whole.frame())
        if size > self.budget:
            self.frame_bytes = size
            if not self.payload_shown:
                self.name_fields()
        elif self.fills(size):
            self.used += size
            self.frame_size = size
            self.frame_in = self.payload_shown = True
        else:
            self.blocked = True

    def name_fields(self) -> None:
        """Name each unmarked field of a frame no part can hold, from the first that no earlier part named, until
        one doesn't fit beside what the part holds: the next part resumes at that field (``fields_named``)."""
        for standin in self._field_standins()[self.fields_named :]:
            if not self.add([standin]):
                return
            self.fields_named += 1
        self.payload_shown = True

    def _field_standins(self) -> list[GeneratedFinding]:
        """A stand-in for each unmarked field of a frame no part can hold, by its pointer: each top-level field
        that isn't itself a marked list, or the whole payload when it isn't an object."""
        payload = self.whole.payload
        if not isinstance(payload, dict):
            return [standin(_pointer("payload"), canonical_size(payload), Severity.error, self.frame_bytes)]
        marked = {path[0] for path in self.whole.paths if len(path) == 1}
        return [
            standin(_pointer("payload", name), canonical_size(value), Severity.error, self.frame_bytes)
            for name, value in payload.items()
            if name not in marked
        ]

    def take_items(self) -> None:
        whole = self.whole
        while self._carried() and not self.blocked and self.position < whole.total:
            index, item = whole.locate(self.position)
            value = whole.lists[index][item]
            pointer = _pointer("payload", *whole.paths[index], item)
            if self.frame_bytes is not None:
                if not self.add_standin(pointer, value, Severity.error):
                    return
            elif self.fills(size := _json_size(value) + 1):
                self.slices[index].append(value)
                self.used += size
                self.taken = True
            elif self.taken:
                self.blocked = True
                return
            else:
                self.standin_alone(pointer, value)
            self.position += 1

    def _carried(self) -> bool:
        """Whether the part still holds the frame, or names the items of a frame no part can hold. Asked on each item,
        since ``standin_alone`` drops the frame."""
        return self.frame_in or self.frame_bytes is not None

    def standin_alone(self, pointer: str, value: Any) -> None:
        """The stand-in for the first item of a part that holds only the frame: beside the frame when both fit,
        else alone, with the frame left for the next part."""
        item = standin(pointer, canonical_size(value), Severity.error, self.frame_size)
        if not self.fills(standin_cost(item)):
            self.used -= self.frame_size
            self.frame_in = False
            self.payload_shown = self.shown_before
        self.add([item])

    def result(self) -> Part:
        whole = self.whole
        payload = whole.sliced(self.slices) if self.frame_in else None
        done = self.position >= whole.total and (self.payload_shown or whole.payload is None)
        return Part(
            findings=tuple(self.findings),
            payload=payload,
            lossy=self.lossy,
            position=self.position,
            payload_shown=self.payload_shown,
            fields_named=self.fields_named,
            done=done,
        )


def next_part(
    whole: Envelope, position: int, budget: int, *, payload_shown: bool = False, fields_named: int = 0
) -> Part:
    """The part of the saved ``whole`` that starts at ``position`` (a ``Bounded.position`` or a ``Part.position``),
    in at most ``budget`` bytes of findings and payload: the findings from ``position``, then the payload with its
    unmarked fields whole and the next slice of each marked list. ``payload_shown`` says an earlier part showed the
    unmarked fields, so this part repeats them only to carry list items.

    An item that doesn't fit an empty part gets a stand-in finding, ``envelope.part_unshowable`` with ``synthetic``
    true, in its place, and the part is lossy. When the unmarked fields don't fit an empty part, no part can show the
    payload: each unmarked field gets a stand-in, then each marked list item does, as many as fit each part. A part
    that names only some of the fields says how many in ``Part.fields_named``, which the next call passes back with
    ``payload_shown``. No part advances past an item it neither shows nor names, and each part advances by at least
    one item, or is the last (FR-039, FR-049)."""
    cursor = Cursor(position=position, payload_shown=payload_shown, fields_named=fields_named)
    return part_after(whole, cursor, budget)


def part_after(whole: Envelope, cursor: Cursor, budget: int, used: int = 0) -> Part:
    """``next_part`` from ``cursor``, for a part that already holds ``used`` bytes: the saved metadata a retrieve
    call returns first after a fallback (FR-054). An item that doesn't fit beside them waits for the next part,
    and gets a stand-in only when it doesn't fit an empty one."""
    cut = _PartCut(_Whole(whole), cursor, budget, used)
    cut.take_findings()
    cut.take_frame()
    cut.take_items()
    return cut.result()


__all__ = [
    "PART_UNSHOWABLE",
    "RESULT_BOUND_BYTES",
    "RETRIEVE_TOOL",
    "Bounded",
    "Fit",
    "Part",
    "bound",
    "canonical_size",
    "left_out_after",
    "retrieve_action",
    "next_part",
    "part_after",
    "process_store",
    "standin",
    "standin_cost",
]
