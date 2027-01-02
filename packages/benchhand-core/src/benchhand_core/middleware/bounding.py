# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The call site of spec 008's cut (FR-063, research R17). The chain calls ``cut`` after the outbound provenance
step and before the outbound audit, policy and validation steps. On the MCP surface ``cut`` calls spec 008's
``bound`` with the bound less ``CHAIN_RESERVE_BYTES``: it orders the findings, refreshes the guidance, and cuts the
result when it is over. A result whose kept parts don't fit is sent as the fallback (``fallback.py``), and so is
one whose cut part would leave out an error to keep the payload's unmarked fields: the payload goes before an error
(bead bhn-x46xh). After a fallback the first retrieved part starts past the errors it shows. The cut
can't raise into the transport: when it fails, the result is the error ``chain.result.cut_failed``. On the command
line, where nothing is cut, ``cut`` calls the builder's ``refresh_guidance()`` itself (spec 008 FR-036; spec 011
FR-028, FR-063), so the findings present at this point set the order and the guidance. The debug surface prints the
result with neither a cut nor a refresh (spec 011 FR-028). Each finding keeps the owner it had. Findings the steps
add after this point are appended and carry ``after_cut: true`` (``marks_later``), and so do the repairs outbound
validation writes into the envelope (``mark_repairs``).

