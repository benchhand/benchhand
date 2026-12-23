# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The call cases: calls and their answers, coverage, concurrency, cancel, timeout, end of input and shutdown."""

from __future__ import annotations

import time
from typing import Any

from . import expect, messages, watch
from .kit import UNTESTABLE_INPUT, Case, Kit, nondeterministic, normalized, outcome, registrar
from .session import CaseFailure, CaseIncomplete, CaseNotApplicable, Reply, Session, SuiteError, expect_error

CASES: list[Case] = []
case = registrar(CASES)


@case(
    "call",
    "each hook answers each of its call inputs with a result in time, writes only what it lists, and repeats it",
)
def call(kit: Kit) -> str:
    notes, untested = [], []
    with kit.ready() as (session, _):
        _require_fixture_hooks(kit)
        for method in kit.declared_hooks():
            for index in range(kit.call_count(method)):
                name = method if kit.call_count(method) == 1 else f"{method} (call {index + 1})"
                note = _call_twice(kit, session, method, name, index)
                (untested if note.startswith(_UNTESTED) else notes).append(note.removeprefix(_UNTESTED))
    if untested:
        raise CaseIncomplete(f"the call input couldn't be tested: {'; '.join(untested)} (--inputs)")
    return "; ".join(notes)


_UNTESTED = "untested: "


def _require_fixture_hooks(kit: Kit) -> None:
    """Every hook the inputs file gives a ``call`` input was declared: a provider may declare a subset of its
    manifest, but one that drops a hook with a fixture would otherwise pass without that fixture ever running."""
    declared = set(kit.declared_hooks())
    missing = [m for m, entry in kit.inputs.items() if "call" in entry and m not in declared]
    if missing:
        raise CaseFailure(
            f"the inputs file gives a call input to {', '.join(sorted(missing))}, which initialize didn't "
            "declare, so its fixtures never ran"
        )


def _call_twice(kit: Kit, session: Session, method: str, name: str, index: int) -> str:
    """One call input put twice: its outcome as a note, ``untested: ...`` when the provider can't take it. Each
    reply must be a result that answers the input (``expect.result_problem``); the second reply too, so an error
    or an empty result there fails. A ``nondeterministic`` result is exempt from the equality of the two and
    from nothing else."""
    first_params = _valid_params(kit, session, method, name, index)
    first = kit.checked_call(session, method, first_params)
    if first.code in UNTESTABLE_INPUT:
        return f"{_UNTESTED}{name}: {first.code}"
    _expect_answer(kit, method, f"{name}", index, first, first_params)
    second_params = _valid_params(kit, session, method, name, index)
    second = kit.checked_call(session, method, second_params)
    _expect_answer(kit, method, f"{name}, the second time", index, second, second_params)
    if not nondeterministic(first) and normalized(first, first_params) != normalized(second, second_params):
        raise CaseFailure(f"{name} gave different results for the same request (section 4, reproducible)")
    return f"{name}: {outcome(first)}"


def _valid_params(kit: Kit, session: Session, method: str, name: str, index: int) -> dict[str, Any]:
    """Params for one put of the call input, which must be a valid typed input once expanded: each put is
    expanded afresh, with its own ``outDir``."""
    params = kit.hook_params(session, method, index=index)
    given = kit.input_for(method, "call", index)
    if given is not None and (problem := expect.input_problem(method, params["input"])) is not None:
        raise SuiteError(f"the call input of {name} isn't a valid {method} input: {problem} (--inputs)")
    return params


def _expect_answer(  # noqa: PLR0913 - the call, its reply and its params
    kit: Kit, method: str, name: str, index: int, reply: Reply, params: dict[str, Any]
) -> None:
    """``reply`` is a result that answers the call input: its typed ``output`` and what the inputs file expects."""
    if reply.code != "result":
        raise CaseFailure(f"{name} failed: {reply.code}: {reply.message['error']['message']}")
    expected = kit.expectation(method, index, params)
    if (problem := expect.result_problem(method, reply.message["result"], expected)) is not None:
        raise CaseFailure(f"{name} didn't answer its input: {problem}")


@case(
    "coverage",
    "a hook given an input outside its coverage returns unknown with a reason, or input-unsupported",
)
def coverage(kit: Kit) -> str:
    hooks = kit.declared_hooks()
    tested = [m for m in hooks if kit.input_for(m, "outside") is not None]
    with kit.ready() as (session, _):
        for method in tested:
            reply = kit.checked_call(session, method, kit.hook_params(session, method, "outside"))
            if "error" in reply.message:
                expect_error(reply.message, "input-unsupported", f"{method} outside its coverage")
            elif reply.message["result"]["coverage"]["status"] != "unknown":
                raise CaseFailure(
                    f"{method} outside its coverage returned {reply.message['result']['coverage']['status']}"
                )
    missing = [m for m in hooks if m not in tested]
    if missing:
        raise CaseIncomplete(f"no `outside` input given for {', '.join(missing)} (--inputs)")
    return ", ".join(tested)


