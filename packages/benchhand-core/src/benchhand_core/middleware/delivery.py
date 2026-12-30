# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the chain notes once an MCP reply is final: the digest of a result it served whole (bead ``bhn-06otg``).

``deliver`` runs after the commit pass, on the envelope that leaves the chain. For a tool that ``BINDING_FIELDS``
names, it marks the payload's digest served to the call's project and session (``Delivered``) when the envelope is
``ok`` and either the tool's whole result, with no ``truncated``, or the last part of its saved whole that
``result.retrieve`` returns, with no ``truncated``, and no part of that whole was lossy, by a stand-in or by a finding
a refit left out. Each part's handle is issued only by the part before it, so a last part is served only after every earlier one. Anything else marks nothing: a
cut part, a fallback, a refusal, an error, a part with a stand-in and a whole that outbound validation stripped of its
payload. A job's final result is kept, not sent, so the chain doesn't call it there."""

from __future__ import annotations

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
    tool, whole = served
    field = BINDING_FIELDS.get(tool)
    payload = whole.payload
    if field is None or whole.status is not EnvelopeStatus.ok or not isinstance(payload, dict):
        return
    digest = payload.get(field)
    if isinstance(digest, str):
        held.delivered.mark(call.context, tool, digest)


def _served(call: CallState, envelope: Envelope, store: ResultStore) -> tuple[str, Envelope] | None:
    """The tool and the whole result ``envelope`` completes: itself, or the saved whole of a last retrieved part
    that no part of was lossy; None when it completes none."""
    from benchhand_core.envelope.bounded import RETRIEVE_TOOL  # noqa: PLC0415 - it imports this package
    from benchhand_core.envelope.store import PartFound  # noqa: PLC0415 - it imports this package

    tool = call.descriptor.name if call.descriptor is not None else None
    if tool != RETRIEVE_TOOL:
        return None if tool is None else (tool, envelope)
    request = call.input
    part = envelope.payload
    if not isinstance(request, RetrieveRequest) or not isinstance(part, dict) or part.get("lossy"):
        return None
    found = store.lookup(call.context, request.handle)
    if not isinstance(found, PartFound) or found.lossy or found.tool is None:
        return None
    return found.tool, found.whole
