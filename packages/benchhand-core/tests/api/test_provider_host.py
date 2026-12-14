# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's connection to a provider, with real processes (spec 010 FR-003, FR-005 to FR-009, FR-018, FR-063).

Every provider here is synthetic (`fixtures/synthetic_provider.py`): it commits one fault at a time, and writes
each body it receives to a log that the tests read back.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import logging
import os
import pkgutil
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from contextlib import suppress
from pathlib import Path
from typing import Any

import benchhand_core.providers as providers
import benchhand_core.providers.connection as connection_module
import pytest
from benchhand_contracts import Finding, validate
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_core.providers import (
    Connection,
    HookOutcome,
    HookRequest,
    ProviderFailure,
    ProviderProcess,
    call_hook,
    diagnostics,
    failure_finding,
    failure_findings,
    negotiation,
    start_provider,
    wire,
)
from benchhand_provider import contract, framing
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


HOST_BUDGET_SECONDS = 0.005


def best_of(work: Callable[[], object], runs: int = 25) -> float:
    """The fastest of `runs` timed calls: one slow run on a busy runner says nothing about the host's own cost."""
    work()
    times = []
    for _ in range(runs):
        started = time.perf_counter()
        work()
        times.append(time.perf_counter() - started)
    return min(times)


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


def test_connection_host_overhead_for_a_60_kib_message_is_under_5_ms() -> None:
    send, receive = message_work()
    sending, receiving = best_of(send), best_of(receive)
    print(f"host overhead for a 59 KiB message: {sending * 1000:.2f} ms out, {receiving * 1000:.2f} ms in")
    # The 5 ms goal is for a developer machine; shared CI runners are slower (as test_compare's CI_RUNNER_FACTOR)
    budget = HOST_BUDGET_SECONDS * (CI_RUNNER_FACTOR if os.environ.get("CI") else 1)
    assert sending < budget
    assert receiving < budget


def test_connection_host_overhead_measure_still_fails_when_framing_is_10_times_slower() -> None:
    send, receive = message_work()

    def slow_send() -> None:
        for _ in range(10):
            send()

    def slow_receive() -> None:
        for _ in range(10):
            receive()

    # Even the fastest of 10 runs of a 10x slowdown is over the developer-machine goal
    assert best_of(slow_send, runs=10) > HOST_BUDGET_SECONDS
    assert best_of(slow_receive, runs=10) > HOST_BUDGET_SECONDS


def test_connection_host_overhead_measure_ignores_runs_slowed_by_a_busy_runner() -> None:
    calls = iter(range(1000))

    def busy_except_one() -> None:
        if next(calls) != 7:
            time.sleep(0.05)

    assert best_of(busy_except_one, runs=25) < 0.05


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


# ---- FR-010 to FR-013, FR-022, FR-023, FR-075: the requests of a ready connection

MAX_IN_FLIGHT = 16  # protocol section 8
WAIT_SECONDS = 10.0


def request_in(number: int, hold: str | None = None, **input_fields: Any) -> HookRequest:
    """A kernel/build request with an outDir of its own; with `hold`, the provider answers it once the file of
    that name is in its release folder."""
    given = {**input_fields, **({"hold": hold} if hold else {})}
    return HookRequest(
        "kernel", "build", {"projectRoot": "/project", "outDir": f"/project/out/{number}", "input": given}
    )


