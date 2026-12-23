# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The messages a connection carries, with real processes: every message validated and undefined properties dropped first (FR-009), the negotiated message limit in both directions, the host's diagnostics outside the protocol (FR-018), params and results passed through (FR-063) and the host's cost per call counted in passes."""

from __future__ import annotations

import dataclasses
import inspect
import json
import logging
import pkgutil
import re
import sys
from collections.abc import Callable
from typing import Any

import benchhand_core.providers as providers
import benchhand_core.providers.connection as connection_module
import pytest
from benchhand_core.providers import (
    HookRequest,
    ProviderFailure,
    diagnostics,
    wire,
)
from benchhand_provider import contract, framing
from job_support import running, wait_until
from pydantic import BaseModel

from .support import (
    KILLED_SECONDS,
    PROTOCOL_DOC,
    PROTOCOL_SCHEMA,
    UNSAFE,
    WAIT_SECONDS,
    Clock,
    Release,
    Session,
    assert_ended_with,
    assert_group_killed,
    build_request,
    hook_out_dirs,
    manifest,
    raised_failure,
    request_in,
)

# ---- FR-009: every message validated, undefined properties dropped first


def test_connection_inbound_extra_properties_are_dropped_and_the_message_validates(
    session: Callable[..., Session],
) -> None:
    each = session(
        {"reply_extra": {"vendorNote": "x"}, "envelope_extra": {"trace": 5}, "fault": "result-extra"}
    )
    each.connection.start()  # the reply, its provider object and its envelope each carry an undefined property
    result = each.connection.call(build_request(part="p1")).result(timeout=KILLED_SECONDS)
    assert result == {
        "coverage": {"status": "pass"},
        "artifacts": [],
        "output": {
            "received": {"projectRoot": "/project", "outDir": "/project/out", "input": {"part": "p1"}}
        },
    }


def test_connection_inbound_wrong_type_fails_that_request_with_its_schema_path_and_keeps_the_connection(
    session: Callable[..., Session],
) -> None:
    each = session({"fault": "result-wrong-type"})
    each.connection.start()
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(build_request()).result(timeout=KILLED_SECONDS)
    failure = raised.value
    assert failure.code == "infra.provider.protocol_violation"
    assert failure.pointer == "/coverage/status"
    assert failure.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/Coverage/properties/status/enum"
    assert failure.message == (
        "the result of the response breaks the protocol schema at /coverage/status: "
        "7 is not one of ['pass', 'fail', 'unknown']"
    )
    assert running(each.process.pid)  # a bad result of one request doesn't end the provider
    each.connection.call(build_request()).exception(timeout=KILLED_SECONDS)  # and the next call is still sent


def test_connection_outbound_message_that_breaks_the_schema_is_refused_with_its_schema_path(
    session: Callable[..., Session],
) -> None:
    each = session()
    each.connection.start()
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(
            HookRequest("kernel", "build", {"projectRoot": "rel", "outDir": "/o", "input": {}})
        )
    assert raised.value.code == "provider.invalid_params"
    assert raised.value.pointer == "/projectRoot"
    assert raised.value.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/AbsPath/pattern"
    assert raised.value.message == (
        "the params of the request to the provider breaks the protocol schema at /projectRoot: 'rel' does not match '^/'"
    )
    each.connection.call(build_request()).result(timeout=KILLED_SECONDS)
    assert each.wait_for_methods(3) == [
        "initialize",
        "initialized",
        "kernel/build",
    ]  # the refused one wasn't sent


