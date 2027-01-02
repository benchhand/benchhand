# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel tools over the real provider host (spec 016, FR-053, FR-065; spec 010): ``HostLink`` finds the kernel
provider among the host's, opens its files through the call's step interface, leases it and sends it the request, so a
tool ends in the provider's answer. The provider is a fixture that serves ``kernel/inspect`` and ``kernel/export`` and
reads nothing: the tools' own cases, with a fake kernel behind the link, are ``test_model_tools.py``."""

from __future__ import annotations

import contextlib
import json
import sys
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.kernel import estimate, link
from benchhand_core.kernel.tools import export_body, inspect_body
from benchhand_core.middleware import CallContext, ChainSlots, Surface
from benchhand_core.middleware.findings import TOOL_FAILED
from benchhand_core.middleware.step import CallFacts, CallState
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.calls import HookOutcome, failed
from benchhand_core.providers.deadlines import CANCEL_GRACE_SECONDS
from benchhand_core.providers.diagnostics import REQUEST_CANCELLED, ProviderFailure, provider_failure
from benchhand_core.providers.discovery import discover
from benchhand_core.tools import wiring
from middleware.test_build import SHIPPED_FLAGS, Inputs, build_chain

from api.kernel_support import JOB, fixed_reader, mesh_bytes
from api.provider_discovery.support import listed, load, write_manifest

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "fake_kernel_provider.py"
WAIT_SECONDS = 60.0


@dataclass(frozen=True)
class HostInputs(Inputs):
    """A run's inputs with the provider host the kernel tools bind."""

    providers: ProviderHost | None = None


STAGED = {"staged": JOB}
"""The build job whose files ``kernel_support.fixed_reader`` writes, which a call names by its job id."""


@pytest.fixture
def host(tmp_path: Path, tmp_path_factory: pytest.TempPathFactory) -> Iterator[ProviderHost]:
    """A host over a project folder and the fixture provider, named kernel-build123d, listed. The version a call
    names is the build job ``fixed_reader`` writes below the project (M5.7 slice (f2) deleted the old layout's
    staged builds)."""
    (tmp_path / "project").mkdir()
    write_manifest(
        tmp_path / "user" / "kernel",
        "kernel-build123d",
        hooks=(("kernel", "inspect"), ("kernel", "export"), ("kernel", "build")),
        command=(sys.executable, str(FIXTURE)),
    )
    site = tmp_path / "site"
    site.mkdir()
    (tmp_path / "builtin").mkdir()
    loaded = load(tmp_path, listed("kernel/benchhand-provider.toml"))
    roots = InputRoots(
        project=tmp_path / "project",
        user_config=tmp_path / "user",
        package=(tmp_path / "builtin",),
        provider=(site,),
    )
    found = ProviderHost(
        loaded,
        project_root=tmp_path / "project",
        builtin_root=tmp_path / "builtin",
        roots=[site],
        input_roots=roots,
    )
    try:
        yield found
    finally:
        found.close()


def call(host: ProviderHost, tmp_path: Path, tool: str, arguments: dict[str, Any]) -> Any:
    root = tmp_path / "project"
    packages = discover(load(tmp_path), builtin_root=tmp_path / "builtin", roots=[tmp_path / "site"]).packages
    versions = fixed_reader(root)
    over = link.HostLink(host)
    body = export_body(over, versions) if tool == "model.export" else inspect_body(tool, over, versions)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(wiring, "BODIES", MappingProxyType({**wiring.BODIES, tool: lambda _inputs: body}))
        _registry, chain = build_chain(
            HostInputs(project_root=root, providers=host),
            defined_flags=SHIPPED_FLAGS,
            enabled_flags=("kernel-tools",),
            slots=ChainSlots(providers=host),
        )
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        user_config_root=tmp_path / "user",
        package_roots=(tmp_path / "builtin",),
        provider_roots=packages,
    )
    return chain.call(tool, json.dumps(arguments).encode(), context)


def test_model_measure_reaches_the_kernel_provider_the_host_lists_and_gives_its_value(
    host: ProviderHost, tmp_path: Path
) -> None:
    arguments = {"version": STAGED, "from": {"pn": "LMP-0001", "face": 1}, "to": {"point": [0, 0, 25]}}

    result = call(host, tmp_path, "model.measure", arguments)

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    assert result.payload == {"operation": "measure", "distance_mm": 12.5, "method": "exact"}
    assert result.provenance is not None
    assert [(use.name, use.version) for use in result.provenance.providers] == [("kernel-build123d", "1.0.0")]