The bound holds for the envelope that leaves the chain, not only for the cut. Outbound validation can repair a
malformed result, which the cut left as it was, into one still over the bound, or add more findings than the reserve
holds. So the chain measures the final envelope (``fits``) and, when it is over, cuts it again (``refit``): a result
that was never cut is saved whole with every finding and cut, and one already cut or sent as the fallback becomes the
fallback, which shows as many of the later findings as fit and counts the rest. What outbound validation withholds
from a cut part, such as the payload of a result that broke its output contract, leaves the saved whole too
(``withhold``). A whole the cut saves (``saves``) is validated before the cut, so the store keeps no part outbound
validation didn't see, even one the part or the fallback leaves out; ``withhold`` still applies to what the check
of the part removes, before any refit rewinds the handle to its start, so no retrieve call returns it. Last, ``enforce`` sends
``chain.result.cut_failed`` in place of anything still over, so no MCP result leaves the chain over the bound."""

from __future__ import annotations

import copy
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from benchhand_contracts import violations
from benchhand_contracts.envelope import ENVELOPE_SCHEMA_ID
from benchhand_contracts.models.common import finding_schema
from benchhand_contracts.models.envelope.envelope_schema import (
    EnvelopeLeftOut,
    EnvelopeLeftOutFindings,
    EnvelopeNextAction,
    EnvelopeStatus,
    EnvelopeTruncation,
)
from pydantic_core import to_json

from benchhand_core.envelope import refresh_guidance
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from benchhand_core.middleware import chain_log
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.findings import (
    CHAIN_RESERVE_BYTES,
    finding_identity,
    holds_findings,
    owners_after,
)
from benchhand_core.middleware.step import NO_PROVIDER_RAN, CallContext, CallState, Envelope, Surface
from benchhand_core.record.finding import Severity

if TYPE_CHECKING:
    from benchhand_core.envelope.bounded import Bounded
    from benchhand_core.envelope.store import Cursor, PartFound, ResultStore, RetrieveHandle

REFRESHING_SURFACES = frozenset({Surface.mcp, Surface.cli})
"""The surfaces whose results the cut call site refreshes. Debug prints the result as the steps left it."""
VALIDATION_OWNER = "validation"
"""The owner of the findings outbound validation writes into the envelope itself (``validation.STEP``)."""


def bound(
    envelope: Envelope,
    context: CallContext,
    store: ResultStore | None = None,
    *,
    tool: str | None = None,
    budget: int = RESULT_BOUND_BYTES - CHAIN_RESERVE_BYTES,
) -> Envelope:
    """The envelope as the MCP surface sends it: whole when it fits ``budget``, the bound less the chain's reserve,
    else its cut part, or the fallback when the parts spec 008 keeps whole don't fit (FR-063). The whole of a result
    that was cut is saved in ``store``, the process's store unless the chain holds its own, under ``tool``, the name
    of the tool that ran, so that a whole with no stamp can still be retrieved (spec 008 FR-045)."""
    # Both import the result store, which imports this package, so they load when a call is cut.
    from benchhand_core.envelope import bounded  # noqa: PLC0415
    from benchhand_core.middleware.fallback import fallback  # noqa: PLC0415

    if not _meets_contract(envelope):
        return envelope  # outbound validation reports it
    cut = bounded.bound(envelope, context, budget, store=store, tool=tool)
    if cut.fit is bounded.Fit.whole:
        return cut.envelope
    if cut.truncated is None or cut.handle is None:
        raise ValueError("spec 008's cut gave no truncation for a result it cut")
    if cut.fit is bounded.Fit.cut:
        whole = _crowded_whole(context, store, cut)
        if whole is None:
            return cut.envelope
        try:
            sent = fallback(whole, _everything(whole, cut.truncated), budget, left=whole.findings)
        except ValueError:  # the fallback doesn't fit: the cut part, which does, stands
            return cut.envelope
    else:
        sent = fallback(cut.envelope, cut.truncated, budget, left=cut.envelope.findings)
    _start_after(context, store, cut.handle, sent)
    return sent


def _crowded_whole(context: CallContext, store: ResultStore | None, cut: Bounded) -> Envelope | None:
    """The saved whole of the cut part ``cut`` when the part leaves out an error while it keeps the payload's
    unmarked fields, else None. The payload goes before an error (bead bhn-x46xh), so such a result is sent as the
    fallback, which keeps no payload and shows the leading errors that fit."""
    from benchhand_core.envelope.bounded import process_store  # noqa: PLC0415
    from benchhand_core.envelope.store import PartFound, RetrieveHandle  # noqa: PLC0415

    truncated = cut.truncated
    if cut.envelope.payload is None or truncated is None or truncated.left_out.findings.error == 0:
        return None
    held = process_store() if store is None else store
    found = held.lookup(context, RetrieveHandle(str(truncated.handle)))
    return found.whole if isinstance(found, PartFound) else None


def _everything(whole: Envelope, truncated: EnvelopeTruncation) -> EnvelopeTruncation:
    """The truncation of a fallback for ``whole``: every finding and the whole payload left out."""
    from benchhand_core.envelope.bounded import left_out_after  # noqa: PLC0415
    from benchhand_core.envelope.store import Cursor  # noqa: PLC0415

    return EnvelopeTruncation(left_out=left_out_after(whole, Cursor()), handle=truncated.handle)


def _start_after(context: CallContext, store: ResultStore | None, handle: str, sent: Envelope) -> None:
    """Start the first retrieved part after a fallback at the saved metadata, then past the whole's errors the
    fallback ``sent`` shows, so no retrieve call returns them twice (FR-054; bead bhn-x46xh)."""
    from benchhand_core.envelope.bounded import process_store  # noqa: PLC0415
    from benchhand_core.envelope.store import Cursor, RetrieveHandle  # noqa: PLC0415
    from benchhand_core.middleware.fallback import shown_of  # noqa: PLC0415

    held = process_store() if store is None else store
    held.set_cursor(context, RetrieveHandle(str(handle)), Cursor(position=shown_of(sent), metadata=(0, 0)))


def marks_later(call: CallState, *, send: bool) -> bool:
    """Whether the findings steps add after the cut carry ``after_cut: true``: on a surface that refreshes, for a
    result that is sent. A job's final result is kept and not sent, and the debug surface neither cuts nor
    refreshes (FR-028; plan A9)."""
    return send and call.context.surface in REFRESHING_SURFACES


def cuts(context: CallContext) -> bool:
    """Whether a call in ``context`` is cut: only one that came through the MCP surface is."""
    return context.surface is Surface.mcp


def refreshes(call: CallState) -> bool:
    """Whether the cut call site refreshes the call's envelope, with the findings the steps added appended: on a
    refreshing surface, for a result that then meets the envelope contract. A malformed result, from a body or a
    step, stays as it is, so outbound validation reports it rather than a refresh repairing it or failing on it
    (spec 011 FR-037)."""
    envelope = call.envelope
    if envelope is None or call.context.surface not in REFRESHING_SURFACES:
        return False
    if not holds_findings(envelope.findings):
        return False
    appended = envelope.model_copy(update={"findings": [*envelope.findings, *call.added]})
    return _meets_contract(appended)


def _meets_contract(envelope: Envelope) -> bool:
    """Whether ``envelope`` holds a list of findings and meets the envelope contract."""
    if not holds_findings(envelope.findings):
        return False
    try:
        return not violations(ENVELOPE_SCHEMA_ID, envelope.to_wire())
    except ValueError:  # a value the wire form can't hold
        return False


def cut(
    call: CallState,
    *,
    refresh: bool,
    send: bool = True,
    store: ResultStore | None = None,
    bound_bytes: int = RESULT_BOUND_BYTES,
) -> None:
    """Refresh the order and guidance of the call's envelope when ``refresh`` holds, the answer of ``refreshes``
    (spec 008 FR-036), then cut it to ``bound_bytes``, the effective ``envelope.result_bound_bytes``, less the
    chain's reserve, when ``send`` holds and the call came through the MCP surface. A job's final result is kept,
    not sent, so its finalise pass gives ``send`` false (spec 011 FR-062). Findings the steps add after this point
    are appended, so they change neither."""
    before = call.envelope
    if before is None:
        return
    rebuilt = _rebuilt(before) if refresh else None
    held = before if rebuilt is None else rebuilt
    if send and cuts(call.context):
        after = _sent(call, held, store, bound_bytes - CHAIN_RESERVE_BYTES)
    else:
        after = held if rebuilt is None else _refreshed(rebuilt)
    if after is not before:
        origin = before if rebuilt is None else rebuilt
        call.finding_owners = owners_after(origin.findings, call.owners_of_findings(), after.findings)
    call.envelope = after


def _sent(call: CallState, envelope: Envelope, store: ResultStore | None, budget: int) -> Envelope:
    """``bound`` of ``envelope`` to ``budget``, or the error that stands in for a cut that raised, with its line in
    the chain log: no exception reaches the transport, and no uncut result goes out in place of the cut."""
    try:
        return bound(envelope, call.context, store, tool=_tool_name(call), budget=budget)
    except Exception as error:  # noqa: BLE001 - FR-063: whatever the cut raises, the reply stays inside the bound
        chain_log.write(call, codes.RESULT_CUT_FAILED, "cut", error)
        return _cut_failed()


def _tool_name(call: CallState) -> str | None:
    """The name of the tool that ran, from its descriptor; None for a call to an unknown tool."""
    return None if call.descriptor is None else call.descriptor.name


def saves(call: CallState, bound_bytes: int, *, send: bool) -> bool:
    """Whether the cut saves the call's envelope for retrieval: it is sent through the MCP surface and, as the cut
    refreshes it, is over ``bound_bytes`` less the chain's reserve. The chain then validates the whole before the
    cut, so the store keeps nothing outbound validation didn't pass (spec 011 FR-037)."""
    from benchhand_core.envelope import bounded  # noqa: PLC0415 - it imports this package

    envelope = call.envelope
    if envelope is None or not send:
        return False
    try:
        return bounded.saves(_rebuilt(envelope) or envelope, call.context, bound_bytes - CHAIN_RESERVE_BYTES)
    except ValueError:  # the builder refuses it, so the cut saves nothing: it fails
        return False


