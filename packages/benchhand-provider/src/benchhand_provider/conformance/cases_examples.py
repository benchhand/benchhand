# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The example cases: each invalid example of the schema, and each mutation of a valid message the host sends.

The example cases come from the packaged fixtures, which ``tools/gen`` generates from the ``examples`` in
the schema (protocol section 11). Every valid example of a message the host sends must be accepted. Of the
generated invalid mutations, ``add-unknown-property`` must be accepted too, because a receiver ignores
unknown fields (section 9; the schemas describe what a sender may send), and every other one refused with
the matching protocol error.
"""

from __future__ import annotations

import copy
import functools
import time
from collections.abc import Callable
from typing import Any

from benchhand_contracts import schema_at

from .. import contract, framing
from . import messages, watch
from .kit import REFUSALS, Case, Kit, nondeterministic, outcome, registrar
from .messages import ROOT, Invalid
from .session import CaseFailure, CaseIncomplete, Reply, Session, expect_error

CASES: list[Case] = []
case = registrar(CASES)


def _onto_scratch(kit: Kit, session: Session, method: str, params: Any) -> Any:
    """``params`` with its string ``projectRoot`` and ``outDir`` moved onto the session's project root."""
    if not isinstance(params, dict):
        return params
    fresh = kit.hook_params(session, method)
    moved = messages.Message(copy.deepcopy(params))  # the example's own params, moved
    moved.source = params.source if isinstance(params, messages.Message) else fresh.source
    for key in ("projectRoot", "outDir"):
        if isinstance(moved.get(key), str):
            moved[key] = fresh[key]
    return moved


HOST_SENT = frozenset({"Request", "Notification", "InitializeParams", "HookParamsBase", "CancelParams"})
"""The definitions of messages a host sends, or of their params, whose invalid examples the kit puts to the
provider. The root schema's own invalid examples are sent when they mutate a request, and a hook's own params
and input definitions (``hook_definitions``) when the provider declares the hook. Every other invalid example
is a message a provider sends, or a part of one, and the kit's own validator refuses it (``schema-refusals``)."""


def hook_definitions(method: str) -> tuple[str, ...]:
    """The params definition of ``method``, then the definition its ``input`` refers to, if it has one."""
    definition = contract.params_definition(method)
    schema = schema_at(contract.schema_id(definition))
    ref = schema.get("properties", {}).get("input", {}).get("$ref", "")
    return (definition, ref.rpartition("/")[2]) if ref.startswith("#/$defs/") else (definition,)


def live(invalid: Invalid) -> bool:
    """Whether a case sends ``invalid`` to the provider (a hook's own examples, when it declares the hook)."""
    if invalid.definition == ROOT:
        return isinstance(invalid.source, dict) and {"id", "method"} <= set(invalid.source)
    hooks = {d for method in contract.HOOK_METHODS for d in hook_definitions(method)}
    return invalid.definition in HOST_SENT or invalid.definition in hooks


def _live(definition: str) -> list[Invalid]:
    return [i for i in messages.invalid_examples() if i.definition == definition]


def refusals() -> list[tuple[Invalid, str]]:
    """Each invalid example of the schema with the schema path the kit's validator refuses it at (SC-012).

    Every one is refused, and refused with a schema path. A receiver drops the unknown fields of a closed
    object first (protocol section 9), so what is left of the generated unknown-property mutation is valid,
    and every other mutation stays invalid. Raises :class:`CaseFailure` for an example that isn't."""
    found = []
    for invalid in messages.invalid_examples():
        definition = "" if invalid.definition == ROOT else invalid.definition
        if not contract.check(definition, invalid.instance):
            raise CaseFailure(f"{invalid.describe()} isn't refused")
        variant = _variant(invalid)
        violations = contract.check(variant, invalid.instance)
        if not violations or not violations[0].schema_path:
            raise CaseFailure(f"{invalid.describe()} isn't refused with a schema path")
        _, left = contract.receive(variant, invalid.instance)
        if invalid.tolerated == bool(left):
            what = "accepted once its unknown field is dropped" if invalid.tolerated else "still invalid"
            raise CaseFailure(f"{invalid.describe()} must be {what}")
        found.append((invalid, violations[0].schema_path))
    return found


def _variant(invalid: Invalid) -> str:
    """The definition a receiver reads ``invalid`` as. The root schema is a choice between the four
    envelopes, which can't drop an unknown field of one of them, so a root example is read as its own."""
    if invalid.definition != ROOT:
        return invalid.definition
    source = invalid.source
    if "method" in source:
        return "Request" if "id" in source else "Notification"
    return "SuccessResponse" if "result" in source else "ErrorResponse"