def deep(levels: int) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for _ in range(levels):
        value = {"a": value}
    return value


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        (deep(70), "nesting deeper than 64 at /params/input" + "/a" * 62),
        ({1: "x"}, "a key that isn't a string at /params/input"),
        ({"in": {"ok": [{None: 1}]}}, "a key that isn't a string at /params/input/in/ok/0"),
        ({"pair": (1, 2)}, "a value of type tuple, which isn't JSON at /params/input/pair"),
        ({"n": float("nan")}, "NaN or Infinity at /params/input/n"),
        ({"n": -UNSAFE}, "an integer outside \u00b1(2^53\u22121) at /params/input/n"),
    ],
    ids=["too-deep", "int-key", "none-key-nested", "tuple", "nan", "unsafe-integer"],
)
def test_connection_outbound_value_json_cant_hold_is_refused_before_it_is_serialised(
    session: Callable[..., Session], value: dict[Any, Any], problem: str
) -> None:
    # a hook's input is an open object, so only the check of the original value can see these
    each = session()
    each.connection.start()
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(
            HookRequest("kernel", "build", {"projectRoot": "/p", "outDir": "/p/o", "input": value})
        )
    assert raised.value.code == "provider.invalid_params"
    assert raised.value.message == f"the request to the provider has {problem}"
    each.connection.call(build_request()).result(timeout=KILLED_SECONDS)
    assert each.wait_for_methods(3) == [
        "initialize",
        "initialized",
        "kernel/build",
    ]  # the refused one wasn't sent


def test_connection_the_checks_leave_out_only_what_the_published_schema_leaves_open() -> None:
    assert wire.elided_fields("Request") == {"params"}
    assert wire.elided_fields("Notification") == {"params"}
    assert wire.elided_fields("SuccessResponse") == {"result"}
    assert wire.elided_fields("ErrorResponse") == set()
    assert wire.open_fields("KernelBuildParams") == {"input"}
    assert wire.open_fields("KernelBuildResult") == {"output"}
    assert wire.open_fields("CliRunParams") == set()  # its input is CliRunInput, which the checks keep
    assert wire.open_fields("InitializeParams") == set()


def test_connection_cli_run_input_is_checked_by_its_schema(session: Callable[..., Session]) -> None:
    each = session({"reply": {"hooks": [{"kind": "cli", "id": "run"}]}}, manifest(("cli", "run")))
    each.connection.start()
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(
            HookRequest("cli", "run", {"projectRoot": "/p", "outDir": "/p/o", "input": {"command": "probe"}})
        )
    assert raised.value.code == "provider.invalid_params"
    assert raised.value.pointer == "/input"
    assert raised.value.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/CliRunInput/required"


@pytest.mark.parametrize(
    ("message", "schema_path"),
    [
        ({"jsonrpc": "1.0", "id": 99, "result": {}}, "SuccessResponse/properties/jsonrpc/const"),
        ({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "m"}}, "ErrorObject/required"),
        ({"jsonrpc": "2.0", "id": 0, "method": "kernel/build"}, "RequestId/minimum"),
        ({"jsonrpc": "1.0", "id": 7, "method": "kernel/build"}, "Request/properties/jsonrpc/const"),
        ({"jsonrpc": "2.0", "method": 5}, "Method/enum"),
        ({"jsonrpc": "2.0", "method": []}, "Method/enum"),
        ({"jsonrpc": "2.0", "method": "$/log", "params": {"level": "loud", "message": "m"}}, None),
    ],
    ids=[
        "unknown-id-response",
        "null-id-error",
        "request-id-zero",
        "request-bad-jsonrpc",
        "int-method",
        "list-method",
        "bad-log-params",
    ],
)
def test_connection_inbound_envelope_is_validated_before_the_message_is_routed_or_ignored(
    session: Callable[..., Session], message: dict[str, Any], schema_path: str | None
) -> None:
    each = session({"after_initialized": [message], "with_child": True})
    each.connection.start()
    failure = assert_ended_with(each, schema_path)
    assert failure.schema_path
    assert "breaks the protocol schema at" in failure.message
    assert not any("error" in body for body in each.bodies())  # no answer went to the provider