class Release:
    """The folder a synthetic provider watches for the names of the held requests it may answer."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir()

    def config(self, **more: Any) -> dict[str, Any]:
        return {"release": str(self.folder), **more}

    def release(self, *names: str) -> None:
        for name in names:
            (self.folder / name).touch()


@pytest.fixture
def release(tmp_path: Path) -> Release:
    return Release(tmp_path / "release")


def hook_ids(each: Session) -> list[int]:
    """The ids of the hook requests in the order the provider read them, which is the order of the wire."""
    return [body["id"] for body in each.bodies() if body.get("method") == "kernel/build"]


def hook_out_dirs(each: Session) -> list[str]:
    return [body["params"]["outDir"] for body in each.bodies() if body.get("method") == "kernel/build"]


def limits(in_flight: int) -> dict[str, Any]:
    return {"reply": {"limits": {"maxMessageBytes": 1048576, "maxInFlight": in_flight}}}


def test_requests_a_declared_max_in_flight_of_20_breaks_the_schema_and_stops_the_load(
    session: Callable[..., Session],
) -> None:
    # The protocol schema bounds maxInFlight at 16 (`Limits`), and every message is validated against it (FR-009,
    # ADR-0017): a reply above the cap is a protocol violation, not a value to cap. A provider that declares 16
    # gets 16 slots: the next test.
    each = session({**limits(20), "with_child": True})
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    assert raised.value.code == "infra.provider.protocol_violation"
    assert raised.value.pointer == "/limits/maxInFlight"
    assert raised.value.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/Limits/properties/maxInFlight/maximum"
    assert_group_killed(each)


def test_requests_a_17th_concurrent_request_waits_for_a_slot(
    session: Callable[..., Session], release: Release
) -> None:
    each = session(release.config(**limits(16)))
    assert each.connection.start().max_in_flight == MAX_IN_FLIGHT
    futures = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(17)]
    assert wait_until(lambda: len(hook_ids(each)) == MAX_IN_FLIGHT)
    time.sleep(0.3)
    assert len(hook_ids(each)) == MAX_IN_FLIGHT
    assert not futures[16].done()
    release.release("h0")
    assert wait_until(lambda: len(hook_ids(each)) == MAX_IN_FLIGHT + 1)
    assert hook_out_dirs(each)[-1] == "/project/out/16"
    release.release(*(f"h{n}" for n in range(17)))
    for future in futures:
        assert future.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}


def test_requests_with_every_slot_taken_and_the_queue_full_the_next_fails_at_once_with_provider_busy_and_nothing_is_sent(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connection_module, "REQUEST_QUEUE_LENGTH", 4)
    each = session(release.config())  # the synthetic provider's maxInFlight is 4
    each.connection.start()
    futures = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(8)]
    assert wait_until(lambda: len(hook_ids(each)) == 4)
    started = time.monotonic()
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(request_in(8, hold="h8"))
    assert time.monotonic() - started < 1.0
    assert raised.value.code == "infra.provider.busy"
    assert raised.value.diagnostic == "provider-busy"
    release.release(*(f"h{n}" for n in range(9)))
    for future in futures:
        future.result(timeout=WAIT_SECONDS)
    assert hook_out_dirs(each) == [f"/project/out/{n}" for n in range(8)]  # nothing was sent for the ninth


def test_requests_a_waiting_request_whose_caller_cancels_leaves_the_queue_and_the_next_waiter_takes_the_free_slot(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connection_module, "REQUEST_QUEUE_LENGTH", 2)
    each = session(release.config())
    each.connection.start()
    held = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(4)]
    first, second = (each.connection.call(request_in(n, hold=f"h{n}")) for n in (4, 5))
    with pytest.raises(ProviderFailure):  # the queue of 2 is full
        each.connection.call(request_in(6, hold="h6"))
    assert first.cancel()
    third = each.connection.call(request_in(7, hold="h7"))  # the cancelled waiter's place is free at once
    release.release("h0")
    assert wait_until(lambda: "/project/out/5" in hook_out_dirs(each))
    release.release("h1", "h2", "h3", "h4", "h5", "h7")
    for future in (*held, second, third):
        future.result(timeout=WAIT_SECONDS)
    assert first.cancelled()
    assert "/project/out/4" not in hook_out_dirs(each)  # nothing was sent for the cancelled waiter
    assert hook_ids(each) == list(range(2, 8))  # in wire order, and the cancelled waiter used no id
    assert hook_out_dirs(each)[:4] == [f"/project/out/{n}" for n in range(4)]
    assert sorted(hook_out_dirs(each)[4:]) == ["/project/out/5", "/project/out/7"]


def test_requests_close_fails_the_waiting_requests_at_once_and_sends_nothing_for_them(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    short_close_timers(monkeypatch, 2.0, 0.5)
    each = session(release.config())
    each.connection.start()
    held = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(4)]
    waiting = each.connection.call(request_in(4, hold="h4"))
    assert wait_until(lambda: len(hook_ids(each)) == 4)
    closing = threading.Thread(target=each.connection.close)
    closing.start()
    with pytest.raises(ProviderFailure) as raised:
        waiting.result(timeout=1.0)  # while close still waits 2 s for a slot for shutdown
    assert raised.value.code == "infra.provider.exited"
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive()
    for future in held:
        with pytest.raises(ProviderFailure):
            future.result(timeout=WAIT_SECONDS)
    assert "/project/out/4" not in hook_out_dirs(each)


def test_requests_ids_count_up_from_1_and_never_repeat_across_50_requests(
    session: Callable[..., Session],
) -> None:
    each = session()
    each.connection.start()
    futures = [each.connection.call(request_in(n)) for n in range(50)]
    for number, future in enumerate(futures):
        assert future.result(timeout=WAIT_SECONDS)["output"]["received"]["outDir"] == f"/project/out/{number}"
    ids = [body["id"] for body in each.bodies() if "id" in body and "method" in body]
    assert ids == list(
        range(1, 52)
    )  # in the order the provider read them: initialize is 1, then the 50 hooks


def test_requests_a_response_to_an_unknown_id_is_logged_and_ignored(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    each = session({"fault": "stray-response"})
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        each.connection.start()
        assert wait_until(
            lambda: "the provider answered request 99, which isn't pending: ignored" in caplog.text
        )
        assert each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)["coverage"] == {
            "status": "pass"
        }


def test_requests_progress_for_an_unknown_id_and_a_decreasing_fraction_are_dropped_and_the_request_completes(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    def progress(request_id: Any, **fields: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "method": "$/progress", "params": {"id": request_id, **fields}}

    before = [
        progress("@id", fraction=0.5, message="half"),
        progress(4242, fraction=0.6),
        progress("@id", fraction=0.3),
        progress("@id", fraction=0.5),
        progress("@id", stage="packing"),
        progress("@id", fraction=0.9),
    ]
    each = session()
    each.connection.start()
    seen: list[dict[str, Any]] = []
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        future = each.connection.call(request_in(0, before_result=before), progress=seen.append)
        assert future.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert [(item.get("fraction"), item.get("stage")) for item in seen] == [
        (0.5, None),
        (0.5, None),
        (None, "packing"),
        (0.9, None),
    ]
    assert seen[0]["id"] == 2
    assert "progress for request 4242, which isn't in flight, is dropped" in caplog.text
    assert "progress of request 2 fell from 0.5 to 0.3: dropped" in caplog.text


def test_requests_log_notifications_reach_the_mcp_sink_only_with_a_client_logging_level(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    def note(level: str, text: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "method": "$/log", "params": {"level": level, "message": text}}

    before = [note("debug", "low"), note("error", "h\u00e9llo")]
    sink: list[tuple[str, str]] = []
    each = session(mcp_log=lambda level, text: sink.append((level, text)))
    each.connection.start()
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        each.connection.call(request_in(0, before_result=before)).result(timeout=WAIT_SECONDS)
    assert sink == []  # no logging level set by the client
    records = [record for record in caplog.records if record.getMessage().startswith("provider synthetic: ")]
    assert [(record.provider_log_level, record.provider_log_bytes) for record in records] == [  # type: ignore[attr-defined]
        ("debug", 3),
        ("error", 6),
    ]
    assert [record.getMessage() for record in records][1] == "provider synthetic: h\u00e9llo"
    each.connection.set_client_log_level("warning")
    each.connection.call(request_in(1, before_result=before)).result(timeout=WAIT_SECONDS)
    assert sink == [("error", "h\u00e9llo")]  # from the level up
    with pytest.raises(ValueError, match="unknown logging level"):
        each.connection.set_client_log_level("loud")


def test_requests_an_unknown_notification_method_is_logged_once_over_three_sends(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    note = {"jsonrpc": "2.0", "method": "x-vendor/note", "params": {}}
    cancel = {"jsonrpc": "2.0", "method": "$/cancelRequest", "params": {"id": 1}}
    each = session({"after_initialized": [note, note, note, cancel, cancel, cancel]})
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        each.connection.start()
        each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)
    assert caplog.text.count("'x-vendor/note'") == 1
    assert caplog.text.count("'$/cancelRequest'") == 1


def test_requests_a_request_from_the_provider_gets_invalid_request(session: Callable[..., Session]) -> None:
    each = session({"fault": "ask"})
    each.connection.start()
    each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)
    assert wait_until(lambda: any("error" in body for body in each.bodies()))
    answer = next(body for body in each.bodies() if "error" in body)
    assert answer["id"] == 7
    assert answer["error"]["code"] == -32600
    assert answer["error"]["data"] == {"code": "invalid-request"}


def test_requests_a_request_with_a_relative_path_is_refused_before_it_is_sent(
    session: Callable[..., Session],
) -> None:
    each = session()
    each.connection.start()
    for name in ("projectRoot", "outDir"):
        params = {"projectRoot": "/project", "outDir": "/project/out", "input": {}, name: "relative/dir"}
        with pytest.raises(ProviderFailure) as raised:
            each.connection.call(HookRequest("kernel", "build", params))
        assert raised.value.code == "provider.invalid_params"
        assert raised.value.pointer == f"/{name}"
    assert each.wait_for_methods(2) == ["initialize", "initialized"]
    assert each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)  # the slots were given back
    assert len(hook_ids(each)) == 1


def test_requests_two_concurrent_requests_cannot_share_an_out_dir(
    session: Callable[..., Session], release: Release
) -> None:
    each = session(release.config())
    each.connection.start()
    first = each.connection.call(request_in(0, hold="a"))
    with pytest.raises(ProviderFailure) as raised:
        each.connection.call(request_in(0, hold="b"))
    assert raised.value.code == "provider.invalid_params"
    assert "/project/out/0" in raised.value.message
    second = each.connection.call(request_in(1, hold="b"))
    release.release("a", "b")
    first.result(timeout=WAIT_SECONDS)
    second.result(timeout=WAIT_SECONDS)
    assert each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)  # free again once it is answered
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/1", "/project/out/0"]


def test_requests_a_clean_shutdown_sends_shutdown_then_exit(session: Callable[..., Session]) -> None:
    each = session()
    each.connection.start()
    each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)
    started = time.monotonic()
    each.connection.close()
    assert time.monotonic() - started < 3.0
    assert each.wait_for_methods(5) == ["initialize", "initialized", "kernel/build", "shutdown", "exit"]
    assert each.process.wait(WAIT_SECONDS) == 0


def test_requests_a_provider_that_ignores_shutdown_gets_exit_after_5_s_and_its_group_is_killed_2_s_later(
    session: Callable[..., Session],
) -> None:
    each = session({"fault": "ignore-shutdown", "with_child": True})
    each.connection.start()
    child = each.child_pid()
    started = time.monotonic()
    closing = threading.Thread(target=each.connection.close)
    closing.start()
    assert wait_until(lambda: "exit" in each.methods(), 8.0)
    exit_after = time.monotonic() - started
    assert 4.9 <= exit_after < 6.0
    assert running(child)
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive()
    killed_after = time.monotonic() - started
    assert 6.9 <= killed_after < 9.0
    assert wait_until(lambda: not running(child), KILLED_SECONDS)
    assert each.methods()[-2:] == ["shutdown", "exit"]


def test_requests_an_exit_nobody_asked_for_fails_every_pending_request_with_provider_exited_and_a_tail_of_4_kib(
    session: Callable[..., Session], release: Release, tmp_path: Path
) -> None:
    die = tmp_path / "die"
    each = session(release.config(die=str(die), stderr_bytes=10000))
    each.connection.start()
    futures = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(6)]  # 4 in flight, 2 waiting
    assert wait_until(lambda: len(hook_ids(each)) == 4)
    die.touch()
    for future in futures:
        with pytest.raises(ProviderFailure) as raised:
            future.result(timeout=KILLED_SECONDS)
        assert raised.value.code == "infra.provider.exited"
        assert raised.value.diagnostic == "provider-exited"
        assert raised.value.stderr_tail == b"x" * 4096


# ---- close, ids and completion under concurrency


class WireLog:
    """Every frame whose first bytes reached the host's side of the pipe, in order. `on_frame` runs just before
    each write, on the writing thread, which holds the write lock; a request refused after it isn't logged."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.frames: list[bytes] = []
        self.on_frame: Callable[[bytes], None] = lambda frame: None
        write_all = connection_module._write_all

        def traced(stream: Any, data: bytes, start: Callable[[memoryview], int] | None = None) -> None:
            frame = bytes(data)
            self.on_frame(frame)
            if start is None:  # a notification or an answer: nothing gates it
                self.frames.append(frame)
                write_all(stream, data)
                return

            def logged(view: memoryview) -> int:
                written = start(view)
                self.frames.append(frame)
                return written

            write_all(stream, data, logged)

        monkeypatch.setattr(connection_module, "_write_all", traced)

    def methods(self) -> list[str | None]:
        return [json.loads(frame.split(b"\r\n\r\n", 1)[1]).get("method") for frame in list(self.frames)]


