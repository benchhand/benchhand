# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kit's fake provider commits each fault and the host reacts as protocol sections 1, 2, 5 and 8 say (FR-058, SC-002, SC-012)."""

from __future__ import annotations

import dataclasses
import json
import logging
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

import benchhand_contracts
import pytest
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_core.providers import (
    Connection,
    Deadlines,
    HookRequest,
    ProviderFailure,
    ProviderProcess,
    start_provider,
)
from benchhand_core.providers.process import STDERR_RING_BYTES, STDERR_TAIL_BYTES, StderrRing
from benchhand_provider.conformance import fake_provider, messages
from job_support import Pids, running, wait_until

from .support import (
    CI_RUNNER_FACTOR,
    GRACE,
    HANG_INITIALIZE_SECONDS,
    KILLED_SECONDS,
    PROTOCOL_SCHEMA,
    Clock,
    build_request,
    manifest,
    raised_failure,
)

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
    detail: dict[str, Any] | None = None
    """What the failure carries besides its message: a hook's deadline gives the seconds it was given."""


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
        detail={"deadline_s": 1.0},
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
    assert failure.detail == reaction.detail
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
    ("HookDecl", 3): ("/hooks/0", "HookDecl/required"),
    ("HookDecl", 5): ("/hooks/0/kind", "HookKind/enum"),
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
    ("HookResultBase", 3): ("/", "HookResultBase/required"),
    ("HookResultBase", 5): ("/coverage", "Coverage/type"),
    ("HookWarm", 0): ("/warm", "HookWarm/allOf/0/then/required"),
    ("HookWarm", 2): ("/warm/warm", "HookWarm/properties/warm/type"),
    ("HookWarm", 3): ("/warm", "HookWarm/required"),
    ("HookWarm", 5): ("/warm/warm", "HookWarm/properties/warm/type"),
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
    ("HookDecl", 4),
    ("HookWarm", 1),
    ("HookWarm", 4),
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
    ("HookResultBase", 4),
    ("Request", 1),
    ("Request", 4),
    ("Notification", 1),
    ("SuccessResponse", 1),
    ("ErrorResponse", 1),
}


def schema_invalid_examples() -> list[tuple[str, int, str]]:
    """Every invalid example of the published schema: its definition, its place and its mutation."""
    return [(each.definition, each.index, each.mutation) for each in messages.invalid_examples()]


PROTOCOL_SCHEMA_FILE = (
    Path(benchhand_contracts.__file__).parent / "schemas" / "provider" / "protocol.schema.json"
)


def test_fake_provider_derives_what_it_never_sends_from_the_schema() -> None:
    # bhn-3y56y: a definition no message the fake sends refers to is not sent, with no row of its own: here a new
    # kernel input inside a hook's open `input`, and its part. One that InitializeResult refers to is sent.
    schema = json.loads(PROTOCOL_SCHEMA_FILE.read_text(encoding="utf-8"))
    schema["$defs"]["KernelWidgetInput"] = {
        "type": "object",
        "properties": {"part": {"$ref": "#/$defs/KernelWidgetPart"}},
    }
    schema["$defs"]["KernelWidgetPart"] = {"type": "string"}
    schema["$defs"]["WidgetLimit"] = {"type": "integer"}
    schema["$defs"]["InitializeResult"]["properties"]["widget"] = {"$ref": "#/$defs/WidgetLimit"}
    given = {"KernelWidgetInput", "KernelWidgetPart", "WidgetLimit", "HookDecl", "InitializeParams"}
    assert fake_provider.not_sent(schema, given) == {
        "KernelWidgetInput",
        "KernelWidgetPart",
        "InitializeParams",
    }
    assert {"KernelInspectInput", "KernelSweepJoint", "SolverDensityOutput"} <= fake_provider.NOT_SENT
    assert not {"HookDecl", "Limits", "Coverage", "ErrorObject"} & fake_provider.NOT_SENT


def test_fake_provider_every_invalid_example_of_the_schema_is_sent_tolerated_or_not_sent_by_name() -> None:
    # a new example, or a removed one, of a definition the fake sends fails here until the two tables name it; one
    # that no message the fake sends refers to is not sent, which the schema decides (fake_provider.NOT_SENT)
    found = {(name, index) for name, index, _ in schema_invalid_examples()}
    not_sent = {(name, index) for name, index in found if name in fake_provider.NOT_SENT}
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
    } == TOLERATED | {
        (name, index)
        for name, index, mutation in schema_invalid_examples()
        if (name, index) in not_sent and mutation == messages.ADD_UNKNOWN
    }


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
