# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider host's live reload over real provider processes (bead bhn-krsec): a changed settings or manifest file
is loaded again and validated at the next call. A setting the host enforces, such as a hook deadline, applies live
to the process that runs; a change to how a provider starts, such as its manifest, is queued at the admission
barrier and adopted once the work admitted under the old launch ends; an invalid file is refused and the host keeps
what it had until the file is fixed."""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.providers import ProviderHost
from benchhand_core.providers import host as host_module
from benchhand_core.providers.diagnostics import ProviderFailure
from job_support import running, wait_until

from api.host_support import call_lease, call_report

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


def _versions(lease: Any) -> list[str]:
    """The versions of the providers a build on ``lease`` used, once it ended."""
    call = lease.call("kernel/build", build_params())
    call.result(WAIT_SECONDS)
    return [each.version for each in call.uses]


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
        (tmp_path / "project" / "benchhand.toml").write_text(
            '[providers.timeouts]\n"synth:kernel/build" = 1\n'
        )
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


def test_a_project_file_gone_for_a_moment_is_refused_and_the_host_keeps_reading_it_once_it_is_back(
    tmp_path: Path, site: Path
) -> None:
    """Bead bhn-lpg45: a write of ``benchhand.toml`` displaces the file before it installs the new one, so another
    thread's check in that window finds none. The host used to load no project file, take that as its settings, and
    never look for the file again, so every later call ran on, and stamped, settings without it. It refuses each
    call that finds the file gone and keeps what it had, telling the user to restore the file or restart the server,
    so the next call loads the file that is back."""
    write_resident_synth(tmp_path)
    text = "# the project's settings\n"
    host = _host(tmp_path, site, project=text)
    project = tmp_path / "project" / "benchhand.toml"
    displaced = project.with_name("benchhand.toml.displaced")
    try:
        project.rename(displaced)
        refused = host.check_inputs()
        again = host.check_inputs()
        displaced.rename(project)
        project.write_text(text + "# saved again\n")
        taken = host.check_inputs()
        held = {file.sha256 for file in host.input_files() if file.kind == "settings"}
    finally:
        host.close()
    assert refused is not None and refused.code == CHANGED
    assert "is gone" in refused.message and "benchhand.toml" in refused.message
    fix = (refused.detail or {}).get("fix", "")
    assert "Restore" in fix and "restart the benchhand server" in fix
    assert again is not None and again.code == CHANGED
    assert taken is None
    assert hashlib.sha256(project.read_bytes()).hexdigest() in held


def test_a_launch_change_waits_for_the_running_lease_which_keeps_the_bytes_it_opened(
    tmp_path: Path, site: Path, pids: Any
) -> None:
    """The lease that runs when its manifest changes keeps the process its call's bytes started, and its build
    ends as it would have: the check queues the change and returns at once, the host holds the old launch while the
    lease runs, and the lease's release adopts the change, so the next lease starts the new provider."""
    folder = write_resident_synth(tmp_path)
    host = _host(tmp_path, site)
    try:
        lease, _ = lease_resident(host, pids, "synth")
        old = lease.identity
        launch = host.launch_digests()["synth"]
        held = hold_a_build(lease, folder)
        _bump(tmp_path)
        checked = host.check_inputs()
        queued, kept = host.queued(), host.launch_digests()["synth"]
        (folder / "release" / "held").touch()
        outcome = held.result(WAIT_SECONDS)
        lease.release()
        adopted = not host.queued() and host.launch_digests()["synth"] != launch
        with call_lease(host, "synth") as after:
            assert after.identity is not None, after.failure
            pids.known.append(after.identity.pid)
            new = after.identity
    finally:
        host.close()
    assert checked is None and queued and kept == launch  # queued: the running lease's launch stays held
    assert outcome.coverage == "pass"  # the running build ended on the process its bytes started
    assert adopted  # the release of the last admitted work adopted the change
    assert old is not None and new != old


def test_a_call_held_back_past_the_wait_is_refused_and_the_change_applies_when_the_lease_ends(
    tmp_path: Path, site: Path, pids: Any
) -> None:
    """A call that the barrier holds back longer than ``reload_wait_s`` is refused, saying the change applies when
    the running build ends and never to restart the server, and the change stays queued: the running lease's
    release adopts it, with no other call."""
    folder = write_resident_synth(tmp_path)
    host = _host(tmp_path, site, reload_wait_s=0.5)
    try:
        lease, _ = lease_resident(host, pids, "synth")
        launch = host.launch_digests()["synth"]
        held = hold_a_build(lease, folder)
        _bump(tmp_path)
        assert host.check_inputs() is None
        refused: ProviderFailure | None = None
        try:
            call_lease(host, "synth")  # its opening waits at the barrier, which holds it back past the wait
        except ProviderFailure as failure:
            refused = failure
        (folder / "release" / "held").touch()
        outcome = held.result(WAIT_SECONDS)
        lease.release()
        adopted = host.launch_digests()["synth"]
    finally:
        host.close()
    assert refused is not None and refused.code == CHANGED
    assert "the change applies when the running build ends" in refused.message
    assert "server" not in (refused.message + str(refused.detail)).lower()
    assert outcome.coverage == "pass"
    assert adopted != launch  # the queued change was adopted as the lease ended


