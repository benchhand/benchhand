# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's connection to a provider, with real processes (spec 010 FR-003, FR-005 to FR-009, FR-018, FR-063).

Every provider here is synthetic (`fixtures/synthetic_provider.py`): it commits one fault at a time, and writes
each body it receives to a log that the tests read back.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import pkgutil
import re
import statistics
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import benchhand_core.providers as providers
import pytest
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_core.providers import (
    Connection,
    HookRequest,
    ProviderFailure,
    ProviderProcess,
    diagnostics,
    negotiation,
    wire,
)
from benchhand_provider import framing
from job_support import Pids, running, wait_until
from pydantic import BaseModel

SYNTHETIC = Path(__file__).resolve().parent.parent / "fixtures" / "synthetic_provider.py"
PROTOCOL_DOC = Path(__file__).resolve().parents[4] / "docs" / "contract" / "provider-protocol.md"
PROTOCOL_SCHEMA = "https://benchhand.github.io/benchhand/contracts/provider/protocol.schema.json"
UNSAFE = 2**53  # one past the largest integer a message may carry
BUILD = ("kernel", "build")
EXPORT = ("kernel", "export")
KILLED_SECONDS = 15.0  # for a killed group to be gone


def manifest(
    *hooks: tuple[str, str], needs: dict[str, bool] | None = None, protocol: tuple[int, int] = (1, 1)
) -> ProviderManifest:
    declared = hooks or (BUILD,)
    return ProviderManifest.model_validate(
        {
            "name": "synthetic",
            "version": "1.0.0",
            "protocol": {"min": protocol[0], "max": protocol[1]},
            "kinds": sorted({kind for kind, _ in declared}),
            "hooks": [{"kind": kind, "id": hook_id} for kind, hook_id in declared],
            "command": ["python", "synthetic_provider.py"],
            "environment": {"kind": "system"},
            "needs": needs or {"freecad": False, "chromium": False, "network": False},
        }
    )


class Session:
    """A synthetic provider, its process and its connection."""

    def __init__(
        self, tmp_path: Path, config: dict[str, Any], declared: ProviderManifest, **options: Any
    ) -> None:
        self.log = tmp_path / "received.log"
        self.child = tmp_path / "child.pid"
        config = {"log": str(self.log), **config}
        if config.pop("with_child", False):
            config["child"] = str(self.child)
        self.process = ProviderProcess(
            [sys.executable, str(SYNTHETIC), json.dumps(config)], project_root=tmp_path
        )
        self.connection = Connection(self.process, declared, project_root=tmp_path, **options)

    def bodies(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_bytes().splitlines()]

    def methods(self) -> list[str]:
        return [body["method"] for body in self.bodies() if "method" in body]

    def wait_for_methods(self, count: int) -> list[str]:
        """The methods received once there are `count` of them: the provider logs a body after it is sent."""
        assert wait_until(lambda: len(self.methods()) >= count), f"the provider received {self.methods()}"
        return self.methods()

    def child_pid(self) -> int:
        assert wait_until(self.child.exists), "the provider started no child"
        return int(self.child.read_text())


@pytest.fixture
def session(tmp_path: Path, pids: Pids) -> Iterator[Callable[..., Session]]:
    made: list[Session] = []

    def make(
        config: dict[str, Any] | None = None, declared: ProviderManifest | None = None, **options: Any
    ) -> Session:
        made.append(Session(tmp_path, config or {}, declared or manifest(), **options))
        return made[-1]

    yield make
    for each in made:
        with suppress(Exception):
            each.connection.close()
        if each.child.exists():
            pids.known.append(int(each.child.read_text()))


def build_request(**input_fields: Any) -> HookRequest:
    return HookRequest(
        "kernel", "build", {"projectRoot": "/project", "outDir": "/project/out", "input": input_fields}
    )


def assert_group_killed(each: Session) -> None:
    """The provider and the child it started are gone: the group was killed, not asked to stop."""
    pid = each.child_pid()
    assert wait_until(lambda: not running(pid), KILLED_SECONDS), "the provider's child outlived the violation"
    assert each.process.wait(KILLED_SECONDS) != 0


# ---- FR-003: framing errors and stray bytes are fatal


