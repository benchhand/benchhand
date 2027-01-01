# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``result.retrieve``: the next part of a saved result (spec 008, FR-039, FR-040, FR-049, FR-054; research R12,
R13; data-model.md, "Retrieve request and retrieved part").

``retrieve`` reads the saved whole through the result store for the call's project and session, and returns an ``ok``
envelope with no verdict. Its findings are the next findings of the saved whole, and its payload is a
``RetrievedPart``: the original tool's name, the whole's status and verdict, the part number, and the next slice of
the saved payload. A part with a stand-in marks its saved whole lossy in the store (``ResultStore.mark_lossy``), so
no digest it names counts as served whole (``delivered``). After a fallback, the leading parts first carry the saved metadata (``metadata``). The part is
sized so that the envelope fits ``budget``, which the chain gives as the bound less its reserve, so ``bound()`` leaves
it whole. When more remains it carries ``truncated`` and the handle of the next part, and its next actions list the
retrieve call for that part first, then the saved whole's own. It never runs the original call.

A handle that names no saved result, one of another project, one of another session and one of a dropped result get
the store's refusal, which holds no tool name and no argument, with ``flow.guide`` as the next action.

A handle the store refuses as expired or unknown is looked up in the ``result_handles`` table (``handle_rows``;
FR-040). A row that names another project changes nothing: the refusal is the unknown handle's, whatever the store
said. A row of this project makes the refusal expired, and its next action is the original call with its saved
arguments when ``HandleRows.replayable`` holds, and ``flow.guide`` with the tool named in its reason when it
doesn't. With no row, the refusal is the store's. Nothing runs the call: the next action only names it."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, cast

from benchhand_contracts import Envelope
from benchhand_contracts.models.common.finding_schema import Finding as GeneratedFinding
from benchhand_contracts.models.common.finding_schema import FindingArgument
from benchhand_contracts.models.envelope.envelope_schema import (
    EnvelopeNextAction,
    EnvelopeStatus,
    EnvelopeTruncation,
)
from benchhand_contracts.models.envelope.retrieve_schema import RetrievedPart
from benchhand_contracts.schema_ids import contract_id

from benchhand_core.envelope.bounded import (
    RESULT_BOUND_BYTES,
    left_out_after,
    part_after,
    process_store,
    retrieve_action,
)
from benchhand_core.envelope.builder import ResultParts, build, refresh_guidance
from benchhand_core.envelope.handle_rows import HandleRow, project_id
from benchhand_core.envelope.metadata import MetaPart, next_metadata
from benchhand_core.envelope.store import (
    EXPIRED_REASON,
    HANDLE_EXPIRED,
    HANDLE_NOT_SAVED,
    HANDLE_UNKNOWN,
    NOT_SAVED_REASON,
    Cursor,
    HandleRefused,
    PartFound,
    ResultStore,
    RetrieveHandle,
    serialise_whole,
)
from benchhand_core.middleware.step import CallContext
from benchhand_core.record.finding import Finding, argument

GUIDE_TOOL = "flow.guide"
_HANDLE_SCHEMA = contract_id("envelope/retrieve.schema.json#/properties/handle")
_GUIDE_REASON = "see where the flow stands, and call the original tool again from there"
_PLACEHOLDER_HANDLE = "0" * 32
_PAYLOAD_KEYS = 64
"""The bytes a part's payload slice, findings and saved fields add to the bare envelope, as a first guess: a part is
measured whole and cut again when it is over."""
_FITTING_ROUNDS = 16
"""The most times a part is cut again to fit the budget once it has been measured."""
_ACTIONS_SHARE = 4
"""The saved whole's own next actions take at most this fraction of the budget in a retrieved part."""


_TOO_LARGE_REASON = "The next part of the result doesn't fit the budget, so none is sent. The command line prints the result whole."


def _guide(reason: str = _GUIDE_REASON) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=GUIDE_TOOL, arguments={}, reason=reason, needs_user=False)


def _refusal(refused: HandleRefused, action: EnvelopeNextAction | None = None) -> Envelope:
    """The refusal of a handle: the same code, reason and next action whatever the cause the store hides, unless
    ``action`` is given, which a saved row of this project gives."""
    where = FindingArgument(pointer="/handle", schema_path=_HANDLE_SCHEMA)
    finding = argument(refused.code, where, "handle", refused.reason)
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            reason=refused.reason,
            findings=[finding],
            next_actions=[_guide() if action is None else action],
        )
    )