def stamp_bytes(call: CallState, stamp: Callable[[CallState], None]) -> int:
    """The bytes ``stamp``, the provenance step's outbound pass, adds to an envelope of ``call``. It stamps a bare
    envelope on a copy of the call, so the call keeps no change; the stamp holds no part of the envelope, so it adds
    the same bytes to any. A stamp that fails adds none here: the chain gives the call its warning in its place."""
    from benchhand_core.envelope.store import serialise_whole  # noqa: PLC0415 - it imports this package

    bare = Envelope(status=EnvelopeStatus.ok, warm=True, findings=[], next_actions=[])
    probe = copy.copy(call)
    probe.envelope, probe.added, probe.added_owners, probe.finding_owners = bare, [], [], []
    try:
        stamp(probe)
    except Exception:  # noqa: BLE001 - the stamp's own failure is the provenance step's to report
        return 0
    stamped = probe.envelope
    if stamped is None:
        return 0
    return max(0, len(serialise_whole(stamped)) - len(serialise_whole(bare)))


# --- the final envelope ----------------------------------------------------------------------------------------


def repairs_present(call: CallState) -> Counter[str]:
    """The findings outbound validation owns in the call's envelope now, by value, so that ``mark_repairs`` can
    tell the ones a later pass of the step adds."""
    envelope = call.envelope
    if envelope is None or not holds_findings(envelope.findings):
        return Counter()
    owned = zip(envelope.findings, call.owners_of_findings(), strict=True)
    return Counter(finding_identity(finding) for finding, owner in owned if owner == VALIDATION_OWNER)