def refuse_the_stop_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the host unable to start the thread that stops a provider no lease holds any more: the start raises
    ``RuntimeError``, as on a host out of threads. The thread still runs, so the test leaves no process behind."""
    start = threading.Thread.start

    def refusing(thread: threading.Thread) -> None:
        start(thread)
        if thread.name == "provider-stop":
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", refusing)


def test_a_cold_provider_whose_stop_cannot_start_after_the_hook_ends_the_call_cold_naming_it(
    host: ProviderHost, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1910 review r1: the lease's release raises after the hook answered, so the body raises before it
    returns; the cold start the lease recorded before the request went out still makes the result cold."""
    refuse_the_stop_thread(monkeypatch)
    arguments = {"version": STAGED, "from": {"pn": "LMP-0001", "face": 1}, "to": {"point": [0, 0, 25]}}

    result = call(host, tmp_path, "model.measure", arguments)

    assert (result.status, [finding.code for finding in result.findings]) == (
        EnvelopeStatus.error,
        [TOOL_FAILED],
    )
    wire = json.loads(result.to_wire_json())
    assert (wire["warm"], wire["warm_reason"]) == (False, "the kernel-build123d provider started cold")


def test_model_export_keeps_the_provider_s_verified_files_under_the_versions_exports(
    host: ProviderHost, tmp_path: Path
) -> None:
    result = call(
        host, tmp_path, "model.export", {"version": STAGED, "parts": ["LMP-0001"], "formats": ["stl", "3mf"]}
    )

    assert (result.status, [finding.code for finding in result.findings]) == (EnvelopeStatus.ok, [])
    folder = tmp_path / "project" / ".benchhand" / "exports" / JOB
    assert sorted(path.name for path in folder.iterdir()) == ["LMP-0001.3mf", "LMP-0001.stl"]
    assert (folder / "LMP-0001.stl").read_bytes() == mesh_bytes("stl", "stl of LMP-0001")
    assert (folder / "LMP-0001.3mf").read_bytes() == mesh_bytes("3mf", "3mf of LMP-0001")
    assert not list((tmp_path / "project" / ".benchhand" / "work" / "kernel").iterdir())


