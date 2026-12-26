# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The input-file report's locks (FR-066, C4): a provider that builds is built from the lock bytes its own call opened, and a lock that changed, grew or was linked is refused."""

from __future__ import annotations

import builtins
import io
import os
import shutil
from pathlib import Path
from typing import Any

import benchhand_core.providers.builtin as builtin_package
import pytest
from benchhand_core.middleware.containment import (
    InputOutsideRoots,
)
from benchhand_core.middleware.step import ToolReport
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.discovery import Source
from benchhand_core.providers.environments.builder import (
    EnvironmentBuilder,
)
from benchhand_core.providers.inputs import MAX_INPUT_BYTES, OpenedInputs
from job_support import running, wait_until
from repo_support import PACKAGES

from api.host_support import call_report
from api.wheel_support import FakeUv, lock_for, make_wheel, sha

from .support import (
    UV,
    WAIT_SECONDS,
    host_of,
    listed,
    manifest_text,
    named,
    register,
    report_of,
    roots_of,
    selecting,
    spawns,
    write_manifest,
)

# ---------------------------------------------------------------------------- the input-file report (FR-066, C4)

BUILT_PROVIDER = PACKAGES / "benchhand-core" / "tests" / "fixtures" / "built_provider.py"


LOCK_PATH = "locks/requirements.txt"


def locked(lock_text: str) -> str:
    """A ``uv`` environment whose lock is ``locks/requirements.txt`` with the sha256 of ``lock_text``."""
    return f'{UV}\n[environment.lock]\npath = "{LOCK_PATH}"\nsha256 = "{sha(lock_text.encode())}"\n'


def test_input_files_a_provider_that_builds_reports_its_lock_under_package_or_provider_with_its_sha256(
    tmp_path: Path, site: Path
) -> None:
    lock = "synthpkg==1.0 --hash=sha256:" + "a" * 64 + "\n"
    write_manifest(tmp_path / "builtin" / "alpha", "alpha", environment=locked(lock))
    (tmp_path / "builtin" / "alpha" / "locks").mkdir()
    (tmp_path / "builtin" / "alpha" / LOCK_PATH).write_text(lock)
    register(
        site,
        "gamma-dist",
        "gamma = gamma_pkg:main",
        "gamma_pkg",
        manifest_text("gamma", environment=locked(lock)),
    )
    (site / "gamma_pkg" / "locks").mkdir()
    (site / "gamma_pkg" / LOCK_PATH).write_text(lock)
    host = host_of(tmp_path, site, None, input_roots=roots_of(tmp_path, site))
    only_manifests = named(host.input_files())
    both = named(host.input_files(["alpha", "gamma"]))
    assert [row for row in both if row not in only_manifests] == [
        ("package", f"alpha/{LOCK_PATH}", sha(lock.encode())),
        ("provider", f"gamma_pkg/{LOCK_PATH}", sha(lock.encode())),
    ]
    assert not [row for row in only_manifests if row[1].endswith("requirements.txt")]  # no call, no lock read


def built_in_world(tmp_path: Path, site: Path, wheels: Path) -> tuple[str, Path]:
    """A built-in ``uv`` provider ``alpha`` with a real lock over the synthetic wheel; its lock's text and path."""
    lock = lock_for(wheels, "1.0")
    folder = tmp_path / "builtin" / "alpha"
    command = ("python", str(BUILT_PROVIDER), "synthpkg")
    write_manifest(folder, "alpha", environment=locked(lock), command=command)
    (folder / "locks").mkdir()
    (folder / LOCK_PATH).write_text(lock)
    return lock, folder / LOCK_PATH


def call_alpha(host: ProviderHost, tmp_path: Path, inputs: Any, pids: Any = None) -> Any:
    """What ``alpha`` answers to a solve under a lease over ``inputs``, which is released after."""
    (tmp_path / "project" / "out").mkdir(exist_ok=True)
    params = {
        "projectRoot": str(tmp_path / "project"),
        "outDir": str(tmp_path / "project" / "out"),
        "input": {},
    }
    with host.lease("alpha", report=inputs.report, inputs=inputs) as lease:
        if pids is not None and lease.identity is not None:
            pids.known.append(lease.identity.pid)
        return lease.call("solver/solve", params).result(WAIT_SECONDS)