def mark_repairs(call: CallState, present: Counter[str], *, send: bool) -> None:
    """Mark ``after_cut: true`` on each finding outbound validation wrote into the envelope in the pass that just
    ended: one it owns that ``present``, taken by ``repairs_present`` before the pass, doesn't hold. The saved result
    holds none of them (FR-028; plan A9). Like ``marks_later``, only on a refreshing surface, for a sent result."""
    envelope = call.envelope
    if not marks_later(call, send=send) or envelope is None or not holds_findings(envelope.findings):
        return
    waiting = Counter(present)
    marked: list[finding_schema.Finding] = []
    for finding, owner in zip(envelope.findings, call.owners_of_findings(), strict=True):
        key = finding_identity(finding)
        if owner != VALIDATION_OWNER or finding.after_cut:
            marked.append(finding)
        elif waiting[key] > 0:
            waiting[key] -= 1
            marked.append(finding)
        else:
            marked.append(finding.model_copy(update={"after_cut": True}))
    call.envelope = envelope.model_copy(update={"findings": marked})


# --- what outbound validation withheld --------------------------------------------------------------------------


WITHHELD_KEPT = ("findings", "truncated")
"""The fields of a cut part whose loss in outbound validation leaves the saved whole's own: the saved findings stay
retrievable, and a part's truncation is no field of the whole."""
WITHHELD_STATE = ("status", "warm", "warm_reason")
"""The fields of the validated part the saved whole takes, so that it says it is an error as the part does."""


def withhold(call: CallState, before: Envelope | None, store: ResultStore | None = None) -> None:
    """Remove from the saved whole of a cut result what outbound validation withheld from ``before``, the part it
    checked: a field it left out of the call's envelope, such as the payload of a result that broke its output
    contract, leaves the saved whole too, which takes the validated status. The saved findings stay. So no retrieve
    call returns a part outbound validation rejected (spec 011 FR-037), and the part's truncation counts only what
    remains to retrieve."""
    after = call.envelope
    if before is None or before.truncated is None or after is None or after is before:
        return
    removed = before.model_fields_set - after.model_fields_set - set(WITHHELD_KEPT)
    if not removed and (after.status is not EnvelopeStatus.error or before.status is EnvelopeStatus.error):
        return
    from benchhand_core.envelope.bounded import left_out_after, process_store  # noqa: PLC0415
    from benchhand_core.envelope.store import PartFound, RetrieveHandle  # noqa: PLC0415

    held = process_store() if store is None else store
    handle = RetrieveHandle(str(before.truncated.handle))
    found = held.lookup(call.context, handle)
    if not isinstance(found, PartFound):
        return
    whole = _stripped(found.whole, removed, after)
    held.replace_whole(call.context, handle, whole)
    truncated = after.truncated
    if truncated is not None and str(truncated.handle) == handle:
        left = left_out_after(whole, found.cursor)
        call.envelope = after.model_copy(
            update={"truncated": truncated.model_copy(update={"left_out": left})}
        )