@pytest.mark.parametrize("fault", ["stray", "huge-header", "big-frame"])
def test_connection_framing_violation_before_initialize_kills_the_group_with_a_protocol_violation(
    session: Callable[..., Session], fault: str
) -> None:
    # a stray stdout byte, a header line of 2000 bytes, and a body of 1 MiB + 1 before `initialize` completes
    each = session({"fault": fault, "with_child": True})
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    assert raised.value.code == "infra.provider.protocol_violation"
    assert raised.value.diagnostic == "provider-protocol-violation"
    assert_group_killed(each)


@pytest.mark.parametrize("fault", ["no-kind", "batch"])
def test_connection_message_that_is_no_request_notification_or_response_is_a_protocol_violation(
    session: Callable[..., Session], fault: str
) -> None:
    each = session({"fault": fault, "with_child": True})
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    assert raised.value.code == "infra.provider.protocol_violation"
    assert raised.value.schema_path == f"{PROTOCOL_SCHEMA}#/oneOf"
    assert raised.value.message.startswith("the message breaks the protocol schema at /")
    assert_group_killed(each)


def test_connection_stray_byte_after_the_handshake_fails_the_pending_request_and_kills_the_group(
    session: Callable[..., Session],
) -> None:
    each = session({"fault": "stray-on-hook", "with_child": True})
    each.connection.start()
    pending = each.connection.call(build_request())
    with pytest.raises(ProviderFailure) as raised:
        pending.result(timeout=KILLED_SECONDS)
    assert raised.value.code == "infra.provider.protocol_violation"
    assert_group_killed(each)
    with pytest.raises(ProviderFailure):  # the connection is over: a later call is refused
        each.connection.call(build_request())


def test_connection_exit_the_host_didnt_ask_for_fails_pending_requests_with_provider_exited_and_the_stderr_tail(
    session: Callable[..., Session],
) -> None:
    each = session({"fault": "exit-on-hook"})
    each.connection.start()
    pending = each.connection.call(build_request())
    with pytest.raises(ProviderFailure) as raised:
        pending.result(timeout=KILLED_SECONDS)
    assert raised.value.code == "infra.provider.exited"
    assert raised.value.stderr_tail == b"boom\n"


def test_connection_initialize_that_is_never_answered_ends_in_a_timeout_and_kills_the_group(
    session: Callable[..., Session],
) -> None:
    each = session({"fault": "hang", "with_child": True}, initialize_seconds=0.5)
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    assert raised.value.code == "infra.provider.timeout"
    assert_group_killed(each)


def assert_ended_with(each: Session, schema_path: str | None = None) -> ProviderFailure:
    """The connection ended with a protocol violation: the group is gone and a later call gets the failure."""
    assert_group_killed(each)
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(build_request())
    assert raised.value.code == "infra.provider.protocol_violation"
    if schema_path is not None:
        assert raised.value.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/{schema_path}"
    return raised.value


def test_connection_unsafe_integer_in_a_hook_result_kills_the_group_and_fails_the_request(
    session: Callable[..., Session],
) -> None:
    each = session({"hook_output": {"n": UNSAFE}, "with_child": True})
    each.connection.start()
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(build_request()).result(timeout=KILLED_SECONDS)
    assert raised.value.code == "infra.provider.protocol_violation"
    assert raised.value.message == (
        "the message has an integer outside \u00b1(2^53\u22121) at /result/output/n"
    )
    assert_ended_with(each)


@pytest.mark.parametrize(
    "message",
    [
        {"jsonrpc": "2.0", "id": 99, "result": {"n": UNSAFE}},
        {"jsonrpc": "2.0", "method": "x-vendor/note", "params": {"n": -UNSAFE}},
        {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "m", "data": {"code": "invalid-request", "detail": UNSAFE}},
        },
    ],
    ids=["unknown-id-response", "unknown-notification", "null-id-error"],
)
def test_connection_unsafe_integer_in_a_message_nothing_reads_still_kills_the_group(
    session: Callable[..., Session], message: dict[str, Any]
) -> None:
    each = session({"after_initialized": [message], "with_child": True})
    each.connection.start()
    failure = assert_ended_with(each)
    assert "an integer outside" in failure.message


# ---- FR-005: initialize, initialized, then hooks