@case(
    "concurrent",
    "maxInFlight calls (up to the host's cap) all in flight at once, each answered in its own outDir",
)
def concurrent(kit: Kit) -> str:
    declared = kit.first_result()["limits"]["maxInFlight"]
    count = min(declared, messages.max_in_flight())
    if count < 2:
        raise CaseNotApplicable("maxInFlight is 1")
    method = kit.declared_hooks()[0]
    kit.need_input(method, "overlap")
    with kit.ready() as (session, _):
        all_params = [kit.hook_params(session, method, "overlap") for _ in range(count)]
        before = watch.snapshot(session.watch_roots)
        deadline = time.monotonic() + kit.timers.hook_seconds(method)
        ids = [session.request(method, params) for params in all_params]
        replies = _overlapping_replies(session, method, ids, deadline)
        session.judge_writes(before, watch.snapshot(session.watch_roots), [session.records[i] for i in ids])
    if (
        not nondeterministic(replies[ids[0]])
        and len({normalized(replies[i], p) for i, p in zip(ids, all_params, strict=True)}) > 1
    ):
        raise CaseFailure(f"concurrent {method} calls with the same input gave different results")
    return f"{count} overlapping {method} calls (declared {declared})"


def _overlapping_replies(session: Session, method: str, ids: list[int], deadline: float) -> dict[int, Reply]:
    """Each reply as it arrives. The ``overlap`` input returns only once all ``ids`` are in flight
    together, so a result proves they overlapped, and any other reply fails at once."""
    replies: dict[int, Reply] = {}
    while len(replies) < len(ids):
        found = session.next_reply(set(ids) - set(replies), deadline)
        if found is None:
            raise CaseFailure(
                f"provider-timeout: {len(ids) - len(replies)} of {len(ids)} overlapping {method} calls "
                "got no answer by their deadline, so the declared maxInFlight wasn't reached"
            )
        request_id, reply = found
        if reply.code != "result":
            position = ids.index(request_id) + 1
            raise CaseFailure(f"concurrent {method} call {position} of {len(ids)} got {reply.code}")
        replies[request_id] = reply
    return replies


@case(
    "cancel",
    "a cancelled call is answered within the cancel grace; then the provider serves the next request",
)
def cancel(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    kit.need_input(method, "slow")
    with kit.ready() as (session, _):
        before = watch.snapshot(session.watch_roots)
        request_id = session.request(method, kit.hook_params(session, method, "slow"))
        # An unknown field on a live cancel is ignored like any other (protocol section 9).
        reply = session.cancel_and_wait(
            request_id, f"a cancelled {method}", extra={"x-conformance-unknown": True}
        )
        session.judge_call(request_id, before)
        session.sentinel()
    return f"{method}: {outcome(reply)}"


@case("timeout", "a call past its deadline gets $/cancelRequest and is answered within the grace")
def timeout(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    kit.need_input(method, "slow")
    with kit.ready() as (session, _):
        before = watch.snapshot(session.watch_roots)
        request_id = session.request(method, kit.hook_params(session, method, "slow"))
        if session.response(request_id, time.monotonic() + kit.probe_deadline) is not None:
            raise CaseIncomplete(
                f"the slow {method} finished within the {kit.probe_deadline:g} s probe deadline"
            )
        reply = session.cancel_and_wait(request_id, f"{method} past a {kit.probe_deadline:g} s deadline")
        session.judge_call(request_id, before)
        session.sentinel()
    return f"{method}: {outcome(reply)}"


def _slow_or_call(kit: Kit, method: str) -> str:
    return "slow" if kit.input_for(method, "slow") is not None else "call"


@case("crash", "when the host goes away mid-request (end of input), the provider exits within the exit timer")
def crash(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    with kit.ready() as (session, _):
        session.request(method, kit.hook_params(session, method, _slow_or_call(kit, method)))
        session.close_stdin()
        status = session.drain_to_eof(kit.timers.exit, "its input closed mid-request")
    return f"exit status {status}"


@case("exit-in-flight", "exit with a request in flight ends the provider within the exit timer")
def exit_in_flight(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    with kit.ready() as (session, _):
        session.request(method, kit.hook_params(session, method, _slow_or_call(kit, method)))
        session.notify("exit")
        status = session.drain_to_eof(kit.timers.exit, "exit mid-request")
    return f"exit status {status}"


@case(
    "shutdown", "shutdown answers null and a later request invalid-request; exit or end of input then gives 0"
)
def shutdown(kit: Kit) -> None:
    with kit.ready() as (session, _):
        session.require(session.request("shutdown"), kit.timers.shutdown, "shutdown")
        reply = session.require(session.request("shutdown"), kit.timers.shutdown, "a second shutdown")
        expect_error(reply, "invalid-request", "a request after shutdown")
    with kit.ready() as (session, _):
        session.require(session.request("shutdown"), kit.timers.shutdown, "shutdown")
        session.close_stdin()
    with kit.ready() as (session, _):
        session.notify("exit")


@case(
    "shutdown-in-flight",
    "shutdown with a request in flight: null within the shutdown timer, after any reply to it",
)
def shutdown_in_flight(kit: Kit) -> str:
    method = kit.declared_hooks()[0]
    kit.need_input(method, "slow")
    with kit.ready() as (session, _):
        request_id = session.request(method, kit.hook_params(session, method, "slow"))
        reply = session.require(
            session.request("shutdown"), kit.timers.shutdown, "shutdown with a call in flight"
        )
        if "error" in reply:
            raise CaseFailure(f"shutdown with a call in flight got {reply['error']['data']['code']}")
        answered = session.answered.get(request_id)
    return f"{method}: {'answered ' + answered.code if answered else 'abandoned'} before the null"