def test_a_lease_nested_in_admitted_work_neither_waits_for_a_queued_change_nor_mixes_launches(
    tmp_path: Path, site: Path, pids: Any
) -> None:
    """PR #1771 fix2: work the host admitted, such as a build, takes its leases while a change to how its
    provider starts is queued. Its nested lease is admitted with it, so it never waits at the barrier (no
    deadlock), and it takes the launch the work began under, from the bytes the work opened, though the file on
    disk now holds the change. A call outside the work waits at the barrier, and once the work ends it runs the new
    launch. The wait is an event the barrier sets; no sleep. A concurrency test: run it 10 times on a change to the
    barrier."""
    write_resident_synth(tmp_path)
    host = _host(tmp_path, site)
    report = call_report(host)
    waiting = threading.Event()
    real_pass = host._pass_barrier
    outside: list[Any] = []

    def pass_barrier(*, enter: bool) -> Any:
        if threading.current_thread().name == "outside":
            waiting.set()
        return real_pass(enter=enter)

    try:
        with host.admit():
            with call_lease(host, "synth", report) as first:
                assert first.identity is not None, first.failure
                pids.known.append(first.identity.pid)
                before = _versions(first)
            _bump(tmp_path)
            assert host.check_inputs() is None and host.queued()
            host._pass_barrier = pass_barrier  # type: ignore[method-assign]
            caller = threading.Thread(
                target=lambda: outside.append(call_lease(host, "synth")), name="outside"
            )
            caller.start()
            assert waiting.wait(WAIT_SECONDS)  # the outside call reached the barrier
            with call_lease(
                host, "synth", report
            ) as nested:  # nested: admitted at once, under the old launch
                assert nested.identity is not None, nested.failure
                during = _versions(nested)
            assert not outside  # the outside call is still held back
        caller.join(WAIT_SECONDS)
        (later,) = outside
        with later:
            assert later.identity is not None, later.failure
            pids.known.append(later.identity.pid)
            after = _versions(later)
    finally:
        host.close()
    assert before == ["1.0.0"]
    assert during == ["1.0.0"]  # no launch is mixed into the admitted work
    assert after == ["1.0.1"]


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


