# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the chain notes once an MCP reply is final: the digest of a result it served whole (bead ``bhn-06otg``).

``deliver`` runs after the commit pass, on the envelope that leaves the chain. For a tool that ``BINDING_FIELDS``
names, it marks the payload's digest served to the call's project and session (``Delivered``) when the envelope is
``ok`` and either the tool's whole result, with no ``truncated``, or the last part of its saved whole that
``result.retrieve`` returns, with no ``truncated``, and no part of that whole was lossy, by a stand-in or by a finding
a refit left out. Each part's handle is issued only by the part before it, so a last part is served only after every
earlier one. Anything else marks nothing: a cut part, a fallback, a refusal, an error, a part with a stand-in and a
whole that outbound validation stripped of its payload. The last part of a saved whole that records a refit's dropped
findings notes its digest as dropped (``Delivered.mark_dropped``), so the tool that takes it can say why it refuses it.
A page of a paged read (``record.read`` past the result bound, bead ``bhn-j971k``) carries only part of the text, so it
notes nothing, though the digest it names is the whole file's: a reader who saw a page hasn't seen what the digest
binds. A job's final result is kept, not sent, so the chain doesn't call it there."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.envelope.retrieve_schema import RetrieveRequest

from benchhand_core.middleware.bounding import cuts
from benchhand_core.middleware.step import CallState, Envelope

if TYPE_CHECKING:
    from benchhand_core.envelope.store import ResultStore


def deliver(call: CallState, store: ResultStore | None = None) -> None:
    """Mark the digest the call's final envelope served whole, if it served one (see the module's docstring), in
    ``store``, the process's store unless the chain holds its own."""
    envelope = call.envelope
    if envelope is None or call.descriptor is None or not cuts(call.context):
        return
    if envelope.status is not EnvelopeStatus.ok or envelope.truncated is not None:
        return
    # Both import the result store, which imports this package, so they load when a reply is final.
    from benchhand_core.envelope.bounded import process_store  # noqa: PLC0415
    from benchhand_core.envelope.delivered import BINDING_FIELDS  # noqa: PLC0415

    held = process_store() if store is None else store
    try:
        served = _served(call, envelope, held)
    except Exception:  # noqa: BLE001 - no note reaches the transport: one that fails credits nothing, so it fails safe
        return
    if served is None:
        return
    field = BINDING_FIELDS.get(served.tool)
    payload = served.whole.payload
    if field is None or served.whole.status is not EnvelopeStatus.ok or not isinstance(payload, dict):
        return
    digest = payload.get(field)
    if not isinstance(digest, str) or _is_page(payload):
        return
    if not served.lossy:
        held.delivered.mark(call.context, served.tool, digest)
    elif served.dropped:
        held.delivered.mark_dropped(call.context, served.tool, digest)


def _is_page(payload: dict[str, object]) -> bool:
    """Whether ``payload`` is one page of a paged read: it starts past the first byte or names a next page."""
    return "next_offset" in payload or bool(payload.get("offset"))


@dataclass(frozen=True)
class _Completed:
    """The whole result a final envelope completes, and whether it was lossy, and if a refit dropped findings."""

    tool: str
    whole: Envelope
    lossy: bool = False
    dropped: bool = False


def _served(call: CallState, envelope: Envelope, store: ResultStore) -> _Completed | None:
    """The whole result ``envelope`` completes: itself, or the saved whole of a last retrieved part, lossy or not;
    None when it completes none."""
    from benchhand_core.envelope.bounded import RETRIEVE_TOOL  # noqa: PLC0415 - it imports this package
    from benchhand_core.envelope.store import PartFound  # noqa: PLC0415 - it imports this package

    tool = call.descriptor.name if call.descriptor is not None else None
    if tool != RETRIEVE_TOOL:
        return None if tool is None else _Completed(tool, envelope)
    request = call.input
    part = envelope.payload
    if not isinstance(request, RetrieveRequest) or not isinstance(part, dict):
        return None
    found = store.lookup(call.context, request.handle)
    if not isinstance(found, PartFound) or found.tool is None:
        return None
    return _Completed(
        found.tool, found.whole, lossy=bool(part.get("lossy")) or found.lossy, dropped=found.dropped
    )