def _stripped(whole: Envelope, removed: set[str], validated: Envelope) -> Envelope:
    """``whole`` without the fields in ``removed`` and with the state of ``validated``; when that breaks the envelope
    contract, the saved findings alone under that state."""
    state = {key: value for key, value in validated.to_wire().items() if key in WITHHELD_STATE}
    kept = {key: value for key, value in whole.to_wire().items() if key not in {*removed, *WITHHELD_STATE}}
    fields = {"next_actions": [], **kept, **state}
    try:
        return Envelope.model_validate(fields)
    except ValueError:
        return Envelope.model_validate({**state, "findings": fields["findings"], "next_actions": []})


def fits(call: CallState, bound_bytes: int, *, send: bool) -> bool:
    """Whether the call's envelope can leave the chain as it is: it isn't sent through the MCP surface, or its
    compact JSON is within ``bound_bytes``, the effective ``envelope.result_bound_bytes`` (FR-063)."""
    envelope = call.envelope
    if envelope is None or not (send and cuts(call.context)):
        return True
    return _within(envelope, bound_bytes)


def refit(call: CallState, bound_bytes: int, store: ResultStore | None = None) -> None:
    """Cut the call's envelope again, after the steps after the cut made it larger than ``bound_bytes``. A result
    never cut, such as a malformed one outbound validation repaired, is saved whole with every finding, none marked
    ``after_cut``, and cut to the bound less the reserve, or sent as its fallback. One already cut, or a fallback,
    becomes the fallback over a new handle of the same saved whole, whose part starts where the part it replaces started
    (the saved whole's beginning for a cut part, the retrieved part's own start for a ``result.retrieve`` reply of that
    whole), past the leading errors the fallback shows, so the findings the part showed are retrieved, each once; the
    fallback shows the later findings that fit
    and counts the others, which the saved whole doesn't hold; one the fallback doesn't show makes the saved whole
    lossy (``mark_lossy``), as a stand-in does, so no digest it names is served whole. A refit that raises gives
    ``chain.result.cut_failed``."""
    before = call.envelope
    if before is None or not holds_findings(before.findings):
        return
    budget = bound_bytes - CHAIN_RESERVE_BYTES
    origin = before
    try:
        if before.truncated is None:
            origin = before.model_copy(update={"findings": [_unmarked(item) for item in before.findings]})
            after = bound(origin, call.context, store, tool=_tool_name(call), budget=budget)
        else:
            after = _fallen_back(call, before, budget, store)
    except Exception as error:  # noqa: BLE001 - FR-063: whatever the cut raises, the reply stays inside the bound
        chain_log.write(call, codes.RESULT_CUT_FAILED, "cut", error)
        after = _cut_failed()
    call.finding_owners = owners_after(origin.findings, call.owners_of_findings(), after.findings)
    call.envelope = after


def enforce(call: CallState, bound_bytes: int, *, send: bool) -> None:
    """The last guard of the bound: an envelope still over ``bound_bytes`` on the MCP surface, whatever made it
    so, leaves as ``chain.result.cut_failed``, never as itself (FR-063)."""
    if fits(call, bound_bytes, send=send):
        return
    chain_log.write(call, codes.RESULT_CUT_FAILED, "cut", ValueError("the result is over the bound"))
    call.envelope = _cut_failed()
    call.finding_owners = [None]