def schema_fragment(path: Any) -> Any:
    """A schema path in the protocol schema as its ``#/...`` fragment. A provider may send the absolute URI
    or the fragment (protocol section 9), so the kit compares both forms as one. Any other value is kept."""
    if isinstance(path, str) and path.startswith(contract.PROTOCOL_SCHEMA_ID + "#/"):
        return path.removeprefix(contract.PROTOCOL_SCHEMA_ID)
    return path


def expect_refusal(reply: dict[str, Any], code: str, what: str, definition: str, sent: Any) -> None:
    """``reply`` refuses ``sent`` with ``code``, and names in ``data.detail.schemaPath`` the schema path of a
    violation of ``sent`` against ``$defs/<definition>`` (protocol section 9: a violation is a typed error
    with the schema path). The path is the absolute URI or the ``#/...`` fragment of the protocol schema."""
    error = expect_error(reply, code, what)
    detail = error["data"].get("detail")
    path = detail.get("schemaPath") if isinstance(detail, dict) else None
    paths = sorted({schema_fragment(v.schema_path) for v in contract.receive(definition, sent)[1]})
    if schema_fragment(path) not in paths:
        raise CaseFailure(
            f"{what} must carry the schema path of its violation in data.detail.schemaPath "
            f"({' or '.join(paths)}), not {path!r}"
        )


@case("schema-refusals", "every invalid example of the schema is refused with its schema path")
def schema_refusals(kit: Kit) -> str:
    found = refusals()
    sent = sum(live(invalid) for invalid, _ in found)
    return f"{len(found)} invalid examples refused, {sent} of them also sent to the provider"


def _transplant(invalid: Invalid, onto: dict[str, Any]) -> messages.Message:
    """``onto`` with the one top-level field ``invalid`` mutates set to its mutated value, or removed. The
    copy keeps the invalid example as its source."""
    key = invalid.pointer.removeprefix("/")
    moved = messages.Message(copy.deepcopy(onto))
    moved.source = invalid.instance.source
    if key in invalid.instance:
        moved[key] = copy.deepcopy(invalid.instance[key])
    else:
        moved.pop(key, None)
    return moved


def _answer(kit: Kit, session: Session, message: Any) -> tuple[dict[str, Any], Any]:
    """Send a request example on a fresh id, with its paths on scratch; the reply and what was sent. A
    message without an integer id can only be answered with a null id."""
    message = copy.deepcopy(message)
    method = message.get("method") if isinstance(message, dict) else None
    request_id = None
    if isinstance(message, dict) and framing.is_integer(message.get("id")):
        request_id = message["id"] = session.next_id()
        if method in contract.HOOK_METHODS and isinstance(message.get("params"), dict):
            message["params"] = _onto_scratch(kit, session, str(method), message["params"])
        session.expect(
            request_id, method if isinstance(method, str) else "x-conformance/invalid", message.get("params")
        )
    else:
        session.expect_null_id()
    session.send(message, check=False)
    seconds = (
        kit.timers.hook_seconds(str(method)) if method in contract.HOOK_METHODS else kit.timers.cancel_grace
    )
    if request_id is None:
        return session.take_null_id_error(f"a request without an integer id: {message!r:.80}"), message
    reply = session.response(request_id, time.monotonic() + seconds)
    if reply is None:
        raise CaseFailure(f"provider-timeout: no answer to {method} within {seconds:g} s")
    return reply.message, message


def _code(reply: dict[str, Any]) -> str:
    return Reply(reply, 0.0, 0).code


@case(
    "request-examples",
    "each Request example's mutations: unknown fields ignored, the rest invalid-request with its schema path",
)
def request_examples(kit: Kit) -> str:
    sent = [i for i in messages.invalid_examples() if i.definition in (ROOT, "Request") and live(i)]
    with kit.ready() as (session, _):
        for invalid in sent:
            expected = _code(_answer(kit, session, invalid.source)[0])
            reply, message = _answer(kit, session, invalid.instance)
            got = _code(reply)
            if invalid.tolerated and got != expected:
                raise CaseFailure(
                    f"a {invalid.describe()} got {got}, the example {expected}: "
                    "unknown fields are ignored (section 9)"
                )
            if not invalid.tolerated:
                expect_refusal(reply, "invalid-request", f"a {invalid.describe()}", "Request", message)
        session.sentinel()
    return f"{len(sent)} requests"


def _initialize_reply(kit: Kit, params: Any) -> dict[str, Any]:
    with kit.session() as session:
        return kit.initialize_reply(session, params)


