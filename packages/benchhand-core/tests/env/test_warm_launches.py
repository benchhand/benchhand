# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A warm-up is credited only to the launch it built for (bead bhn-krsec; PR #1771 review r1, P1): once the host
takes a valid edit that gives a provider another lock, the doctor and setup read the provider's environment as the
new launch's, never the earlier warm-up's, whether that warm-up had ended or still ran when the host took the edit."""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest
from api.host_support import call_report
from api.wheel_support import FakeUv, lock_for
from benchhand_contracts import Envelope
from benchhand_contracts.models.env.doctor_schema import CheckStatus
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.env.providers import ProviderEnvironmentCheck, ProviderEnvironmentSource, warm_provider
from benchhand_core.env.setup import SetupPlanner
from benchhand_core.middleware import CallContext, Surface
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.discovery import DiscoveredProvider
from benchhand_core.providers.environments.builder import BuildRequest, EnvironmentBuilder
from benchhand_core.providers.environments.warmer import PrepareOf
from benchhand_core.providers.inputs import InputRoots
from benchhand_core.providers.inspection import ProviderInspection

from .provider_support import UV, Session, manifest_text, session
from .test_warm import Machine, machine_of

WAIT_SECONDS = 120.0
LOCK = "lock.txt"


def _locked(lock: str) -> str:
    """The ``uv`` environment of a manifest that names ``lock`` by its sha256."""
    return (
        f'{UV}\n\n[environment.lock]\npath = "{LOCK}"\nsha256 = "{hashlib.sha256(lock.encode()).hexdigest()}"'
    )


def _pin(live: Session, lock: str) -> None:
    """Give beta the lock ``lock``, with a manifest that names it: a valid edit that changes how beta starts."""
    folder = live.user / "beta"
    (folder / LOCK).write_text(lock)
    (folder / "benchhand-provider.toml").write_text(manifest_text("beta", _locked(lock)))


def _environment(live: Session) -> CheckStatus:
    (check,) = ProviderEnvironmentCheck("beta", "beta", live.host).run()
    return check.status


def _planned(live: Session, home: Path) -> list[str]:
    warm = warm_provider(live.host.discover, lambda only: live.warmer.start(only), live.host.check_inputs)
    planner = SetupPlanner([ProviderEnvironmentSource(live.host, warm, live.cache)], home)
    root = home / "projects" / "lamp"
    root.mkdir(parents=True, exist_ok=True)
    return [step.id for step in planner.plan(root).result.steps]


def _live(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, prepare: PrepareOf | None = None
) -> tuple[Session, str]:
    """A session whose host reloads, with beta a ``uv`` provider whose manifest names its lock."""
    lock = lock_for(wheels, "1.0")
    live = session(tmp_path, wheels, fake_uv, {"beta": _locked(lock)}, reload=True, prepare=prepare)
    (live.user / "beta" / LOCK).write_text(lock)
    return live, lock


def test_a_finished_warm_up_of_an_earlier_lock_is_credited_to_neither_the_doctor_nor_setup(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """Over 1 s: a warm-up through the real warmer and builder. PR-justified: PR #1771 review r1 (P1), the one run of
    a warm-up credited across a live reload, which the nightly run finds too late for a doctor that reports ready
    an environment no one built."""
    live, lock = _live(tmp_path, wheels, fake_uv)
    try:
        assert live.warmer.start(live.host.discover()).ended.wait(WAIT_SECONDS)
        before = _environment(live)
        _pin(live, lock + "# another lock\n")
        assert live.host.check_inputs() is None  # the host took the new lock
        after = _environment(live)
        planned = _planned(live, tmp_path / "home")
    finally:
        live.host.close()
    assert before is CheckStatus.pass_
    assert after is not CheckStatus.pass_  # the old code read the earlier warm-up's ready folder
    assert planned == ["provider.environment.beta"]  # and planned no build for the new lock


def test_a_warm_up_of_an_earlier_lock_still_running_is_neither_joined_nor_credited(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """The earlier warm-up is held on its worker by an event until the host took the new lock; a concurrency test:
    run it 10 times on a change to the warmer.

    Over 1 s: a warm-up through the real warmer and builder. PR-justified: PR #1771 review r1 (P1), the one run of
    a setup that would join a warm-up of another lock, which the nightly run finds too late."""
    entered, release = threading.Event(), threading.Event()

    def held(provider: DiscoveredProvider, request: BuildRequest, cancel: threading.Event) -> BuildRequest:
        entered.set()
        assert release.wait(WAIT_SECONDS)
        return request

    live, lock = _live(tmp_path, wheels, fake_uv, prepare=held)
    try:
        earlier = live.warmer.start(live.host.discover())
        assert entered.wait(WAIT_SECONDS)
        _pin(live, lock + "# another lock\n")
        assert live.host.check_inputs() is None
        joined = live.warmer.start(live.host.discover())  # as setup's step asks while the earlier one runs
        release.set()
        assert earlier.ended.wait(WAIT_SECONDS)
        after = _environment(live)
    finally:
        release.set()
        live.host.close()
    assert joined.reused
    assert "beta" not in joined.providers  # the old code reported the earlier warm-up as covering beta
    assert after is not CheckStatus.pass_


def _doctor(machine: Machine) -> Envelope:
    """``env.doctor`` on the cli surface, over the machine's host."""
    live = machine.live
    context = CallContext(
        project_root=live.project,
        session_id="session",
        call_id="call-env.doctor",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        user_config_root=live.user,
        package_roots=(machine.package_root,),
        provider_roots=live.host.input_roots.provider,
    )
    return machine.chain.call("env.doctor", b"{}", context)