def _within(envelope: Envelope, bound_bytes: int) -> bool:
    try:
        return len(to_json(envelope.to_wire())) <= bound_bytes
    except ValueError:  # a value the wire form can't hold is never sent
        return False


def _unmarked(finding: finding_schema.Finding) -> finding_schema.Finding:
    """``finding`` without ``after_cut``, for a whole that is saved with it."""
    if not finding.after_cut:
        return finding
    fields = finding.model_dump(mode="json", by_alias=True, exclude_unset=True)
    fields.pop("after_cut", None)
    return type(finding).model_validate(fields)


def _fallen_back(call: CallState, envelope: Envelope, budget: int, store: ResultStore | None) -> Envelope:
    """The fallback for ``envelope``, a cut part or a fallback over the bound, over its handle (see ``refit``)."""
    from benchhand_core.envelope.bounded import process_store  # noqa: PLC0415
    from benchhand_core.envelope.store import PartFound, RetrieveHandle  # noqa: PLC0415
    from benchhand_core.middleware.fallback import fallback  # noqa: PLC0415

    truncated = envelope.truncated
    if truncated is None:
        raise ValueError("a result that was never cut has no handle to fall back on")
    later = [item for item in envelope.findings if item.after_cut]
    shown = [item for item in envelope.findings if not item.after_cut and not item.synthetic]
    held = process_store() if store is None else store
    handle = RetrieveHandle(str(truncated.handle))
    envelope = _without_continuation(call, envelope, held, handle)
    found = held.lookup(call.context, handle)
    if isinstance(found, PartFound):
        sent, handle = _fallback_over_saved(call, envelope, budget, later, (held, handle, found))
    else:  # no saved whole answers the handle, which says so: the counts are the part's own, and no code is named
        left = EnvelopeLeftOut(
            findings=_plus(truncated.left_out.findings, shown), payload_bytes=truncated.left_out.payload_bytes
        )
        sent = fallback(envelope, EnvelopeTruncation(left_out=left, handle=handle), budget, later)
    if len(later) > sum(bool(item.after_cut) for item in sent.findings):
        # a finding the chain added is in no part, so nothing of the result was served whole
        held.mark_lossy(call.context, handle, dropped=True)
    return sent


def _without_continuation(call: CallState, envelope: Envelope, store: ResultStore, handle: str) -> Envelope:
    """``envelope`` without the ``result.retrieve`` actions that continue the saved result ``handle`` names. The
    fallback names its own continuation over that result, and one the cut or a retrieve call issued starts past
    what the fallback no longer shows, so a caller following it would skip that. Every other action stays, and the
    handles those actions named stay issued with their cursors."""
    from benchhand_core.envelope.bounded import RETRIEVE_TOOL  # noqa: PLC0415

    def continues(action: EnvelopeNextAction) -> bool:
        named = None if action.arguments is None else action.arguments.get("handle")
        return (
            action.tool == RETRIEVE_TOOL
            and isinstance(named, str)
            and (named == handle or store.same_result(call.context, named, handle))
        )

    kept = [action for action in envelope.next_actions if not continues(action)]
    if len(kept) == len(envelope.next_actions):
        return envelope
    return envelope.model_copy(update={"next_actions": kept})