def _accepted_code(kit: Kit, params: Any) -> str:
    """What an acceptable InitializeParams must get: a result, or ``required-feature-missing`` when it
    doesn't offer a feature the provider requires (protocol section 3)."""
    required = kit.first_result()["features"]["required"]
    capabilities = params.get("capabilities") if isinstance(params, dict) else None
    offered = capabilities.get("features", []) if isinstance(capabilities, dict) else []
    return "required-feature-missing" if any(f not in offered for f in required) else "result"


@case(
    "initialize-examples",
    "InitializeParams examples and unknown fields are accepted; other mutations invalid-params with the path",
)
def initialize_examples(kit: Kit) -> str:
    valid = messages.valid_examples("InitializeParams")
    invalid = _live("InitializeParams")
    for example in valid:
        code, expected = _code(_initialize_reply(kit, example)), _accepted_code(kit, example)
        if code != expected:
            raise CaseFailure(f"the InitializeParams example must get {expected}, not {code}")
    for mutation in invalid:
        reply = _initialize_reply(kit, mutation.instance)
        if not mutation.tolerated:
            expect_refusal(
                reply, "invalid-params", mutation.describe(), "InitializeParams", mutation.instance
            )
        elif _code(reply) != _accepted_code(kit, mutation.instance):
            raise CaseFailure(
                f"{mutation.describe()} must get {_accepted_code(kit, mutation.instance)}, not {_code(reply)}"
            )
    with kit.session() as session:
        params = kit.initialize_params(session)
        for key in ("host", "capabilities", "limits"):
            params[key]["x-conformance-unknown"] = True
        reply = kit.initialize_reply(session, params)
        if "error" in reply:
            raise CaseFailure(
                f"unknown fields in host, capabilities and limits got {reply['error']['data']['code']}"
            )
    return f"{len(valid)} valid, {len(invalid)} mutations, nested unknown fields"


def _sameoutcome(reply: Reply, unmutated: Reply) -> bool:
    """Whether two calls ended alike: the same outcome, or only the same reply code when the first call's
    result is marked nondeterministic."""
    if nondeterministic(unmutated):
        return reply.code == unmutated.code
    return outcome(reply) == outcome(unmutated)


def _judge_mutation(  # noqa: PLR0913 - the call, the mutation and its unmutated params
    kit: Kit, session: Session, method: str, mutation: Invalid, params: Any, unmutated: Any
) -> None:
    """A tolerated mutation ends like the same call without its unknown field (``unmutated``), since the
    field is ignored (section 9). Any other gets ``invalid-params`` with its schema path."""
    what = f"{method} with {mutation.describe()}"
    if not mutation.tolerated:
        reply = kit.checked_call(session, method, params, check=False)
        expect_refusal(reply.message, "invalid-params", what, contract.params_definition(method), params)
        return
    expected = kit.checked_call(session, method, unmutated)
    reply = kit.checked_call(session, method, params, check=False)
    if not _sameoutcome(reply, expected):
        raise CaseFailure(
            f"{what} got {outcome(reply)}, the same params without it {outcome(expected)}: "
            "unknown fields are ignored (section 9)"
        )


def _own_examples(kit: Kit, session: Session, method: str) -> int:
    """The invalid examples of the hook's own params, moved onto scratch, and of its own input, sent as
    the input of its params. Each tolerated one is compared with its source example. The number sent."""
    sent = 0
    for position, definition in enumerate(hook_definitions(method)):
        for mutation in _live(definition):
            if position == 0:
                params = _onto_scratch(kit, session, method, mutation.instance)
                unmutated = _onto_scratch(kit, session, method, mutation.source)
            else:
                params, unmutated = kit.hook_params(session, method), kit.hook_params(session, method)
                params["input"], unmutated["input"] = mutation.instance, mutation.source
            _judge_mutation(kit, session, method, mutation, params, unmutated)
            sent += 1
    return sent


@case(
    "hook-examples",
    "each hook accepts its example params and unknown fields, and refuses other mutations with the path",
)
def hook_examples(kit: Kit) -> str:
    invalid = _live("HookParamsBase")
    hooks = kit.declared_hooks()
    own = []
    with kit.ready() as (session, _):
        for method in hooks:
            reply = kit.checked_call(session, method, kit.hook_params(session, method))
            if reply.code in REFUSALS:
                raise CaseFailure(f"{method} refused its example params with {reply.code}")
            for mutation in invalid:
                params = _transplant(mutation, kit.hook_params(session, method))
                _judge_mutation(kit, session, method, mutation, params, kit.hook_params(session, method))
            own.append(f"{method} {_own_examples(kit, session, method)}")
    return f"{len(hooks)} hooks, 1 valid and {len(invalid)} mutations each; their own: {', '.join(own)}"