def test_a_lease_validated_before_a_launch_change_keeps_its_launch_and_the_next_serves_the_new_one(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1771 review r1 (P1): a call validates manifest 1.0.0 and pauses before its lease registers the provider.
    A check finds 1.0.1 meanwhile. The paused lease is admitted work, so the change is queued, not adopted: the
    lease starts and reports 1.0.0, the launch the host still holds, and a call after its release runs 1.0.1. On
    the old code the reload adopted 1.0.1 at once and the paused lease installed 1.0.0's process for the host that
    held 1.0.1, whose next lease then reported 1.0.0. The pause is an event at the last check before the
    registration; a concurrency test: run it 10 times on a change to the lease."""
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
        assert host.check_inputs() is None  # queued: the paused lease is admitted under 1.0.0
        queued = host.queued()
        resume.set()
        caller.join(WAIT_SECONDS)
        (paused_lease,) = leased
        with paused_lease:
            assert paused_lease.identity is not None, paused_lease.failure
            pids.known.append(paused_lease.identity.pid)
            kept = paused_lease.call("kernel/build", build_params())
            kept.result(WAIT_SECONDS)
        with call_lease(host, "synth") as current:
            assert current.identity is not None, current.failure
            pids.known.append(current.identity.pid)
            built = current.call("kernel/build", build_params())
            built.result(WAIT_SECONDS)
    finally:
        host.close()
    assert queued
    assert [each.version for each in kept.uses] == ["1.0.0"]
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


def test_a_lease_whose_setup_raises_ends_its_admission(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1771 review r3 (follow-up): a standalone lease is admitted at the barrier before it is set up. A setup
    that raises where no refusal was expected ends that admission too, so a launch change found next is adopted at
    once rather than queued behind work that no longer runs. The fix2 code kept the admission, and every later
    caller waited out the barrier."""
    write_resident_synth(tmp_path)
    host = _host(tmp_path, site, reload_wait_s=0.5)

    def broken(*_args: object) -> object:
        raise RuntimeError("an unexpected failure of the lease's setup")

    monkeypatch.setattr(host, "_lease_once", broken)
    try:
        launch = host.launch_digests()["synth"]
        with pytest.raises(RuntimeError):
            host.lease("synth")
        _bump(tmp_path)
        checked = host.check_inputs()
        adopted = host.launch_digests()["synth"]
    finally:
        host.close()
    assert checked is None
    assert adopted != launch  # no admitted work holds the change back


def test_an_edit_that_changes_a_limit_and_a_launch_is_refused_whole_and_queues_no_launch(
    tmp_path: Path, site: Path
) -> None:
    """PR #1784 review r1 (P1), bead bhn-6esof: a limit applies when the server restarts, so a settings edit that
    changes one is refused, naming it, even when a manifest edit beside it changes a launch, which alone would be
    taken live. The launch change isn't queued: the host holds the launch it had until the limit edit is undone, and
    then takes the manifest edit."""
    write_resident_synth(tmp_path)
    host = _host(tmp_path, site)
    settings = tmp_path / "project" / "benchhand.toml"
    try:
        launch = host.launch_digests()["synth"]
        held = settings.read_text() if settings.exists() else ""
        _bump(tmp_path)
        settings.write_text(held + "\n[providers]\nhook_timeout_s = 7\n")
        refused = host.check_inputs()
        refused_queued = host.queued()
        refused_launch = host.launch_digests()["synth"]
        settings.write_text(held)
        taken = host.check_inputs()
        taken_launch = host.launch_digests()["synth"]
    finally:
        host.close()
    assert refused is not None and refused.code == "infra.provider.manifest_changed", refused
    assert "providers.hook_timeout_s" in refused.message, refused.message
    assert "applies when the benchhand server restarts" in refused.message, refused.message
    assert not refused_queued  # nothing of the refused edit waits at the barrier
    assert refused_launch == launch
    assert taken is None
    assert taken_launch != launch


def test_a_refused_save_after_a_queued_launch_change_drops_the_change_so_it_is_never_adopted(
    tmp_path: Path, site: Path, pids: Any
) -> None:
    """PR #1804 review r1 (P2): while a lease runs a build, a valid manifest edit A is queued; then a settings save
    B that changes a limit is refused. B superseded A on disk, so the refusal drops A: nothing is queued, and once the
    build ends and the lease is released the host still holds the launch it had, and keeps the running provider.
    The r0 code left A queued, and the lease's release adopted it, under settings the host had refused."""
    folder = write_resident_synth(tmp_path)
    host = _host(tmp_path, site)
    settings = tmp_path / "project" / "benchhand.toml"
    try:
        lease, _ = lease_resident(host, pids, "synth")
        launch = host.launch_digests()["synth"]
        held = hold_a_build(lease, folder)
        _bump(tmp_path)
        assert host.check_inputs() is None and host.queued()  # A waits for the running build
        kept = settings.read_text() if settings.exists() else ""
        settings.write_text(kept + "\n[providers]\nhook_timeout_s = 7\n")
        refused = host.check_inputs()
        queued = host.queued()
        (folder / "release" / "held").touch()
        held.result(WAIT_SECONDS)
        lease.release()
        after = host.launch_digests()["synth"]
    finally:
        host.close()
    assert refused is not None and "providers.hook_timeout_s" in refused.message, refused
    assert not queued
    assert after == launch  # A was never adopted


def test_a_reload_the_host_closes_under_queues_and_adopts_nothing(tmp_path: Path, site: Path) -> None:
    """PR #1804 review r1 (P2): a valid manifest edit is being loaded when the host closes. Nothing of it is queued
    or adopted after the close: a closed host starts no provider again. The r0 code checked the close only when it
    adopted, so the load queued the change on the closed host."""
    write_resident_synth(tmp_path)
    hosts: list[ProviderHost] = []

    def load_then_close() -> Any:
        loaded = load(tmp_path)
        hosts[0].close()
        return loaded

    host = host_of(tmp_path, site, listed(MANIFEST), "", reload=load_then_close)
    hosts.append(host)
    try:
        launch = host.launch_digests()["synth"]
        with host.admit():  # admitted work, so the change would be queued rather than adopted at once
            _bump(tmp_path)
            host.check_inputs()
            queued = host.queued()
        after = host.launch_digests()["synth"]
    finally:
        host.close()
    assert not queued
    assert after == launch
