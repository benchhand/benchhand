# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider host's live reload over real provider processes (bead bhn-krsec): a changed settings or manifest file
is loaded again and validated at the next call. A setting the host enforces, such as a hook deadline, applies live
to the process that runs; a setting fixed when the process starts, such as its manifest, restarts the provider once
its running leases end; an invalid file is refused and the host keeps what it had until the file is fixed."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.providers import ProviderHost
from benchhand_core.providers import host as host_module
from benchhand_core.providers.residency import ManagedProvider
from job_support import running, wait_until

from api.host_support import call_lease

from .support import (
    WAIT_SECONDS,
    build_params,
    hold_a_build,
    host_of,
    lease_resident,
    listed,
    load,
    write_resident_synth,
)

CHANGED = "infra.provider.manifest_changed"
MANIFEST = "synth/benchhand-provider.toml"


def _host(tmp_path: Path, site: Path, project: str = "", **options: Any) -> ProviderHost:
    """The host of a session whose user lists the resident synthetic provider, with a project file of its own, and
    which loads both files again as it loaded them."""
    return host_of(tmp_path, site, listed(MANIFEST), project, reload=lambda: load(tmp_path), **options)


def _built(lease: Any) -> Any:
    return lease.call("kernel/build", build_params()).result(WAIT_SECONDS)


def _manifest(tmp_path: Path) -> Path:
    return tmp_path / "user" / MANIFEST


def _bump(tmp_path: Path) -> None:
    """A manifest edit that changes how the provider starts: its version."""
    manifest = _manifest(tmp_path)
    manifest.write_text(manifest.read_text().replace('version = "1.0.0"', 'version = "1.0.1"'))


def test_a_deadline_edit_applies_to_the_running_provider_with_no_restart(
    tmp_path: Path, site: Path, pids: Any
) -> None:
    folder = write_resident_synth(tmp_path)
    host = _host(tmp_path, site)
    try:
        with lease_resident(host, pids, "synth")[0] as first:
            started = first.identity
            assert _built(first).coverage == "pass"
        launch = host.launch_digests()["synth"]
        (tmp_path / "project" / "benchhand.toml").write_text("[providers]\nhook_timeout_s = 1\n")
        assert host.check_inputs() is None
        kept_launch = host.launch_digests()["synth"]
        with call_lease(host, "synth") as second:
            kept = second.identity
            held = hold_a_build(second, folder).result(WAIT_SECONDS)
    finally:
        host.close()
    assert kept == started  # the same process: a deadline is no start-time setting
    assert kept_launch == launch  # so a build that runs keeps reusing under its key
    assert held.failure is not None and held.failure.code == "infra.provider.timeout", held


def test_a_manifest_edit_restarts_the_provider_at_its_next_lease(
    tmp_path: Path, site: Path, pids: Any
) -> None:
    write_resident_synth(tmp_path)
    host = _host(tmp_path, site)
    try:
        with lease_resident(host, pids, "synth")[0] as first:
            old = first.identity
            assert _built(first).coverage == "pass"
        before = host.launch_digests()["synth"]
        _bump(tmp_path)
        assert host.check_inputs() is None
        after = host.launch_digests()["synth"]
        with call_lease(host, "synth") as second:
            assert second.identity is not None, second.failure
            pids.known.append(second.identity.pid)
            new = second.identity
            built = _built(second)
        versions = [each.version for each in host.inspect().providers if each.name == "synth"]
    finally:
        host.close()
    assert old is not None and new != old
    assert wait_until(lambda: not running(old.pid), WAIT_SECONDS)
    assert built.coverage == "pass"
    assert versions == ["1.0.1"]
    assert after != before  # a build that began before it reuses nothing more for synth


def test_an_invalid_manifest_is_refused_naming_it_and_the_host_runs_on_once_it_is_fixed(
    tmp_path: Path, site: Path, pids: Any
) -> None:
    write_resident_synth(tmp_path)
    host = _host(tmp_path, site)
    manifest = _manifest(tmp_path)
    good = manifest.read_text()
    try:
        with lease_resident(host, pids, "synth")[0] as first:
            started = first.identity
        manifest.write_text(good.replace('version = "1.0.0"', "version = [1.0.0"))
        refused = host.check_inputs()
        manifest.write_text(good)
        with call_lease(host, "synth") as again:
            kept = again.identity
            built = _built(again)
    finally:
        host.close()
    assert refused is not None and refused.code == CHANGED
    assert "benchhand-provider.toml" in refused.message and "no longer validates" in refused.message
    assert "server" not in str(refused.detail).lower()
    assert kept == started  # the fixed file holds the bytes the host validated: nothing was taken or stopped
    assert built.coverage == "pass"