def test_connection_notification_of_a_method_the_schema_doesnt_name_is_dropped_and_logged_once(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    note = {"jsonrpc": "2.0", "method": "x-vendor/note", "params": {"a": [1]}}
    each = session({"after_initialized": [note, note]})
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        each.connection.start()
        assert each.connection.call(build_request()).result(timeout=KILLED_SECONDS)["coverage"] == {
            "status": "pass"
        }
    assert caplog.text.count("unknown method from the provider is dropped: 'x-vendor/note'") == 1


# ---- the negotiated maxMessageBytes binds both directions


def test_connection_negotiated_message_limit_refuses_a_larger_request_before_it_is_sent(
    session: Callable[..., Session],
) -> None:
    each = session({"reply": {"limits": {"maxMessageBytes": 65536, "maxInFlight": 1}}})
    assert each.connection.start().max_message_bytes == 65536
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(build_request(pad="a" * 65536))
    assert raised.value.code == "provider.message_too_large"
    each.connection.call(build_request()).result(timeout=KILLED_SECONDS)
    assert each.wait_for_methods(3) == ["initialize", "initialized", "kernel/build"]


def test_connection_the_message_limit_binds_the_frame_sent_with_its_send_budget_not_one_made_before_it(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On a clock that moves only when told, a request with a reply headroom of 1 s is made at the call, with a
    # send budget of 58.999999999999886 s, and made again at its write, once the clock reads 59 s left: 58.0 s.
    # Its body at the write is 2 bytes under the limit; the one made first would be 12 over.
    limit = 65536
    clock = Clock()
    clock.now = 1000.1
    due = clock.now + 60
    each = session(
        release.config(reply={"limits": {"maxMessageBytes": limit, "maxInFlight": 1}}),
        manifest(timeouts={"kernel/build": 60}),
        deadlines=clock.deadlines,
    )
    each.connection.start()

    def body(pad: str, budget: float) -> bytes:
        given = {"hold": "never", "pad": pad, connection_module.BUDGET_FIELD: budget}
        params = {"projectRoot": "/project", "outDir": "/project/out", "input": given}
        return framing.dumps({"jsonrpc": "2.0", "id": 2, "method": "kernel/build", "params": params})

    pad = "a" * (limit - 2 - len(body("", 58.0)))
    assert len(body(pad, due - clock.now - 1.0)) == limit + 12
    write_all = connection_module._write_all

    def moving_the_clock(
        stream: Any, data: bytes, start: Callable[[memoryview], memoryview] | None = None
    ) -> None:
        if start is not None and b'"pad"' in bytes(data):
            clock.now = due - 59.0  # after the frame made at the call, before the one made at the write
        write_all(stream, data, start)

    monkeypatch.setattr(connection_module, "_write_all", moving_the_clock)
    pending = each.connection.call(build_request(hold="never", pad=pad), reply_headroom=1.0)
    assert wait_until(lambda: "kernel/build" in each.methods())
    sent = next(body for body in each.bodies() if body.get("method") == "kernel/build")
    assert sent["params"]["input"][connection_module.BUDGET_FIELD] == 58.0
    assert not pending.done()


def test_connection_a_queued_request_with_a_reply_headroom_is_sent_when_its_frame_at_the_write_fits_the_limit(
    session: Callable[..., Session], release: Release
) -> None:
    # One slot, held. The request queued with a reply headroom of 1 s on a 1000 s deadline would carry a send
    # budget of 999.0 s if sent at once: 1 byte over the limit. It is sent once the clock reads 9 s left, with
    # a budget of 8.0 s, and its frame is 1 byte under.
    limit = 65536
    clock = Clock()
    due = clock.now + 1000
    each = session(
        release.config(reply={"limits": {"maxMessageBytes": limit, "maxInFlight": 1}}),
        manifest(timeouts={"kernel/build": 1000}),
        deadlines=clock.deadlines,
    )
    each.connection.start()

    def size(pad: str, budget: float, request_id: int) -> int:
        given = {"hold": "never", "pad": pad, connection_module.BUDGET_FIELD: budget}
        params = {"projectRoot": "/project", "outDir": "/project/out/1", "input": given}
        message = {"jsonrpc": "2.0", "id": request_id, "method": "kernel/build", "params": params}
        return len(framing.dumps(message))

    pad = "a" * (limit - 1 - size("", 8.0, 3))
    assert size(pad, 999.0, 1) == limit + 1
    assert size(pad, 8.0, 3) == limit - 1
    holder = each.connection.call(request_in(0, hold="h0"))
    queued = each.connection.call(request_in(1, hold="never", pad=pad), reply_headroom=1.0)
    clock.advance(due - clock.now - 9.0)
    release.release("h0")
    assert holder.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert wait_until(lambda: hook_out_dirs(each) == ["/project/out/0", "/project/out/1"])
    sent = next(body for body in each.bodies() if body.get("params", {}).get("outDir") == "/project/out/1")
    assert sent["params"]["input"][connection_module.BUDGET_FIELD] == 8.0
    assert not queued.done()


def test_connection_a_queued_request_with_a_reply_headroom_whose_frame_at_the_write_is_over_the_limit_fails(
    session: Callable[..., Session], release: Release
) -> None:
    limit = 65536
    each = session(
        release.config(reply={"limits": {"maxMessageBytes": limit, "maxInFlight": 1}}),
        manifest(timeouts={"kernel/build": 1000}),
    )
    each.connection.start()
    holder = each.connection.call(request_in(0, hold="h0"))
    queued = each.connection.call(request_in(1, pad="a" * limit), reply_headroom=1.0)
    release.release("h0")
    holder.result(timeout=WAIT_SECONDS)
    failure = raised_failure(queued)
    assert failure.code == "provider.message_too_large"
    assert hook_out_dirs(each) == ["/project/out/0"]


def test_connection_negotiated_message_limit_kills_the_group_on_a_larger_reply(
    session: Callable[..., Session],
) -> None:
    config = {
        "reply": {"limits": {"maxMessageBytes": 65536, "maxInFlight": 1}},
        "hook_output": {"pad": "a" * 65536},
    }
    each = session({**config, "with_child": True})
    each.connection.start()
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(build_request()).result(timeout=KILLED_SECONDS)
    assert raised.value.code == "infra.provider.protocol_violation"
    assert "exceeds the limit of 65536" in raised.value.message
    assert_group_killed(each)


# ---- FR-018: the host's diagnostics stay out of the protocol


def test_connection_no_frame_the_host_sends_holds_a_host_diagnostic_name(
    session: Callable[..., Session],
) -> None:
    each = session({"fault": "ask"})
    each.connection.start()
    each.connection.call(build_request()).result(timeout=KILLED_SECONDS)
    assert wait_until(lambda: any("error" in body for body in each.bodies()))
    sent = each.log.read_bytes()
    answer = next(body for body in each.bodies() if "error" in body)
    assert answer["error"]["data"] == {
        "code": "invalid-request"
    }  # the request of the provider got this answer
    for name in diagnostics.HOST_DIAGNOSTICS:
        assert name.encode() not in sent
        assert name.replace("-", "_").encode() not in sent
        assert name.removeprefix("provider-").encode() not in sent


def test_connection_host_diagnostics_are_the_ones_protocol_section_10_names() -> None:
    section = PROTOCOL_DOC.read_text().split("## 10. Error codes")[1].split("## 11.")[0]
    sentence = section.split("The host also raises these codes in its own diagnostics.")[1].split(".")[0]
    assert diagnostics.HOST_DIAGNOSTICS == set(re.findall(r"`(provider-[a-z-]+)`", sentence))


# ---- FR-010, FR-023 as far as the connection reads them


def test_connection_response_to_an_unknown_id_is_ignored_and_logged(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    each = session({"fault": "stray-response"})
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        each.connection.start()
        assert wait_until(lambda: "request 99" in caplog.text)
    assert each.connection.call(build_request()).result(timeout=KILLED_SECONDS)["coverage"] == {
        "status": "pass"
    }


def test_connection_error_with_a_null_id_is_ignored_and_logged(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    error = {"code": -32600, "message": "id 1 is not above 1", "data": {"code": "invalid-request"}}
    each = session({"after_initialized": [{"jsonrpc": "2.0", "id": None, "error": error}]})
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        each.connection.start()
        assert wait_until(lambda: "an error with no id: ignored" in caplog.text)
    each.connection.call(build_request()).result(timeout=KILLED_SECONDS)


def test_connection_provider_error_reaches_the_caller_with_the_code_provider_name(
    session: Callable[..., Session],
) -> None:
    each = session({"fault": "hook-error"})
    each.connection.start()
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(build_request()).result(timeout=KILLED_SECONDS)
    assert raised.value.code == "provider.external_missing"
    assert raised.value.message == "FreeCAD is missing"
    assert raised.value.detail == {"fix": "install it"}


# ---- FR-063: params and results pass through


def test_connection_synthetic_kernel_build_params_and_result_pass_through_unchanged(
    session: Callable[..., Session],
) -> None:
    each = session()
    each.connection.start()
    params = {
        "projectRoot": "/project",
        "outDir": "/project/out",
        "input": {
            "part": "bracket",
            "dims": [1, 2.5, {"deep": [None, True, "ü"]}],
            "": 0,
            "nested": {"a": {"b": {}}},
        },
    }
    result = each.connection.call(HookRequest("kernel", "build", params)).result(timeout=KILLED_SECONDS)
    assert each.bodies()[2]["params"] == params  # what the provider received
    assert result == {"coverage": {"status": "pass"}, "artifacts": [], "output": {"received": params}}


KIND_MODEL = re.compile(
    r"^(Kernel|CadApp|Solver|Collision|Renderer|Viewer|ProcessCheck|Store|Policy)\w*(Params|Result)$"
)


def test_connection_the_providers_package_defines_no_model_of_any_kind_except_cli() -> None:
    names: list[str] = []
    for info in pkgutil.walk_packages(providers.__path__, "benchhand_core.providers."):
        module = sys.modules.get(info.name) or __import__(info.name, fromlist=["_"])
        for name, value in vars(module).items():
            if inspect.isclass(value) and value.__module__ == module.__name__:
                if issubclass(value, BaseModel) or KIND_MODEL.match(name):
                    names.append(f"{module.__name__}.{name}")
    assert names == []


# ---- plan, Performance Goals: the host's own cost per call, counted in passes over the message, not timed


@dataclasses.dataclass
class MessagePasses:
    """The passes the host makes over one message: each serialisation, each parse, each walk for the transport
    limits and each check against the protocol schema. They are the host's cost for a message, and they don't
    depend on the speed of the machine."""

    serialisations: int = 0
    parses: int = 0
    limit_walks: int = 0
    schema_checks: int = 0
    schema_receives: int = 0
    judged: list[SchemaCall] = dataclasses.field(default_factory=list)  # what each schema call was given


@dataclasses.dataclass(frozen=True)
class SchemaCall:
    """One call to the protocol schema, by ``schema_checks`` or ``schema_receives``: the definition, the top level of the value as the call got it, and the
    size of the whole value in bytes, taken at the call, as the host puts parts back into a value afterwards."""

    call: str
    definition: str
    top: dict[str, Any]
    size: int


def count_passes(monkeypatch: pytest.MonkeyPatch) -> MessagePasses:
    """Count the passes from here on: a test builds its message first, which serialises it, and counts after."""
    counted = MessagePasses()

    def counting(owner: object, name: str, field: str) -> None:
        original = getattr(owner, name)

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            setattr(counted, field, getattr(counted, field) + 1)
            if field.startswith("schema_"):
                counted.judged.append(SchemaCall(field, args[0], dict(args[1]), len(json.dumps(args[1]))))
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, wrapper)

    counting(framing, "dumps", "serialisations")
    counting(framing, "loads_strict", "parses")
    counting(wire, "_first_problem", "limit_walks")
    counting(contract, "check", "schema_checks")
    counting(contract, "receive", "schema_receives")
    return counted


SCHEMA_CALL_BYTES = 1024


def message_work() -> tuple[Callable[[], None], Callable[[], None]]:
    """Send and receive for a 60 KiB message in each direction: the request (serialise, validate, frame) and the
    result (parse, validate), with the provider's work excluded."""
    items = [{"name": f"p{i}", "v": i * 1.5, "t": ["a", "b"]} for i in range(1500)]
    params = {"projectRoot": "/project", "outDir": "/project/out", "input": {"items": items}}
    request = {"jsonrpc": "2.0", "id": 2, "method": "kernel/build", "params": params}
    result = {"coverage": {"status": "pass"}, "artifacts": [], "output": {"items": items}}
    response = framing.dumps({"jsonrpc": "2.0", "id": 2, "result": result})
    assert 55 * 1024 < len(response) < 64 * 1024
    assert 55 * 1024 < len(framing.dumps(request)) < 64 * 1024

    def send() -> None:
        framing.encode_frame(wire.encode(request, "Request", wire.params_payload("kernel/build")))

    def receive() -> None:
        value = framing.loads_strict(response)
        accepted = wire.accept(value, response, "SuccessResponse", wire.result_payload("kernel/build"))
        assert accepted["result"] == result

    return send, receive


def test_connection_a_60_kib_message_is_sent_with_one_serialisation_one_walk_and_two_schema_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The count is the host's cost, not a time: the message is serialised once, walked once for its limits, and
    checked twice against the schema, its envelope and its payload, whose open objects stay out of the check."""
    send, _ = message_work()
    passes = count_passes(monkeypatch)

    send()

    assert (passes.serialisations, passes.limit_walks, passes.schema_checks) == (1, 1, 2)
    assert (passes.parses, passes.schema_receives) == (0, 0)
    # The schema is given the envelope with its `params` elided, then the payload with its open `input` elided:
    # never the 60 KiB of items, which a call on the whole payload would pass to the validator and, on receive,
    # deep-copy.
    assert [
        (call.definition, call.top["params"] if "params" in call.top else call.top["input"])
        for call in passes.judged
    ] == [
        ("Request", {}),
        ("KernelBuildParams", {}),
    ]
    assert max(call.size for call in passes.judged) < SCHEMA_CALL_BYTES


def test_connection_a_60_kib_message_is_received_with_one_parse_and_two_schema_receives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The result is parsed once and judged twice by the schema's receiver, its envelope and its payload; the host
    serialises nothing to receive it."""
    _, receive = message_work()
    passes = count_passes(monkeypatch)

    receive()

    assert (passes.parses, passes.schema_receives) == (1, 2)
    assert (passes.serialisations, passes.limit_walks) == (0, 0)
    # Each receive, and the check inside it, is given the envelope with its `result` elided, then the payload with
    # its open `output` elided: the deep copy the receiver makes is of those, not of the 60 KiB of items.
    received = [call for call in passes.judged if call.call == "schema_receives"]
    assert [(call.definition, call.top.get("result", call.top.get("output"))) for call in received] == [
        ("SuccessResponse", {}),
        ("KernelBuildResult", {}),
    ]
    assert max(call.size for call in passes.judged) < SCHEMA_CALL_BYTES


def test_connection_a_message_with_a_lone_surrogate_or_an_unsafe_integer_is_still_refused_in_an_open_object() -> (
    None
):
    for text in (b'"\\ud800"', b"9007199254740993", b"1e999"):
        body = (
            b'{"jsonrpc":"2.0","id":2,"result":{"coverage":{"status":"pass"},"artifacts":[],"output":{"x":'
            + text
            + b"}}}"
        )
        value = framing.loads_strict(body)
        with pytest.raises(ProviderFailure) as raised:
            wire.accept(value, body, "SuccessResponse", wire.result_payload("kernel/build"))
        assert raised.value.code == "infra.provider.protocol_violation"
