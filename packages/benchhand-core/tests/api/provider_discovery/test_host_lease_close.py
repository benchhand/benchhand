# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`ProviderHost.lease` and `close` over real provider processes: what a lease refused or failed starts, and how a close reaps, hands off and ends under callbacks (FR-074)."""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from typing import Any

import benchhand_core.providers.connection as connection_module
import benchhand_core.providers.process as process_module
import benchhand_core.providers.residency as residency_module
import pytest
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.calls import start_provider
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.environments.builder import (
    EnvironmentBuilder,
)
from benchhand_core.providers.environments.warmer import EnvironmentWarmer
from benchhand_core.providers.manifests import load_manifest
from job_support import running, wait_until

from api.host_support import call_lease, call_report

from .support import (
    ECHO_PROVIDER,
    WAIT_SECONDS,
    AbsentFreeCAD,
    build_params,
    group_gone,
    hold_a_build,
    host_of,
    install_synthetic_providers,
    lease_resident,
    listed,
    named,
    reaped,
    record_spawns,
    refuse_thread,
    sha_of,
    write_manifest,
    write_resident_synth,
)


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_host_lease_on_a_uv_provider_with_no_builder_starts_nothing_and_its_calls_are_unknown(
    tmp_path: Path, site: Path
) -> None:
    user = install_synthetic_providers(tmp_path, site)
    host = host_of(tmp_path, site, user)
    try:
        outcome = call_lease(host, "beta").call("solver/solve", {}).result(WAIT_SECONDS)
        assert outcome.coverage == "unknown"
        assert outcome.failure is not None
        assert outcome.failure.code == "infra.provider.environment_failed"
        assert outcome.failure.message == (
            "beta is a uv provider and this host has no environment builder, so it isn't started"
        )
    finally:
        host.close()


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_host_lease_on_a_freecad_provider_with_no_freecad_starts_nothing_and_its_calls_are_unknown(
    tmp_path: Path, site: Path
) -> None:
    user = install_synthetic_providers(tmp_path, site)
    host = host_of(tmp_path, site, user, freecad=AbsentFreeCAD())
    try:
        outcome = call_lease(host, "gamma").call("solver/solve", {}).result(WAIT_SECONDS)
        assert outcome.coverage == "unknown"
        assert outcome.failure is not None
        assert outcome.failure.code == "provider.external_missing"
        assert outcome.failure.message.startswith("FreeCAD can't be located")
    finally:
        host.close()


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_host_lease_on_an_unselected_or_unknown_name_holds_no_provider(tmp_path: Path, site: Path) -> None:
    user = install_synthetic_providers(tmp_path, site)
    host = host_of(tmp_path, site, user)
    try:
        unselected, unknown = host.lease("delta"), host.lease("omega")
        assert unselected.failure is not None
        assert (unselected.failure.code, unselected.failure.fix) == (
            "provider.unselected",
            "add delta to providers.select in the project's benchhand.toml",
        )
        assert unknown.failure is not None
        assert (unknown.failure.code, unknown.failure.message) == (
            "provider.hook_missing",
            "no runnable provider is named omega",
        )
        assert unknown.call("solver/solve", {}).result(WAIT_SECONDS).coverage == "unknown"
    finally:
        host.close()


def echo_host(tmp_path: Path, site: Path) -> ProviderHost:
    """A host whose one provider is the system-kind echo provider."""
    command = (sys.executable, str(ECHO_PROVIDER))
    write_manifest(tmp_path / "user" / "echo", "echo", hooks=(), cli=("probe",), command=command)
    return host_of(tmp_path, site, listed("echo/benchhand-provider.toml"))


