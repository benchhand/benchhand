# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``result.retrieve`` tool body (spec 008, FR-039, FR-040; spec 011, FR-058, FR-069).

The body hands the call's validated handle and the call's own context to ``envelope.retrieve.retrieve``, which reads
the saved result for that project and session. The project and the session come from the context the chain was
called with, never from the arguments. The body validates, audits, stamps and finalises nothing: spec 011's chain
does that for every tool, and its call to ``bound()`` cuts the part like any other result.

STUB(bhn-ozek): the part is sized to the whole result bound. When the chain's call to ``bound()`` passes its
budget, the bound less the chain's reserve, this body must size the part to that budget."""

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
        return retrieve(call.context, request.handle)

    return body