def _slow_call(kit: Kit, session: Session, method: str) -> tuple[int, watch.Snapshot]:
    """A fresh slow call, the only request in flight, still unanswered ``probe_deadline`` after it was sent.
    Raises :class:`CaseIncomplete` when it was answered by then: it is too quick to aim a cancel at."""
    before = watch.snapshot(session.watch_roots)
    request_id = session.request(method, kit.hook_params(session, method, "slow"))
    if session.response(request_id, time.monotonic() + kit.probe_deadline) is not None:
        raise CaseIncomplete(f"the slow {method} finished within the {kit.probe_deadline:g} s probe deadline")
    return request_id, before


def _aimed_notification(session: Session, message: Any, request_id: int) -> None:
    message["params"] = messages.cancel_params(request_id)
    session.send(message, check=False)


def _unaimed_params(session: Session, params: Any, _request_id: int) -> None:
    session.notify("$/cancelRequest", params, check=False)  # no usable id: it can name no request


def _malformed_cancels(session: Session) -> list[tuple[str, Callable[[int], None]]]:
    """Each malformed ``$/cancelRequest``, as what it is and how to send it at a request id."""
    found: list[tuple[str, Callable[[int], None]]] = [
        (f"a {m.describe()}", functools.partial(_aimed_notification, session, m.instance))
        for m in _live("Notification")
        if not m.tolerated
    ]
    found += [
        (f"a $/cancelRequest with {m.describe()}", functools.partial(_unaimed_params, session, m.instance))
        for m in _live("CancelParams")
        if not m.tolerated
    ]
    return found


def _left_running(kit: Kit, session: Session, method: str, what: str, send: Callable[[int], None]) -> bool:
    """A fresh slow call gets ``what``, sent by ``send``, and is still unanswered a cancel grace later; a
    valid cancel then ends it, so one request is in flight at a time (section 8, ``maxInFlight``).

    ``request-cancelled`` in that time fails: only a cancel ends a call so. Any other answer is False: the
    call may have finished on its own or been stopped by ``what``, and timing can't tell them apart."""
    request_id, before = _slow_call(kit, session, method)
    send(request_id)
    reply = session.response(request_id, time.monotonic() + kit.timers.cancel_grace)
    if reply is None:
        session.cancel_and_wait(request_id, f"a cancelled {method}")
    elif reply.code == "request-cancelled":
        raise CaseFailure(f"{what} cancelled request {request_id}: an invalid notification is ignored")
    session.judge_call(request_id, before)
    return reply is None


def _cancelled_with_unknown_fields(kit: Kit, session: Session, method: str) -> None:
    """A fresh slow call gets the cancel with unknown fields in the envelope and the params, and answers
    within the cancel grace: the fields are ignored (section 9)."""
    request_id, before = _slow_call(kit, session, method)
    (cancel,) = [m.instance for m in _live("Notification") if m.tolerated]
    (cancel["params"],) = [m.instance for m in _live("CancelParams") if m.tolerated]
    cancel["params"]["id"] = request_id
    session.send(cancel, check=False)
    if session.response(request_id, time.monotonic() + kit.timers.cancel_grace) is None:
        session.kill()
        raise CaseFailure(
            f"provider-timeout: a $/cancelRequest with unknown fields got {method} no answer within the "
            f"{kit.timers.cancel_grace:g} s cancel grace: unknown fields are ignored (section 9)"
        )
    session.judge_call(request_id, before)


@case(
    "cancel-examples",
    "a malformed $/cancelRequest aimed at a call in flight leaves it running; one with unknown fields cancels",
)
def cancel_examples(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    kit.need_input(method, "slow")
    with kit.ready() as (session, _):
        malformed = _malformed_cancels(session)
        unclear = [what for what, send in malformed if not _left_running(kit, session, method, what, send)]
        _cancelled_with_unknown_fields(kit, session, method)
        session.sentinel()
    if unclear:
        raise CaseIncomplete(
            f"the slow {method} was answered within the {kit.timers.cancel_grace:g} s cancel grace after "
            f"{'; '.join(unclear)}, so timing can't tell whether it kept running and finished or was stopped; "
            "a `slow` input that runs until it is cancelled settles it"
        )
    return (
        f"{len(malformed)} malformed each left a fresh call running, then 1 with unknown fields cancelled one"
    )
