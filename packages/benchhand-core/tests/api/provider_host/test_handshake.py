# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's handshake with a provider, with real processes: framing errors and stray bytes are fatal (FR-003), initialize then initialized then hooks (FR-005), version and feature negotiation (FR-006), the reply agreeing with the manifest (FR-007) and only declared hooks (FR-008)."""

from __future__ import annotations

import logging
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.providers import (
    HookRequest,
    ProviderFailure,
    negotiation,
)
from job_support import wait_until

from .support import (
    BUILD,
    EXPORT,
    KILLED_SECONDS,
    PROTOCOL_SCHEMA,
    UNSAFE,
    Session,
    assert_ended_with,
    assert_group_killed,
    build_request,
    manifest,
)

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
            "features": [
                "project-root",
                "progress",
                "cancel",
                "artifacts",
                "rich-unfold",
                "integer-parameters",
                "step-import",
                "reach-engagement",
                "reach-insertion",
                "fit-diameter",
            ],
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