def _fallback_over_saved(
    call: CallState,
    envelope: Envelope,
    budget: int,
    later: Sequence[finding_schema.Finding],
    saved_part: tuple[ResultStore, RetrieveHandle, PartFound],
) -> tuple[Envelope, RetrieveHandle]:
    """The fallback for ``envelope`` over the saved whole its handle names, and the new handle the fallback names.
    The fallback's part starts where the part it replaces started (``_part_start``), then past the leading errors
    the fallback shows, so no retrieve call returns them twice (FR-054; beads bhn-x46xh, bhn-f19yb). A handle
    already issued keeps its cursor: a retry of the call that issued it gets that handle back, so rewriting it would
    rewind a continuation a caller already holds. The fallback gets its own part's handle, issued at that start."""
    from benchhand_core.envelope.bounded import left_out_after  # noqa: PLC0415
    from benchhand_core.envelope.store import Cursor  # noqa: PLC0415
    from benchhand_core.middleware.fallback import fallback, shown_of  # noqa: PLC0415

    held, handle, found = saved_part
    start = _part_start(call, held, handle) or Cursor(metadata=(0, 0))
    left = left_out_after(found.whole, start)
    saved = list(found.whole.findings[start.position :])
    # The errors the fallback shows set where its part starts, so it is built first over the handle it replaces.
    # Every handle has the same length, so the fallback over the new one shows the same errors.
    draft = fallback(envelope, EnvelopeTruncation(left_out=left, handle=handle), budget, later, left=saved)
    after = replace(start, position=start.position + shown_of(draft))
    issued = held.issue_part(call.context, handle, found.part, after)
    if issued is None:
        raise ValueError("the saved result has its most handles, so the fallback has none to name")
    sent = fallback(envelope, EnvelopeTruncation(left_out=left, handle=issued), budget, later, left=saved)
    if shown_of(sent) != shown_of(draft):
        raise ValueError("the fallback over its new handle shows other errors than its part starts past")
    return sent, issued


def _part_start(call: CallState, store: ResultStore, handle: str) -> Cursor | None:
    """Where the part a ``result.retrieve`` call returned starts in its saved whole, for the fallback over ``handle``
    that replaces it: the fallback shows none of the part's findings, so its handle starts again there and no finding
    is served twice or skipped (bead bhn-f19yb). None for any other call, when the handle it named is no longer held,
    or when it names another saved whole than ``handle``, as when the cut saved the reply anew: the fallback then
    starts at the saved whole's beginning, as a cut part's does."""
    from benchhand_core.envelope.bounded import RETRIEVE_TOOL  # noqa: PLC0415
    from benchhand_core.envelope.store import PartFound  # noqa: PLC0415

    if _tool_name(call) != RETRIEVE_TOOL or call.arguments is None:
        return None
    requested = call.arguments.get("handle")
    if not isinstance(requested, str) or not store.same_result(call.context, requested, handle):
        return None
    named = store.lookup(call.context, requested)
    return named.cursor if isinstance(named, PartFound) else None


def _plus(
    counts: EnvelopeLeftOutFindings, findings: Iterable[finding_schema.Finding]
) -> EnvelopeLeftOutFindings:
    by = Counter(item.severity for item in findings)
    return EnvelopeLeftOutFindings(
        error=counts.error + by[Severity.error],
        warning=counts.warning + by[Severity.warning],
        info=counts.info + by[Severity.info],
    )


def _cut_failed() -> Envelope:
    message = "The result could not be cut to fit the bound, so none of it is sent. The command line prints it whole."
    finding = codes.chain_finding(codes.RESULT_CUT_FAILED, Severity.error, "chain.result", message)
    return Envelope(
        status=EnvelopeStatus.error,
        warm=True,
        warm_reason=NO_PROVIDER_RAN,
        findings=[finding],
        next_actions=[],
    )


def _rebuilt(envelope: Envelope) -> Envelope | None:
    """``envelope`` with each finding rebuilt through its model's validation, so a wire-valid finding that skipped
    it, with a string where the enum belongs, sorts like any other. None when a finding fails the rebuild, so the
    result is left for outbound validation."""
    try:
        rebuilt = [
            type(finding).model_validate(finding.model_dump(mode="json", exclude_unset=True, warnings=False))
            for finding in envelope.findings
        ]
    except ValueError:  # a finding its model refuses
        return None
    return envelope.model_copy(update={"findings": rebuilt})


def _refreshed(envelope: Envelope) -> Envelope:
    """``envelope`` with its order and guidance re-derived, or as it is when the builder refuses it."""
    try:
        return refresh_guidance(envelope)
    except ValueError:
        return envelope