def test_a_provider_still_working_when_the_calls_budget_ends_is_cancelled_and_the_call_ends_in_a_timeout(
    host: ProviderHost, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spec 011 FR-011: a call estimated under the threshold still runs within it. The fixture's mass properties work
    until they are cancelled; with the budget cut to 2 s the link cancels them and the call ends in an error."""
    monkeypatch.setattr(estimate, "LONG_CALL_S", 2.0)

    result = call(host, tmp_path, "model.mass_props", {"version": STAGED, "parts": ["LMP-0001"]})

    assert result.status is EnvelopeStatus.error
    assert [(finding.code, finding.message) for finding in result.findings] == [
        ("infra.provider.timeout", "the kernel call ran past the 2 s a call may run, so it was cancelled")
    ]
    assert result.payload is None


def test_a_host_with_no_kernel_provider_ends_the_call_in_an_error_with_the_missing_hook(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory
) -> None:
    (tmp_path / "project").mkdir()
    (tmp_path / "site").mkdir()
    (tmp_path / "builtin").mkdir()
    (tmp_path / "user").mkdir()
    roots = InputRoots(
        project=tmp_path / "project",
        user_config=tmp_path / "user",
        package=(tmp_path / "builtin",),
        provider=(tmp_path / "site",),
    )
    host = ProviderHost(
        load(tmp_path),
        project_root=tmp_path / "project",
        builtin_root=tmp_path / "builtin",
        roots=[tmp_path / "site"],
        input_roots=roots,
    )
    try:
        arguments = {"version": STAGED, "from": {"pn": "LMP-0001", "face": 1}, "to": {"point": [0, 0, 25]}}
        result = call(host, tmp_path, "model.measure", arguments)
    finally:
        host.close()

    assert result.status is EnvelopeStatus.error
    assert [finding.code for finding in result.findings] == ["provider.hook_missing"]
    assert result.payload is None


# --------------------------------------------------------------------------- the body deadline, on a simulated clock


class _Clock:
    """The link's ``time.monotonic``, moved only by the waits the link makes, so each case's elapsed time is the sum
    of the waits it asked for: no wall clock."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


@dataclass
class _Pending:
    """A provider request that hasn't answered by the body deadline. ``ignores_cancel``: it ends only when its group
    is killed, the cancel grace after the cancel. Else it answers with ``late``, a pass, just after the wait expired,
    before the cancel arrives."""

    clock: _Clock
    ignores_cancel: bool
    uses: tuple[Any, ...] = ()
    cancelled_at: float | None = None
    settled: HookOutcome | None = None
    waits: list[float | None] = field(default_factory=list)
    dispatched: bool = True

    def result(self, timeout: float | None = None) -> HookOutcome:
        self.waits.append(timeout)
        if self.settled is not None:
            return self.settled
        if self.cancelled_at is not None:
            killed = self.cancelled_at + CANCEL_GRACE_SECONDS
            if timeout is None or self.clock.now + timeout >= killed:
                self.clock.now = killed
                self.settled = failed(provider_failure(REQUEST_CANCELLED, "killed after the cancel grace"))
                return self.settled
        assert timeout is not None, "the first wait is the body's, and is bounded"
        self.clock.now += timeout
        if not self.ignores_cancel:
            self.settled = HookOutcome("pass", result={"operation": "measure", "distance_mm": 1.0})
        raise TimeoutError

    def cancel(self) -> bool:
        if self.settled is not None:
            return False
        self.cancelled_at = self.clock.now
        return True


@dataclass
class _Lease:
    pending: _Pending
    failure: None = None

    def call(self, method: str, params: dict[str, Any]) -> _Pending:
        return self.pending

    def cold_start(self) -> None:
        return None

    def __enter__(self) -> _Lease:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


@dataclass
class _Host:
    pending: _Pending
    project_root: Path = Path("/project")

    def provider(self, name: str) -> object:
        return object()

    @contextlib.contextmanager
    def admit(self) -> Iterator[None]:
        yield

    def open_inputs(self, report: object, names: list[str]) -> object:
        return object()

    def lease(self, name: str, **_: object) -> _Lease:
        return _Lease(self.pending)

    def record_uses(self, call_id: str, uses: object) -> None:
        return None


@pytest.mark.parametrize("ignores_cancel", [True, False], ids=["ignores-the-cancel", "succeeds-late"])
def test_a_provider_past_the_body_deadline_ends_in_the_timeout_by_the_30_s_and_never_in_its_result(
    ignores_cancel: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Spec 011 FR-011. A provider that ignores the cancel would hold the call the 5 s cancel grace past the deadline:
    the link waits for the cancel's end only for the reserve, so the call returns by the 30 s. A provider whose pass
    settles after the wait expired, so its cancel finds it over, still ends the call in the timeout, not its result."""
    clock = _Clock()
    monkeypatch.setattr(link, "time", clock)
    pending = _Pending(clock, ignores_cancel)
    state = CallState(
        descriptor=None,
        context=CallContext(
            project_root=tmp_path, session_id="s", call_id="c", benchhand_version="0.0.0", surface=Surface.cli
        ),
        facts=CallFacts(started=clock.now),
    )

    reply = link.HostLink(cast(ProviderHost, _Host(pending))).send(state, "measure", tmp_path, {})

    assert reply.outcome.result is None
    assert reply.outcome.failure is not None
    assert (reply.outcome.failure.code, reply.outcome.failure.message) == (
        "infra.provider.timeout",
        "the kernel call ran past the 30 s a call may run, so it was cancelled",
    )
    assert None not in pending.waits
    assert clock.now - state.facts.started <= estimate.LONG_CALL_S
    assert pending.waits[0] == estimate.LONG_CALL_S - link.CLEANUP_RESERVE_S


def test_a_kernel_selection_edit_as_the_kernel_is_chosen_never_runs_the_call_on_a_kernel_the_new_settings_drop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1804 review r1 (P2): only cadquery is listed, so the link chooses it; just as it does, a valid edit lists
    build123d too, the default kernel. The call is admitted before the choice and for its whole length, so the host
    adopts no launch change under it: its inputs check finds the settings changed since the snapshot it chose from,
    and the call is refused, with no kernel run. The next call chooses build123d. The r0 code chose before it was
    admitted, so its admission took the edit between the choice and the lease, and it ran cadquery, the old choice,
    on the new launch set."""
    (tmp_path / "project").mkdir()
    for name in link.KERNEL_PROVIDERS:
        write_manifest(
            tmp_path / "user" / name,
            name,
            hooks=(("kernel", "inspect"), ("kernel", "export"), ("kernel", "build")),
            command=(sys.executable, str(FIXTURE)),
        )
    site = tmp_path / "site"
    site.mkdir()
    (tmp_path / "builtin").mkdir()
    host = ProviderHost(
        load(tmp_path, listed("kernel-cadquery/benchhand-provider.toml")),
        project_root=tmp_path / "project",
        builtin_root=tmp_path / "builtin",
        roots=[site],
        input_roots=InputRoots(
            project=tmp_path / "project",
            user_config=tmp_path / "user",
            package=(tmp_path / "builtin",),
            provider=(site,),
        ),
        reload=lambda: load(tmp_path),
    )
    real_provider = host.provider
    edited: list[str] = []

    def provider_then_edit(name: str) -> Any:
        found = real_provider(name)
        if name == "kernel-cadquery" and not isinstance(found, ProviderFailure) and not edited:
            both = listed(*(f"{each}/benchhand-provider.toml" for each in link.KERNEL_PROVIDERS))
            (tmp_path / "user" / "benchhand.toml").write_text(both)
            edited.append(name)
        return found

    monkeypatch.setattr(host, "provider", provider_then_edit)
    arguments = {"version": STAGED, "from": {"pn": "LMP-0001", "face": 1}, "to": {"point": [0, 0, 25]}}
    try:
        raced = call(host, tmp_path, "model.measure", arguments)
        again = call(host, tmp_path, "model.measure", arguments)
    finally:
        host.close()

    assert edited == ["kernel-cadquery"]
    assert raced.provenance is None or [use.name for use in raced.provenance.providers] == [], (
        raced.provenance
    )
    assert (raced.status, [finding.code for finding in raced.findings]) == (
        EnvelopeStatus.error,
        ["infra.provider.manifest_changed"],
    )
    assert again.status is EnvelopeStatus.ok and again.provenance is not None
    assert [use.name for use in again.provenance.providers] == ["kernel-build123d"]