def _replay_action(context: CallContext, store: ResultStore, row: HandleRow) -> EnvelopeNextAction:
    """The next action of an expired handle whose row names this project: the original call, when it may be offered
    again, else ``flow.guide`` with the tool named, so the agent can call it again after checking (FR-040)."""
    if store.rows.replayable(context, row):
        try:
            return EnvelopeNextAction(
                tool=row.tool,
                arguments=row.arguments,
                reason=f"run {row.tool} again, as the saved result has expired",
                needs_user=False,
            )
        except ValueError:  # a tool name no contract allows is never a call to offer
            pass
    return _guide(
        f"the saved result of {row.tool} has expired: see where the flow stands, then call it again"
    )


def _refused(context: CallContext, store: ResultStore, handle: str, refused: HandleRefused) -> Envelope:
    """The envelope for a handle the store refuses, with the saved row of an expired or unknown one applied."""
    if refused.code not in {HANDLE_EXPIRED, HANDLE_UNKNOWN}:
        return _refusal(refused)
    row = store.rows.read(context, handle)
    if row is None:
        return _refusal(refused)
    if context.project_root is None or row.project != project_id(context.project_root):
        return _refusal(refused)  # a foreign row answers as the store answers any handle it has no entry for
    return _refusal(HandleRefused(HANDLE_EXPIRED, EXPIRED_REASON), _replay_action(context, store, row))


@dataclass
class _Plan:
    """One part of the saved whole, before its envelope is built."""

    fields: dict[str, Any] = field(default_factory=dict)
    """The saved metadata the part carries, with ``metadata_continues`` when more of it follows."""
    findings: list[GeneratedFinding] = field(default_factory=list)
    payload: Any = None
    lossy: bool = False
    after: Cursor | None = None
    """Where the next part starts; None when this part is the last."""


def _plan(whole: Envelope, start: Cursor, budget: int) -> _Plan:
    """The part that starts at ``start`` in at most ``budget`` bytes: the saved metadata first, then the findings and
    payload slices, which start in the part that ends the metadata (FR-054)."""
    meta = MetaPart()
    if start.metadata is not None:
        meta = next_metadata(whole, start.metadata, budget)
        if meta.cursor is not None:
            fields = meta.fields | {"metadata_continues": True}
            return _Plan(
                fields, list(meta.standins), None, bool(meta.standins), replace(start, metadata=meta.cursor)
            )
    part = part_after(whole, replace(start, metadata=None), budget, meta.used)
    after = None if part.done else part.cursor
    return _Plan(
        meta.fields, [*meta.standins, *part.findings], part.payload, bool(meta.standins) or part.lossy, after
    )