def test_a_restart_waits_for_the_running_lease_which_keeps_the_bytes_it_opened(
    tmp_path: Path, site: Path, pids: Any
) -> None:
    """The lease that runs when its manifest changes keeps the process its call's bytes started, and its build
    ends as it would have: the reload waits for it, then stops the provider, and the next lease starts the new
    one. A concurrency test: run it 10 times on a change to the reload."""
    folder = write_resident_synth(tmp_path)
    host = _host(tmp_path, site)
    reloaded: list[Any] = []
    retiring = threading.Event()
    real_retire = ManagedProvider.retire

    def retire(self: ManagedProvider, timeout: float) -> bool:
        retiring.set()  # the reload reached the stop of the provider, which waits for the lease
        return real_retire(self, timeout)

    try:
        lease, _ = lease_resident(host, pids, "synth")
        old = lease.identity
        held = hold_a_build(lease, folder)
        _bump(tmp_path)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(ManagedProvider, "retire", retire)
            checker = threading.Thread(target=lambda: reloaded.append(host.check_inputs()), daemon=True)
            checker.start()
            assert retiring.wait(WAIT_SECONDS)
            waiting = not reloaded  # the lease is held: the stop can't end, so the reload hasn't returned
            (folder / "release" / "held").touch()
            outcome = held.result(WAIT_SECONDS)
            lease.release()
            checker.join(WAIT_SECONDS)
        with call_lease(host, "synth") as after:
            assert after.identity is not None, after.failure
            pids.known.append(after.identity.pid)
            new = after.identity
    finally:
        host.close()
    assert waiting
    assert outcome.coverage == "pass"  # the running build ended on the process its bytes started
    assert reloaded == [None]
    assert old is not None and new != old


def test_a_restart_whose_lease_outlasts_the_wait_is_refused_and_the_lease_runs_on(
    tmp_path: Path, site: Path, pids: Any
) -> None:
    folder = write_resident_synth(tmp_path)
    host = _host(tmp_path, site, reload_wait_s=0.5)
    try:
        lease, _ = lease_resident(host, pids, "synth")
        held = hold_a_build(lease, folder)
        _bump(tmp_path)
        refused = host.check_inputs()
        (folder / "release" / "held").touch()
        outcome = held.result(WAIT_SECONDS)
        lease.release()
        retried = host.check_inputs()
    finally:
        host.close()
    assert refused is not None and refused.code == CHANGED
    assert "didn't end within 0.5 s" in refused.message
    assert "server" not in str(refused.detail).lower()
    assert outcome.coverage == "pass"
    assert retried is None  # the next call, with no lease running, takes the change


@pytest.mark.usefixtures("nothing_runs")
def test_a_host_with_no_reload_still_refuses_a_changed_file(tmp_path: Path, site: Path) -> None:
    write_resident_synth(tmp_path)
    host = host_of(tmp_path, site, listed(MANIFEST))
    try:
        host.discover()
        _bump(tmp_path)
        refused = host.check_inputs()
    finally:
        host.close()
    assert refused is not None and refused.code == CHANGED


def test_a_lease_validated_before_a_reload_took_a_new_manifest_never_serves_the_new_one(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1771 review r1 (P1): a call validates manifest 1.0.0 and pauses before its lease registers the provider.
    A reload takes 1.0.1 meanwhile, with no process up to stop. The paused lease must not start 1.0.0's process for
    the host that now holds 1.0.1: it is refused, and a call over 1.0.1 runs 1.0.1. On the old code the paused lease
    started 1.0.0, and the next call's lease got that process and reported 1.0.0. The pause is an event at the last
    check before the registration; a concurrency test: run it 10 times on a change to the lease."""
    write_resident_synth(tmp_path)
    host = _host(tmp_path, site)
    paused, resume = threading.Event(), threading.Event()
    real = host_module._unstartable
    first = threading.Lock()

    def pause_once(*args: Any, **kwargs: Any) -> Any:
        if first.acquire(blocking=False):
            paused.set()
            assert resume.wait(WAIT_SECONDS)
        return real(*args, **kwargs)

    monkeypatch.setattr(host_module, "_unstartable", pause_once)
    leased: list[Any] = []
    try:
        caller = threading.Thread(target=lambda: leased.append(call_lease(host, "synth")), daemon=True)
        caller.start()
        assert paused.wait(WAIT_SECONDS)  # the call validated 1.0.0 and waits before the registration
        _bump(tmp_path)
        assert host.check_inputs() is None  # the reload takes 1.0.1: no process is up to stop
        resume.set()
        caller.join(WAIT_SECONDS)
        (stale,) = leased
        if stale.identity is not None:
            pids.known.append(stale.identity.pid)
        with call_lease(host, "synth") as current:
            assert current.identity is not None, current.failure
            pids.known.append(current.identity.pid)
            built = current.call("kernel/build", build_params())
            built.result(WAIT_SECONDS)
        stale.release()
    finally:
        host.close()
    assert stale.failure is not None and stale.failure.code == CHANGED, stale.failure
    assert [each.version for each in built.uses] == ["1.0.1"]


def test_an_env_passthrough_edit_restarts_the_provider_with_the_names_it_now_lists(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1771 review r1 (P2): ``[providers] env_passthrough`` is the environment a provider starts with, so a
    reload that lists a name restarts the provider with it, and one that drops it restarts it without it. On the
    old code the host never passed the list to the process, so the name was never there."""
    environ = tmp_path / "environ.json"
    write_resident_synth(tmp_path, environ=str(environ))
    monkeypatch.setenv("BH_RELOAD_PASSED", "seen")
    settings = tmp_path / "project" / "benchhand.toml"
    passing = '[providers]\nenv_passthrough = ["BH_RELOAD_PASSED"]\n'
    host = _host(tmp_path, site, passing)
    seen: list[str | None] = []
    try:
        for text in (passing, ""):
            settings.write_text(text)
            assert host.check_inputs() is None
            with call_lease(host, "synth") as lease:
                assert lease.identity is not None, lease.failure
                pids.known.append(lease.identity.pid)
                seen.append(json.loads(environ.read_text()).get("BH_RELOAD_PASSED"))
    finally:
        host.close()
    assert seen == ["seen", None]