def test_connection_initialize_precedes_initialized_and_no_hook_request_is_sent_before_both(
    session: Callable[..., Session],
) -> None:
    each = session()
    with pytest.raises(RuntimeError, match="no hook request before initialize and initialized"):
        each.connection.call(build_request())
    assert each.bodies() == []  # the refused call sent nothing, not even initialize
    each.connection.start()
    each.connection.call(build_request()).result(timeout=KILLED_SECONDS)
    assert each.wait_for_methods(3) == ["initialize", "initialized", "kernel/build"]
    assert [body["id"] for body in each.bodies() if "id" in body] == [1, 2]  # ids count up from 1
    initialize = each.bodies()[0]["params"]
    assert initialize == {
        "protocolVersion": 1,
        "minProtocolVersion": 1,
        "host": {"name": "benchhand", "version": "0"},
        "capabilities": {"hooks": ["kernel"], "features": ["project-root", "progress"]},
        "limits": {"maxMessageBytes": 16777216, "maxInFlight": 16},
        "projectRoot": str(each.log.parent),
    }


def test_connection_initialize_is_the_first_frame_even_when_the_provider_writes_first(
    session: Callable[..., Session], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the provider sends a request before it reads anything, and the host is slow to build initialize: the
    # host's answer to that request still goes out after initialize
    ready = tmp_path / "ready"
    request = {"jsonrpc": "2.0", "id": 7, "method": "kernel/build", "params": {}}
    each = session({"before_read": [request], "ready": str(ready)})
    assert wait_until(ready.exists), "the provider never wrote its request"
    build = negotiation.initialize_params

    def slow(*args: Any) -> dict[str, Any]:
        time.sleep(0.5)
        return build(*args)

    monkeypatch.setattr(negotiation, "initialize_params", slow)
    each.connection.start()
    assert wait_until(lambda: any("error" in body for body in each.bodies()))
    bodies = each.bodies()
    assert bodies[0]["method"] == "initialize"
    assert [body["id"] for body in bodies if "error" in body] == [7]


# ---- FR-006: version and feature negotiation


def test_connection_unsupported_version_reports_both_ranges(session: Callable[..., Session]) -> None:
    error = {
        "code": -32001,
        "message": "no common version",
        "data": {"code": "protocol-version-unsupported", "supported": {"min": 3, "max": 4}},
    }
    each = session({"error": error})
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    assert raised.value.code == "infra.provider.protocol_version_unsupported"
    assert raised.value.message == "the host speaks protocol versions 1 to 1, the provider 3 to 4"
    assert raised.value.detail == {"host": {"min": 1, "max": 1}, "provider": {"min": 3, "max": 4}}
    assert each.process.wait(KILLED_SECONDS) != 0


def test_connection_version_refusal_without_the_providers_range_reports_the_registered_one(
    session: Callable[..., Session],
) -> None:
    error = {"code": -32001, "message": "no", "data": {"code": "protocol-version-unsupported"}}
    each = session({"error": error}, manifest(protocol=(1, 1)))
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    assert raised.value.code == "infra.provider.protocol_version_unsupported"
    assert raised.value.message == "the host speaks protocol versions 1 to 1, the provider 1 to 1"
    assert raised.value.detail == {"host": {"min": 1, "max": 1}, "provider": {"min": 1, "max": 1}}


def test_connection_reply_version_outside_the_registered_range_stops_the_load(
    session: Callable[..., Session],
) -> None:
    each = session({"with_child": True}, manifest(protocol=(2, 3)))  # the reply chooses version 1
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    assert raised.value.code == "infra.provider.protocol_version_unsupported"
    assert raised.value.message == (
        "the host speaks protocol versions 1 to 1, the provider 2 to 3, and its reply chose 1"
    )
    assert raised.value.detail == {
        "host": {"min": 1, "max": 1},
        "provider": {"min": 2, "max": 3},
        "chosen": 1,
    }
    assert each.wait_for_methods(1) == ["initialize"]  # no initialized: the provider isn't used
    assert_group_killed(each)


def test_connection_required_feature_the_host_lacks_stops_the_load(session: Callable[..., Session]) -> None:
    each = session({"reply": {"features": {"required": ["x-geometry"], "optional": []}}, "with_child": True})
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    assert raised.value.code == "infra.provider.required_feature_missing"
    assert raised.value.message == "the provider requires features the host lacks: x-geometry"
    assert each.wait_for_methods(1) == ["initialize"]  # no initialized: the provider isn't used
    assert_group_killed(each)


def test_connection_optional_feature_the_host_lacks_is_skipped_with_no_finding(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    each = session({"reply": {"features": {"required": [], "optional": ["cancel", "x-private"]}}})
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        negotiated = each.connection.start()
    assert negotiated.hooks == {BUILD}
    assert [record for record in caplog.records if record.levelno >= logging.WARNING] == []
    each.connection.call(build_request()).result(timeout=KILLED_SECONDS)


# ---- FR-007: the reply agrees with the manifest


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (
            {"hooks": [{"kind": "kernel", "id": "build"}, {"kind": "kernel", "id": "export"}]},
            "the provider declares hooks the manifest doesn't list: synthetic:kernel/export",
        ),
        (
            {"hooks": [{"kind": "kernel", "id": "build"}, {"kind": "store", "id": "put"}]},
            "the provider declares hooks the manifest doesn't list: synthetic:store/put",
        ),
        (
            {"needs": {"freecad": True, "chromium": False, "network": False}},
            "the provider declares the needs {'freecad': True, 'chromium': False, 'network': False}, "
            "the manifest {'freecad': False, 'chromium': False, 'network': False}",
        ),
    ],
    ids=["unlisted-hook", "unlisted-kind", "other-needs"],
)
def test_connection_reply_that_disagrees_with_the_manifest_is_a_declaration_mismatch(
    session: Callable[..., Session], reply: dict[str, Any], message: str
) -> None:
    each = session({"reply": reply, "with_child": True})
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    assert raised.value.code == "infra.provider.declaration_mismatch"
    assert raised.value.message == message
    assert each.wait_for_methods(1) == ["initialize"]  # no initialized: the provider isn't used
    assert_group_killed(each)


