# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An ``op_id`` the server makes when a write call leaves it out (bead bhn-9rd01).

A write names its attempt with an ``op_id``, a ULID: a retry with the same one returns the first reply and writes
nothing. Asking every caller to make a ULID cost an agent a hand-written generator in each script, for a retry it
seldom needs. The seven write tools, ``flow.advance``, ``flow.loop_back``, ``record.approve_decision``,
``record.write_decision``, ``record.write_exploration``, ``version.restore`` and ``version.save``, take ``op_id`` as optional: the body runs on the one the call
gave, or on a new one made here, and the envelope carries the one it ran on as ``op_id``. A made id reaches the
caller only in that result, so a call whose reply is lost isn't safe to retry: the same call sent again gets another
id and runs as a new write. A caller that may retry gives its own ``op_id`` before the first attempt, and the tools'
``idempotentHint`` is false. The chain's validation step leaves arguments as sent, so the wrapper is the body's first
step, not the chain's."""

from __future__ import annotations

from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.project.ulid import new_ulid

__all__ = ["minting", "minting_op_id", "op_id_of"]


def op_id_of(arguments: object) -> str:
    """The ``op_id`` a write tool's body runs on: the call's own, or the one :func:`minting_op_id` put in its
    arguments. A body reached without the wrapper and without an ``op_id`` is a wiring bug, not a caller's."""
    op_id = getattr(arguments, "op_id", None)
    if not isinstance(op_id, str):
        raise TypeError("a write tool runs only on an op_id, given or made by minting_op_id")
    return op_id


def minting_op_id(body: ToolBody) -> ToolBody:
    """``body`` run on the call's ``op_id``, or a new ULID when the call gave none, with the envelope reporting the
    one it ran on."""

    def wrapped(call: CallState) -> Envelope:
        given = call.input
        if given is None:
            return body(call)
        op_id = getattr(given, "op_id", None)
        if op_id is None:
            op_id = new_ulid()
            call.input = given.model_copy(update={"op_id": op_id})
        try:
            envelope = body(call)
        finally:
            call.input = given
        return envelope.model_copy(update={"op_id": op_id})

    return wrapped


def minting(factory: BodyFactory) -> BodyFactory:
    """``factory`` whose body makes the ``op_id`` a call left out; the area modules of the seven write tools wrap
    their factories with it."""

    def wrapped(inputs: RunInputs) -> ToolBody:
        return minting_op_id(factory(inputs))

    return wrapped