def solve_alpha(host: ProviderHost, tmp_path: Path, inputs: Any) -> Any:
    try:
        return call_alpha(host, tmp_path, inputs)
    finally:
        host.close()


def blocked_opens(monkeypatch: pytest.MonkeyPatch, *paths: Path) -> list[str]:
    """From now on, an ``open`` of any of ``paths`` fails the test, through ``open``, ``io.open`` and ``os.open``.
    Returns the attempts."""
    blocked = {str(path) for path in paths} | {str(path.resolve()) for path in paths}
    attempts: list[str] = []

    def guarded(real: Any) -> Any:
        def wrapper(file: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(file, (str, os.PathLike)) and os.fspath(file) in blocked:
                attempts.append(os.fspath(file))
                raise AssertionError(f"{os.fspath(file)} was opened again")
            return real(file, *args, **kwargs)

        return wrapper

    monkeypatch.setattr(builtins, "open", guarded(builtins.open))
    monkeypatch.setattr(io, "open", guarded(io.open))
    monkeypatch.setattr(os, "open", guarded(os.open))
    return attempts


def test_input_files_the_host_and_the_builder_finish_the_call_from_the_opened_bytes_and_a_copy_of_the_lock(
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock, lock_path = built_in_world(tmp_path, site, wheels)
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = host_of(tmp_path, site, None, builder=builder, input_roots=roots_of(tmp_path, site))
    host.discover()
    report = report_of(tmp_path, site)
    opened = host.open_inputs(report, ["alpha"])
    attempts = blocked_opens(monkeypatch, lock_path, tmp_path / "builtin/alpha/benchhand-provider.toml")
    outcome = solve_alpha(host, tmp_path, opened)
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result["output"]["version"] == "1.0"
    assert attempts == []
    report.freeze()
    assert ("package", f"alpha/{LOCK_PATH}", sha(lock.encode())) in named(report.inputs)
    (sync,) = [each for each in fake_uv.arguments() if each["arguments"][:2] == ["pip", "sync"]]
    copy = sync["arguments"][sync["arguments"].index("--require-hashes") + 1]
    assert copy != str(lock_path)
    assert not Path(copy).is_relative_to(tmp_path / "builtin")
    assert sync["files"][copy] == lock  # the copy held the lock's bytes as the tool opened them
    assert str(lock_path) not in [argument for each in fake_uv.arguments() for argument in each["arguments"]]


def test_input_files_a_listed_providers_hashed_pin_of_benchhand_provider_0_0_0_is_built_as_its_lock_says(
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """Only the built-in sheet-flatmat provider's lock gets checkout wheels in place of its placeholder pins. A
    listed provider that pins a wheel of its own as ``benchhand-provider==0.0.0``, with that wheel's sha256, runs on
    that wheel, from this checkout too: the builder gets the lock as it is, and no checkout wheel is built."""
    make_wheel(wheels, "benchhand_provider", "0.0.0")
    own = sha((wheels / "benchhand_provider-0.0.0-py3-none-any.whl").read_bytes())
    lock = lock_for(wheels, "1.0") + f"benchhand-provider==0.0.0 \\\n    --hash=sha256:{own}\n"
    folder = tmp_path / "user" / "beta"
    command = ("python", str(BUILT_PROVIDER), "benchhand_provider")
    write_manifest(folder, "beta", environment=locked(lock), command=command)
    (folder / "locks").mkdir()
    (folder / LOCK_PATH).write_text(lock)
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = host_of(tmp_path, site, listed("beta/benchhand-provider.toml"), selecting("beta"), builder=builder)
    host.discover()
    report = report_of(tmp_path, site)
    opened = host.open_inputs(report, ["beta"])
    (tmp_path / "project" / "out").mkdir()
    params = {
        "projectRoot": str(tmp_path / "project"),
        "outDir": str(tmp_path / "project" / "out"),
        "input": {},
    }
    try:
        with host.lease("beta", report=report, inputs=opened) as lease:
            outcome = lease.call("solver/solve", params).result(WAIT_SECONDS)
    finally:
        host.close()
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    # The module of the pinned wheel, not the checkout's benchhand_provider.
    assert outcome.result["output"]["version"] == "0.0.0"
    (sync,) = [each for each in fake_uv.arguments() if each["arguments"][:2] == ["pip", "sync"]]
    assert sync["files"][sync["arguments"][-1]] == lock
    assert "build" not in fake_uv.commands()
    assert not (tmp_path / "cache" / "workspace-wheels").exists()


@pytest.mark.parametrize(
    ("name", "source"),
    [
        ("beta", Source.SETTINGS),
        ("solver-calculix", Source.SETTINGS),
        ("solver-calculix", Source.BUILTIN),
        ("topopt-scikit", Source.SETTINGS),
        ("topopt-scikit", Source.BUILTIN),
    ],
    ids=[
        "listed",
        "listed-under-a-checkout-providers-name",
        "built-in-elsewhere-under-a-checkout-providers-name",
        "listed-under-topopts-name",
        "built-in-elsewhere-under-topopts-name",
    ],
)
def test_input_files_a_placeholder_pin_of_a_provider_the_checkout_doesnt_authorise_gets_no_checkout_wheel(  # noqa: PLR0913 - the fixtures and the case
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv, name: str, source: Source
) -> None:
    """Only a built-in provider at the manifest ``CHECKOUT_PROVIDERS`` names for it in this checkout gets checkout
    wheels in place of its placeholder pins. A listed provider, or a built-in one under another root, that pins
    ``benchhand-provider`` at the empty file's sha256 gets the lock as it is, even under the name of a provider that
    the checkout does authorise: no checkout wheel is built, and its own pin fails the build."""
    lock = lock_for(wheels, "1.0") + f"benchhand-provider==0.0.0 --hash=sha256:{sha(b'')}\n"
    folder = tmp_path / ("builtin" if source is Source.BUILTIN else "user") / name
    command = ("python", str(BUILT_PROVIDER), "benchhand_provider")
    write_manifest(folder, name, environment=locked(lock), command=command)
    (folder / "locks").mkdir()
    (folder / LOCK_PATH).write_text(lock)
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    user = selecting(name) if source is Source.BUILTIN else listed(f"{name}/benchhand-provider.toml")
    host = host_of(tmp_path, site, user, builder=builder)
    discovered = host.discover()
    assert [(each.name, each.source) for each in discovered.providers] == [(name, source)]
    report = report_of(tmp_path, site)
    opened = host.open_inputs(report, [name])
    (tmp_path / "project" / "out").mkdir()
    params = {
        "projectRoot": str(tmp_path / "project"),
        "outDir": str(tmp_path / "project" / "out"),
        "input": {},
    }
    try:
        with host.lease(name, report=report, inputs=opened) as lease:
            outcome = lease.call("solver/solve", params).result(WAIT_SECONDS)
    finally:
        host.close()
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.environment_failed", outcome.failure
    (sync,) = [each for each in fake_uv.arguments() if each["arguments"][:2] == ["pip", "sync"]]
    assert sync["files"][sync["arguments"][-1]] == lock
    assert "build" not in fake_uv.commands()
    assert not (tmp_path / "cache" / "workspace-wheels").exists()


def test_input_files_lock_bytes_that_no_longer_match_the_sha256_fail_the_build_before_uv_and_initialize(
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock, lock_path = built_in_world(tmp_path, site, wheels)
    host = host_of(
        tmp_path,
        site,
        None,
        builder=EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache"),
        input_roots=roots_of(tmp_path, site),
    )
    host.discover()
    lock_path.write_text(
        lock + "# edited after discovery\n"
    )  # the lock's bytes change; its manifest's sha256 doesn't
    report = report_of(tmp_path, site)
    opened = host.open_inputs(report, ["alpha"])
    spawned = spawns(monkeypatch)  # an initialize needs a spawn
    outcome = solve_alpha(host, tmp_path, opened)
    assert outcome.failure is not None
    assert (outcome.failure.code, outcome.failure.message) == (
        "infra.provider.environment_failed",
        "the lock of the manifest alpha doesn't hash to its sha256, so nothing is built",
    )
    assert fake_uv.commands() == []
    assert spawned == []
    report.freeze()
    assert ("package", f"alpha/{LOCK_PATH}", sha((lock + "# edited after discovery\n").encode())) in named(
        report.inputs
    )  # the stamp names the bytes the build refused


def test_input_files_a_uv_provider_with_a_lock_that_no_tool_opened_is_not_built(
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    built_in_world(tmp_path, site, wheels)
    host = host_of(
        tmp_path,
        site,
        None,
        builder=EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache"),
        input_roots=roots_of(tmp_path, site),
    )
    spawned = spawns(monkeypatch)
    without_the_lock = host.open_inputs(report_of(tmp_path, site))  # the settings and manifests, no lock
    outcome = solve_alpha(host, tmp_path, without_the_lock)
    assert outcome.failure is not None
    assert outcome.failure.message == (
        "the lock of alpha wasn't opened through the step interface for this call, so it isn't started"
    )
    assert fake_uv.commands() == []
    assert spawned == []


# ------------------------------------------------------------------------- the lease's input check and the lock


def as_on_disk(host: ProviderHost, name: str) -> OpenedInputs:
    """Inputs that hold the bytes each of the files of a call on ``name`` holds on disk now, as if opened."""
    files = host.input_files([name])
    return OpenedInputs({file.real: file.real.read_bytes() for file in files}, files, call_report(host))


UV_PROGRAM = ("python", str(BUILT_PROVIDER), "synthpkg")


@pytest.mark.parametrize("edit", ["manifest", "select"])
def test_an_unlocked_uv_provider_whose_manifest_or_selection_changed_after_discovery_is_not_built_or_started(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch, edit: str
) -> None:
    manifest = write_manifest(tmp_path / "builtin" / "alpha", "alpha", environment=UV, command=UV_PROGRAM)
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = host_of(tmp_path, site, None, selecting("alpha"), builder=builder)
    host.discover()
    if edit == "manifest":
        manifest.write_text(manifest.read_text().replace('version = "1.0.0"', 'version = "1.0.1"'))
    else:
        (tmp_path / "project" / "benchhand.toml").write_text(selecting("alpha", "beta"))
    spawned = spawns(monkeypatch)
    try:
        with pytest.raises(ProviderFailure) as refused:
            host.open_inputs(report_of(tmp_path, site), ["alpha"])
        bare = host.lease("alpha")  # no input opened: refused, fail closed
        edited = as_on_disk(host, "alpha")
        stale = host.lease("alpha", report=edited.report, inputs=edited)  # the edited bytes
        outcome = stale.call("solver/solve", {}).result(WAIT_SECONDS)
    finally:
        host.close()
    assert refused.value.code == "infra.provider.manifest_changed"
    assert bare.failure is not None
    assert (bare.failure.code, bare.failure.message) == (
        "infra.provider.inputs_unopened",
        "the call opened no settings or manifest file of alpha through the step interface, so it isn't started",
    )
    assert stale.failure is not None
    assert stale.failure.code == "infra.provider.manifest_changed"
    subject = "the manifest of alpha" if edit == "manifest" else "a benchhand.toml"
    assert stale.failure.message.startswith(f"{subject} changed since discovery read it")
    assert outcome.coverage == "unknown"
    assert fake_uv.commands() == []  # nothing built
    assert spawned == []  # nothing started


def test_a_lease_over_the_snapshot_an_earlier_call_opened_is_refused_before_uv_or_a_spawn(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = write_manifest(tmp_path / "builtin" / "alpha", "alpha", environment=UV, command=UV_PROGRAM)
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = host_of(tmp_path, site, None, selecting("alpha"), builder=builder)
    first = report_of(tmp_path, site)
    snapshot = host.open_inputs(first, ["alpha"])  # the first call opens its files and reports them
    manifest.write_text(manifest.read_text() + "# edited between the calls\n")
    second = report_of(tmp_path, site)  # the second call opens and reports nothing
    spawned = spawns(monkeypatch)
    try:
        lease = host.lease("alpha", report=second, inputs=snapshot)
        outcome = lease.call("solver/solve", {}).result(WAIT_SECONDS)
    finally:
        host.close()
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == (
        "infra.provider.inputs_unopened",
        "the files of alpha weren't opened through the step interface by this call, so it isn't started",
    )
    assert outcome.coverage == "unknown"
    assert fake_uv.commands() == []  # nothing built
    assert spawned == []  # nothing started
    second.freeze()
    assert second.inputs == []  # the second call reported no input, and started nothing from the first's


def test_the_shipped_built_in_names_are_the_folders_of_the_package_that_hold_a_manifest() -> None:
    package = Path(builtin_package.__file__).parent
    held = sorted(
        folder.name for folder in package.iterdir() if (folder / "benchhand-provider.toml").is_file()
    )
    assert held == sorted(builtin_package.SHIPPED)


def test_a_settings_file_removed_after_discovery_refuses_the_next_call_before_uv_or_a_spawn(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_manifest(tmp_path / "builtin" / "alpha", "alpha", environment=UV, command=UV_PROGRAM)
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = host_of(tmp_path, site, None, selecting("alpha"), builder=builder)
    (tmp_path / "project" / "benchhand.toml").unlink()  # a file discovery read is gone
    spawned = spawns(monkeypatch)
    try:
        with pytest.raises(ProviderFailure) as refused:
            host.open_inputs(report_of(tmp_path, site), ["alpha"])
    finally:
        host.close()
    assert (refused.value.code, refused.value.message) == (
        "infra.provider.manifest_changed",
        "a benchhand.toml is gone or unreadable since discovery read it, so the call is refused; "
        "restart to pick up the change",
    )
    assert fake_uv.commands() == []
    assert spawned == []


def test_a_lease_over_inputs_that_miss_the_providers_manifest_is_refused(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_manifest(tmp_path / "builtin" / "alpha", "alpha", environment=UV, command=UV_PROGRAM)
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = host_of(tmp_path, site, selecting("alpha"), builder=builder)
    settings_only = tuple(file for file in host.input_files() if file.kind == "settings")
    assert len(settings_only) == 1
    spawned = spawns(monkeypatch)
    report = report_of(tmp_path, site)
    inputs = OpenedInputs(
        {file.real: file.real.read_bytes() for file in settings_only}, settings_only, report
    )
    lease = host.lease("alpha", report=report, inputs=inputs)
    host.close()
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == (
        "infra.provider.inputs_unopened",
        "the manifest of alpha wasn't opened through the step interface for this call, so alpha isn't started",
    )
    assert fake_uv.commands() == []
    assert spawned == []


def test_a_lock_over_the_cap_whose_prefix_matches_its_sha256_is_refused_before_uv_and_spawns_nothing(
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = lock_for(wheels, "1.0")
    prefix = (
        lock + "#" * (MAX_INPUT_BYTES + 1 - len(lock) - 1) + "\n"
    )  # a lock and a comment: the cap and one
    assert len(prefix.encode()) == MAX_INPUT_BYTES + 1
    folder = tmp_path / "builtin" / "alpha"
    write_manifest(folder, "alpha", environment=locked(prefix), command=UV_PROGRAM)  # pins the prefix
    (folder / "locks").mkdir()
    (folder / LOCK_PATH).write_text(prefix + "# more of the file, past the cap\n")
    host = host_of(tmp_path, site, None, builder=EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache"))
    spawned = spawns(monkeypatch)
    with pytest.raises(ProviderFailure) as refused:
        host.open_inputs(report_of(tmp_path, site), ["alpha"])
    over = (
        "infra.provider.environment_failed",
        f"the lock of alpha is over {MAX_INPUT_BYTES} bytes, so nothing is built",
    )
    assert (refused.value.code, refused.value.message) == over
    outcome = solve_alpha(host, tmp_path, as_on_disk(host, "alpha"))  # a start given the whole file anyway
    assert outcome.failure is not None
    assert (outcome.failure.code, outcome.failure.message) == over
    assert fake_uv.commands() == []  # no uv command
    assert spawned == []


def test_a_lock_linked_into_the_project_root_is_refused_unread_and_nothing_is_built(
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    lock = lock_for(wheels, "1.0")
    folder = tmp_path / "builtin" / "alpha"
    write_manifest(folder, "alpha", environment=locked(lock), command=UV_PROGRAM)
    (folder / "locks").mkdir()
    (tmp_path / "project" / "requirements.txt").write_text(lock)  # an allowed root, but not alpha's package
    (folder / LOCK_PATH).symlink_to(tmp_path / "project" / "requirements.txt")
    host = host_of(tmp_path, site, None, builder=EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache"))
    spawned = spawns(monkeypatch)
    report = report_of(tmp_path, site)
    with pytest.raises(ProviderFailure) as refused:
        host.open_inputs(report, ["alpha"])
    assert (refused.value.code, refused.value.message) == (
        "infra.provider.environment_failed",
        "the lock of alpha resolves outside its provider's package, so it isn't read and nothing is built",
    )
    report.freeze()
    assert [row for row in named(report.inputs) if row[1] == "requirements.txt"] == []  # never opened
    assert [row for row in named(host.input_files(["alpha"])) if row[1] == "requirements.txt"] == []
    outcome = solve_alpha(host, tmp_path, host.open_inputs(report_of(tmp_path, site)))
    assert outcome.failure is not None
    assert outcome.failure.message == (
        "the lock of alpha wasn't opened through the step interface for this call, so it isn't started"
    )
    assert fake_uv.commands() == []
    assert spawned == []


def test_a_retry_after_the_lock_was_corrected_starts_from_the_bytes_its_own_call_opened(
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv, pids: Any
) -> None:
    lock, lock_path = built_in_world(tmp_path, site, wheels)
    lock_path.write_text(lock + "# a wrong edit\n")
    host = host_of(tmp_path, site, None, builder=EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache"))
    try:
        first = call_alpha(host, tmp_path, host.open_inputs(report_of(tmp_path, site), ["alpha"]), pids)
        lock_path.write_text(lock)  # corrected
        report = report_of(tmp_path, site)
        again = call_alpha(host, tmp_path, host.open_inputs(report, ["alpha"]), pids)
    finally:
        host.close()
    assert first.failure is not None
    assert (
        first.failure.message
        == "the lock of the manifest alpha doesn't hash to its sha256, so nothing is built"
    )
    assert again.coverage == "pass", again.reason
    assert again.result["output"]["version"] == "1.0"
    report.freeze()
    assert ("package", f"alpha/{LOCK_PATH}", sha(lock.encode())) in named(report.inputs)


def test_a_cold_rebuild_after_an_idle_shutdown_reads_the_lock_its_own_call_opened_and_reports_it(
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv, pids: Any
) -> None:
    lock, _ = built_in_world(tmp_path, site, wheels)  # alpha isn't resident: it stops once idle
    host = host_of(tmp_path, site, None, builder=EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache"))
    lock_entry = ("package", f"alpha/{LOCK_PATH}", sha(lock.encode()))
    try:
        first = call_alpha(host, tmp_path, host.open_inputs(report_of(tmp_path, site), ["alpha"]), pids)
        assert first.coverage == "pass", first.reason
        assert wait_until(
            lambda: all(not running(pid) for pid in pids.known), WAIT_SECONDS
        )  # the idle shutdown
        shutil.rmtree(tmp_path / "cache")  # its environment is gone: the next start builds it again
        syncs = fake_uv.commands().count("pip sync")
        without_the_lock = host.open_inputs(report_of(tmp_path, site))
        stale = call_alpha(host, tmp_path, without_the_lock, pids)  # never the first call's lock bytes
        report = report_of(tmp_path, site)
        opened = host.open_inputs(report, ["alpha"])
        again = call_alpha(host, tmp_path, opened, pids)
    finally:
        host.close()
    assert stale.failure is not None
    assert stale.failure.message == (
        "the lock of alpha wasn't opened through the step interface for this call, so it isn't started"
    )
    assert again.coverage == "pass", again.reason
    assert fake_uv.commands().count("pip sync") == syncs + 1  # built again, from this call's bytes
    report.freeze()
    assert lock_entry in named(report.inputs)  # the call that rebuilt reports the lock it read


# --- grp9 r2 P1: the input check refuses an entry point's manifest link switched since discovery ----------------


def test_check_inputs_refuses_an_entry_point_manifest_link_switched_after_discovery(
    tmp_path: Path, site: Path
) -> None:
    register(site, "omega-dist", "omega = omega_pkg:main", "omega_pkg", None)
    package = site / "omega_pkg"
    package.mkdir()
    (package / "one.toml").write_text(manifest_text("omega"))
    (package / "benchhand-provider.toml").symlink_to("one.toml")
    host = host_of(tmp_path, site)
    assert [(each.name, each.source) for each in host.discover().providers] == [("omega", Source.ENTRY_POINT)]
    (package / "two.toml").write_text(manifest_text("omega", environment=UV))
    (package / "staged").symlink_to("two.toml")
    (package / "staged").replace(package / "benchhand-provider.toml")  # one.toml stays as discovery read it
    failure = host.check_inputs()
    host.close()
    assert failure is not None
    assert failure.code == "infra.provider.manifest_changed"
    assert failure.message == (
        "the provider manifest entry point omega of omega-dist leads to another file than the one discovery "
        "read, so the call is refused; restart to pick up the change"
    )


# ----------------------------------------------- a shared lock, one resolution for containment and open, a moved link


def shared_lock_world(tmp_path: Path, site: Path, wheels: Path, **options: Any) -> tuple[str, ProviderHost]:
    """Two ``uv`` providers that pin one lock: ``outer`` names the lock of the package ``inner`` nested in its folder."""
    lock = lock_for(wheels, "1.0")
    outer = tmp_path / "user" / "outer"
    inner = outer / "inner"
    (inner / "locks").mkdir(parents=True)
    (inner / LOCK_PATH).write_text(lock)
    pin = f'{UV}\n[environment.lock]\npath = "{{path}}"\nsha256 = "{sha(lock.encode())}"\n'
    write_manifest(outer, "outer", environment=pin.format(path=f"inner/{LOCK_PATH}"), command=UV_PROGRAM)
    write_manifest(inner, "inner", environment=pin.format(path=LOCK_PATH), command=UV_PROGRAM)
    listing = listed("outer/benchhand-provider.toml", "outer/inner/benchhand-provider.toml")
    return lock, host_of(tmp_path, site, listing, **options)


def test_two_providers_pinning_one_lock_both_keep_it_and_the_file_is_read_once(
    tmp_path: Path, site: Path, wheels: Path
) -> None:
    lock, host = shared_lock_world(tmp_path, site, wheels)
    report = report_of(tmp_path, site)
    opened = host.open_inputs(report, ["outer", "inner"])
    report.freeze()
    entry = ("user-config", f"outer/inner/{LOCK_PATH}", sha(lock.encode()))
    assert named(report.inputs).count(entry) == 1  # deduplicated: read once
    assert [(file.owner, file.kind) for file in opened.files if file.kind == "lock"] == [
        ("outer", "lock"),
        ("inner", "lock"),
    ]
    for name in ("outer", "inner"):
        found = opened.lock_of(name)
        assert found is not None
        assert found[1] == lock.encode()


def test_two_providers_pinning_one_lock_both_start(
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    _, host = shared_lock_world(tmp_path, site, wheels, builder=builder)
    (tmp_path / "project" / "out").mkdir(exist_ok=True)
    params = {
        "projectRoot": str(tmp_path / "project"),
        "outDir": str(tmp_path / "project" / "out"),
        "input": {},
    }
    try:
        opened = host.open_inputs(report_of(tmp_path, site), ["outer", "inner"])
        outcomes = []
        for name in ("outer", "inner"):
            with host.lease(name, report=opened.report, inputs=opened) as lease:
                outcomes.append(
                    (name, lease.failure, lease.call("solver/solve", params).result(WAIT_SECONDS))
                )
    finally:
        host.close()
    assert [(name, failure) for name, failure, _ in outcomes] == [("outer", None), ("inner", None)]
    assert [outcome.coverage for _, _, outcome in outcomes] == ["pass", "pass"]


def test_a_nested_owner_whose_lock_is_outside_its_package_gets_its_own_refusal_after_a_valid_outer_owner(
    tmp_path: Path, site: Path, wheels: Path
) -> None:
    lock = lock_for(wheels, "1.0")
    outer = tmp_path / "user" / "outer"
    inner = outer / "inner"
    (outer / "locks").mkdir(parents=True)
    inner.mkdir()
    (outer / LOCK_PATH).write_text(lock)
    (inner / "locks").mkdir()
    (inner / LOCK_PATH).symlink_to(outer / LOCK_PATH)  # the same file, outside inner's package
    pin = f'{UV}\n[environment.lock]\npath = "{LOCK_PATH}"\nsha256 = "{sha(lock.encode())}"\n'
    write_manifest(outer, "outer", environment=pin, command=UV_PROGRAM)  # valid, and visited first
    write_manifest(inner, "inner", environment=pin, command=UV_PROGRAM)
    host = host_of(
        tmp_path, site, listed("outer/benchhand-provider.toml", "outer/inner/benchhand-provider.toml")
    )
    with pytest.raises(ProviderFailure) as refused:
        host.open_inputs(report_of(tmp_path, site), ["outer", "inner"])
    assert (refused.value.code, refused.value.message) == (
        "infra.provider.environment_failed",
        "the lock of inner resolves outside its provider's package, so it isn't read and nothing is built",
    )


class SwappingReport:
    """A call's report that runs ``swap`` just before it opens a file: the folder of the lock changes after the host
    chose and checked the path, as an ordinary concurrent edit would."""

    def __init__(self, report: ToolReport, swap: Any) -> None:
        self.report = report
        self.swap = swap

    def open_input(self, path: Any, **options: Any) -> Any:
        self.swap()
        return self.report.open_input(path, **options)


def test_a_lock_folder_linked_out_of_the_package_between_the_check_and_the_open_is_refused_by_the_opener(
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    lock, lock_path = built_in_world(tmp_path, site, wheels)
    host = host_of(tmp_path, site, None, builder=EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache"))
    outside = (
        tmp_path / "project" / "locks"
    )  # an allowed root, but not alpha's package, holding the same bytes
    outside.mkdir()
    (outside / "requirements.txt").write_text(lock)

    def swap() -> None:
        if not lock_path.parent.is_symlink():  # the host resolved a folder; the opener now finds a link out
            shutil.rmtree(lock_path.parent)
            lock_path.parent.symlink_to(outside)

    report = report_of(tmp_path, site)
    try:
        with pytest.raises(InputOutsideRoots):
            host.open_inputs(SwappingReport(report, swap), ["alpha"])  # type: ignore[arg-type]
    finally:
        host.close()
    report.freeze()
    assert [row for row in named(report.inputs) if row[1].endswith("requirements.txt")] == []
    assert [finding.code for finding in report.refusals] == ["chain.provenance.input_outside_roots"]


def test_a_nested_package_moved_and_linked_back_between_the_check_and_the_open_refuses_the_outer_owner(
    tmp_path: Path, site: Path, wheels: Path
) -> None:
    # The host checks that the shared lock lies in both packages; then inner moves to a sibling of outer and leaves a
    # link behind. The lock now resolves outside outer's package, which the opener must refuse (data-model.md).
    _, host = shared_lock_world(tmp_path, site, wheels)
    inner = tmp_path / "user" / "outer" / "inner"
    sibling = tmp_path / "user" / "sibling"

    def swap() -> None:
        if not inner.is_symlink():
            inner.rename(sibling)
            inner.symlink_to(sibling)

    report = report_of(tmp_path, site)
    try:
        with pytest.raises(InputOutsideRoots) as refused:
            host.open_inputs(SwappingReport(report, swap), ["outer", "inner"])  # type: ignore[arg-type]
    finally:
        host.close()
    report.freeze()
    assert inner.is_symlink()  # the swap ran before the open
    assert str(refused.value) == "A reported input resolves outside the folder it must stay in."
    assert [row for row in named(report.inputs) if row[1].endswith(LOCK_PATH)] == []
    assert [finding.code for finding in report.refusals] == ["chain.provenance.input_outside_roots"]


def test_a_settings_symlink_retargeted_after_discovery_is_refused_as_manifest_changed(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_manifest(tmp_path / "builtin" / "alpha", "alpha", environment=UV, command=UV_PROGRAM)
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    (project / "first.toml").write_text(selecting("alpha"))
    (project / "second.toml").write_text(selecting("alpha"))  # the same bytes: only the target differs
    (project / "benchhand.toml").symlink_to("first.toml")
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = host_of(tmp_path, site, None, builder=builder)
    opened = host.open_inputs(report_of(tmp_path, site), ["alpha"])  # the call opens its files
    (project / "benchhand.toml").unlink()
    (project / "benchhand.toml").symlink_to("second.toml")
    spawned = spawns(monkeypatch)
    try:
        with pytest.raises(ProviderFailure) as refused:
            host.open_inputs(report_of(tmp_path, site), ["alpha"])
        lease = host.lease("alpha", inputs=opened)
    finally:
        host.close()
    changed = (
        "infra.provider.manifest_changed",
        "a benchhand.toml leads to another file than the one discovery read, so the call is refused; "
        "restart to pick up the change",
    )
    assert (refused.value.code, refused.value.message) == changed
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == changed
    assert fake_uv.commands() == []
    assert spawned == []