def test_host_lease_whose_start_raises_after_the_spawn_is_a_named_failure_and_leaves_no_process(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    spawned = record_spawns(monkeypatch, pids)
    refuse_thread(monkeypatch, "provider-reader")
    host = echo_host(tmp_path, site)
    try:
        lease = call_lease(host, "echo")
    finally:
        monkeypatch.undo()
        host.close()
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == (
        "infra.provider.spawn_failed",
        f"can't start the provider {sys.executable!r}: can't start a new thread",
    )
    (process,) = spawned
    assert wait_until(lambda: not running(process.pid), WAIT_SECONDS)
    assert wait_until(lambda: group_gone(process.pid), WAIT_SECONDS)


def test_a_file_deleted_between_open_inputs_and_lease_leaves_the_lease_on_the_bytes_already_verified(
    tmp_path: Path, site: Path, pids: Any
) -> None:
    host = echo_host(tmp_path, site)
    report = call_report(host)
    opened = host.open_inputs(report, ["echo"])
    files = {
        "benchhand.toml": tmp_path / "user" / "benchhand.toml",
        "echo/benchhand-provider.toml": tmp_path / "user" / "echo" / "benchhand-provider.toml",
    }
    verified = {path: sha_of(file) for path, file in files.items()}
    for file in files.values():
        file.unlink()  # gone after the call opened and verified them, before its lease
    try:
        lease = host.lease("echo", report=report, inputs=opened)
        assert lease.failure is None
        assert lease.identity is not None
        pids.known.append(lease.identity.pid)
        params = {
            "projectRoot": str(tmp_path / "project"),
            "outDir": str(tmp_path / "project" / "out"),
            "input": {"command": "probe", "args": []},
        }
        outcome = lease.call("cli/run", params).result(WAIT_SECONDS)
        lease.release()
    finally:
        host.close()
    report.freeze()
    assert outcome.coverage == "pass", outcome.failure
    assert named(report.inputs) == sorted(
        [("user-config", path, digest) for path, digest in verified.items()], key=str
    )


def test_host_close_that_two_providers_callbacks_run_ends_within_the_close_deadline_and_leaves_no_process(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The join deadline of a close, made far longer than the watchdog below: a close whose two stops wait on each
    # other waits for it, and the watchdog fails the test first, whatever the scheduler does.
    monkeypatch.setattr(residency_module, "CLOSE_JOIN_SECONDS", 10 * WAIT_SECONDS)
    one_slot = {"limits": {"maxMessageBytes": 1048576, "maxInFlight": 1}}
    names = ("synth-a", "synth-b")
    for name in names:
        write_resident_synth(tmp_path, name, reply=one_slot)
    host = host_of(tmp_path, site, listed(*(f"{name}/benchhand-provider.toml" for name in names)))
    held_calls, queued_calls, supervisors = [], [], []
    for name in names:
        lease, supervisor = lease_resident(host, pids, name)
        supervisors.append(supervisor)
        held_calls.append(hold_a_build(lease, tmp_path / name, name))
        queued = lease.call("kernel/build", build_params(f"{name}-2"))
        assert not queued.done()  # it waits for the one slot

        def close_from_the_callback(name: str = name) -> None:  # on the thread that stops this provider
            (tmp_path / name / "release" / "held").touch()
            host.close()

        queued.add_done_callback(close_from_the_callback)
        queued_calls.append(queued)
    closing = threading.Thread(target=host.close, daemon=True)
    closing.start()
    closing.join(WAIT_SECONDS)
    assert not closing.is_alive(), "host.close() waited for its join deadline: two stops waited on each other"
    for pid in supervisors:
        assert wait_until(lambda pid=pid: not running(pid) and group_gone(pid), WAIT_SECONDS)
    assert [call.result(WAIT_SECONDS).coverage for call in held_calls] == ["pass", "pass"]
    assert [call.result(WAIT_SECONDS).failure.code for call in queued_calls] == [  # type: ignore[union-attr]
        "infra.provider.exited",
        "infra.provider.exited",
    ]


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists a folder whatever its mode")
def test_host_lease_after_close_runs_no_discovery(tmp_path: Path, site: Path) -> None:
    host = host_of(tmp_path, site)
    (tmp_path / "builtin").chmod(0o300)  # it can be statted, but listing it raises PermissionError
    try:
        host.close()
        lease = host.lease("alpha")
    finally:
        (tmp_path / "builtin").chmod(0o700)
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == (
        "infra.provider.exited",
        "the host closed the provider alpha",
    )


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_host_lease_on_a_uv_provider_with_no_builder_starts_no_thread(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = host_of(tmp_path, site, install_synthetic_providers(tmp_path, site))
    report = call_report(host)
    opened = host.open_inputs(report, ["beta"])
    managed: list[str] = []
    real_init = residency_module.ManagedProvider.__init__

    def recording(self: Any, manifest: Any, *args: Any, **kwargs: Any) -> None:
        managed.append(str(manifest.name))
        real_init(self, manifest, *args, **kwargs)

    monkeypatch.setattr(residency_module.ManagedProvider, "__init__", recording)
    before = set(threading.enumerate())
    lease = host.lease("beta", report=report, inputs=opened)
    started = set(threading.enumerate()) - before
    host.close()
    assert started == set()
    assert managed == []  # refused before the host manages the provider
    assert (lease.identity, lease.failure.code) == (None, "infra.provider.environment_failed")  # type: ignore[union-attr]


@pytest.mark.parametrize("thread", ["provider-deadlines", "provider-reader"])
def test_start_provider_whose_thread_cant_start_is_a_named_failure_and_leaves_no_process(
    tmp_path: Path, pids: Any, monkeypatch: pytest.MonkeyPatch, thread: str
) -> None:
    command = (sys.executable, str(ECHO_PROVIDER))
    path = write_manifest(tmp_path / "echo", "echo", hooks=(), cli=("probe",), command=command)
    declared = load_manifest(path)
    spawned = record_spawns(monkeypatch, pids)
    refuse_thread(monkeypatch, thread)
    try:
        started = start_provider(declared, list(command), project_root=tmp_path)  # no shared scheduler
    finally:
        monkeypatch.undo()
    assert isinstance(started, ProviderFailure)
    assert (started.code, started.message) == (
        "infra.provider.spawn_failed",
        f"can't start the provider {sys.executable!r}: can't start a new thread",
    )
    (process,) = spawned
    assert wait_until(lambda: not running(process.pid), WAIT_SECONDS)
    assert wait_until(lambda: group_gone(process.pid), WAIT_SECONDS)


def test_host_close_claims_each_providers_start_cancellation_once_and_leaves_no_process(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    signals: list[int] = []
    real_signal = SupervisedProcess.signal_kill

    def counting(self: SupervisedProcess) -> None:  # the close's SIGKILL of a start, by handle
        signals.append(id(self))
        real_signal(self)

    monkeypatch.setattr(SupervisedProcess, "signal_kill", counting)
    silent = (sys.executable, "-c", "import time; time.sleep(60)")  # never answers initialize
    names = ("mute-a", "mute-b")
    for name in names:
        write_manifest(tmp_path / "user" / name, name, hooks=(("kernel", "build"),), command=silent)
    host = host_of(tmp_path, site, listed(*(f"{name}/benchhand-provider.toml" for name in names)))
    spawned = record_spawns(monkeypatch, pids)
    leases: list[Any] = []
    takers = [
        threading.Thread(target=lambda name=name: leases.append(call_lease(host, name))) for name in names
    ]
    for taker in takers:
        taker.start()
    assert wait_until(lambda: len(spawned) == 2, WAIT_SECONDS)  # both starts wait in their handshakes
    closing = threading.Thread(target=host.close, daemon=True)
    closing.start()
    closing.join(
        WAIT_SECONDS
    )  # the providers answer nothing for 60 s: the close cancels the starts, not outwaits them
    assert not closing.is_alive(), "host.close() waited for the starts to end on their own"
    supervisors_reaped = [reaped(process.pid) for process in spawned]
    for taker in takers:
        taker.join(WAIT_SECONDS)
    assert supervisors_reaped == [True, True]  # when close() returned
    assert len(signals) == 2
    assert len(set(signals)) == 2  # one SIGKILL for each provider's start, none twice
    assert sorted(lease.failure.code for lease in leases) == [  # type: ignore[union-attr]
        "infra.provider.exited",
        "infra.provider.exited",
    ]
    for process in spawned:
        assert wait_until(lambda process=process: not running(process.pid), WAIT_SECONDS)
        assert wait_until(lambda process=process: group_gone(process.pid), WAIT_SECONDS)


def test_host_close_that_the_callback_of_a_successful_reply_runs_doesnt_wait_and_leaves_no_process(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the join deadline is far longer than the wait for the callback's close: a close that waits it out fails that
    monkeypatch.setattr(residency_module, "CLOSE_JOIN_SECONDS", 10 * WAIT_SECONDS)
    folder = write_resident_synth(tmp_path)
    host = host_of(tmp_path, site, listed("synth/benchhand-provider.toml"))
    lease, supervisor = lease_resident(host, pids, "synth")
    call = hold_a_build(lease, folder)
    closed = threading.Event()
    seen: dict[str, Any] = {}

    def close_from_the_callback() -> None:  # on the reader, which delivers the reply
        seen["thread"] = threading.current_thread().name
        host.close()
        closed.set()

    call.add_done_callback(close_from_the_callback)
    (folder / "release" / "held").touch()
    assert closed.wait(WAIT_SECONDS)
    try:
        assert seen["thread"] == "provider-reader"
        assert call.result(WAIT_SECONDS).coverage == "pass"
    finally:
        host.close()
    assert reaped(supervisor)
    assert wait_until(lambda: group_gone(supervisor), WAIT_SECONDS)


def test_start_provider_whose_connection_close_raises_keyboard_interrupt_still_leaves_no_process(
    tmp_path: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(_self: Any) -> None:
        raise KeyboardInterrupt

    command = (sys.executable, str(ECHO_PROVIDER))
    declared = load_manifest(
        write_manifest(tmp_path / "echo", "echo", hooks=(), cli=("probe",), command=command)
    )
    spawned = record_spawns(monkeypatch, pids)
    refuse_thread(monkeypatch, "provider-reader")
    monkeypatch.setattr(connection_module.Connection, "close", interrupted)
    try:
        with pytest.raises(KeyboardInterrupt):
            start_provider(declared, list(command), project_root=tmp_path)
    finally:
        monkeypatch.undo()
    (process,) = spawned
    assert wait_until(lambda: reaped(process.pid), WAIT_SECONDS)
    assert wait_until(lambda: group_gone(process.pid), WAIT_SECONDS)


def test_host_close_that_only_a_reply_callback_runs_reaps_the_provider_and_closes_the_warmer(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the join deadline is far longer than the wait below: a close that waits it out fails that
    monkeypatch.setattr(residency_module, "CLOSE_JOIN_SECONDS", 10 * WAIT_SECONDS)
    folder = write_resident_synth(tmp_path)
    warmer = EnvironmentWarmer(EnvironmentBuilder("uv", tmp_path / "cache"), lambda _provider: None)
    warmer_closed = threading.Event()
    real_warmer_close = warmer.close

    def recording_close(timeout: float = 30.0) -> tuple[threading.Thread, ...]:
        try:
            return real_warmer_close(timeout)
        finally:
            warmer_closed.set()

    monkeypatch.setattr(warmer, "close", recording_close)
    host = host_of(tmp_path, site, listed("synth/benchhand-provider.toml"), warmer=warmer)
    lease, supervisor = lease_resident(host, pids, "synth")
    call = hold_a_build(lease, folder)
    call.add_done_callback(host.close)  # the only close of the test
    (folder / "release" / "held").touch()
    assert wait_until(
        lambda: reaped(supervisor) and group_gone(supervisor) and warmer_closed.is_set(), WAIT_SECONDS
    )
    assert call.result(WAIT_SECONDS).coverage == "pass"
    assert host.lease("synth").failure.code == "infra.provider.exited"  # type: ignore[union-attr]


def test_close_after_the_start_reaped_its_supervisor_sends_no_signal_to_that_pid(
    tmp_path: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[int, int]] = []
    real_killpg = os.killpg

    def recording(pgid: int, sig: int) -> None:
        sent.append((pgid, sig))
        real_killpg(pgid, sig)

    reaped_event, go = threading.Event(), threading.Event()
    spawned: list[process_module.ProviderProcess] = []

    def start(*, deadlines: Any, on_spawn: Any) -> Any:  # noqa: ARG001 - the Starter signature
        sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
        spawned.append(process_module.ProviderProcess(sleeper, project_root=tmp_path, on_spawn=on_spawn))
        pids.known.append(spawned[0].pid)
        spawned[0].close()  # the failed handshake's cleanup: the supervisor is reaped
        reaped_event.set()
        assert go.wait(WAIT_SECONDS)  # the interval before the start's turn ends
        return ProviderFailure("provider-spawn-failed", "infra.provider.spawn_failed", "the handshake failed")

    managed = residency_module.ManagedProvider(load_manifest(write_manifest(tmp_path / "m", "mute")), start)
    taker = threading.Thread(target=managed.lease, daemon=True)
    taker.start()
    assert reaped_event.wait(WAIT_SECONDS)
    assert reaped(spawned[0].pid)
    monkeypatch.setattr(os, "killpg", recording)
    closer = threading.Thread(target=managed.close, daemon=True)
    closer.start()

    def began() -> bool:  # under the lock begin_close holds through its signal: once seen, the signal is done
        with managed._lock:  # noqa: SLF001
            return managed._closed  # noqa: SLF001

    assert wait_until(began, WAIT_SECONDS)
    go.set()
    closer.join(WAIT_SECONDS)
    taker.join(WAIT_SECONDS)
    assert not closer.is_alive()
    monkeypatch.undo()
    assert [(pgid, sig) for pgid, sig in sent if pgid == spawned[0].pid] == []


def test_host_close_that_two_callbacks_run_hands_off_once_and_refuses_the_next_lease_at_once(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_resident_synth(tmp_path)
    host = host_of(tmp_path, site, listed("synth/benchhand-provider.toml"))
    lease, supervisor = lease_resident(host, pids, "synth")
    handed_off: list[str] = []
    real_start = threading.Thread.start

    def recording(self: threading.Thread) -> None:
        if self.name == "provider-host-close":
            handed_off.append(self.name)
        real_start(self)

    monkeypatch.setattr(threading.Thread, "start", recording)
    call = lease.call("kernel/build", build_params())
    seen: dict[str, Any] = {}
    done = threading.Event()

    def close_twice_and_lease() -> None:
        host.close()
        host.close()
        seen["lease"] = host.lease("synth").failure
        done.set()

    call.add_done_callback(close_twice_and_lease)
    assert done.wait(WAIT_SECONDS)
    assert handed_off == ["provider-host-close"]
    assert seen["lease"] is not None
    assert seen["lease"].code == "infra.provider.exited"
    assert wait_until(lambda: reaped(supervisor) and group_gone(supervisor), WAIT_SECONDS)
