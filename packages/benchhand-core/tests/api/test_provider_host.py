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
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import benchhand_core.providers as providers
import benchhand_core.providers.connection as connection_module
import benchhand_core.providers.deadlines as deadlines_module
import benchhand_core.providers.process as process_module
import pytest
from benchhand_contracts import Finding, validate
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_core.jobs import identity as identity_module
from benchhand_core.providers import (
    Connection,
    DeadlinePolicy,
    Deadlines,
    HookOutcome,
    HookRequest,
    ProviderFailure,
    ProviderProcess,
    SettingsRefused,
    call_hook,
    diagnostics,
    failure_finding,
    failure_findings,
    negotiation,
    sinks,
    start_provider,
    wire,
)
from benchhand_core.providers.process import STDERR_RING_BYTES, STDERR_TAIL_BYTES, StderrRing
from benchhand_provider import contract, framing
from benchhand_provider.conformance import fake_provider, messages
from deadline_support import load_policy
from job_support import STARTUP_SECONDS, Pids, running, wait_until
from pydantic import BaseModel

SYNTHETIC = Path(__file__).resolve().parent.parent / "fixtures" / "synthetic_provider.py"
PROTOCOL_DOC = Path(__file__).resolve().parents[4] / "docs" / "contract" / "provider-protocol.md"
PROTOCOL_SCHEMA = "https://benchhand.dev/contracts/provider/protocol.schema.json"
UNSAFE = 2**53  # one past the largest integer a message may carry
BUILD = ("kernel", "build")
EXPORT = ("kernel", "export")
KILLED_SECONDS = 15.0  # for a killed group to be gone


def manifest(
    *hooks: tuple[str, str],
    needs: dict[str, bool] | None = None,
    protocol: tuple[int, int] = (1, 1),
    timeouts: dict[str, int] | None = None,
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
            **({"timeouts": timeouts} if timeouts else {}),
        }
    )


class Session:
    """A synthetic provider, its process and its connection."""

    def __init__(
        self, tmp_path: Path, config: dict[str, Any], declared: ProviderManifest, **options: Any
    ) -> None:
        stderr_sizes = options.pop("stderr_sizes", None)
        self.log = tmp_path / "received.log"
        self.child = tmp_path / "child.pid"
        config = {"log": str(self.log), **config}
        with_child = config.pop("with_child", False)
        if with_child:
            config["child"] = str(self.child)
        self.process = ProviderProcess(
            [sys.executable, str(SYNTHETIC), json.dumps(config)],
            project_root=tmp_path,
            stderr_sizes=stderr_sizes,
        )
        if (
            with_child
        ):  # before a timer of the connection runs: the child is up however slowly the provider starts
            try:
                self.child_pid()
            except BaseException:
                self.process.kill()
                raise
        self.connection = Connection(self.process, declared, project_root=tmp_path, **options)

    def bodies(self) -> list[dict[str, Any]]:
        """The bodies the provider logged. The provider may be writing a line while this reads, so a last line
        with no newline yet isn't read."""
        if not self.log.exists():
            return []
        lines = self.log.read_bytes().split(b"\n")
        return [json.loads(line) for line in lines[:-1] if line]

    def methods(self) -> list[str]:
        return [body["method"] for body in self.bodies() if "method" in body]

    def wait_for_methods(self, count: int) -> list[str]:
        """The methods received once there are `count` of them: the provider logs a body after it is sent."""
        assert wait_until(lambda: len(self.methods()) >= count), f"the provider received {self.methods()}"
        return self.methods()

    def child_pid(self) -> int:
        assert wait_until(self.child.exists, STARTUP_SECONDS), "the provider started no child"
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


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="the fill-input fault fills its own stdin through /proc/self/fd/0",
)
def test_connection_a_provider_that_stops_reading_mid_handshake_is_killed_when_the_initialize_timer_runs_out(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    stuck = tmp_path / "stuck"
    each = session({"fault": "fill-input", "stuck": str(stuck), "with_child": True}, initialize_seconds=1.0)
    raised: list[ProviderFailure] = []

    def start() -> None:
        try:
            each.connection.start()
        except ProviderFailure as failure:
            raised.append(failure)

    started = time.monotonic()
    starter = threading.Thread(target=start, daemon=True)
    starter.start()
    starter.join(KILLED_SECONDS)
    if starter.is_alive():
        each.process.kill()  # free the `initialized` write, which nothing else ends
        starter.join(KILLED_SECONDS)
        pytest.fail("start() blocked on its `initialized` write past the initialize timer")
    assert stuck.exists()  # the reply came: it was the write that blocked
    assert [failure.code for failure in raised] == ["infra.provider.timeout"]
    assert time.monotonic() - started < KILLED_SECONDS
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
        "capabilities": {
            "hooks": ["kernel"],
            "features": ["project-root", "progress", "cancel", "artifacts"],
        },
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


CI_RUNNER_FACTOR = 6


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
"""What a schema call may be given of a 60 KiB message: the elided message is under 100 bytes."""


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
    with pytest.raises(ProviderFailure) as raised:  # returns while every holder is still held
        each.connection.call(request_in(8, hold="h8"))
    assert raised.value.code == "infra.provider.busy"
    assert raised.value.diagnostic == "provider-busy"
    release.release(*(f"h{n}" for n in range(9)))
    for future in futures:
        future.result(timeout=WAIT_SECONDS)
    assert hook_out_dirs(each) == [f"/project/out/{n}" for n in range(8)]  # nothing was sent for the ninth


def test_requests_queued_requests_reach_the_wire_in_the_order_they_queued_though_the_sender_starts_late(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two slots free at once, so two queued requests hold one each. Every send thread is held at its start until
    # both handoffs are staged, so no timing decides the result: exactly one sender must have been scheduled for
    # the two, and once it runs, it writes the first before the second.
    each = session(release.config(**limits(2)))
    each.connection.start()
    senders: list[threading.Thread] = []
    go = threading.Event()
    thread_start = threading.Thread.start

    def gated_start(self: threading.Thread) -> None:
        if self.name == "provider-send":
            senders.append(self)
            run = self.run
            self.run = lambda: (go.wait(WAIT_SECONDS), run())[1]  # type: ignore[method-assign]
        thread_start(self)

    monkeypatch.setattr(threading.Thread, "start", gated_start)
    try:
        futures = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(2)]
        futures += [each.connection.call(request_in(n)) for n in (2, 3)]
        assert not senders  # both waited for a slot: nothing was handed off yet
        release.release("h0", "h1")
        for future in futures[:2]:
            future.result(timeout=WAIT_SECONDS)
        admission = each.connection._admission
        assert admission is not None
        assert wait_until(lambda: admission.waiting == 0)  # both waiters hold a slot, so both are handed off
        assert wait_until(lambda: len(senders) >= 1)
        assert not wait_until(lambda: len(senders) > 1, timeout=0.3), "more than one sender was scheduled"
        assert hook_ids(each) == [2, 3]  # nothing of the two queued was sent while the sender waits
    finally:
        go.set()
    for future in futures:
        future.result(timeout=WAIT_SECONDS)
    assert hook_out_dirs(each) == [f"/project/out/{n}" for n in range(4)]
    assert hook_ids(each) == [2, 3, 4, 5]


class BlockedWriter:
    """A hook request whose frame holds the write lock, on a thread of its own, until `unblock()`."""

    def __init__(self, each: Session, wire_log: WireLog, number: int) -> None:
        self.writing, self.go = threading.Event(), threading.Event()
        marker = f'"/project/out/{number}"'.encode()

        def hold(frame: bytes) -> None:
            if marker in frame and not self.writing.is_set():
                self.writing.set()
                self.go.wait(WAIT_SECONDS)

        wire_log.on_frame = hold
        self.futures: list[Future[Any]] = []
        self.failures: list[ProviderFailure] = []

        def call() -> None:
            try:
                self.futures.append(each.connection.call(request_in(number)))
            except ProviderFailure as failure:
                self.failures.append(failure)

        self.thread = threading.Thread(target=call, daemon=True)
        self.thread.start()
        assert self.writing.wait(WAIT_SECONDS)

    def unblock(self) -> None:
        self.go.set()
        self.thread.join(WAIT_SECONDS)
        assert not self.thread.is_alive()


def test_requests_the_callback_of_a_queued_request_that_fails_unsent_can_wait_for_the_request_queued_after_it(
    session: Callable[..., Session], release: Release, wire_log: WireLog
) -> None:
    # The first queued request takes a slot and times out waiting for the write lock; its callback waits for the
    # second, which takes the slot it freed. The second is sent while the callback still waits.
    config, declared = two_hooks(release, 2, build=60, export=2)
    each = session(config, declared)
    each.connection.start()
    held = each.connection.call(request_in(0, hold="h0"))
    writer = BlockedWriter(each, wire_log, 1)
    started = time.monotonic()
    expiring = each.connection.call(export_in(2, "never"))
    later = each.connection.call(request_in(3))
    waited: list[Any] = []
    expiring.add_done_callback(lambda _: waited.append(later.result(timeout=WAIT_SECONDS)))
    release.release("h0")
    assert held.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert time.monotonic() - started < 1.8  # the expiring request holds the freed slot before its deadline
    failure = raised_failure(expiring, 5.0)
    assert (failure.diagnostic, failure.code) == ("provider-timeout", "infra.provider.timeout")
    writer.unblock()
    assert wait_until(lambda: len(waited) == 1, 5.0), "the callback held back the request it waits for"
    assert waited[0]["coverage"] == {"status": "pass"}
    assert writer.futures[0].result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/1", "/project/out/3"]


def test_requests_a_queued_request_with_a_slot_whose_deadline_passes_behind_a_blocked_write_fails_at_once(
    session: Callable[..., Session], release: Release, wire_log: WireLog
) -> None:
    # Two queued requests take a slot each. The first waits for the write lock, which a frame holds; the
    # second's deadline passes behind it. It fails then, and its slot goes to the next waiter.
    config, declared = two_hooks(release, 3, build=60, export=2)
    each = session(config, declared)
    each.connection.start()
    held = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(2)]
    writer = BlockedWriter(each, wire_log, 2)
    started = time.monotonic()
    head = each.connection.call(request_in(3))
    expiring = each.connection.call(export_in(4, "never"))
    after = each.connection.call(request_in(5))
    release.release("h0", "h1")
    for future in held:
        future.result(timeout=WAIT_SECONDS)
    assert time.monotonic() - started < 1.8  # both queued requests hold a slot before the deadline
    failure = raised_failure(expiring, 5.0)
    assert (failure.diagnostic, failure.code) == ("provider-timeout", "infra.provider.timeout")
    assert time.monotonic() - started < 3.5
    assert not head.done()  # it still waits for the write lock, and the expiring request didn't wait for it
    writer.unblock()
    assert head.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert after.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}  # it took the freed slot
    assert hook_out_dirs(each) == [f"/project/out/{n}" for n in (0, 1, 2, 3, 5)]
    assert cancels(each) == []


