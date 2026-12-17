# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``result.retrieve`` tool body (spec 008, FR-039, FR-040; spec 011, FR-058, FR-069).

The body hands the call's validated handle and the call's own context to ``envelope.retrieve.retrieve``, which reads
the saved result for that project and session. The project and the session come from the context the chain was
called with, never from the arguments. The body validates, audits, stamps and finalises nothing: spec 011's chain
does that for every tool, and its call to ``bound()`` cuts the part like any other result.

The body reads the store the chain's cut saves into (``ChainSlots.store``), the process's store when the chain holds
none, and sizes the part so that, once the chain stamps it, it fits the cut's budget, the run's result bound less
the chain's reserve (``CallState.reply``). So the cut never cuts a retrieved part again, and each handle a part
carries names the next part of the original tool's result."""

from __future__ import annotations

from benchhand_contracts.models.envelope.retrieve_schema import RetrieveRequest

from benchhand_core.envelope.retrieve import retrieve
from benchhand_core.middleware import CallState, Envelope, ToolBody

__all__ = ["TOOL", "result_retrieve_body"]

TOOL = "result.retrieve"


def result_retrieve_body() -> ToolBody:
    """The body of ``result.retrieve``."""

    def body(call: CallState) -> Envelope:
        request = call.input
        if not isinstance(request, RetrieveRequest):
            raise TypeError("result.retrieve runs only on its validated arguments")
        reply = call.reply
        if reply is None:  # outside a chain: the process's store and the whole bound
            return retrieve(call.context, request.handle)
        return retrieve(call.context, request.handle, store=reply.store, budget=reply.room())

    return body