def test_connection_reply_that_leaves_out_a_kind_the_manifest_lists_is_a_declaration_mismatch(
    session: Callable[..., Session],
) -> None:
    each = session({}, manifest(BUILD, ("store", "put")))
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    assert raised.value.code == "infra.provider.declaration_mismatch"
    assert (
        raised.value.message == "the provider declares the kinds ['kernel'], the manifest ['kernel', 'store']"
    )


# ---- FR-008: only declared hooks, named <provider>:<kind>/<id>


def test_connection_call_to_an_undeclared_hook_is_refused_before_anything_is_sent(
    session: Callable[..., Session],
) -> None:
    each = session({}, manifest(BUILD, EXPORT))  # the manifest lists export; the provider declares only build
    each.connection.start()
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(
            HookRequest("kernel", "export", {"projectRoot": "/p", "outDir": "/p/o", "input": {}})
        )
    assert raised.value.code == "provider.hook_missing"
    assert raised.value.message == "the provider didn't declare the hook synthetic:kernel/export"
    each.connection.call(build_request()).result(
        timeout=KILLED_SECONDS
    )  # sent after the refused one, in order
    assert each.wait_for_methods(3) == ["initialize", "initialized", "kernel/build"]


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


# ---- plan, Performance Goals: the host's own cost per call


CI_RUNNER_FACTOR = 6


def test_connection_host_overhead_for_a_60_kib_message_is_under_5_ms() -> None:
    """The host's part of one call with the provider's work excluded, for a 60 KiB message in each direction in
    turn: the request (serialise, validate, frame) and the result (parse, validate)."""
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

    def median_of(work: Callable[[], None]) -> float:
        work()
        times = []
        for _ in range(25):
            started = time.perf_counter()
            work()
            times.append(time.perf_counter() - started)
        return statistics.median(times)

    sending, receiving = median_of(send), median_of(receive)
    print(f"host overhead for a 59 KiB message: {sending * 1000:.2f} ms out, {receiving * 1000:.2f} ms in")
    # The 5 ms goal is for a developer machine; shared CI runners are slower (as test_compare's CI_RUNNER_FACTOR)
    budget = 0.005 * (CI_RUNNER_FACTOR if os.environ.get("CI") else 1)
    assert sending < budget
    assert receiving < budget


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