def test_requests_close_fails_every_queued_request_that_holds_a_slot_and_wasnt_sent_before_it_returns(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    short_close_timers(monkeypatch, 0.5, 0.5)
    each = session(release.config(**limits(3)))
    each.connection.start()
    held = [each.connection.call(request_in(n, hold=f"h{n}")) for n in range(2)]
    writer = BlockedWriter(each, wire_log, 2)
    unsent = [each.connection.call(request_in(n)) for n in (3, 4, 5)]  # two take a slot, the third waits
    release.release("h0", "h1")
    for future in held:
        future.result(timeout=WAIT_SECONDS)
    closing = threading.Thread(target=each.connection.close, daemon=True)
    closing.start()
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive()
    for future in unsent:
        assert future.exception(timeout=0).code == "infra.provider.exited"  # type: ignore[union-attr]
    writer.unblock()
    assert [failure.code for failure in writer.failures] == ["infra.provider.exited"]
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/1"]


def test_requests_a_queued_request_whose_send_thread_cant_start_fails_and_the_next_one_is_sent(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    each = session(release.config(**limits(1)))
    each.connection.start()
    refusing = [True]

    class RefusingThread(threading.Thread):
        def start(self) -> None:
            if refusing[0] and self.name == "provider-send":
                raise RuntimeError("can't start new thread")
            super().start()

    monkeypatch.setattr(threading, "Thread", RefusingThread)
    first = each.connection.call(request_in(0, hold="h0"))
    stranded = [each.connection.call(request_in(n)) for n in (1, 2)]
    release.release("h0")
    assert first.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    for future in stranded:
        assert raised_failure(future, WAIT_SECONDS).diagnostic == "internal-error"
    refusing[0] = False
    again = each.connection.call(request_in(3, hold="h3"))
    queued = each.connection.call(request_in(4))  # waits for the one slot, which nothing holds back
    release.release("h3")
    assert again.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert queued.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert hook_out_dirs(each) == ["/project/out/0", "/project/out/3", "/project/out/4"]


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
        assert wait_until(
            lambda: len(seen) == 4
        )  # progress is delivered off the reader, maybe after the result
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


def test_requests_a_clean_shutdown_sends_shutdown_then_exit(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(connection_module, "SHUTDOWN_SECONDS", 60.0)
    each = session()
    each.connection.start()
    each.connection.call(request_in(0)).result(timeout=WAIT_SECONDS)
    ended, raised = threading.Event(), []

    def close() -> None:
        try:
            each.connection.close()
        except BaseException as error:  # handed to the test thread below
            raised.append(error)
        finally:
            ended.set()

    threading.Thread(target=close, daemon=True).start()
    assert ended.wait(WAIT_SECONDS), "close waited for its timer, not for the reply to shutdown"
    assert raised == [], "close raised"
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

        def traced(stream: Any, data: bytes, start: Callable[[memoryview], memoryview] | None = None) -> None:
            frame = bytes(data)
            self.on_frame(frame)
            if start is None:  # a notification or an answer: nothing gates it
                self.frames.append(frame)
                write_all(stream, data)
                return

            def logged(view: memoryview) -> memoryview:
                rest = start(view)
                self.frames.append(frame)
                return rest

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
        stream: Any, data: bytes, start: Callable[[memoryview], memoryview] | None = None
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


def cut_after_a_prefix(monkeypatch: pytest.MonkeyPatch, marker: bytes) -> threading.Event:
    """Make the frame of the request whose bytes hold `marker` fail in a way the host didn't expect, once its
    first 16 bytes reached the pipe. The event is set as they go out."""
    write_all = connection_module._write_all
    cut = threading.Event()

    def cutting(stream: Any, data: bytes, start: Callable[[memoryview], memoryview] | None = None) -> None:
        if start is None or marker not in bytes(data) or cut.is_set():
            write_all(stream, data, start)
            return
        start(memoryview(data)[:16])  # a real prefix goes out, and the request is registered
        cut.set()
        raise RuntimeError("the host's own bug")

    monkeypatch.setattr(connection_module, "_write_all", cutting)
    return cut


def test_a_frame_cut_short_ends_the_connection_and_a_callback_that_waits_for_the_cut_request_holds_nothing_back(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One slot. The queued request takes it as the first is answered, and its frame is cut short. The request
    # queued after it has a done callback that waits for it: the end must not complete them in turn on one thread.
    each = session(release.config(**limits(1), with_child=True))
    each.connection.start()
    cut = cut_after_a_prefix(monkeypatch, b'"/project/out/1"')
    first = each.connection.call(request_in(0, hold="h0"))
    cut_request = each.connection.call(request_in(1))
    queued = each.connection.call(request_in(2))
    waited: list[BaseException | None] = []
    queued.add_done_callback(lambda _: waited.append(cut_request.exception(timeout=WAIT_SECONDS)))
    release.release("h0")
    assert first.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
    assert cut.wait(WAIT_SECONDS)
    failure = cut_request.exception(timeout=3.0)
    assert isinstance(failure, ProviderFailure)
    assert failure.message == "the host failed to send a request"
    assert queued.exception(timeout=3.0) is failure
    assert wait_until(lambda: len(waited) == 1, 3.0), "the callback held back the request it waits for"
    assert waited[0] is failure
    assert_group_killed(each)
    assert hook_out_dirs(each) == ["/project/out/0"]  # the provider never read the cut frame whole


class CutWindow(logging.Handler):
    """Runs `act` once, on the thread that reports the cut frame, before the connection ends for it."""

    def __init__(self, act: Callable[[], None]) -> None:
        super().__init__()
        self.act = act

    def emit(self, record: logging.LogRecord) -> None:
        if record.getMessage() == "the host failed to send a request":
            self.act()


def test_after_a_frame_is_cut_short_no_request_or_notification_writes_a_byte(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The frame of request 1 is cut short. As the host reports it, before the connection ends, a request is called
    # and a request in flight is cancelled: neither the request nor the `$/cancelRequest` may follow the cut bytes.
    each = session(release.config(**limits(3)))
    each.connection.start()
    in_flight = each.connection.call(request_in(0, hold="never"))
    assert wait_until(lambda: hook_out_dirs(each) == ["/project/out/0"])
    cut_after_a_prefix(monkeypatch, b'"/project/out/1"')
    tried: list[bytes] = []
    traced = connection_module._write_all

    def tracing(stream: Any, data: bytes, start: Callable[[memoryview], memoryview] | None = None) -> None:
        tried.append(bytes(data))
        traced(stream, data, start)

    monkeypatch.setattr(connection_module, "_write_all", tracing)
    refused: list[BaseException] = []

    def in_the_window() -> None:
        try:
            each.connection.call(request_in(9))
        except ProviderFailure as failure:
            refused.append(failure)
        assert each.connection.cancel(in_flight)
        wait_until(lambda: len(tried) > 1, 0.5)  # a `$/cancelRequest` would be written by now

    window = CutWindow(in_the_window)
    logging.getLogger(connection_module.log.name).addHandler(window)
    try:
        with pytest.raises(ProviderFailure, match="the host failed to send a request"):
            each.connection.call(request_in(1))
    finally:
        logging.getLogger(connection_module.log.name).removeHandler(window)
    assert len(refused) == 1
    assert len(tried) == 1, [frame[:120] for frame in tried]  # the cut frame, and nothing after it
    assert b'"/project/out/1"' in tried[0]
    raised_failure(in_flight)


def test_after_a_frame_is_cut_short_a_request_from_the_provider_gets_no_answer_and_no_second_end(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As the host reports the cut frame, before the connection ends for it, a request of the provider is read.
    # Its answer is skipped under the write lock: the end the cut began stays the only one, with its own failure.
    each = session(release.config(**limits(2)))
    each.connection.start()
    cut_after_a_prefix(monkeypatch, b'"/project/out/1"')
    tried: list[bytes] = []
    traced = connection_module._write_all

    def tracing(stream: Any, data: bytes, start: Callable[[memoryview], memoryview] | None = None) -> None:
        tried.append(bytes(data))
        traced(stream, data, start)

    monkeypatch.setattr(connection_module, "_write_all", tracing)
    asked = {"jsonrpc": "2.0", "id": 77, "method": "tools/list"}

    def in_the_window() -> None:
        each.connection._dispatch(asked, framing.dumps(asked))

    window = CutWindow(in_the_window)
    logging.getLogger(connection_module.log.name).addHandler(window)
    try:
        with pytest.raises(ProviderFailure, match="the host failed to send a request"):
            each.connection.call(request_in(1))
    finally:
        logging.getLogger(connection_module.log.name).removeHandler(window)
    assert len(tried) == 1, [frame[:120] for frame in tried]  # the cut frame, and no answer after it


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


# ---- FR-019 to FR-021, FR-023, FR-064: deadlines, cancel, grace and kill (critique C2; security review S6)

TWO_HOOKS = [{"kind": "kernel", "id": "build"}, {"kind": "kernel", "id": "export"}]
GRACE = 5.0  # protocol section 8: the cancel grace


def export_in(number: int, hold: str, **input_fields: Any) -> HookRequest:
    """A kernel/export request, held like `request_in`'s."""
    return HookRequest(
        "kernel",
        "export",
        {
            "projectRoot": "/project",
            "outDir": f"/project/out/{number}",
            "input": {**input_fields, "hold": hold},
        },
    )


def cancels(each: Session) -> list[int]:
    """The ids of the `$/cancelRequest` notifications the provider received."""
    return [body["params"]["id"] for body in each.bodies() if body.get("method") == "$/cancelRequest"]


def two_hooks(release: Release, in_flight: int, **timeouts: int) -> tuple[dict[str, Any], ProviderManifest]:
    """The config and manifest of a provider with kernel/build and kernel/export, `in_flight` slots and the
    manifest's deadlines `timeouts` by method (`kernel/build` as `build`)."""
    named = {f"kernel/{name}": seconds for name, seconds in timeouts.items()}
    config = release.config(
        reply={"hooks": TWO_HOOKS, "limits": {"maxMessageBytes": 1048576, "maxInFlight": in_flight}}
    )
    return config, manifest(BUILD, EXPORT, timeouts=named)


def raised_failure(future: Future[Any], timeout: float = KILLED_SECONDS) -> ProviderFailure:
    with pytest.raises(ProviderFailure) as raised:
        future.result(timeout=timeout)
    return raised.value


def test_timeout_a_hung_hook_gets_a_cancel_at_its_deadline_and_provider_timeout_after_the_grace_with_the_whole_group_gone(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    """The oracle `test_process_lifecycle.py:174`: a timeout ends the whole family before it reports."""
    each = session(
        release.config(with_child=True), manifest(timeouts={"kernel/build": 1}), deadlines=clock.deadlines
    )
    each.connection.start()
    future = each.connection.call(request_in(1, hold="never"))
    assert wait_until(lambda: "kernel/build" in each.methods())
    assert clock.armed(1.0)  # the hook's deadline
    clock.advance(1.0)
    assert wait_until(lambda: cancels(each) == [2], KILLED_SECONDS), (
        each.methods()
    )  # initialize is 1, the hook 2
    assert clock.armed(GRACE)
    clock.advance(GRACE)
    failure = raised_failure(future)
    assert (failure.diagnostic, failure.code) == ("provider-timeout", "infra.provider.timeout")
    assert each.process.wait(0) != 0  # the group was gone before the failure was reported
    assert wait_until(lambda: not running(each.child_pid()), KILLED_SECONDS), "the provider's child lived"


def test_cancel_a_provider_that_honours_the_cancel_ends_the_request_cancelled_and_stays_up(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    each = session(release.config(), deadlines=clock.deadlines)
    each.connection.start()
    future = each.connection.call(request_in(1, hold="never", on_cancel="cancelled"))
    assert wait_until(lambda: "kernel/build" in each.methods())
    assert each.connection.cancel(future)
    failure = raised_failure(
        future
    )  # on a clock that never moves: the provider's answer, not the grace's end
    assert (failure.diagnostic, failure.code) == ("request-cancelled", "provider.request_cancelled")
    assert cancels(each) == [2]
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0.3)  # the provider was not killed
    release.release("again")
    assert each.connection.call(request_in(2, hold="again")).result(timeout=WAIT_SECONDS)["coverage"] == {
        "status": "pass"
    }


def test_cancel_a_provider_that_cannot_stop_is_killed_when_the_grace_ends_and_the_request_ends_cancelled(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    each = session(release.config(with_child=True), deadlines=clock.deadlines)
    each.connection.start()
    future = each.connection.call(request_in(1, hold="never"))
    assert wait_until(lambda: "kernel/build" in each.methods())
    assert each.connection.cancel(future)
    assert wait_until(lambda: cancels(each) == [2], KILLED_SECONDS), each.methods()
    assert clock.armed(GRACE)
    clock.advance(GRACE)
    failure = raised_failure(future)
    assert (failure.diagnostic, failure.code) == ("request-cancelled", "provider.request_cancelled")
    assert each.process.wait(0) != 0
    assert wait_until(lambda: not running(each.child_pid()), KILLED_SECONDS)


def test_cancel_a_request_that_waits_for_a_slot_leaves_the_queue_and_nothing_is_sent_for_it(
    session: Callable[..., Session], release: Release
) -> None:
    config, declared = two_hooks(release, 1)
    each = session(config, declared)
    each.connection.start()
    holder = each.connection.call(request_in(1, hold="h1"))
    waiting = each.connection.call(export_in(2, "h2"))
    assert each.connection.cancel(waiting)
    assert waiting.cancelled()
    release.release("h1", "h2")
    holder.result(timeout=WAIT_SECONDS)
    time.sleep(0.3)
    assert "kernel/export" not in each.methods()
    assert cancels(each) == []


def test_timeout_a_request_queued_behind_a_full_max_in_flight_whose_deadline_passes_is_failed_unsent(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    config, declared = two_hooks(release, 1, build=60, export=1)
    each = session(config, declared, deadlines=clock.deadlines)
    each.connection.start()
    holder = each.connection.call(request_in(1, hold="h1"))
    waiting = each.connection.call(export_in(2, "h2"))
    clock.advance(0.9)
    settle()
    assert not waiting.done()
    clock.advance(0.2)
    failure = raised_failure(waiting, 5.0)
    assert (failure.diagnostic, failure.code) == ("provider-timeout", "infra.provider.timeout")
    release.release("h1", "h2")
    assert holder.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}  # the holder is untouched
    time.sleep(0.3)
    assert each.methods() == ["initialize", "initialized", "kernel/build"]  # no export, no cancel
    assert cancels(each) == []


def test_timeout_a_deadline_that_passes_before_the_request_is_written_fails_it_unsent(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    each = session({}, manifest(timeouts={"kernel/build": 1}))
    each.connection.start()
    transmit = connection_module.Connection._transmit

    def late(self: Connection, make: Callable[[int], dict[str, Any]], entry: Any) -> None:
        if entry.hook:
            time.sleep(
                1.5
            )  # the host is slow to write: the deadline passes with a slot held, before any byte
        transmit(self, make, entry)

    monkeypatch.setattr(connection_module.Connection, "_transmit", late)
    with pytest.raises(ProviderFailure) as raised:  # a request that couldn't be sent is raised by the call
        each.connection.call(request_in(1))
    assert (raised.value.diagnostic, raised.value.code) == ("provider-timeout", "infra.provider.timeout")
    time.sleep(0.3)
    assert each.methods() == ["initialize", "initialized"]  # nothing was sent, not even a cancel


class ArmedDeadlines(Deadlines):
    """`Deadlines` that record the seconds each timer was armed for, once it is armed."""

    def __init__(self, policy: DeadlinePolicy | None = None, *, clock: Callable[[], float]) -> None:
        super().__init__(policy, clock=clock)
        self.armed: list[tuple[float, deadlines_module.Timer]] = []

    @property
    def armed_for(self) -> list[float]:
        return [seconds for seconds, _ in self.armed]

    def schedule(self, seconds: float, action: Callable[[], None]) -> deadlines_module.Timer:
        timer = super().schedule(seconds, action)
        self.armed.append((seconds, timer))
        return timer


class Clock:
    """A monotonic clock that moves only when the test moves it, for the timers of one `Deadlines`."""

    def __init__(self, policy: DeadlinePolicy | None = None) -> None:
        self.now = 1000.0
        self.deadlines = ArmedDeadlines(policy, clock=lambda: self.now)

    def advance(self, seconds: float) -> None:
        self.now += seconds
        self.deadlines.wake()

    def armed(self, seconds: float) -> bool:
        """Whether a timer was armed for exactly `seconds` and is due that long after now, which is when the
        clock last moved: the timer runs from the moment its event began. The wait is bounded."""
        if not wait_until(lambda: seconds in self.deadlines.armed_for, KILLED_SECONDS):
            return False
        timer = [timer for armed, timer in self.deadlines.armed if armed == seconds][-1]
        return timer.due == self.now + seconds


@pytest.fixture
def clock() -> Iterator[Clock]:
    """A controlled clock, whose scheduler is closed at the end."""
    controlled = Clock()
    yield controlled
    controlled.deadlines.close()


def settle() -> None:
    """Give the scheduler's thread time to run a timer that was wrongly due, before a test asserts that it did not."""
    time.sleep(0.1)


def test_timeout_the_slot_wait_counts_against_the_deadline_from_the_call(
    session: Callable[..., Session], release: Release
) -> None:
    # On a clock that moves only when told: the export is called at 0 with a deadline of 1 s and gets its slot
    # at 0.6. At 1.1 the deadline from the call has passed; one restarted at the send would be due at 1.6.
    clock = Clock()
    config, declared = two_hooks(release, 1, build=60, export=1)
    each = session(config, declared, deadlines=clock.deadlines)
    each.connection.start()
    holder = each.connection.call(request_in(1, hold="h1"))
    waiting = each.connection.call(export_in(2, "never"))
    clock.advance(0.6)
    release.release("h1")
    holder.result(timeout=WAIT_SECONDS)
    assert wait_until(lambda: "kernel/export" in each.methods()), each.methods()  # sent at 0.6
    time.sleep(0.3)
    assert cancels(each) == []  # its deadline isn't due yet
    clock.advance(0.5)
    assert wait_until(lambda: cancels(each) == [3], 4.0), each.methods()  # at 1.1, the deadline from the call
    clock.advance(GRACE)
    failure = raised_failure(waiting)
    assert (failure.diagnostic, failure.code) == ("provider-timeout", "infra.provider.timeout")


def test_timeout_a_request_whose_frame_still_blocks_when_the_grace_kill_comes_ends_with_provider_timeout(
    session: Callable[..., Session], monkeypatch: pytest.MonkeyPatch, wire_log: WireLog
) -> None:
    # The request's first bytes went out, and the rest of its frame holds the write lock on a provider that
    # reads nothing: its cancel waits behind it, the grace runs out and the kill breaks the pipe under the write.
    grace = 0.5
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", grace)
    each = session({"fault": "deaf", "with_child": True}, manifest(timeouts={"kernel/build": 1}))
    each.connection.start()
    writing = threading.Event()
    wire_log.on_frame = when_frame_has(b'"kernel/build"', writing)
    raised: list[ProviderFailure] = []

    def call() -> None:
        try:
            each.connection.call(request_in(0, pad="a" * 900_000))  # far past the 64 KiB a pipe holds
        except ProviderFailure as failure:
            raised.append(failure)

    started = time.monotonic()
    caller = threading.Thread(target=call, daemon=True)
    caller.start()
    assert writing.wait(WAIT_SECONDS)
    caller.join(KILLED_SECONDS)
    assert not caller.is_alive(), "the blocked write outlived the kill"
    assert [(failure.diagnostic, failure.code) for failure in raised] == [
        ("provider-timeout", "infra.provider.timeout")
    ]  # its own outcome, not the provider-exited of the broken pipe
    assert 1.0 + grace - 0.2 <= time.monotonic() - started < 1.0 + grace + 2.0
    assert_group_killed(each)


def test_timeout_a_request_that_waits_for_the_write_lock_behind_a_blocked_frame_fails_unsent_at_its_deadline(
    session: Callable[..., Session],
    release: Release,
    monkeypatch: pytest.MonkeyPatch,
    wire_log: WireLog,
) -> None:
    short_close_timers(monkeypatch, 0.5, 0.5)
    config, declared = two_hooks(release, 4, build=60, export=1)
    each = session({**config, "fault": "deaf", "with_child": True}, declared)
    each.connection.start()
    writing = threading.Event()
    wire_log.on_frame = when_frame_has(b'"kernel/build"', writing)
    raised: dict[str, ProviderFailure] = {}

    def call(name: str, request: HookRequest) -> None:
        try:
            each.connection.call(request)
        except ProviderFailure as failure:
            raised[name] = failure

    blocking = threading.Thread(target=call, args=("build", request_in(0, pad="a" * 900_000)), daemon=True)
    blocking.start()
    assert writing.wait(
        WAIT_SECONDS
    )  # the build's partial frame holds the write lock, its deadline 60 s away
    started = time.monotonic()
    waiting = threading.Thread(target=call, args=("export", export_in(1, "never")), daemon=True)
    waiting.start()
    waiting.join(4.0)
    assert not waiting.is_alive(), "the export waited for the write lock past its deadline"
    assert 0.9 <= time.monotonic() - started < 2.5
    assert (raised["export"].diagnostic, raised["export"].code) == (
        "provider-timeout",
        "infra.provider.timeout",
    )
    assert wire_log.methods() == ["initialize", "initialized", "kernel/build"]  # no export, no cancel
    assert blocking.is_alive()  # the build is untouched: the provider wasn't killed for the export
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0.1)
    each.connection.close()
    blocking.join(WAIT_SECONDS)
    assert raised["build"].diagnostic == "provider-exited"


def test_cancel_a_slow_progress_callback_doesnt_hold_off_the_reply_to_the_cancel_and_nothing_is_killed(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    grace = 0.5
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", grace)
    each = session(release.config())
    each.connection.start()
    entered = threading.Event()

    def slow(_: dict[str, Any]) -> None:
        entered.set()
        time.sleep(grace + 1.0)  # past the grace

    progress = {"jsonrpc": "2.0", "method": "$/progress", "params": {"id": "@id", "fraction": 0.1}}
    request = request_in(1, hold="never", on_cancel="cancelled", before_result=[progress])
    future = each.connection.call(request, progress=slow)
    assert entered.wait(WAIT_SECONDS)
    assert each.connection.cancel(future)
    failure = raised_failure(future, grace + 0.5)  # before the callback returns
    assert (failure.diagnostic, failure.message) == ("request-cancelled", "stopped")  # the provider's answer
    assert cancels(each) == [2]
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(grace + 1.5)  # past the grace and the callback: the provider was not killed
    release.release("again")
    assert each.connection.call(request_in(2, hold="again")).result(timeout=WAIT_SECONDS)["coverage"] == {
        "status": "pass"
    }


def test_timeout_callbacks_of_the_timed_out_and_the_displaced_request_that_wait_for_each_other_hold_off_neither(
    session: Callable[..., Session], release: Release, monkeypatch: pytest.MonkeyPatch
) -> None:
    grace = 0.5
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", grace)
    config, declared = two_hooks(release, 4, build=60, export=1)
    each = session(config, declared)
    each.connection.start()
    other = each.connection.call(request_in(1, hold="never"))
    hung = each.connection.call(export_in(2, "never"))
    waited: list[BaseException | None] = []
    other.add_done_callback(lambda _: waited.append(hung.exception(timeout=10.0)))
    hung.add_done_callback(lambda _: waited.append(other.exception(timeout=10.0)))
    started = time.monotonic()
    own = raised_failure(hung, 1.0 + grace + 3.0)
    assert (own.diagnostic, own.code) == ("provider-timeout", "infra.provider.timeout")
    assert time.monotonic() - started < 1.0 + grace + 2.0
    displaced = raised_failure(other, 1.0)
    assert (displaced.diagnostic, displaced.code) == ("provider-exited", "infra.provider.exited")
    assert wait_until(lambda: len(waited) == 2, 2.0)


def test_timeout_a_reply_that_arrives_during_the_grace_is_kept(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    each = session(release.config(), manifest(timeouts={"kernel/build": 1}), deadlines=clock.deadlines)
    each.connection.start()
    future = each.connection.call(request_in(1, hold="never", on_cancel="result", cancel_delay=0.2))
    assert wait_until(lambda: "kernel/build" in each.methods())
    clock.advance(1.1)  # the deadline: the cancel goes out, and the reply comes during the grace
    result = future.result(timeout=WAIT_SECONDS)
    assert result["coverage"] == {"status": "pass"}
    assert cancels(each) == [2]
    clock.advance(GRACE)  # past the end of the grace
    settle()
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0.1)  # the provider was not killed after its reply


def test_timeout_a_second_in_flight_request_on_the_killed_provider_fails_provider_exited(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    config, declared = two_hooks(release, 4, build=60, export=1)
    each = session(config, declared, deadlines=clock.deadlines)
    each.connection.start()
    other = each.connection.call(request_in(1, hold="never"))
    hung = each.connection.call(export_in(2, "never"))
    assert wait_until(lambda: "kernel/export" in each.methods()), each.methods()
    assert clock.armed(1.0)  # the export's deadline
    clock.advance(1.0)
    assert wait_until(lambda: cancels(each) == [3], KILLED_SECONDS), each.methods()
    assert clock.armed(GRACE)
    clock.advance(GRACE)
    own = raised_failure(hung)
    assert (own.diagnostic, own.code) == ("provider-timeout", "infra.provider.timeout")
    displaced = raised_failure(other, 1.0)
    assert (displaced.diagnostic, displaced.code) == ("provider-exited", "infra.provider.exited")


def test_timeout_a_provider_whose_progress_callback_blocks_is_still_killed_on_time(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    each = session(release.config(), manifest(timeouts={"kernel/build": 1}), deadlines=clock.deadlines)
    each.connection.start()
    entered, unblock = threading.Event(), threading.Event()

    def blocked(_: dict[str, Any]) -> None:
        entered.set()
        unblock.wait(60.0)

    progress = {"jsonrpc": "2.0", "method": "$/progress", "params": {"id": "@id", "fraction": 0.1}}
    future = each.connection.call(request_in(1, hold="never", before_result=[progress]), progress=blocked)
    try:
        assert entered.wait(WAIT_SECONDS)  # the callback is stuck
        assert clock.armed(1.0)
        clock.advance(1.0)
        assert wait_until(lambda: cancels(each) == [2], KILLED_SECONDS)  # out though the reader was stuck
        assert clock.armed(GRACE)
        clock.advance(GRACE)
        failure = raised_failure(future)
        assert failure.diagnostic == "provider-timeout"
        assert each.process.wait(0) != 0
    finally:
        unblock.set()


def test_timeout_progress_does_not_extend_a_deadline(
    session: Callable[..., Session], release: Release, clock: Clock
) -> None:
    each = session(release.config(), manifest(timeouts={"kernel/build": 1}), deadlines=clock.deadlines)
    each.connection.start()
    seen: list[float] = []
    future = each.connection.call(
        request_in(1, hold="never", ticks=True), progress=lambda params: seen.append(params["fraction"])
    )
    assert wait_until(lambda: len(seen) >= 1)
    clock.advance(0.5)
    before = len(seen)
    assert wait_until(lambda: len(seen) >= before + 2)  # progress kept coming after the clock moved
    assert cancels(each) == []
    clock.advance(0.6)  # the original deadline, not one restarted by a progress message
    assert wait_until(lambda: cancels(each) == [2], KILLED_SECONDS)
    clock.advance(GRACE)
    assert raised_failure(future).diagnostic == "provider-timeout"


def test_timeout_an_answered_request_is_never_cancelled_after_its_deadline(
    session: Callable[..., Session],
) -> None:
    each = session({}, manifest(timeouts={"kernel/build": 1}))
    each.connection.start()
    each.connection.call(request_in(1)).result(timeout=WAIT_SECONDS)
    time.sleep(1.6)
    assert cancels(each) == []
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0.1)


def test_timeout_a_malformed_providers_timeouts_override_refuses_the_call_and_sends_nothing(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    policy = load_policy(tmp_path, user='[providers.timeouts]\n"kernel/build" = "soon"\n')
    each = session({}, deadlines=Deadlines(policy), initialize_seconds=30.0)
    each.connection.start()
    with pytest.raises(SettingsRefused) as raised:
        each.connection.call(request_in(1))  # not the class default of 300 s
    assert raised.value.code == "settings.invalid_value"
    assert "soon" not in raised.value.message
    time.sleep(0.2)
    assert each.methods() == ["initialize", "initialized"]


def test_timeout_an_override_over_its_class_ceiling_refuses_the_call_and_sends_nothing(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    policy = load_policy(tmp_path, project='[providers.timeouts]\n"synthetic:kernel/build" = 4801\n')
    each = session({}, deadlines=Deadlines(policy), initialize_seconds=30.0)
    each.connection.start()
    with pytest.raises(SettingsRefused) as raised:
        each.connection.call(request_in(1))
    assert raised.value.code == "settings.limit_out_of_range"
    time.sleep(0.2)
    assert each.methods() == ["initialize", "initialized"]


def test_timeout_the_deadline_of_an_override_applies_over_the_manifests(
    session: Callable[..., Session], release: Release, tmp_path: Path
) -> None:
    policy = load_policy(tmp_path, user='[providers.timeouts]\n"synthetic:kernel/build" = 1\n')
    controlled = Clock(policy)
    each = session(
        release.config(), manifest(timeouts={"kernel/build": 3000}), deadlines=controlled.deadlines
    )
    try:
        each.connection.start()
        future = each.connection.call(request_in(1, hold="never"))
        assert wait_until(lambda: "kernel/build" in each.methods())
        controlled.advance(0.9)
        settle()
        assert cancels(each) == []
        controlled.advance(0.2)  # the override's 1 s, long before the manifest's 3000 s
        assert wait_until(lambda: cancels(each) == [2], KILLED_SECONDS)
        controlled.advance(GRACE)
        assert raised_failure(future).diagnostic == "provider-timeout"
    finally:
        controlled.deadlines.close()


def test_timeout_initialize_gets_the_timer_of_its_policy_and_a_provider_that_never_answers_is_killed(
    session: Callable[..., Session],
) -> None:
    controlled = Clock(DeadlinePolicy(initialize_s=int(HANG_INITIALIZE_SECONDS)))
    each = session({"fault": "hang", "with_child": True}, deadlines=controlled.deadlines)
    try:
        with ThreadPoolExecutor(max_workers=1) as starting:
            future = starting.submit(each.connection.start)
            assert controlled.armed(HANG_INITIALIZE_SECONDS), (
                "the initialize timer of the policy was never armed"
            )
            assert controlled.deadlines.armed_for == [HANG_INITIALIZE_SECONDS]  # not a hook's timer
            controlled.advance(
                HANG_INITIALIZE_SECONDS
            )  # the timer's action ends the start, not the wait for the reply
            assert raised_failure(future).diagnostic == "provider-timeout"
    finally:
        controlled.deadlines.close()
    assert_group_killed(each)


# ---- FR-014 to FR-017, FR-065: the outcome of a hook call

FINDING_SCHEMA = "https://benchhand.dev/contracts/common/finding.schema.json"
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


UNFOLD = ("cad-app", "unfold")
UNFOLD_INPUT = {"step": "/project/LMP-0007.step", "kFactor": 0.44}  # `dxf` is under each call's outDir
DXF_TEXT = "0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n"
FLAT_STEP_TEXT = "ISO-10303-21;\nEND-ISO-10303-21;\n"
DXF_WRITTEN = {  # the provider writes the DXF the input names and lists it with its role
    "setup": [write("@out/LMP-0007.dxf", DXF_TEXT)],
    "artifacts": [listing("@out/LMP-0007.dxf", DXF_TEXT.encode(), role="dxf", mediaType="image/vnd.dxf")],
}
FLAT_STEP_LISTING = listing(
    "@out/LMP-0007-flat.step", FLAT_STEP_TEXT.encode(), role="flat-step", mediaType="model/step"
)
L_BRACKET_BEND = {
    "kind": "bend",
    "direction": "up",
    "angle": 90.0,
    "innerRadius": 2.0,
    "kFactor": 0.44,
    "bendAllowance": 4.523893,
    "bendDeduction": 3.476107,
    "outsideSetback": 4.0,
}
L_BRACKET_FLAT = {  # the trial's L-bracket at K 0.44, which SheetMetal unfolds to the same flat
    "thickness": 2.0,
    "flatSize": {"x": 66.523893, "y": 20.0},
    "flatArea": 1302.203535,
    "bends": [L_BRACKET_BEND],
    "warnings": [],
}
SHARP_BEND_WARNING = {"code": "SHARP_BEND_ASSUMED_RADIUS", "message": "a sharp bend was given radius 0.5"}


def unfold_config(config: dict[str, Any]) -> dict[str, Any]:
    """The synthetic provider's config for an unfold call: it declares the hook, writes the DXF and lists it,
    with `config`'s `setup` and `result` keys in place of the defaults."""
    result = {"artifacts": DXF_WRITTEN["artifacts"]} | config.get("result", {})
    return (
        {"reply": {"hooks": [{"kind": "cad-app", "id": "unfold"}]}, "setup": DXF_WRITTEN["setup"]}
        | config
        | {"result": result}
    )


def unfold_params(out: Path, **input_fields: Any) -> dict[str, Any]:
    given = UNFOLD_INPUT | {"dxf": str(out / "LMP-0007.dxf")} | input_fields
    return {"projectRoot": str(out.parent), "outDir": str(out), "input": given}


def unfold_call(
    session: Callable[..., Session], tmp_path: Path, config: dict[str, Any], **input_fields: Any
) -> tuple[HookOutcome, Session]:
    """One `cad-app/unfold` call through `call_hook` against a synthetic provider that declares it."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    each = session(unfold_config(config), manifest(UNFOLD))
    each.connection.start()
    request = HookRequest(*UNFOLD, unfold_params(out, **input_fields))
    return call_hook([each.connection], request).result(timeout=KILLED_SECONDS), each


def test_unfold_a_pass_with_its_flat_pattern_is_handed_over(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = unfold_call(session, tmp_path, {"result": {"output": L_BRACKET_FLAT}})
    assert outcome.failure is None
    assert outcome.coverage == "pass"
    assert outcome.result is not None
    assert outcome.result["output"] == L_BRACKET_FLAT
    assert [(each.name, each.role, each.data) for each in outcome.artifacts] == [
        ("LMP-0007.dxf", "dxf", DXF_TEXT.encode())
    ]


def test_unfold_a_pass_with_its_dxf_and_requested_flat_step_is_handed_over(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {
        "setup": [*DXF_WRITTEN["setup"], write("@out/LMP-0007-flat.step", FLAT_STEP_TEXT)],
        "result": {"output": L_BRACKET_FLAT, "artifacts": [*DXF_WRITTEN["artifacts"], FLAT_STEP_LISTING]},
    }
    outcome, _ = unfold_call(session, tmp_path, config, flatStep=str(tmp_path / "out" / "LMP-0007-flat.step"))
    assert outcome.failure is None
    assert outcome.coverage == "pass"
    assert [(each.name, each.role) for each in outcome.artifacts] == [
        ("LMP-0007.dxf", "dxf"),
        ("LMP-0007-flat.step", "flat-step"),
    ]


def test_unfold_a_pass_without_its_dxf_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {"setup": [], "result": {"output": L_BRACKET_FLAT, "artifacts": []}}
    outcome, _ = unfold_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == (
        "a cad-app/unfold pass lacks the artifacts its input names: dxf LMP-0007.dxf"
    )


def test_unfold_a_pass_whose_dxf_is_listed_under_another_role_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    as_report = listing("@out/LMP-0007.dxf", DXF_TEXT.encode(), role="report")
    outcome, _ = unfold_call(
        session, tmp_path, {"result": {"output": L_BRACKET_FLAT, "artifacts": [as_report]}}
    )
    assert assert_output_invalid(outcome).message == (
        "a cad-app/unfold pass lacks the artifacts its input names: dxf LMP-0007.dxf"
    )


def test_unfold_a_pass_without_its_requested_flat_step_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    flat_step = str(tmp_path / "out" / "LMP-0007-flat.step")
    outcome, _ = unfold_call(session, tmp_path, {"result": {"output": L_BRACKET_FLAT}}, flatStep=flat_step)
    assert assert_output_invalid(outcome).message == (
        "a cad-app/unfold pass lacks the artifacts its input names: flat-step LMP-0007-flat.step"
    )


@pytest.mark.parametrize(
    ("field", "place"),
    [
        ("dxf", "/project/out/LMP-0007.dxf"),  # another folder
        ("dxf", "@out/../LMP-0007.dxf"),  # a `..` part
        ("flatStep", "@out"),  # outDir itself
    ],
)
def test_unfold_an_input_destination_outside_its_out_dir_is_refused_before_it_is_sent(
    session: Callable[..., Session], tmp_path: Path, field: str, place: str
) -> None:
    destination = place.replace("@out", str(tmp_path / "out"))
    outcome, each = unfold_call(
        session, tmp_path, {"result": {"output": L_BRACKET_FLAT}}, **{field: destination}
    )
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.invalid_params"
    assert outcome.failure.pointer == f"/input/{field}"
    assert outcome.failure.message == (
        f"the cad-app/unfold input {field} {destination} is not a plain path beneath the request's outDir"
    )
    assert outcome.coverage == "unknown"
    assert "cad-app/unfold" not in each.methods()


def test_call_a_changed_out_dir_after_the_call_is_sent_changes_nothing_that_is_verified(
    session: Callable[..., Session], tmp_path: Path, release: Release
) -> None:
    out, elsewhere = tmp_path / "out", tmp_path / "elsewhere"
    out.mkdir()
    elsewhere.mkdir()
    config = release.config(
        setup=[write("@out/a.bin", "data")], result={"artifacts": [listing("@out/a.bin", b"data")]}
    )
    each = session(config)
    each.connection.start()
    params = {"projectRoot": str(tmp_path), "outDir": str(out), "input": {"hold": "h"}}
    pending = call_hook([each.connection], HookRequest("kernel", "build", params))
    params["outDir"] = str(elsewhere)  # the caller's dict, changed once the call is sent
    release.release("h")
    outcome = pending.result(timeout=KILLED_SECONDS)
    assert outcome.failure is None
    assert outcome.coverage == "pass"
    assert [(each.name, each.data) for each in outcome.artifacts] == [("a.bin", b"data")]


def test_unfold_a_pass_without_output_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = unfold_call(session, tmp_path, {"result_without": ["output"]})
    assert assert_output_invalid(outcome).message == "a cad-app/unfold pass has no output"


def test_unfold_a_pass_with_flatmat_warnings_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    warned = L_BRACKET_FLAT | {"warnings": [SHARP_BEND_WARNING]}
    outcome, _ = unfold_call(session, tmp_path, {"result": {"output": warned}})
    assert assert_output_invalid(outcome).message == (
        "a cad-app/unfold pass has flatmat warnings: SHARP_BEND_ASSUMED_RADIUS"
    )


def test_unfold_a_warned_flat_reported_unknown_is_handed_over_as_unknown(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    warned = L_BRACKET_FLAT | {"warnings": [SHARP_BEND_WARNING]}
    unknown = {"status": "unknown", "reason": "SHARP_BEND_ASSUMED_RADIUS"}
    outcome, _ = unfold_call(session, tmp_path, {"result": {"coverage": unknown, "output": warned}})
    assert outcome.failure is None
    assert (outcome.coverage, outcome.reason) == ("unknown", "SHARP_BEND_ASSUMED_RADIUS")


def test_unfold_a_part_flatmat_refuses_is_a_fail_without_output(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    refused = {"status": "fail", "reason": "NOT_TWO_SKINS: the solid is not a sheet"}
    outcome, _ = unfold_call(
        session, tmp_path, {"result": {"coverage": refused}, "result_without": ["output"]}
    )
    assert outcome.failure is None
    assert (outcome.coverage, outcome.reason) == ("fail", "NOT_TWO_SKINS: the solid is not a sheet")


def test_unfold_an_output_that_breaks_its_definition_is_refused_with_its_schema_path(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    folded = L_BRACKET_FLAT | {"bends": [L_BRACKET_BEND | {"kind": "fold"}]}
    outcome, _ = unfold_call(session, tmp_path, {"result": {"output": folded}})
    failure = assert_output_invalid(outcome)
    assert failure.pointer == "/output/bends/0/kind"
    assert failure.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/CadAppUnfoldBend/properties/kind/enum"


def test_unfold_an_output_field_its_definition_lacks_is_dropped(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = unfold_call(session, tmp_path, {"result": {"output": L_BRACKET_FLAT | {"svg": "x"}}})
    assert outcome.failure is None
    assert outcome.result is not None
    assert outcome.result["output"] == L_BRACKET_FLAT


def test_unfold_an_input_that_breaks_its_definition_is_refused_before_it_is_sent(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, each = unfold_call(session, tmp_path, {"result": {"output": L_BRACKET_FLAT}}, kFactor=1.5)
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.invalid_params"
    assert outcome.failure.pointer == "/input/kFactor"
    assert (
        outcome.failure.schema_path
        == f"{PROTOCOL_SCHEMA}#/$defs/CadAppUnfoldInput/properties/kFactor/maximum"
    )
    assert outcome.coverage == "unknown"
    assert "cad-app/unfold" not in each.methods()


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


def test_outcome_a_request_that_still_waits_is_cancelled_with_nothing_sent_and_the_one_in_flight_is_untouched(
    session: Callable[..., Session], release: Release, tmp_path: Path
) -> None:
    each = session(release.config(**limits(1)))
    each.connection.start()
    running_call = call_hook([each.connection], request_in(0, hold="h0"))
    waiting = call_hook([each.connection], request_in(1, hold="h1"))
    assert waiting.cancel()
    assert cancels(each) == []  # nothing went to the provider for the waiting one
    cancelled = waiting.result(timeout=WAIT_SECONDS)
    assert (cancelled.coverage, cancelled.failure.code if cancelled.failure else None) == (
        "unknown",
        "provider.request_cancelled",
    )
    release.release("h0")
    assert running_call.result(timeout=WAIT_SECONDS).coverage == "pass"
    assert hook_out_dirs(each) == ["/project/out/0"]


def test_outcome_cancelling_a_sent_request_cancels_it_at_the_provider_and_ends_it_cancelled_within_the_grace(
    session: Callable[..., Session], release: Release, tmp_path: Path, clock: Clock
) -> None:
    each = session(release.config(), deadlines=clock.deadlines)
    each.connection.start()
    pending = call_hook([each.connection], held_out_request(tmp_path, BUILD, on_cancel="cancelled"))
    assert wait_until(lambda: "kernel/build" in each.methods())  # the request is on the wire
    assert pending.cancel()
    outcome = pending.result(timeout=WAIT_SECONDS)  # on a clock that never moves: the provider's answer
    assert (outcome.coverage, outcome.failure.code if outcome.failure else None) == (
        "unknown",
        "provider.request_cancelled",
    )
    assert cancels(each) == [2]  # initialize is 1, the hook 2
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0.3)  # the provider answered in the grace and was not killed
    assert not pending.cancel()  # the request is over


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


# ---- FR-019 to FR-021, FR-065: a deadline's end through the hook outcome, as a value


def held_out_request(tmp_path: Path, kind_and_id: tuple[str, str], **input_fields: Any) -> HookRequest:
    """A held request whose `outDir` is a real folder beneath `tmp_path`, named after its hook."""
    out = tmp_path / f"out-{kind_and_id[1]}"
    out.mkdir(exist_ok=True)
    params = {"projectRoot": str(tmp_path), "outDir": str(out), "input": {"hold": "never", **input_fields}}
    return HookRequest(*kind_and_id, params)


def test_outcome_a_timeout_and_the_kill_after_its_grace_resolve_to_unknown_outcomes_and_raise_nothing(
    session: Callable[..., Session], release: Release, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", 0.5)
    config, declared = two_hooks(release, 4, build=60, export=1)
    each = session(config, declared)
    each.connection.start()
    other = call_hook([each.connection], held_out_request(tmp_path, BUILD))
    hung = call_hook([each.connection], held_out_request(tmp_path, EXPORT))
    own, displaced = hung.result(timeout=KILLED_SECONDS), other.result(timeout=KILLED_SECONDS)
    for outcome, diagnostic in ((own, "provider-timeout"), (displaced, "provider-exited")):
        assert outcome.failure is not None
        assert (outcome.coverage, outcome.failure.diagnostic) == ("unknown", diagnostic)
        assert outcome.failure.infrastructure
        assert (outcome.result, outcome.artifacts) == (None, ())
    assert each.process.wait(0) != 0  # the grace ran out and the group was killed


@pytest.mark.parametrize("linked", [False, True], ids=["regular", "symlink"])
def test_outcome_a_reply_accepted_during_the_grace_has_its_artifacts_verified(
    session: Callable[..., Session], release: Release, tmp_path: Path, linked: bool
) -> None:
    (tmp_path / "elsewhere.bin").write_bytes(b"data")
    made = (
        {"op": "symlink", "path": "@out/a.bin", "target": str(tmp_path / "elsewhere.bin")}
        if linked
        else write("@out/a.bin", "data")
    )
    config = release.config(setup=[made], result={"artifacts": [listing("@out/a.bin", b"data")]})
    each = session(config, manifest(timeouts={"kernel/build": 1}))
    each.connection.start()
    request = held_out_request(tmp_path, BUILD, on_cancel="result", cancel_delay=0.5)
    outcome = call_hook([each.connection], request).result(timeout=GRACE + 3.0)
    assert cancels(each) == [2]  # the reply came after the cancel, within the grace
    if linked:
        assert assert_output_invalid(outcome).message.startswith("the artifact path part 'a.bin' is a link")
    else:
        assert (outcome.failure, outcome.coverage) == (None, "pass")
        assert [(a.name, a.data) for a in outcome.artifacts] == [("a.bin", b"data")]
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0.1)  # a provider that answered within the grace is not killed


# ---- FR-069: native Windows starts no provider (R18)


@pytest.fixture
def native_windows(monkeypatch: pytest.MonkeyPatch) -> list[Sequence[str]]:
    """The platform patched to native Windows, and the supervisor spawn replaced by one that records its command
    and fails the test. The list holds the commands it was asked to start."""
    spawned: list[Sequence[str]] = []

    def spawn(command: Sequence[str], **_: Any) -> None:
        spawned.append(command)
        raise AssertionError("a provider was started on native Windows")

    monkeypatch.setattr(identity_module, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(identity_module.sys, "platform", "win32")
    monkeypatch.setattr(process_module, "SupervisedProcess", spawn)
    return spawned


def test_windows_start_provider_starts_no_process(
    native_windows: list[Sequence[str]], tmp_path: Path
) -> None:
    result = start_provider(manifest(), [sys.executable, str(SYNTHETIC), "{}"], project_root=tmp_path)
    assert isinstance(result, ProviderFailure)
    assert result.code == "infra.provider.platform_unsupported"
    assert native_windows == []


def test_windows_hook_call_starts_no_process(native_windows: list[Sequence[str]], tmp_path: Path) -> None:
    call_hook([], out_request(tmp_path / "out")).result()
    assert native_windows == []


def test_windows_hook_call_is_unknown_with_platform_unsupported(
    native_windows: list[Sequence[str]], tmp_path: Path
) -> None:
    outcome = call_hook([], out_request(tmp_path / "out")).result()
    assert outcome.coverage == "unknown"
    assert outcome.result is None
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.platform_unsupported"
    assert outcome.failure.infrastructure
    assert (
        outcome.reason
        == "providers don't run natively on this platform: process groups are POSIX only; win32 has none"
    )


def test_windows_finding_fix_names_the_container(native_windows: list[Sequence[str]], tmp_path: Path) -> None:
    outcome = call_hook([], out_request(tmp_path / "out")).result()
    assert outcome.failure is not None
    finding = failure_finding(outcome.failure, None, "kernel", "build")
    assert finding.code == "infra.provider.platform_unsupported"
    assert finding.action == "benchhand mcp --container"


# ---- FR-058, SC-002, SC-012: the kit's fake provider commits each fault, and the host reacts as protocol sections 1, 2, 5 and 8 say

FAKE = [sys.executable, "-m", "benchhand_provider.conformance.fake_provider"]
READY = b"fake-provider ready\n"
# SC-002: a reaction comes within the fault's timer plus 1 s on a quiet runner; the wall time is scaled for a loaded one
SLACK = 1.0 * CI_RUNNER_FACTOR
FRAME_FAULT_MESSAGES = {
    "missing-content-length": "framing error on standard output: missing Content-Length",
    "duplicate-content-length": "framing error on standard output: duplicate Content-Length",
    "oversized-body": "framing error on standard output: a body of 16777217 bytes exceeds the limit of {limit}",
    "deep-nesting": "framing error on standard output: nesting deeper than 64",
    "duplicate-keys": "framing error on standard output: duplicate key 'jsonrpc' in an object",
    "long-header-line": "framing error on standard output: header line longer than 1024 bytes",
    "too-many-headers": "framing error on standard output: more than 8 header lines",
    "batch": "the message breaks the protocol schema at /: [] is not valid under any of the given schemas",
    "stray-stdout": "framing error on standard output: header lines must end in CRLF",
}
PRE_INITIALIZE_LIMIT = 1048576  # protocol section 1: the body limit before `initialize` completes
HANG_INITIALIZE_SECONDS = (
    2 * KILLED_SECONDS
)  # longer than any real wait for the start: only the timer ends it
NEGOTIATED_LIMIT = 16777216  # the host's proposal, which the fake provider's reply leaves as it is


class InProcessProvider:
    """The kit's `FakeProvider` on a thread of this process, with the surface of a `ProviderProcess` that
    `Connection` uses. A kill ends the thread: the host's reaction to a fault is the same, with no spawn of a
    process, and the real process and its group are the tests' elsewhere (`REAL_PROCESS_FAULTS`)."""

    def __init__(self, fault: str, at: str, monkeypatch: pytest.MonkeyPatch) -> None:
        host_in_read, host_in_write = os.pipe()
        host_out_read, host_out_write = os.pipe()
        error_read, self._error_write = os.pipe()
        self.stdin = os.fdopen(host_in_write, "wb", 0)
        self.stdout = os.fdopen(host_out_read, "rb", 0)
        self.stderr = StderrRing(os.fdopen(error_read, "rb", 0), STDERR_RING_BYTES, STDERR_TAIL_BYTES)
        self.killed = threading.Event()
        self._ended_on_its_own = False
        self._status: int | None = None
        self._provider = (os.fdopen(host_in_read, "rb"), os.fdopen(host_out_write, "wb"))
        monkeypatch.setattr(fake_provider, "note", self._note)
        monkeypatch.setattr(fake_provider, "hang", self._hang)
        self._thread = threading.Thread(
            target=self._serve, args=(fault, at), name="fake-provider", daemon=True
        )
        self._thread.start()

    def _note(self, line: str) -> None:
        os.write(self._error_write, f"{line}\n".encode())

    def _hang(self) -> None:
        self.killed.wait()
        raise _Killed

    def _serve(self, fault: str, at: str) -> None:
        stdin, stdout = self._provider
        try:
            self._note("fake-provider ready")
            fake_provider.FakeProvider(fault, at, stdin, stdout).run()
            self._status = -signal.SIGKILL if self.killed.is_set() else 0
        except SystemExit as exit_:
            self._status = int(exit_.code or 0)
        except (_Killed, OSError, ValueError):  # killed: the host closed what the provider was serving
            self._status = -signal.SIGKILL
        finally:
            for stream in (stdin, stdout):
                with suppress(OSError, ValueError):
                    stream.close()
            os.close(self._error_write)

    def command_exited(self, timeout: float = 0.0) -> bool:
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def wait(self, timeout: float) -> int:
        self._thread.join(timeout)
        if self._thread.is_alive():
            raise subprocess.TimeoutExpired("fake-provider", timeout)
        assert self._status is not None
        return self._status

    def kill(self, timeout: float | None = None) -> int:
        self._ended_on_its_own = self._ended_on_its_own or not self._thread.is_alive()
        if not self._ended_on_its_own:
            self.killed.set()
            with suppress(OSError):
                self.stdin.close()  # a provider that waits for a frame reads its end
        return self.wait(KILLED_SECONDS if timeout is None else timeout)

    def ended_on_its_own(self) -> bool:
        return self._ended_on_its_own or (not self._thread.is_alive() and not self.killed.is_set())

    def terminate(self) -> int:
        return self.kill()

    def close(self) -> None:
        try:
            self.terminate()
        finally:
            for pipe in (self.stdin, self.stdout):
                with suppress(OSError):
                    pipe.close()
            self.stderr.stop()


class _Killed(BaseException):
    """The host killed the in-process provider while it held."""


class Fake:
    """The kit's fake provider, started as a provider with one fault, and its connection."""

    def __init__(  # noqa: PLR0913 - the fault, where it is committed and how the provider is carried, keyword-only
        self,
        tmp_path: Path,
        fault: str,
        *,
        at: str | None = None,
        child: bool = False,
        in_process: pytest.MonkeyPatch | None = None,
        declared: ProviderManifest | None = None,
        **options: Any,
    ) -> None:
        self.child = tmp_path / "fake-child.pid"
        self.clock: Clock | None = None
        command = [
            *FAKE,
            fault,
            *(["--at", at] if at else []),
            *(["--spawn-child", str(self.child)] if child else []),
        ]
        self.process = (
            cast("ProviderProcess", InProcessProvider(fault, at or "initialize", in_process))
            if in_process is not None
            else ProviderProcess(command, project_root=tmp_path)
        )
        self.connection = Connection(self.process, declared or manifest(), project_root=tmp_path, **options)
        assert wait_until(lambda: self.process.stderr.contents().startswith(READY)), (
            "the fake never got ready"
        )

    def stderr(self) -> bytes:
        return self.process.stderr.contents()

    def request(self, **input_fields: Any) -> HookRequest:
        return build_request(**input_fields)

    def assert_group_gone(self) -> None:
        """The provider and its child are gone: the host ended the group."""
        pid = int(self.child.read_text())
        assert wait_until(lambda: not running(pid), KILLED_SECONDS), "the provider's child outlived the fault"
        assert self.process.wait(KILLED_SECONDS) != 0


@pytest.fixture
def fake(tmp_path: Path, pids: Pids) -> Iterator[Callable[..., Fake]]:
    made: list[Fake] = []

    def make(fault: str, **options: Any) -> Fake:
        made.append(Fake(tmp_path, fault, **options))
        return made[-1]

    yield make
    for each in made:
        with suppress(Exception):
            each.connection.close()
        if each.clock is not None:
            each.clock.deadlines.close()
        if each.child.exists():
            pids.known.append(int(each.child.read_text()))


def assert_the_host_serves_another_provider(tmp_path: Path, *, deadlines: Deadlines | None = None) -> None:
    """SC-002: after the fault, a second provider starts and answers a call through the same host, on the host's
    scheduler when the fault ran on one."""
    (tmp_path / "second-project").mkdir()
    second = start_provider(
        manifest(), [*FAKE, "none"], project_root=tmp_path / "second-project", deadlines=deadlines
    )
    assert isinstance(second, Connection), second
    try:
        result = second.call(build_request()).result(timeout=KILLED_SECONDS)
        assert result == {"coverage": {"status": "pass"}, "artifacts": []}
    finally:
        second.close()


def failed_start(each: Fake) -> ProviderFailure:
    """The failure of `start`, run on a thread so that a start that never ends fails the wait for it."""
    starting = ThreadPoolExecutor(max_workers=1)
    try:
        return raised_failure(starting.submit(each.connection.start))
    finally:
        starting.shutdown(wait=False)


def failed_hung_start(each: Fake) -> ProviderFailure:
    """`initialize` is never answered; its timer is on the controlled clock, which moves once, by that timer."""
    assert each.clock is not None
    with ThreadPoolExecutor(max_workers=1) as starting:
        future = starting.submit(each.connection.start)
        assert each.clock.armed(HANG_INITIALIZE_SECONDS), "the initialize timer was never armed"
        assert each.clock.deadlines.armed_for == [HANG_INITIALIZE_SECONDS]
        each.clock.advance(HANG_INITIALIZE_SECONDS)
        return raised_failure(future)


def failed_hook(each: Fake) -> ProviderFailure:
    each.connection.start()
    return raised_failure(each.connection.call(each.request()))


def failed_cancel(each: Fake) -> ProviderFailure:
    each.connection.start()
    future = each.connection.call(each.request())
    assert wait_until(lambda: b"request 2 held\n" in each.stderr()), each.stderr()
    assert each.connection.cancel(future)
    # the cancel is delivered, and the host's grace timer, on the controlled clock, is armed and not yet due
    assert wait_until(lambda: b"cancel ignored: 2\n" in each.stderr()), each.stderr()
    assert not future.done()
    assert each.clock is not None
    assert each.clock.armed(GRACE)
    each.clock.advance(GRACE)
    return raised_failure(future)


def failed_hang(each: Fake) -> ProviderFailure:
    """The hook is held; its deadline and then its cancel grace run on the controlled clock."""
    assert each.clock is not None
    each.connection.start()
    future = each.connection.call(each.request())
    assert wait_until(lambda: b"request 2 held\n" in each.stderr()), each.stderr()
    assert each.clock.armed(1.0)
    each.clock.advance(1.0)
    assert each.clock.armed(GRACE)
    each.clock.advance(GRACE)
    return raised_failure(future)


@dataclasses.dataclass(frozen=True)
class Reaction:
    """What the host does about a fault: how it ends, and how long its timer is."""

    fault: str
    at: str | None
    act: Callable[[Fake], ProviderFailure]
    diagnostic: str
    code: str
    message: str
    timer: float = 0.0
    """The seconds the host's timer takes on the controlled clock, which only the act moves; 0 for a fault that
    the host reports at once, with the clock frozen."""
    stderr: bytes = READY
    """What the provider wrote to standard error, which a failure of the host's shows as its tail."""
    options: Callable[[], dict[str, Any]] = dict


def frame_reaction(fault: str, at: str) -> Reaction:
    limit = PRE_INITIALIZE_LIMIT if at == "initialize" else NEGOTIATED_LIMIT
    return Reaction(
        fault,
        at,
        failed_start if at == "initialize" else failed_hook,
        "provider-protocol-violation",
        "infra.provider.protocol_violation",
        FRAME_FAULT_MESSAGES[fault].format(limit=limit),
    )


REACTIONS = {
    **{
        f"{fault}-at-{at}": frame_reaction(fault, at)
        for fault in FRAME_FAULT_MESSAGES
        for at in ("initialize", "hook")
    },
    "hang-initialize": Reaction(
        "hang-initialize",
        None,
        failed_hung_start,
        "provider-timeout",
        "infra.provider.timeout",
        "the provider didn't complete initialize in time",
        timer=HANG_INITIALIZE_SECONDS,
        options=lambda: {"initialize_seconds": HANG_INITIALIZE_SECONDS},
    ),
    "hang-hook": Reaction(
        "hang-hook",
        None,
        failed_hang,
        "provider-timeout",
        "infra.provider.timeout",
        "the hook synthetic:kernel/build passed its deadline of 1 s",
        timer=1.0 + GRACE,
        # the deadline is the manifest's, and the shared scheduler runs it, as it runs the second provider's
        options=lambda: {"declared": manifest(timeouts={"kernel/build": 1})},
        stderr=READY + b"request 2 held\n",
    ),
    "ignore-cancel": Reaction(
        "ignore-cancel",
        None,
        failed_cancel,
        "request-cancelled",
        "provider.request_cancelled",
        "the request was cancelled by its caller",
        timer=GRACE,
        stderr=READY + b"request 2 held\ncancel ignored: 2\n",  # the cancel reached it, and it did nothing
    ),
    "exit-mid-request": Reaction(
        "exit-mid-request",
        None,
        failed_hook,
        "provider-exited",
        "infra.provider.exited",
        "the provider exited: the provider closed its output",
        stderr=READY + b"boom\n",
    ),
}


def run_reaction(each: Fake, reaction: Reaction, clock: Clock) -> ProviderFailure:
    """The failure of the host to the fault, which the clock took exactly the reaction's timer to give."""
    started = clock.now
    failure = reaction.act(each)
    assert (failure.diagnostic, failure.code) == (reaction.diagnostic, reaction.code)
    assert failure.message == reaction.message
    assert (
        clock.now - started == reaction.timer
    )  # a fault that has no timer was reported with the clock frozen
    return failure


def assert_stderr(each: Fake, reaction: Reaction, failure: ProviderFailure) -> None:
    """What the provider wrote to standard error, which a failure of the host's shows as its tail."""
    assert each.stderr() == reaction.stderr
    if reaction.diagnostic == "provider-exited":
        assert failure.stderr_tail == reaction.stderr


def reaction_options(reaction: Reaction, clock: Clock) -> dict[str, Any]:
    return {**reaction.options(), "deadlines": clock.deadlines}  # the host's scheduler, for both providers


@pytest.mark.parametrize("name", list(REACTIONS))
def test_fake_provider_each_fault_gets_the_reaction_of_the_protocol_and_the_host_ends_a_provider_it_didnt_see_exit(
    fake: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """The reactions of protocol sections 1, 2, 5 and 8 for every fault, on the kit's fake provider in this process:
    the host's side of each is the same whatever carries the provider's bytes. A second provider then answers a
    call through the same scheduler (SC-002)."""
    reaction = REACTIONS[name]
    clock = Clock()
    each = fake(reaction.fault, at=reaction.at, in_process=monkeypatch, **reaction_options(reaction, clock))
    each.clock = clock
    failure = run_reaction(each, reaction, clock)
    assert each.process.wait(KILLED_SECONDS) == (3 if reaction.diagnostic == "provider-exited" else -9)
    assert each.process.ended_on_its_own() == (reaction.diagnostic == "provider-exited")
    assert_stderr(each, reaction, failure)
    # SC-002 and T014: the same scheduler runs a second provider's call after the fault
    second = fake("none", in_process=monkeypatch, deadlines=clock.deadlines)
    second.connection.start()
    result = second.connection.call(second.request()).result(timeout=KILLED_SECONDS)
    assert result == {"coverage": {"status": "pass"}, "artifacts": []}


REAL_PROCESS_FAULTS = [
    "missing-content-length-at-initialize",  # a fault of the frame, before the handshake ends
    "batch-at-hook",  # a fault of the message, after it
    "hang-initialize",  # the start's timer
    "hang-hook",  # the hook's deadline, then its grace
    "ignore-cancel",  # the grace after a cancel
    "exit-mid-request",  # the provider's own exit
]


@pytest.mark.parametrize("name", REAL_PROCESS_FAULTS)
def test_fake_provider_a_fault_of_each_kind_ends_the_whole_process_group_within_its_timer_plus_1_s_and_the_host_serves_another_provider(
    fake: Callable[..., Fake], tmp_path: Path, name: str
) -> None:
    """SC-002 on real processes, one fault of each kind: the group is gone, not asked to stop, and a second
    provider answers through the same host. The other faults are in the test above."""
    reaction = REACTIONS[name]
    clock = Clock()
    each = fake(reaction.fault, at=reaction.at, child=True, **reaction_options(reaction, clock))
    each.clock = clock
    failure = run_reaction(each, reaction, clock)
    each.assert_group_gone()
    assert_stderr(each, reaction, failure)
    assert_the_host_serves_another_provider(tmp_path, deadlines=clock.deadlines)


def test_fake_provider_progress_for_an_unknown_id_is_dropped_and_logged_and_the_request_goes_on(
    fake: Callable[..., Fake], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # The provider sends progress for request 4242, then a valid one for the request, then the result. The valid
    # one's callback is the point after which a wrongly queued delivery of the first would have run.
    each = fake("progress-unknown-id", child=True)
    each.connection.start()
    seen: list[dict[str, Any]] = []
    delivered = threading.Event()

    def on_progress(params: dict[str, Any]) -> None:
        seen.append(params)
        delivered.set()

    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        future = each.connection.call(each.request(), progress=on_progress)
        assert delivered.wait(KILLED_SECONDS), "the valid progress was never delivered"
        result = future.result(timeout=KILLED_SECONDS)
    assert result == {"coverage": {"status": "pass"}, "artifacts": []}
    assert [params["id"] for params in seen] == [2]  # the only delivery: nobody waits for request 4242
    assert "progress for request 4242, which isn't in flight, is dropped" in caplog.text
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0)  # the provider is still alive: this fault doesn't end it
    assert_the_host_serves_another_provider(tmp_path)


@pytest.mark.parametrize("at", ["initialize", "hook"])
def test_fake_provider_one_invalid_header_byte_with_standard_output_left_open_is_a_protocol_violation(
    fake: Callable[..., Fake], at: str
) -> None:
    # Protocol section 1: any other byte on standard output is a framing error. A byte without a newline after it
    # must be classified when it arrives, not when the initialize or hook timer runs out.
    each = fake("stray-byte", at=at, child=True, initialize_seconds=SLACK)
    if at == "initialize":
        failure = failed_start(each)
    else:
        each.connection.start()
        failure = raised_failure(each.connection.call(each.request()), SLACK)
    assert (failure.diagnostic, failure.code) == (
        "provider-protocol-violation",
        "infra.provider.protocol_violation",
    )
    each.assert_group_gone()


def test_fake_provider_with_spawn_child_an_exit_in_the_middle_of_a_request_also_ends_the_child(
    fake: Callable[..., Fake],
) -> None:
    each = fake("exit-mid-request", child=True)
    each.connection.start()
    child = int(each.child.read_text())
    assert running(child)  # the child is up while the request is in flight
    failure = raised_failure(each.connection.call(each.request()))
    assert (failure.diagnostic, failure.stderr_tail) == ("provider-exited", READY + b"boom\n")
    assert wait_until(lambda: not running(child), KILLED_SECONDS), "the child outlived the provider's exit"


# SC-012, host direction: each invalid example that a provider could send is refused with its schema path. The
# table is literal. It is keyed by the example's definition and its place in that definition's `invalid` list,
# and holds the pointer and the schema path (after `#/$defs/`) of the refusal.
ROOT = "protocol.schema.json"
REFUSED = {
    (ROOT, 0): ("/", "Request/required"),
    (ROOT, 2): ("/jsonrpc", "Request/properties/jsonrpc/const"),
    (ROOT, 3): ("/", "Notification/required"),
    (ROOT, 5): ("/jsonrpc", "Notification/properties/jsonrpc/const"),
    (ROOT, 6): ("/", "ErrorResponse/required"),
    (ROOT, 8): ("/jsonrpc", "ErrorResponse/properties/jsonrpc/const"),
    ("HookDecl", 0): ("/hooks/0", "HookDecl/required"),
    ("HookDecl", 2): ("/hooks/0/kind", "HookKind/enum"),
    ("ErrorObject", 0): ("/error", "ErrorObject/required"),
    ("ErrorObject", 2): ("/error/code", "ErrorObject/properties/code/type"),
    ("Limits", 1): ("/limits/maxMessageBytes", "Limits/properties/maxMessageBytes/type"),
    ("InitializeResult", 0): ("/", "InitializeResult/required"),
    ("InitializeResult", 2): ("/protocolVersion", "ProtocolVersion/type"),
    ("InitializeResult", 3): ("/", "InitializeResult/required"),
    ("InitializeResult", 5): ("/protocolVersion", "ProtocolVersion/type"),
    ("InitializeResult", 6): ("/", "InitializeResult/required"),
    ("InitializeResult", 8): ("/protocolVersion", "ProtocolVersion/type"),
    ("Needs", 0): ("/needs", "Needs/required"),
    ("Needs", 2): ("/needs/freecad", "Needs/properties/freecad/type"),
    ("ProgressParams", 0): ("/", "ProgressParams/required"),
    ("ProgressParams", 2): ("/id", "RequestId/type"),
    ("LogParams", 0): ("/", "LogParams/required"),
    ("LogParams", 2): ("/level", "LogParams/properties/level/enum"),
    ("Artifact", 0): ("/artifacts/0", "Artifact/required"),
    ("Artifact", 2): ("/artifacts/0/path", "AbsPath/type"),
    ("Coverage", 0): ("/coverage", "Coverage/allOf/0/then/required"),
    ("Coverage", 2): ("/coverage/status", "Coverage/properties/status/enum"),
    ("Coverage", 3): ("/coverage", "Coverage/required"),
    ("Coverage", 5): ("/coverage/status", "Coverage/properties/status/enum"),
    ("HookResultBase", 0): ("/", "HookResultBase/required"),
    ("HookResultBase", 2): ("/coverage", "Coverage/type"),
    ("Request", 0): ("/", "Request/required"),
    ("Request", 2): ("/jsonrpc", "Request/properties/jsonrpc/const"),
    ("Request", 3): ("/", "Request/required"),
    ("Request", 5): ("/jsonrpc", "Request/properties/jsonrpc/const"),
    ("Notification", 0): ("/", "Notification/required"),
    ("Notification", 2): ("/jsonrpc", "Notification/properties/jsonrpc/const"),
    ("SuccessResponse", 0): ("/", "SuccessResponse/required"),
    ("SuccessResponse", 2): ("/jsonrpc", "SuccessResponse/properties/jsonrpc/const"),
    ("ErrorResponse", 0): ("/", "ErrorResponse/required"),
    ("ErrorResponse", 2): ("/jsonrpc", "ErrorResponse/properties/jsonrpc/const"),
}
TOLERATED = {  # an unknown property is allowed (additive change): the example is not refused, and not sent
    (ROOT, 1),
    (ROOT, 4),
    (ROOT, 7),
    ("HookDecl", 1),
    ("ErrorObject", 1),
    ("Limits", 0),
    ("InitializeResult", 1),
    ("InitializeResult", 4),
    ("InitializeResult", 7),
    ("Needs", 1),
    ("ProgressParams", 1),
    ("LogParams", 1),
    ("Artifact", 1),
    ("Coverage", 1),
    ("Coverage", 4),
    ("HookResultBase", 1),
    ("Request", 1),
    ("Request", 4),
    ("Notification", 1),
    ("SuccessResponse", 1),
    ("ErrorResponse", 1),
}
REFUSED_NOT_SENT = {  # the definitions the host never receives, with how many invalid examples each has
    "InitializeParams": 3,
    "CancelParams": 3,
    "HookParamsBase": 3,
    "CliRunParams": 3,
    "CliRunInput": 3,
    "KernelBuildPart": 3,
    "KernelBuildPartResult": 6,
    "KernelFileRef": 3,
    "KernelIdentity": 3,
    "KernelBuildInput": 6,
    "KernelBuildPartsInput": 3,
    "KernelPartRequest": 3,
    "KernelBuildAssembleInput": 3,
    "PartGeometry": 3,
    "ExportTree": 3,
    "ExportTreeNode": 3,
    "ExportTreeLeaf": 3,
    "KernelInterferenceOccurrence": 3,
    "KernelBuildOutput": 3,
    "KernelBuildPartsOutput": 3,
    "KernelPartResult": 9,
    "KernelPartDiagnostics": 6,
    "KernelBuildAssembleOutput": 3,
    "KernelExportInput": 3,
    "KernelExportOutput": 3,
    "KernelInspectInput": 6,
    "KernelPartRef": 3,
    "KernelFaceRef": 3,
    "KernelPointRef": 3,
    "KernelMeasureInput": 3,
    "KernelSectionInput": 3,
    "KernelMassPropsInput": 3,
    "KernelInterferenceInput": 3,
    "KernelInspectPartsInput": 3,
    "KernelWallThicknessInput": 3,
    "KernelJointSweepInput": 3,
    "KernelSweepJoint": 3,
    "KernelSweepFit": 3,
    "KernelStepQueryInput": 6,
    "KernelStepFaces": 3,
    "KernelStepBounds": 3,
    "KernelStepDistance": 3,
    "KernelStepFace": 3,
    "KernelDiffInput": 3,
    "KernelDiffPair": 3,
    "KernelMeasureOutput": 3,
    "KernelSectionOutput": 3,
    "KernelMassPropsOutput": 3,
    "KernelInterferenceOutput": 3,
    "KernelInspectPartsOutput": 3,
    "KernelWallThicknessPart": 6,
    "KernelWallThicknessOutput": 3,
    "KernelJointSweepOutput": 3,
    "KernelSweepRun": 3,
    "KernelSweepPass": 3,
    "KernelSweepFail": 3,
    "KernelSweepBoundary": 3,
    "KernelSweepUnknown": 3,
    "KernelSweepFixed": 3,
    "KernelStepQueryOutput": 6,
    "KernelStepFacesValue": 3,
    "KernelStepBoundsValue": 3,
    "KernelStepDistanceValue": 3,
    "KernelDiffOutput": 3,
    "KernelQueryInvalidOutput": 6,
    "CadAppUnfoldInput": 3,
    "CadAppUnfoldFlatSize": 3,
    "CadAppUnfoldBend": 3,
    "CadAppUnfoldWarning": 3,
    "CadAppUnfoldOutput": 3,
    "CadAppRotation": 3,
    "CadAppDocumentVersion": 3,
    "CadAppDocumentMaterial": 3,
    "CadAppDocumentPart": 3,
    "CadAppDocumentSubassembly": 3,
    "CadAppDocumentOccurrence": 3,
    "CadAppDocumentJoint": 3,
    "CadAppDocumentExportInput": 3,
    "CadAppDocumentProperties": 3,
    "CadAppDocumentObject": 3,
    "CadAppDocumentExportOutput": 3,
    "SolverMeshInput": 3,
    "SolverGroupRequest": 3,
    "SolverMeshOutput": 3,
    "SolverGroupCount": 3,
    "SolverGroupMap": 3,
    "SolverGroup": 3,
    "SolverDensityInput": 3,
    "SolverElasticMaterial": 3,
    "SolverDensityCase": 3,
    "SolverDensityLoad": 3,
    "SolverDensityOutput": 6,
}


def schema_invalid_examples() -> list[tuple[str, int, str]]:
    """Every invalid example of the published schema: its definition, its place and its mutation."""
    return [(each.definition, each.index, each.mutation) for each in messages.invalid_examples()]


def test_fake_provider_every_invalid_example_of_the_schema_is_sent_tolerated_or_not_sent_by_name() -> None:
    # a new example, or a removed one, in any definition fails here until the three tables name it
    found = {(name, index) for name, index, _ in schema_invalid_examples()}
    not_sent = {(name, index) for name, count in REFUSED_NOT_SENT.items() for index in range(count)}
    assert set(fake_provider.NOT_SENT) == set(REFUSED_NOT_SENT)
    assert not (set(REFUSED) & TOLERATED | set(REFUSED) & not_sent | TOLERATED & not_sent)
    assert found == set(REFUSED) | TOLERATED | not_sent
    # what the fake sends is exactly the refused ones; what is tolerated carries an unknown property
    sent = {
        (name, index)
        for name, index, mutation in schema_invalid_examples()
        if name not in fake_provider.NOT_SENT and mutation != messages.ADD_UNKNOWN
    }
    assert sent == set(REFUSED)
    assert {
        (name, index)
        for name, index, mutation in schema_invalid_examples()
        if mutation == messages.ADD_UNKNOWN
    } == TOLERATED | {(name, index) for name, index in not_sent if index % 3 == 1}


@pytest.mark.parametrize(("definition", "index"), list(REFUSED), ids=[f"{d}-{i}" for d, i in REFUSED])
def test_fake_provider_an_invalid_example_of_the_schema_is_refused_with_its_schema_path(
    fake: Callable[..., Fake], definition: str, index: int
) -> None:
    pointer, path = REFUSED[(definition, index)]
    each = fake(f"invalid:{definition}:{index}", child=True)
    if definition in fake_provider.INVALID_AT_INITIALIZE:
        failure = failed_start(each)
    else:
        failure = failed_hook(each)
    assert (failure.diagnostic, failure.code) == (
        "provider-protocol-violation",
        "infra.provider.protocol_violation",
    )
    assert failure.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/{path}"
    assert (failure.pointer or "/") == pointer


def test_fake_provider_an_initialize_result_that_breaks_the_schema_is_refused_though_the_provider_exits_before_the_start_ends_the_connection(
    fake: Callable[..., Fake], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reader reads the refused reply, then the provider's exit, before the thread that started the handshake
    ends the connection: the refusal is the first reason, not the exit (FR-005, FR-023). The start thread is held
    until the provider has exited and the reader has read it."""
    each = fake("invalid:InitializeResult:0", in_process=monkeypatch)
    connection = each.connection
    reader, stop = connection._reader, connection._stop  # noqa: SLF001 - the two threads' order is the point

    def stop_once_the_exit_is_read(failure: ProviderFailure) -> ProviderFailure:
        if threading.current_thread() is not reader:
            each.process.stdin.close()  # the provider reads its end of file, and exits
            reader.join(KILLED_SECONDS)
            assert not reader.is_alive(), "the reader never read the provider's exit"
        return stop(failure)

    monkeypatch.setattr(connection, "_stop", stop_once_the_exit_is_read)
    failure = failed_start(each)
    assert (failure.diagnostic, failure.code) == (
        "provider-protocol-violation",
        "infra.provider.protocol_violation",
    )
    assert failure.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/InitializeResult/required"
    assert (failure.pointer or "/") == "/"


# ---- FR-004, FR-012, FR-023, FR-073: each sink holds provider-supplied text as written, cut at its byte limit

MARKER = "SINK_MARKER_7F3A!!"  # 18 bytes. Text is never scanned or masked (ADR-0026), so it shows as written.
CUT_LOG = MARKER + "\u00e9" * 2039  # 4096 bytes: the `$/log` limit
CUT_PROGRESS = MARKER + "\u00e9" * 247  # 512 bytes: the `$/progress` message limit
CUT_ERROR = MARKER + "\u00e9" * 2039  # 4096 bytes: the provider error message limit
STDERR_TEXT = "\u00e9" * 5000 + MARKER  # 10018 bytes; its last 4096 are the failure tail
STDERR_TAIL = "\u00e9" * 2039 + MARKER
SINK_LOG = "\u00e9" * 3000  # 6000 bytes, within the schema's 4000 characters
SINK_PROGRESS = "\u00e9" * 300  # 600 bytes, within the schema's 500 characters


def long_notes() -> list[dict[str, Any]]:
    """A `$/log` and a `$/progress` of the request, each longer than its sink's byte limit."""
    return [
        {"jsonrpc": "2.0", "method": "$/log", "params": {"level": "error", "message": MARKER + SINK_LOG}},
        {
            "jsonrpc": "2.0",
            "method": "$/progress",
            "params": {"id": "@id", "fraction": 0.5, "message": MARKER + SINK_PROGRESS},
        },
    ]


@dataclasses.dataclass
class Seen:
    """What the caller of a call sees through its sinks."""

    mcp: list[tuple[str, str]] = dataclasses.field(default_factory=list)
    progress: list[dict[str, Any]] = dataclasses.field(default_factory=list)


def sink_session(session: Callable[..., Session], config: dict[str, Any]) -> tuple[Session, Seen]:
    seen = Seen()
    each = session(config, mcp_log=lambda level, text: seen.mcp.append((level, text)))
    each.connection.set_client_log_level("debug")
    each.connection.start()
    return each, seen


def assert_note_sinks(seen: Seen, caplog: pytest.LogCaptureFixture) -> None:
    """The `$/log` and the `$/progress` of `long_notes()` reached each sink as written, cut at its limit."""
    assert wait_until(lambda: len(seen.progress) == 1)
    assert seen.mcp == [("error", CUT_LOG)]
    assert seen.progress[0]["message"] == CUT_PROGRESS
    records = [record for record in caplog.records if hasattr(record, "provider_log_bytes")]
    assert [record.getMessage() for record in records] == [f"provider synthetic: {CUT_LOG}"]
    assert records[0].provider_log_bytes == 4096  # type: ignore[attr-defined]


def stderr_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if hasattr(record, "provider_stderr_bytes")]


def test_sinks_a_success_holds_log_and_progress_text_as_written_cut_at_their_limits(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    each, seen = sink_session(session, {"stderr_text": STDERR_TEXT})
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        future = each.connection.call(
            request_in(0, before_result=long_notes()), progress=seen.progress.append
        )
        assert future.result(timeout=WAIT_SECONDS)["coverage"] == {"status": "pass"}
        assert_note_sinks(seen, caplog)
    assert stderr_records(caplog) == []  # a success shows no stderr tail


def test_sinks_a_provider_failure_holds_its_error_message_and_notes_as_written_cut_at_their_limits(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    error = {"code": -32007, "message": MARKER + "\u00e9" * 3000, "data": {"code": "external-missing"}}
    each, seen = sink_session(session, {"hook_error": error})
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        future = each.connection.call(
            request_in(0, before_result=long_notes()), progress=seen.progress.append
        )
        failure = raised_failure(future)
        assert_note_sinks(seen, caplog)
    assert failure.message == CUT_ERROR
    assert failure_finding(failure, "synthetic").message == CUT_ERROR


def test_sinks_an_exit_shows_the_stderr_tail_as_written_at_4_kib_in_the_finding_and_the_host_log(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    each, seen = sink_session(session, {"fault": "exit-on-hook", "stderr_text": STDERR_TEXT})
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        future = each.connection.call(
            request_in(0, before_result=long_notes()), progress=seen.progress.append
        )
        failure = raised_failure(future)
        assert_note_sinks(seen, caplog)
    assert failure.stderr_tail.decode() == STDERR_TAIL
    assert len(failure.stderr_tail) == 4096
    assert failure_finding(failure, "synthetic").message == (
        "the provider exited: the provider closed its output\n"
        f"the provider's standard error ended with:\n{STDERR_TAIL}"
    )
    (record,) = stderr_records(caplog)
    assert record.provider_stderr_bytes == 4096  # type: ignore[attr-defined]
    assert record.getMessage() == (
        f"provider synthetic: the end of its standard error (4096 bytes): {STDERR_TAIL}"
    )


def test_sinks_a_cancel_holds_the_error_message_and_notes_as_written_cut_at_their_limits(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture, release: Release
) -> None:
    each, seen = sink_session(session, release.config())
    request = request_in(
        1,
        hold="never",
        on_cancel="cancelled",
        cancel_message=MARKER + "\u00e9" * 3000,
        before_result=long_notes(),
    )
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        future = each.connection.call(request, progress=seen.progress.append)
        assert wait_until(lambda: "kernel/build" in each.methods())
        assert each.connection.cancel(future)
        failure = raised_failure(future)
        assert_note_sinks(seen, caplog)
    assert (failure.code, failure.message) == ("provider.request_cancelled", CUT_ERROR)


def test_sinks_a_cancel_the_provider_cannot_stop_shows_the_stderr_tail_as_written_at_4_kib(
    session: Callable[..., Session],
    caplog: pytest.LogCaptureFixture,
    release: Release,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", 0.5)
    each, seen = sink_session(session, release.config(stderr_text=STDERR_TEXT))
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        future = each.connection.call(
            request_in(1, hold="never", before_result=long_notes()), progress=seen.progress.append
        )
        assert wait_until(lambda: "kernel/build" in each.methods())
        assert each.connection.cancel(future)
        failure = raised_failure(future)
        assert_note_sinks(seen, caplog)
    assert failure.code == "provider.request_cancelled"
    assert failure.stderr_tail.decode() == STDERR_TAIL
    assert failure_finding(failure, "synthetic").message.endswith(
        f"the provider's standard error ended with:\n{STDERR_TAIL}"
    )
    (record,) = stderr_records(caplog)
    assert record.provider_stderr_bytes == 4096  # type: ignore[attr-defined]


# ---- FR-073, ADR-0026 cut 9: every text a provider supplies is cut before a diagnostic holds it, with literal byte counts

ODD = "x" + MARKER  # 19 bytes: the multi-byte text after it puts a byte limit inside a character
STDERR_ODD = "\u00e9" * 5000 + ODD  # 10019 bytes; the last 4096 start in the middle of an \u00e9
STDERR_ODD_TAIL = (
    "\u00e9" * 2038 + ODD
)  # 4095 bytes, which is as much of the last 4096 as is whole characters


def utf8_len(text: str | bytes) -> int:
    return len(text if isinstance(text, bytes) else text.encode("utf-8"))


def test_caps_cap_cuts_on_a_character_boundary_from_either_end() -> None:
    text = "x" + "\u00e9" * 10  # 21 bytes
    assert (utf8_len(sinks.cap(text, 20)), utf8_len(sinks.cap(text, 21))) == (19, 21)
    assert sinks.cap(text, 20) == "x" + "\u00e9" * 9
    assert (sinks.cap(text, 20, keep_end=True), utf8_len(sinks.cap(text, 20, keep_end=True))) == (
        "\u00e9" * 10,
        20,
    )
    assert sinks.cap(text, 0) == ""


def test_caps_stderr_tail_is_valid_utf8_within_the_limit_whatever_the_bytes() -> None:
    invalid = sinks.stderr_tail(b"\xff" * 4096, 4096)  # each invalid byte decodes to a 3-byte U+FFFD
    assert (utf8_len(invalid), invalid.decode("utf-8")[:2]) == (4095, "\ufffd\ufffd")
    cut = sinks.stderr_tail("\u00e9".encode() * 100, 99)  # the last 99 bytes begin inside an \u00e9
    assert (utf8_len(cut), cut.decode("utf-8")) == (98, "\u00e9" * 49)
    assert sinks.stderr_tail(b"boom\n", 4096) == b"boom\n"


def test_caps_an_exit_with_the_tail_limit_inside_a_character_shows_whole_characters_only(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    each = session({"fault": "exit-on-hook", "stderr_text": STDERR_ODD})
    each.connection.start()
    with caplog.at_level(logging.DEBUG, logger="benchhand.providers"):
        failure = raised_failure(each.connection.call(request_in(0)))
    assert utf8_len(failure.stderr_tail) == 4095
    assert failure.stderr_tail.decode("utf-8") == STDERR_ODD_TAIL  # strict: valid, and no U+FFFD
    message = failure_finding(failure, "synthetic").message
    assert utf8_len(message.split(":\n", 1)[1]) == 4095
    assert "\ufffd" not in message
    (record,) = stderr_records(caplog)
    assert record.provider_stderr_bytes == 4095  # type: ignore[attr-defined]
    assert utf8_len(record.getMessage().split("): ", 1)[1]) == 4095


def test_caps_the_configured_tail_limit_binds_the_displayed_tail(session: Callable[..., Session]) -> None:
    each = session({"fault": "exit-on-hook", "stderr_text": STDERR_ODD}, stderr_sizes=(65536, 100))
    each.connection.start()
    failure = raised_failure(each.connection.call(request_in(0)))
    assert utf8_len(failure.stderr_tail) == 99
    assert failure.stderr_tail.decode("utf-8") == "\u00e9" * 40 + ODD


def test_caps_an_initialize_error_message_is_cut_at_4_kib_inside_a_character(
    session: Callable[..., Session],
) -> None:
    long = ODD + "\u00e9" * 3000  # 4096 falls between the two bytes of an \u00e9: 19 + 2 * 2038 = 4095
    for code, number, lead in (
        ("required-feature-missing", -32002, "the provider requires a feature the host lacks: "),
        ("internal-error", -32603, "the provider answered initialize with internal-error: "),
    ):
        error = {"code": number, "message": long, "data": {"code": code}}
        each = session({"error": error})
        with pytest.raises(ProviderFailure) as raised:
            each.connection.start()
        assert utf8_len(raised.value.message) == utf8_len(lead) + 4095
        assert raised.value.message == lead + "x" + MARKER + "\u00e9" * 2038


def test_caps_a_hook_errors_fix_becomes_the_findings_action_cut_at_512_bytes(
    session: Callable[..., Session],
) -> None:
    fix = ODD + "\u00e9" * 600  # 19 + 2 * 246 = 511 of the first 512 bytes
    error = {"code": -32007, "message": "missing", "data": {"code": "external-missing", "fix": fix}}
    each = session({"hook_error": error})
    each.connection.start()
    failure = raised_failure(each.connection.call(request_in(0)))
    assert utf8_len(failure.fix or "") == 511
    action = failure_finding(failure, "synthetic", "kernel", "build").action
    assert action == ODD + "\u00e9" * 246
    assert utf8_len(action or "") == 511


def test_caps_a_hook_errors_big_detail_is_dropped_with_a_note_and_a_small_one_kept(
    session: Callable[..., Session],
) -> None:
    big = {"log": "y" * 5000}
    kept = {"log": "y" * 4000}  # serialises to 4012 bytes
    for detail, expected in (
        (big, "dropped: the detail was 5011 bytes, over 4096"),
        (kept, kept),
    ):
        error = {"code": -32007, "message": "m", "data": {"code": "external-missing", "detail": detail}}
        each = session({"hook_error": error})
        each.connection.start()
        failure = raised_failure(each.connection.call(request_in(0)))
        assert failure.detail == {"detail": expected}


def test_caps_an_initialize_error_data_is_bounded_like_a_hook_errors(session: Callable[..., Session]) -> None:
    data = {"code": "required-feature-missing", "fix": "z" * 2000, "detail": ["w" * 5000]}
    each = session({"error": {"code": -32002, "message": "m", "data": data}})
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    detail = raised.value.detail
    assert detail is not None
    assert (detail["code"], utf8_len(detail["fix"])) == ("required-feature-missing", 512)
    assert detail["detail"] == "dropped: the detail was 5004 bytes, over 4096"


def test_caps_a_coverage_reason_is_cut_at_4_kib_inside_a_character(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    reason = ODD + "\u00e9" * 3000
    config = {"result": {"coverage": {"status": "unknown", "reason": reason}}}
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert outcome.failure is None
    assert outcome.reason == ODD + "\u00e9" * 2038
    assert utf8_len(outcome.reason or "") == 4095


def test_caps_an_artifact_failure_quotes_the_provider_path_at_512_bytes_inside_a_character(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    path = "/elsewhere/" + "\u00e9" * 3000  # 11 bytes, then \u00e9: 512 falls after 11 + 2 * 250 = 511
    outcome, _ = outcome_of_call(session, tmp_path, {"result": {"artifacts": [listing(path, b"data")]}})
    message = assert_output_invalid(outcome).message
    assert message == "the artifact /elsewhere/" + "\u00e9" * 250 + " is not beneath the request's outDir"
    assert utf8_len(message) == len("the artifact  is not beneath the request's outDir") + 511


def test_caps_a_duplicate_key_of_the_parser_is_quoted_at_512_bytes_inside_a_character(
    session: Callable[..., Session],
) -> None:
    key = "\u00e9" * 600
    each = session({"raw_reply": f'{{"{key}": 1, "{key}": 2}}', "with_child": True})
    with pytest.raises(ProviderFailure) as raised:
        each.connection.start()
    lead = (
        "framing error on standard output: duplicate key '"  # the excerpt holds 15 + 248 \u00e9 = 511 bytes
    )
    assert raised.value.message == lead + "\u00e9" * 248
    assert utf8_len(raised.value.message) == utf8_len("framing error on standard output: ") + 511


def test_caps_the_unknown_methods_remembered_are_bounded_in_size_and_number(
    session: Callable[..., Session], caplog: pytest.LogCaptureFixture
) -> None:
    notes = [
        {"jsonrpc": "2.0", "method": f"x-vendor/{n:03d}" + "\u00e9" * 100, "params": {}} for n in range(70)
    ]
    each = session({"after_initialized": notes})
    with caplog.at_level(logging.WARNING, logger="benchhand.providers"):
        each.connection.start()
        assert each.connection.call(build_request()).result(timeout=KILLED_SECONDS)["coverage"] == {
            "status": "pass"
        }
    dropped = [r.getMessage() for r in caplog.records if "unknown method from the provider" in r.getMessage()]
    assert len(dropped) == 64
    assert max(utf8_len(message.split(": ", 1)[1]) for message in dropped) <= 80 + 2  # the quotes of `%r`
    assert sum("no more are remembered" in r.getMessage() for r in caplog.records) == 1
    names = each.connection._dropped  # noqa: SLF001 - the bound is the point
    assert (len(names), max(utf8_len(name) for name in names)) == (64, 80)


def test_caps_a_schema_violation_quotes_the_providers_value_at_512_bytes() -> None:
    """A malformed reply's validator message quotes the provider's value; the failure quotes at most 512 bytes."""
    from benchhand_contracts import ContractViolation
    from benchhand_core.providers.wire import violation_failure

    huge = "\u00e9" * 3000  # 6,000 bytes of two-byte characters
    found = [ContractViolation("provider", "/error/message", "/x", f"[{huge!r}] is not of type 'string'")]
    failure = violation_failure(found, "the initialize reply")
    quoted = failure.message.split(": ", 1)[1]
    assert len(quoted.encode("utf-8")) <= 512
    assert failure.message.startswith("the initialize reply breaks the protocol schema at /error/message: ")