def test_a_doctor_that_inspected_a_ready_launch_neither_passes_nor_stamps_a_lock_another_call_found(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1771 review r2 (P1.3): the doctor's environment check of beta reads the ready warm-up of beta's lock.
    Then, before the check reads the lock, another call finds a valid new lock and manifest. The doctor is admitted
    work, so the host adopts no launch while it runs: the check judges the launch it inspected, whose lock no longer
    holds its bytes, so it doesn't pass, and the call carries no stamp, since a change is queued. The other call's
    check is made as the inspection returns, on a thread of its own, so no timing decides it. The old code adopted
    the new lock there, so the check passed an environment no one warmed for it.

    Over 1 s: a warm-up through the real warmer and builder, then a doctor call through the chain. PR-justified:
    the one run of a doctor check across a concurrent adoption, which the nightly run finds too late."""
    live, lock = _live(tmp_path, wheels, fake_uv)
    machine = machine_of(live, tmp_path)
    real_entries = ProviderEnvironmentCheck._entries
    found: list[object] = []

    def entries_then_change(self: ProviderEnvironmentCheck) -> list[ProviderInspection]:
        entries = real_entries(self)
        if not found:
            _pin(live, lock + "# another lock\n")
            other = threading.Thread(target=lambda: found.append(live.host.check_inputs()))
            other.start()
            other.join(WAIT_SECONDS)
        return entries

    monkeypatch.setattr(ProviderEnvironmentCheck, "_entries", entries_then_change)
    try:
        assert live.warmer.start(live.host.discover()).ended.wait(WAIT_SECONDS)
        envelope = _doctor(machine)
    finally:
        live.host.close()
    assert found == [None]  # the other call's check took or queued the valid change
    assert envelope.payload is not None
    (check,) = [each for each in envelope.payload["checks"] if each["id"] == "provider.environment.beta"]
    assert check["status"] != "pass", check
    assert envelope.provenance is None


def test_the_first_warmer_a_host_makes_takes_the_bounds_the_host_holds_then(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """PR #1771 review r2 (P2): a host with a builder and no warmer yet makes one at its first warm-up. A
    limits-only edit taken live after the call opened its files applies to it: the warmer takes the host's bounds
    as it is made, never those of the snapshot the files were opened under. The old code took the opened
    snapshot's pool size."""
    live, _lock = _live(tmp_path, wheels, fake_uv)
    live.host.close()
    paths = ConfigPaths(
        user_file=live.user / "benchhand.toml",
        project_file=live.project / "benchhand.toml",
        home=tmp_path / "home",
    )
    host = ProviderHost(
        load_config(paths),
        project_root=live.project,
        builder=EnvironmentBuilder(str(fake_uv.path), live.cache),
        builtin_root=tmp_path / "builtin",
        roots=[tmp_path / "site"],
        input_roots=InputRoots(project=live.project, user_config=live.user),
        reload=lambda: load_config(paths),
    )
    try:
        opened = host.open_inputs(call_report(host), ["beta"])
        listing = live.user / "benchhand.toml"
        listing.write_text(listing.read_text() + "warm_pool_size = 2\n")
        assert host.check_inputs() is None  # live: no launch changes
        started = host.warm(opened)
        assert started.ended.wait(WAIT_SECONDS)
        warmer = host._warmer  # noqa: SLF001 - the bounds the warmer was made with
        assert warmer is not None
        pool = warmer._pool_size  # noqa: SLF001
    finally:
        host.close()
    assert pool == 2