class _Retrieval:
    """One retrieve call on a saved whole."""

    def __init__(
        self, store: ResultStore, context: CallContext, handle: str, found: PartFound, tool: str
    ) -> None:
        self.store = store
        self.context = context
        self.handle = RetrieveHandle(handle)
        self.found = found
        self.tool = tool

    def envelope(self, plan: _Plan, next_handle: str | None, budget: int) -> Envelope:
        """The retrieve envelope of ``plan``; ``next_handle`` is the handle of the part after it, if any."""
        whole = self.found.whole
        number = self.found.part + 1
        payload = {"tool": self.tool, "whole_status": whole.status, "part": number}
        if whole.status is EnvelopeStatus.ok and whole.verdict is not None:
            payload["whole_verdict"] = whole.verdict
        if plan.lossy:
            payload["lossy"] = True
        payload |= plan.fields
        if plan.payload is not None:
            payload["payload"] = plan.payload
        checked = RetrievedPart.model_validate(payload)
        actions = _actions(whole.next_actions, next_handle, budget // _ACTIONS_SHARE)
        built = build(
            ResultParts(
                status=EnvelopeStatus.ok,
                findings=cast("list[Finding]", plan.findings),
                payload=checked.model_dump(mode="json", by_alias=True, exclude_none=True),
                next_actions=actions,
            )
        )
        if plan.after is None or next_handle is None:
            return built
        truncation = EnvelopeTruncation(left_out=left_out_after(whole, plan.after), handle=next_handle)
        return refresh_guidance(built.model_copy(update={"truncated": truncation}))

    def room(self, budget: int, *, terminal: bool) -> int:
        """The bytes of findings and payload a part is first sized to: the budget less the bare envelope of a
        last part, or of one with a continuation and a reserve for what the slices add."""
        if terminal:
            return budget - len(serialise_whole(self.envelope(_Plan(), None, budget)))
        bare = self.envelope(_Plan(after=self.found.cursor), _PLACEHOLDER_HANDLE, budget)
        return budget - len(serialise_whole(bare)) - _PAYLOAD_KEYS

    def measured(self, budget: int) -> tuple[_Plan, Envelope]:
        """The part and its envelope. The last part is tried first and measured whole, so that an item that fits
        only beside no continuation is shown, not declared unshowable; else the part with a continuation, cut
        again until it fits, if it does."""
        plan, built = self.fitted(self.room(budget, terminal=True), budget)
        if plan.after is None and len(serialise_whole(built)) <= budget:
            return plan, built
        return self.fitted(self.room(budget, terminal=False), budget)

    def fitted(self, room: int, budget: int) -> tuple[_Plan, Envelope]:
        """The part in ``room`` bytes, cut again until its envelope fits ``budget``: the part is sized from what
        its envelope takes round it, and measured whole."""
        plan, built = self.attempt(room, budget)
        step = 0
        for _ in range(_FITTING_ROUNDS):
            over = len(serialise_whole(built)) - budget
            if over <= 0:
                break
            step = max(over, step * 2)  # an item leaves a part in steps, so a part too large shrinks faster
            room -= step
            plan, built = self.attempt(room, budget)
        return plan, built

    def attempt(self, room: int, budget: int) -> tuple[_Plan, Envelope]:
        """The part in ``room`` bytes of findings and payload, and its envelope."""
        plan = _plan(self.found.whole, self.found.cursor, max(room, 1))
        return plan, self.envelope(plan, None if plan.after is None else _PLACEHOLDER_HANDLE, budget)

    def run(self, budget: int) -> Envelope:
        plan, built = self.measured(budget)
        if len(serialise_whole(built)) > budget:  # no part of it fits: none is sent, and no handle is issued
            return _refusal(HandleRefused(HANDLE_NOT_SAVED, _TOO_LARGE_REASON))
        if plan.lossy:  # a stand-in holds an item's place, so no caller is served this whole (Delivered)
            self.store.mark_lossy(self.context, self.handle)
        if plan.after is None:
            return built
        issued = self.store.issue_part(self.context, self.handle, self.found.part + 1, plan.after)
        if issued is None:  # the result has its most handles: the part can't be followed, so none is sent
            return _refusal(HandleRefused(HANDLE_NOT_SAVED, NOT_SAVED_REASON))
        return self.envelope(plan, issued, budget)


def _actions(saved: list[EnvelopeNextAction], next_handle: str | None, room: int) -> list[EnvelopeNextAction]:
    """The next actions of a part: the retrieve call for the next part first, then the saved whole's own, as many
    as ``room`` bytes of them hold."""
    actions = [] if next_handle is None else [retrieve_action(RetrieveHandle(next_handle))]
    used = 0
    for action in saved:
        used += len(action.model_dump_json(by_alias=True, exclude_unset=True).encode())
        if used > room:
            break
        actions.append(action)
    return actions


def retrieve(
    context: CallContext,
    handle: str,
    *,
    store: ResultStore | None = None,
    budget: int = RESULT_BOUND_BYTES,
) -> Envelope:
    """The part of the saved result ``handle`` names for the call's project and session, as an ``ok`` envelope that
    fits ``budget`` bytes. ``store`` is the process's store unless a caller passes one. The tool's name is the one
    saved with the whole, which a result with no provenance stamp has too (FR-045). A part that can't be sized to
    ``budget`` is refused, not sent over it."""
    held = process_store() if store is None else store
    found = held.lookup(context, handle)
    if isinstance(found, HandleRefused):
        return _refused(context, held, handle, found)
    tool = found.tool
    if tool is None:  # a whole saved with neither a tool name nor a stamp can't say whose result it is
        return _refusal(HandleRefused(HANDLE_NOT_SAVED, NOT_SAVED_REASON))
    return _Retrieval(held, context, handle, found, tool).run(budget)