@pytest.fixture
def wire_log(monkeypatch: pytest.MonkeyPatch) -> WireLog:
    return WireLog(monkeypatch)


def when_frame_has(marker: bytes, event: threading.Event) -> Callable[[bytes], None]:
    return lambda frame: event.set() if marker in frame else None


def short_close_timers(monkeypatch: pytest.MonkeyPatch, shutdown: float, exit_wait: float) -> float:
    monkeypatch.setattr(connection_module, "SHUTDOWN_SECONDS", shutdown)
    monkeypatch.setattr(connection_module, "EXIT_SECONDS", exit_wait)
    return shutdown + exit_wait


def test_close_kills_the_group_within_its_deadlines_while_a_hook_write_blocks_on_a_full_pipe(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    deadlines = short_close_timers(monkeypatch, 1.0, 0.5)
    each = session({"fault": "deaf", "with_child": True})  # reads nothing after initialized
    each.connection.start()
    writing = threading.Event()
    wire_log.on_frame = when_frame_has(b'"kernel/build"', writing)
    failures: list[ProviderFailure] = []

    def call() -> None:
        try:
            each.connection.call(request_in(0, pad="a" * 900_000))  # far past the 64 KiB a pipe holds
        except ProviderFailure as failure:
            failures.append(failure)

    caller = threading.Thread(target=call, daemon=True)
    caller.start()
    assert writing.wait(WAIT_SECONDS)  # the write holds the write lock and can't finish
    closing = threading.Thread(target=each.connection.close, daemon=True)
    started = time.monotonic()
    closing.start()
    closing.join(deadlines + 5.0)
    assert not closing.is_alive(), "close() waited for a write the provider never reads"
    assert time.monotonic() - started < deadlines + 5.0
    assert_group_killed(each)
    caller.join(WAIT_SECONDS)  # the kill broke the pipe, so the blocked write ended too
    assert [failure.code for failure in failures] == ["infra.provider.exited"]


def test_close_with_every_slot_taken_for_the_shutdown_timer_skips_shutdown_and_sends_exit(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # shutdown would be a fifth pending request on a provider with a maxInFlight of 4 (protocol section 8)
    shutdown_seconds = 1.0
    short_close_timers(monkeypatch, shutdown_seconds, 2.0)
    each = session(release.config())
    each.connection.start()
    held = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(4)]
    assert wait_until(lambda: len(hook_ids(each)) == 4)
    started = time.monotonic()
    each.connection.close()
    assert time.monotonic() - started >= shutdown_seconds  # it waited the timer for a slot to free
    assert each.process.wait(WAIT_SECONDS) == 0  # exit was sent, and the provider ended by itself
    assert each.methods() == ["initialize", "initialized", *["kernel/build"] * 4, "exit"]
    for future in held:
        assert future.exception(WAIT_SECONDS).code == "infra.provider.exited"  # type: ignore[union-attr]


def test_close_sends_shutdown_once_a_slot_frees_within_the_shutdown_timer(
    session: Callable[..., Session], release: Release
) -> None:
    # every slot is taken as close begins, and the hook finishes 200 ms later: shutdown still goes (FR-022)
    each = session(release.config(**limits(1)))
    each.connection.start()
    held = each.connection.call(request_in(0, hold="h0"))
    assert wait_until(lambda: len(hook_ids(each)) == 1)
    closing = threading.Thread(target=each.connection.close)
    closing.start()
    time.sleep(0.2)
    release.release("h0")
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive()
    assert each.methods() == ["initialize", "initialized", "kernel/build", "shutdown", "exit"]
    assert held.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert each.process.wait(WAIT_SECONDS) == 0


def test_a_callback_that_calls_close_again_doesnt_hold_close_off_its_deadlines(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the waiter fails as close begins and the request in flight as it ends: each callback calls close() again,
    # on the thread that completes the future
    deadlines = short_close_timers(monkeypatch, 1.0, 0.5)
    each = session(release.config(fault="ignore-shutdown", with_child=True, **limits(1)))
    each.connection.start()
    held = each.connection.call(request_in(0, hold="h0"))
    waiting = each.connection.call(request_in(1))
    called_again: list[str] = []

    def close_again(done: Future[Any]) -> None:
        called_again.append(threading.current_thread().name)
        each.connection.close()

    held.add_done_callback(close_again)
    waiting.add_done_callback(close_again)
    closing = threading.Thread(target=each.connection.close, name="first-close", daemon=True)
    started = time.monotonic()
    closing.start()
    closing.join(deadlines + 5.0)
    assert not closing.is_alive(), "a callback's close() waited for the close that completed its future"
    # not the 2 s more of a reader that is joined while it waits in a callback for this close
    assert time.monotonic() - started < deadlines + 1.5
    assert wait_until(lambda: len(called_again) == 2)
    assert called_again[0] == "first-close"  # the waiter fails on the closing thread, as close begins
    assert waiting.exception(timeout=0).code == "infra.provider.exited"  # type: ignore[union-attr]
    assert held.exception(timeout=0).code == "infra.provider.exited"  # type: ignore[union-attr]
    assert_group_killed(each)


def test_exit_never_overtakes_shutdown_when_a_hook_holds_the_write_lock_past_the_reply_timer(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    shutdown_seconds = 1.0
    short_close_timers(monkeypatch, shutdown_seconds, 3.0)
    each = session()
    each.connection.start()
    hook_writing, exit_encoded, exit_written = threading.Event(), threading.Event(), threading.Event()

    def hold_the_hook(frame: bytes) -> None:
        if b'"exit"' in frame:
            exit_written.set()
        if b'"kernel/build"' in frame and not hook_writing.is_set():
            hook_writing.set()
            # The hook holds the write lock past the reply timer, until exit is on its way (or a while longer).
            exit_encoded.wait(shutdown_seconds + 0.5)
            time.sleep(0.2)

    wire_log.on_frame = hold_the_hook
    encode = wire.encode

    def noting_exit(message: dict[str, Any], envelope: str, payload: Any) -> bytes:
        if message.get("method") == "exit":
            exit_encoded.set()
        return encode(message, envelope, payload)

    monkeypatch.setattr(wire, "encode", noting_exit)
    transmit = connection_module.Connection._transmit

    def late_shutdown(self: Connection, make: Any, entry: Any) -> None:
        # shutdown reaches the write lock only after exit is written, or 2 s on: the lock's order can't decide
        if entry.method == "shutdown":
            exit_written.wait(shutdown_seconds + 1.0)
        transmit(self, make, entry)

    monkeypatch.setattr(connection_module.Connection, "_transmit", late_shutdown)

    def call() -> None:
        with suppress(
            ProviderFailure
        ):  # refused or failed: what is checked here is the order of the other two
            each.connection.call(request_in(0))

    caller = threading.Thread(target=call)
    caller.start()
    assert hook_writing.wait(WAIT_SECONDS)
    closing = threading.Thread(target=each.connection.close)
    closing.start()
    closing.join(WAIT_SECONDS)
    caller.join(WAIT_SECONDS)
    assert not closing.is_alive()
    assert [name for name in wire_log.methods() if name in ("shutdown", "exit")] == ["shutdown", "exit"]
    assert each.process.wait(WAIT_SECONDS) == 0  # the provider got both, in order, and ended by itself


def test_a_promoted_waiter_registered_as_close_begins_sends_nothing(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the promoted waiter's frame is built, so it would be registered, and close begins before it is written
    short_close_timers(monkeypatch, 2.0, 0.5)
    each = session(release.config(**limits(1)))
    each.connection.start()
    framing_it, go = threading.Event(), threading.Event()
    encode_frame = framing.encode_frame

    def held_encode_frame(body: bytes) -> bytes:
        if threading.current_thread().name == "provider-send" and b'"/project/out/1"' in body:
            framing_it.set()
            go.wait(WAIT_SECONDS)
        return encode_frame(body)

    monkeypatch.setattr(framing, "encode_frame", held_encode_frame)
    first = each.connection.call(request_in(0, hold="h0"))
    promoted = each.connection.call(request_in(1))
    queued = each.connection.call(request_in(2))
    release.release("h0")
    assert framing_it.wait(WAIT_SECONDS)
    closing = threading.Thread(target=each.connection.close)
    closing.start()
    assert queued.exception(timeout=WAIT_SECONDS).code == "infra.provider.exited"  # type: ignore[union-attr]
    go.set()  # close has begun
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive()
    assert hook_out_dirs(each) == ["/project/out/0"]
    assert first.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert promoted.exception(timeout=WAIT_SECONDS).code == "infra.provider.exited"  # type: ignore[union-attr]
    assert each.methods()[-2:] == ["shutdown", "exit"]  # its slot came back in time for shutdown


def test_concurrent_sends_reach_the_wire_in_the_order_of_their_ids(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    each = session()
    each.connection.start()
    first_encoding, second_writing = threading.Event(), threading.Event()
    wire_log.on_frame = when_frame_has(b'"/project/out/1"', second_writing)
    encode = wire.encode

    def held_encode(message: dict[str, Any], envelope: str, payload: Any) -> bytes:
        if (message.get("params") or {}).get("outDir") == "/project/out/0":
            first_encoding.set()
            # The first request waits between its id and its write for the second to reach the wire. With ids
            # taken under the write lock the second can't, and the wait runs out.
            second_writing.wait(1.0)
        return encode(message, envelope, payload)

    monkeypatch.setattr(wire, "encode", held_encode)
    futures: dict[int, Future[Any]] = {}
    callers = [
        threading.Thread(target=lambda n=n: futures.update({n: each.connection.call(request_in(n))}))
        for n in (0, 1)
    ]
    callers[0].start()
    assert first_encoding.wait(WAIT_SECONDS)
    callers[1].start()
    for caller in callers:
        caller.join(WAIT_SECONDS)
    for future in futures.values():
        future.result(timeout=WAIT_SECONDS)
    assert hook_ids(each) == [2, 3]  # in the order the provider read them
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/1"]


def test_a_queued_write_that_fails_as_the_provider_exits_has_one_completer_and_the_end_runs_to_completion(
    session: Callable[..., Session],
    release: Release,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    die = release.folder.parent / "die"
    each = session(release.config(die=str(die), **limits(1)))
    each.connection.start()
    attempts: list[tuple[Future[Any], str]] = []
    reader_failing = threading.Event()

    class TracedFuture(Future[Any]):
        def set_exception(self, exception: BaseException | None) -> None:
            attempts.append((self, threading.current_thread().name))
            if threading.current_thread().name == "provider-reader":
                # The connection's end has reached this future: let the promotion thread finish first, so both
                # paths reach the future before either completes it.
                reader_failing.set()
                for thread in threading.enumerate():
                    if thread.name == "provider-send":
                        thread.join(WAIT_SECONDS)
            super().set_exception(exception)

    monkeypatch.setattr(connection_module, "Future", TracedFuture)

    write_all = connection_module._write_all

    def broken_pipe_once_the_end_runs(
        stream: Any, data: bytes, start: Callable[[memoryview], int] | None = None
    ) -> None:
        if start is None or b'"/project/out/1"' not in data:
            write_all(stream, data, start)
            return
        start(memoryview(data)[:1])  # one byte out, so the request is registered and the end can reach it
        die.touch()  # the provider exits, and the reader sees its output end
        assert reader_failing.wait(WAIT_SECONDS)
        raise BrokenPipeError

    monkeypatch.setattr(connection_module, "_write_all", broken_pipe_once_the_end_runs)
    first = each.connection.call(request_in(0, hold="h0"))
    queued = each.connection.call(request_in(1))  # waits for the one slot
    with caplog.at_level(logging.ERROR, logger="benchhand.providers"):
        release.release(
            "h0"
        )  # the answer frees the slot, and the queued request is written on its own thread
        assert first.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
        assert queued.exception(timeout=KILLED_SECONDS).code == "infra.provider.exited"  # type: ignore[union-attr]
        each.connection.close()
    assert [name for future, name in attempts if future is queued] == ["provider-reader"]
    assert "the host failed to read" not in caplog.text


def test_a_second_close_waits_for_the_first_and_the_handshake_runs_to_exit(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    short_close_timers(monkeypatch, 2.0, 0.5)
    each = session({"fault": "ignore-shutdown", "with_child": True})
    each.connection.start()
    shutdown_written = threading.Event()
    wire_log.on_frame = when_frame_has(b'"shutdown"', shutdown_written)
    second_returned: list[float] = []

    def second_close() -> None:
        each.connection.close()
        second_returned.append(time.monotonic())

    first = threading.Thread(target=each.connection.close)
    second = threading.Thread(target=second_close)
    started = time.monotonic()
    first.start()
    assert shutdown_written.wait(WAIT_SECONDS)
    second.start()
    second.join(WAIT_SECONDS)
    first.join(WAIT_SECONDS)
    assert not second.is_alive()
    assert not first.is_alive()
    assert second_returned[0] - started >= 2.0  # it didn't cut the shutdown timer short
    assert each.methods()[-2:] == ["shutdown", "exit"]
    assert_group_killed(each)


def test_a_waiter_promoted_as_close_begins_sends_nothing(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    short_close_timers(monkeypatch, 2.0, 0.5)
    each = session(release.config(fault="ignore-shutdown", **limits(1)))
    each.connection.start()
    promoted, go = threading.Event(), threading.Event()
    hook_method = contract.hook_method

    def held_hook_method(kind: str, hook_id: str) -> str:
        if threading.current_thread().name == "provider-send" and not promoted.is_set():
            promoted.set()  # the waiter holds the slot and is on its way to the wire
            go.wait(WAIT_SECONDS)
        return hook_method(kind, hook_id)

    monkeypatch.setattr(contract, "hook_method", held_hook_method)
    first = each.connection.call(request_in(0, hold="h0"))
    waiting = each.connection.call(request_in(1))
    release.release("h0")
    assert promoted.wait(WAIT_SECONDS)
    closing_written = threading.Event()
    wire_log.on_frame = lambda frame: (
        closing_written.set() if b'"shutdown"' in frame or b'"exit"' in frame else None
    )
    closing = threading.Thread(target=each.connection.close)
    closing.start()
    assert closing_written.wait(WAIT_SECONDS)
    go.set()
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive()
    assert first.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert waiting.exception(timeout=WAIT_SECONDS).code == "infra.provider.exited"  # type: ignore[union-attr]
    methods = wire_log.methods()
    since_close = methods[next(i for i, name in enumerate(methods) if name in ("shutdown", "exit")) :]
    assert "kernel/build" not in since_close
    assert hook_out_dirs(each) == ["/project/out/0"]


def test_a_queued_request_sends_the_params_it_was_called_with(
    session: Callable[..., Session], release: Release
) -> None:
    each = session(release.config(**limits(1)))
    each.connection.start()
    first = each.connection.call(request_in(0, hold="h0"))
    request = request_in(1)
    queued = each.connection.call(request)  # waits for the one slot
    request.params["outDir"] = "/project/out/0"  # the live request's outDir
    request.params["input"]["late"] = True
    release.release("h0")
    first.result(timeout=WAIT_SECONDS)
    received = queued.result(timeout=WAIT_SECONDS)["output"]["received"]
    assert received == {"projectRoot": "/project", "outDir": "/project/out/1", "input": {}}
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/1"]


# ---- FR-014 to FR-017, FR-065: the outcome of a hook call

FINDING_SCHEMA = "https://benchhand.github.io/benchhand/contracts/common/finding.schema.json"
OUTPUT_INVALID = "infra.provider.output_invalid"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def listing(path: str, data: bytes, **wrong: Any) -> dict[str, Any]:
    """An artifact entry for `data` at `path` (`@out` is the request's outDir), with the fields in `wrong` changed."""
    entry = {
        "path": path,
        "mediaType": "application/octet-stream",
        "role": "report",
        "bytes": len(data),
        "sha256": digest(data),
    }
    return entry | wrong


def write(path: str, text: str) -> dict[str, str]:
    return {"op": "write", "path": path, "text": text}


def out_request(out: Path) -> HookRequest:
    return HookRequest("kernel", "build", {"projectRoot": str(out.parent), "outDir": str(out), "input": {}})


def outcome_of_call(
    session: Callable[..., Session], tmp_path: Path, config: dict[str, Any], **options: Any
) -> tuple[HookOutcome, Session]:
    """One hook call through `call_hook` against a synthetic provider, with `outDir` as `tmp_path/out`."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    each = session(config, **options)
    each.connection.start()
    return call_hook([each.connection], out_request(out)).result(timeout=KILLED_SECONDS), each


def assert_output_invalid(outcome: HookOutcome) -> ProviderFailure:
    assert outcome.failure is not None
    assert outcome.failure.code == OUTPUT_INVALID
    assert outcome.failure.diagnostic == "provider-output-invalid"
    assert outcome.coverage == "unknown"
    assert outcome.artifacts == ()
    assert outcome.result is None
    return outcome.failure


def test_artifact_a_regular_file_beneath_out_dir_is_handed_over_as_a_verified_copy(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    data, nested = b"solid bracket\n", b"\x00\x01\x02"
    config = {
        "setup": [
            write("@out/a.step", "solid bracket\n"),
            {"op": "write", "path": "@out/sub/b.bin", "text": "\u0000"},
        ],
        "result": {"artifacts": [listing("@out/a.step", data), listing("@out/sub/b.bin", b"\x00")]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert outcome.failure is None
    assert outcome.coverage == "pass"
    assert [(a.name, a.size, a.sha256, a.data) for a in outcome.artifacts] == [
        ("a.step", 14, digest(data), data),
        ("sub/b.bin", 1, digest(b"\x00"), b"\x00"),
    ]
    assert nested  # keeps the literal above in one place


def test_artifact_a_symlink_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    (tmp_path / "elsewhere.bin").write_bytes(b"data")
    config = {
        "setup": [{"op": "symlink", "path": "@out/a.bin", "target": str(tmp_path / "elsewhere.bin")}],
        "result": {"artifacts": [listing("@out/a.bin", b"data")]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message.startswith("the artifact path part 'a.bin' is a link")


def test_artifact_a_path_with_a_symlinked_parent_folder_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "x.bin").write_bytes(b"data")
    config = {
        "setup": [{"op": "symlink", "path": "@out/sub", "target": str(tmp_path / "elsewhere")}],
        "result": {"artifacts": [listing("@out/sub/x.bin", b"data")]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message.startswith("the artifact path part 'sub' is a link")


def test_artifact_a_nul_in_the_path_is_refused_with_output_invalid_and_the_call_resolves(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {"result": {"artifacts": [listing("@out/a\u0000b.bin", b"data")]}}
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == (
        f"the artifact {tmp_path}/out/a\x00b.bin is not a plain path beneath the request's outDir"
    )


def test_artifact_a_folder_the_host_cant_read_fails_the_call_instead_of_passing_it(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads any folder")
    locked = tmp_path / "out" / "locked"
    locked.mkdir(parents=True)
    locked.chmod(0)
    try:
        config = {
            "setup": [write("@out/a.bin", "data")],
            "result": {"artifacts": [listing("@out/a.bin", b"data")]},
        }
        outcome, _ = outcome_of_call(session, tmp_path, config)
    finally:
        locked.chmod(0o700)
    assert assert_output_invalid(outcome).message.startswith("outDir can't be listed completely")


def test_artifact_a_fifo_is_refused_with_output_invalid_and_never_blocks_the_host(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {
        "setup": [{"op": "fifo", "path": "@out/pipe"}],
        "result": {"artifacts": [listing("@out/pipe", b"")]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == f"the artifact {tmp_path}/out/pipe is not a regular file"


def test_artifact_a_path_outside_out_dir_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    (tmp_path / "other.bin").write_bytes(b"data")
    config = {"result": {"artifacts": [listing(str(tmp_path / "other.bin"), b"data")]}}
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == (
        f"the artifact {tmp_path}/other.bin is not beneath the request's outDir"
    )


def test_artifact_a_dot_dot_part_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    (tmp_path / "other.bin").write_bytes(b"data")
    config = {"result": {"artifacts": [listing("@out/../other.bin", b"data")]}}
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == (
        f"the artifact {tmp_path}/out/../other.bin is not a plain path beneath the request's outDir"
    )


def test_artifact_a_file_the_result_doesnt_list_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {
        "setup": [write("@out/a.bin", "data"), write("@out/sub/extra.bin", "more")],
        "result": {"artifacts": [listing("@out/a.bin", b"data")]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert (
        assert_output_invalid(outcome).message == "outDir holds files the result doesn't list: sub/extra.bin"
    )


@pytest.mark.parametrize(("delta", "message"), [(1, "has 4 bytes, the result lists 5"), (-1, None)])
def test_artifact_a_size_off_by_one_byte_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path, delta: int, message: str | None
) -> None:
    config = {
        "setup": [write("@out/a.bin", "data")],
        "result": {"artifacts": [listing("@out/a.bin", b"data", bytes=4 + delta)]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    expected = message or "is longer than the 3 bytes the result lists"
    assert assert_output_invalid(outcome).message == f"the artifact {tmp_path}/out/a.bin {expected}"


def test_artifact_a_wrong_sha256_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {
        "setup": [write("@out/a.bin", "data")],
        "result": {"artifacts": [listing("@out/a.bin", b"data", sha256=digest(b"date"))]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == (
        f"the artifact {tmp_path}/out/a.bin doesn't have the sha256 the result lists"
    )


def assert_no_path_in(value: Any, path: str) -> None:
    """The text of `path` is in no field of `value`: not in its repr, nor in any string or bytes leaf of its
    dataclass fields, dicts, lists and tuples."""
    assert path not in repr(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        for each in dataclasses.fields(value):
            assert_no_path_in(getattr(value, each.name), path)
    elif isinstance(value, dict):
        for key, item in value.items():
            assert_no_path_in(key, path)
            assert_no_path_in(item, path)
    elif isinstance(value, list | tuple):
        for item in value:
            assert_no_path_in(item, path)
    elif isinstance(value, str | bytes):
        assert path.encode() not in (value if isinstance(value, bytes) else value.encode())


def test_artifact_a_file_the_provider_rewrites_after_replying_is_handed_over_as_the_verified_copy(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    go, done = tmp_path / "go", tmp_path / "rewritten"
    config = {
        "setup": [write("@out/a.bin", "original")],
        "result": {"artifacts": [listing("@out/a.bin", b"original")]},
        "after_reply": {"wait_for": str(go), "ops": [write("@out/a.bin", "tampered")], "done": str(done)},
    }
    (tmp_path / "out").mkdir()
    each = session(config)
    each.connection.start()
    pending = call_hook([each.connection], out_request(tmp_path / "out"))
    assert wait_until(pending.done)  # the reply is in, and the host has its copy
    go.touch()
    assert wait_until(done.exists)
    outcome = pending.result(timeout=KILLED_SECONDS)
    assert (tmp_path / "out" / "a.bin").read_bytes() == b"tampered"  # the provider's file changed
    [artifact] = outcome.artifacts
    assert digest(artifact.data) == digest(b"original") == artifact.sha256  # the copy the host verified
    assert artifact.data == b"original"
    assert artifact.name == "a.bin"
    # the caller never gets the artifact's path, anywhere (the provider's own output may echo outDir)
    assert_no_path_in(outcome, str(tmp_path / "out" / "a.bin"))
    assert outcome.result is not None
    assert "artifacts" not in outcome.result  # the verified copies are `outcome.artifacts`, nothing else
    assert outcome.result["coverage"] == {"status": "pass"}


def test_outcome_an_unknown_result_is_unknown_with_its_reason_and_never_a_pass(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {"result": {"coverage": {"status": "unknown", "reason": "no mesh for this part"}}}
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert (outcome.coverage, outcome.reason, outcome.failure) == ("unknown", "no mesh for this part", None)


def test_outcome_an_unknown_result_without_a_reason_breaks_the_schema_and_is_unknown_with_the_failure(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = outcome_of_call(session, tmp_path, {"result": {"coverage": {"status": "unknown"}}})
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.protocol_violation"
    assert outcome.failure.message == (
        "the result of the response breaks the protocol schema at /coverage: 'reason' is a required property"
    )


def test_outcome_a_failing_result_is_fail_and_a_passing_one_is_pass(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    failing, _ = outcome_of_call(
        session, tmp_path, {"result": {"coverage": {"status": "fail", "reason": "thin"}}}
    )
    assert (failing.coverage, failing.reason) == ("fail", "thin")
    passing, _ = outcome_of_call(session, tmp_path, {})
    assert (passing.coverage, passing.reason, passing.artifacts) == ("pass", None, ())


def test_outcome_input_unsupported_is_unknown_with_its_reason_and_never_a_pass(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    error = {"code": -32006, "message": "no IGES import", "data": {"code": "input-unsupported"}}
    outcome, _ = outcome_of_call(session, tmp_path, {"hook_error": error})
    assert (outcome.coverage, outcome.reason, outcome.result) == ("unknown", "no IGES import", None)
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.input_unsupported"
    assert not outcome.failure.infrastructure


def test_outcome_a_hook_no_provider_declares_is_a_host_reported_unknown_and_nothing_is_sent(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    each = session()
    each.connection.start()
    request = HookRequest(
        "kernel", "export", {"projectRoot": "/p", "outDir": str(tmp_path / "o"), "input": {}}
    )
    outcome = call_hook([each.connection], request).result(timeout=KILLED_SECONDS)
    assert (outcome.coverage, outcome.reason) == (
        "unknown",
        "no available provider declares the hook kernel/export",
    )
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.hook_missing"
    assert each.wait_for_methods(2) == ["initialize", "initialized"]  # and no kernel/export after them


def test_outcome_a_hook_with_no_provider_at_all_is_unknown_with_hook_missing(tmp_path: Path) -> None:
    outcome = call_hook([], out_request(tmp_path / "out")).result()
    assert (outcome.coverage, outcome.reason) == (
        "unknown",
        "no available provider declares the hook kernel/build",
    )
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.hook_missing"


def test_outcome_a_provider_that_isnt_started_is_not_available(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    each = session()  # never started: it declares nothing yet
    outcome = call_hook([each.connection], out_request(tmp_path / "out")).result()
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.hook_missing"


def test_outcome_external_missing_keeps_the_providers_fix(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = outcome_of_call(session, tmp_path, {"fault": "hook-error"})
    assert outcome.coverage == "unknown"
    failure = outcome.failure
    assert failure is not None
    assert (failure.code, failure.fix, failure.message) == (
        "provider.external_missing",
        "install it",
        "FreeCAD is missing",
    )
    finding = failure_finding(failure, "synthetic", "kernel", "build")
    assert (finding.code, finding.action, finding.subject) == (
        "provider.external_missing",
        "install it",
        "synthetic:kernel/build",
    )


def test_outcome_a_missing_system_command_is_a_spawn_failure_that_names_it(tmp_path: Path) -> None:
    result = start_provider(manifest(), ["benchhand-no-such-program"], project_root=tmp_path)
    assert isinstance(result, ProviderFailure)
    assert result.code == "infra.provider.spawn_failed"
    assert result.diagnostic == "provider-spawn-failed"
    assert result.message.startswith("can't start the provider 'benchhand-no-such-program': ")
    assert result.infrastructure


def test_outcome_start_failure_of_a_provider_that_answers_wrongly_is_a_value_with_the_provider_stopped(
    tmp_path: Path,
) -> None:
    config = json.dumps({"log": str(tmp_path / "log"), "fault": "exit"})
    result = start_provider(manifest(), [sys.executable, str(SYNTHETIC), config], project_root=tmp_path)
    assert isinstance(result, ProviderFailure)
    assert (result.code, result.stderr_tail) == ("infra.provider.exited", b"boom\n")


def test_outcome_a_started_provider_is_a_connection_that_calls_hooks(tmp_path: Path) -> None:
    config = json.dumps({"log": str(tmp_path / "log")})
    result = start_provider(manifest(), [sys.executable, str(SYNTHETIC), config], project_root=tmp_path)
    assert isinstance(result, Connection)
    try:
        (tmp_path / "out").mkdir()
        outcome = call_hook([result], out_request(tmp_path / "out")).result(timeout=KILLED_SECONDS)
        assert outcome.coverage == "pass"
    finally:
        result.close()


def failure_of(kind: str, tmp_path: Path, session: Callable[..., Session]) -> ProviderFailure:
    """A failure of each family, made on the production path."""
    if kind == "exit-on-hook":
        outcome, _ = outcome_of_call(session, tmp_path, {"fault": "exit-on-hook"})
    elif kind == "stray-on-hook":
        outcome, _ = outcome_of_call(session, tmp_path, {"fault": "stray-on-hook"})
    elif kind == "hook-error":
        outcome, _ = outcome_of_call(session, tmp_path, {"fault": "hook-error"})
    elif kind == "output-invalid":
        outcome, _ = outcome_of_call(
            session, tmp_path, {"result": {"artifacts": [listing("/nowhere/a", b"")]}}
        )
    elif kind == "undeclared":
        outcome = call_hook([], out_request(tmp_path / "out")).result()
    else:
        each = session({"fault": "hang"}, initialize_seconds=0.3)
        with pytest.raises(ProviderFailure) as raised:
            each.connection.start()
        return raised.value
    assert outcome.failure is not None
    return outcome.failure


FAILURES = [
    ("exit-on-hook", "infra.provider.exited"),
    ("stray-on-hook", "infra.provider.protocol_violation"),
    ("output-invalid", OUTPUT_INVALID),
    ("hang", "infra.provider.timeout"),
    ("hook-error", "provider.external_missing"),
    ("undeclared", "provider.hook_missing"),
]


@pytest.mark.parametrize(("kind", "code"), FAILURES)
def test_failure_every_start_and_transport_failure_is_infra_provider_and_every_other_code_is_provider(
    session: Callable[..., Session], tmp_path: Path, kind: str, code: str
) -> None:
    failure = failure_of(kind, tmp_path, session)
    assert failure.code == code
    assert failure.infrastructure == code.startswith("infra.provider.")
    assert code.startswith("infra.provider." if failure.infrastructure else "provider.")


@pytest.mark.parametrize(("kind", "code"), FAILURES)
def test_failure_every_provider_failure_is_a_finding_that_validates_with_a_subject_and_no_path(
    session: Callable[..., Session], tmp_path: Path, kind: str, code: str
) -> None:
    failure = failure_of(kind, tmp_path, session)
    for subject, parts in (("synthetic", ()), ("synthetic:kernel/build", ("kernel", "build"))):
        finding = failure_finding(failure, "synthetic", *parts)
        document = finding.model_dump(mode="json", exclude_none=True, by_alias=True)
        validate(FINDING_SCHEMA, document)
        assert (document["code"], document["severity"], document["subject"]) == (code, "error", subject)
        assert "path" not in document
        assert "argument" not in document
        assert "host_path" not in document


def test_failure_a_finding_carries_the_schema_path_and_the_stderr_tail_in_its_message() -> None:
    failure = ProviderFailure(
        "provider-protocol-violation",
        "infra.provider.protocol_violation",
        "the result breaks the protocol schema at /coverage",
        schema_path=f"{PROTOCOL_SCHEMA}#/x",
        stderr_tail=b"boom\n",
    )
    finding = failure_finding(failure, "synthetic")
    assert finding.message == (
        f"the result breaks the protocol schema at /coverage (schema path {PROTOCOL_SCHEMA}#/x)\n"
        "the provider's standard error ended with:\nboom\n"
    )
    assert isinstance(finding, Finding)


def test_failure_a_hook_no_provider_declares_has_a_finding_with_the_hook_as_its_subject() -> None:
    failure = call_hook([], out_request(Path("/p/out"))).result().failure
    assert failure is not None
    assert failure_finding(failure, None, "kernel", "build").subject == "host:kernel/build"


def test_failure_the_start_and_transport_failures_come_first_among_the_findings(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    missing = failure_of("hook-error", tmp_path, session)
    exited = failure_of("exit-on-hook", tmp_path, session)
    codes = [finding.code for finding in failure_findings([missing, exited], "synthetic")]
    assert codes == ["infra.provider.exited", "provider.external_missing"]


@pytest.mark.parametrize(
    "kind", ["exit-on-hook", "stray-on-hook", "hook-error", "undeclared", "output-invalid"]
)
def test_failure_no_provider_failure_escapes_a_call_as_an_exception(
    session: Callable[..., Session], tmp_path: Path, kind: str
) -> None:
    failure = failure_of(kind, tmp_path, session)  # the call, `.result()` and the conversion raise nothing
    assert isinstance(failure, ProviderFailure)


def test_failure_a_call_on_a_closed_connection_is_an_outcome_and_not_an_exception(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    each = session()
    each.connection.start()
    each.connection.close()
    outcome = call_hook([each.connection], out_request(tmp_path / "out")).result(timeout=KILLED_SECONDS)
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.exited"


def test_outcome_a_request_that_still_waits_is_cancelled_with_nothing_sent_and_an_in_flight_one_is_not(
    session: Callable[..., Session], release: Release, tmp_path: Path
) -> None:
    each = session(release.config(**limits(1)))
    each.connection.start()
    running_call = call_hook([each.connection], request_in(0, hold="h0"))
    waiting = call_hook([each.connection], request_in(1, hold="h1"))
    assert waiting.cancel()
    assert not running_call.cancel()  # the provider has it: its cancel comes with the deadlines
    cancelled = waiting.result(timeout=WAIT_SECONDS)
    assert (cancelled.coverage, cancelled.failure.code if cancelled.failure else None) == (
        "unknown",
        "provider.request_cancelled",
    )
    release.release("h0")
    assert running_call.result(timeout=WAIT_SECONDS).coverage == "pass"
    assert hook_out_dirs(each) == ["/project/out/0"]


def test_failure_every_host_diagnostic_and_provider_reason_derives_a_registered_finding_code() -> None:
    from benchhand_core.codes import CODES

    infra = sorted(diagnostics.finding_code(name, infra=True) for name in diagnostics.HOST_DIAGNOSTICS)
    assert infra == [
        "infra.provider.busy",
        "infra.provider.declaration_mismatch",
        "infra.provider.environment_failed",
        "infra.provider.exited",
        "infra.provider.output_invalid",
        "infra.provider.protocol_violation",
        "infra.provider.spawn_failed",
        "infra.provider.timeout",
    ]
    reasons = [
        diagnostics.finding_code(name, infra=False)
        for name in (
            diagnostics.HOOK_MISSING,
            diagnostics.INPUT_UNSUPPORTED,
            diagnostics.EXTERNAL_MISSING,
            diagnostics.REQUEST_CANCELLED,
            diagnostics.INTERNAL_ERROR,
        )
    ]
    assert reasons == [
        "provider.hook_missing",
        "provider.input_unsupported",
        "provider.external_missing",
        "provider.request_cancelled",
        "provider.internal_error",
    ]
    assert not [code for code in (*infra, *reasons) if code not in CODES]
