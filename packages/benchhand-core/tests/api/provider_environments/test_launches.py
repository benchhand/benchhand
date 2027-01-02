# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider kinds on the host: FreeCAD, uv and system providers start in their environments."""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.provider.manifest_schema import PinnedFile
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.freecad.host import Host as FreeCADHost
from benchhand_core.providers import (
    HookOutcome,
    InputRoots,
    ProviderFailure,
    ProviderHost,
    ProviderLease,
    calls,
)
from benchhand_core.providers.environments.builder import (
    EnvironmentBuilder,
    ResolvedBuild,
)
from benchhand_core.providers.environments.freecad import FreeCADInterpreter, FreeCADNotFound
from benchhand_core.providers.environments.store import (
    environments_folder,
)
from benchhand_core.providers.manifests import MANIFEST_FILE
from job_support import wait_until

from ..host_support import call_lease
from ..provider_discovery.support import AbsentFreeCAD
from ..wheel_support import FakeUv
from .support import (
    BUILT_PROVIDER,
    ENVIRONMENT_FAILED,
    UPSTREAM,
    WAIT_SECONDS,
    PinnedServer,
    assert_no_build_process,
    builder_in,
    codes,
    leftovers,
    partial_folders,
    solve,
)


class FoundFreeCAD:
    """A test locator that finds the interpreter it was given, as a ``supported`` selection: a selection with no
    status fails closed, and every verdict of it is UNKNOWN (FR-052)."""

    def __init__(self, interpreter: Path, place: str | None = None) -> None:
        self.interpreter = interpreter
        self.place = place

    def find(self) -> FreeCADInterpreter | FreeCADNotFound:
        return FreeCADInterpreter(self.interpreter, status="supported", place=self.place)


def kind_host(  # noqa: PLR0913 - one provider's manifest and the host's two optional inputs, named
    tmp_path: Path,
    kind: str,
    command: list[str],
    *,
    files: tuple[PinnedFile, ...] = (),
    freecad: Any = None,
    builder: EnvironmentBuilder | None = None,
    environment: tuple[str, ...] = (),
    cli_limits: dict[str, int] | None = None,
) -> ProviderHost:
    """A host over one listed provider named ``kindly`` of kind ``kind``, with the command and pinned files given,
    and the ``environment`` lines that follow its kind."""
    user, project = tmp_path / "user", tmp_path / "project"
    (user / "kindly").mkdir(parents=True)
    project.mkdir()
    lines = ['name = "kindly"', 'version = "1.0.0"', 'kinds = ["solver"]', f"command = {json.dumps(command)}"]
    lines += ["", "[protocol]", "min = 1", "max = 1", "", "[[hooks]]", 'kind = "solver"', 'id = "solve"', ""]
    lines += ["[environment]", f'kind = "{kind}"', *environment, ""]
    for pinned in files:
        lines += ["[[environment.files]]", f'name = "{pinned.name}"', f'url = "{pinned.url}"']
        lines += [f'sha256 = "{pinned.sha256}"', ""]
    lines += ["[needs]", "freecad = false", "chromium = false", "network = false", ""]
    (user / "kindly" / MANIFEST_FILE).write_text("\n".join(lines))
    (user / "benchhand.toml").write_text('[providers]\nmanifests = ["kindly/benchhand-provider.toml"]\n')
    paths = ConfigPaths(
        user_file=user / "benchhand.toml", project_file=project / "benchhand.toml", home=tmp_path
    )
    (tmp_path / "builtin").mkdir()
    return ProviderHost(
        load_config(paths),
        project_root=project,
        builtin_root=tmp_path / "builtin",
        roots=[],
        freecad=freecad,
        builder=builder,
        input_roots=InputRoots(project=project, user_config=user, package=(tmp_path / "builtin",)),
        cli_limits=cli_limits,
    )


def solved_by(host: ProviderHost, tmp_path: Path) -> HookOutcome:
    """What the host's one provider ``kindly`` answers to a solve, with the host closed afterwards."""
    try:
        return solve(call_lease(host, "kindly"), tmp_path / "project")
    finally:
        host.close()


BUILT_COMMAND = ["python", str(BUILT_PROVIDER), "json"]
"""A provider that needs nothing built: it imports the standard library's ``json`` and reports its environment."""


FREECAD_COMMAND = ["/nonexistent/benchhand-test/freecadcmd", str(BUILT_PROVIDER), "json"]
"""A ``freecad`` manifest's command whose first word runs nothing: the provider answers only when the locator's
interpreter replaced it."""


def pinned_freecad_host(
    tmp_path: Path,
    files_server: PinnedServer,
    command: list[str],
    *,
    builder: EnvironmentBuilder | None = None,
    freecad: FoundFreeCAD | None = None,
) -> ProviderHost:
    """A `freecad` provider that lists the pinned file `ccx.bin`, under a locator that finds this interpreter."""
    return kind_host(
        tmp_path,
        "freecad",
        command,
        files=(files_server.pin("ccx.bin", UPSTREAM),),
        freecad=freecad or FoundFreeCAD(Path(sys.executable)),
        builder=builder,
    )


def refused_outside_root(host: ProviderHost, tmp_path: Path) -> ProviderFailure:
    """The failure of a solve after the provider's location changed to leave its root: refused at the launch check."""
    (provider,) = host.discover().providers
    moved = dataclasses.replace(provider, location="kindly/../../outside/benchhand-provider.toml")
    held = host.snapshot()  # the location changed since
    host._snapshot = dataclasses.replace(
        held, discovery=dataclasses.replace(held.discovery, providers=(moved,))
    )
    outcome = solved_by(host, tmp_path)
    assert outcome.failure is not None
    assert codes(outcome.failure) == ("outside-root", "infra.provider.outside_root")
    return outcome.failure


def assert_closed_by_host(lease: ProviderLease) -> None:
    """The lease's provider was never started: the host closed it."""
    assert lease.failure is not None
    assert codes(lease.failure) == ("provider-exited", "infra.provider.exited")
    assert lease.failure.message == "the host closed the provider kindly"


@pytest.mark.usefixtures("process_allowed")
def test_freecad_provider_starts_under_the_located_interpreter_with_freecadcmd_set(tmp_path: Path) -> None:
    host = kind_host(tmp_path, "freecad", FREECAD_COMMAND, freecad=FoundFreeCAD(Path(sys.executable)))
    outcome = solved_by(host, tmp_path)
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    assert outcome.result["output"]["freecadcmd"] == sys.executable
    assert Path(outcome.result["output"]["prefix"]).resolve() == Path(sys.prefix).resolve()
    assert outcome.result["output"]["files"] is None  # no pinned file, so no files folder and no build
    assert not (tmp_path / "cache").exists()


@pytest.mark.usefixtures("process_allowed")
def test_freecad_provider_is_handed_the_selections_place_and_status_for_the_probe(tmp_path: Path) -> None:
    """Spec 015, FR-057: the probe reports the place and the listed status the host's lookup gave, with no second
    lookup, so the host hands both over beside ``FREECADCMD``. A selection with no place hands over none."""
    placed = kind_host(
        tmp_path / "a", "freecad", FREECAD_COMMAND, freecad=FoundFreeCAD(Path(sys.executable), "managed")
    )
    unplaced = kind_host(
        tmp_path / "b", "freecad", FREECAD_COMMAND, freecad=FoundFreeCAD(Path(sys.executable))
    )
    given = solved_by(placed, tmp_path / "a").result
    withheld = solved_by(unplaced, tmp_path / "b").result

    assert given is not None and withheld is not None
    assert (given["output"]["freecad_place"], given["output"]["freecad_status"]) == ("managed", "supported")
    assert (withheld["output"]["freecad_place"], withheld["output"]["freecad_status"]) == (None, "supported")


@pytest.mark.usefixtures("process_allowed")
def test_freecad_provider_with_a_pinned_file_that_matches_its_sha256_sees_the_file_and_the_key(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    builder = builder_in(tmp_path)
    host = pinned_freecad_host(tmp_path, files_server, FREECAD_COMMAND, builder=builder)
    root = tmp_path / "project"
    (root / "out").mkdir()
    try:
        params = {"projectRoot": str(root), "outDir": str(root / "out"), "input": {}}
        pending = call_lease(host, "kindly").call("solver/solve", params)
        outcome = pending.result(WAIT_SECONDS)
    finally:
        host.close()
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    (folder,) = [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"]
    assert outcome.result["output"]["files"] == str(folder / "files")
    assert outcome.result["output"]["env_key"] == folder.name
    # the call's use names the key of the environment the host launched it in, as reuse binds print files to it
    assert [(use.name, use.environment_key) for use in pending.uses] == [("kindly", folder.name)]
    assert outcome.result["output"]["freecadcmd"] == sys.executable
    assert (folder / "files" / "ccx.bin").read_bytes() == UPSTREAM
    assert files_server.requests == ["/ccx.bin"]


def test_freecad_provider_whose_pinned_file_does_not_match_its_sha256_is_refused_before_launch(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", b"upstream, tampered with")
    builder = builder_in(tmp_path)
    host = pinned_freecad_host(tmp_path, files_server, BUILT_COMMAND, builder=builder)
    outcome = solved_by(host, tmp_path)  # the guard of no_build fails the test if a process starts
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert codes(outcome.failure) == ENVIRONMENT_FAILED
    assert outcome.failure.message == "the file ccx.bin doesn't hash to its pinned sha256"
    assert files_server.requests == ["/ccx.bin"]
    assert leftovers(builder, "ccx.bin") == []
    assert [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"] == []


def test_freecad_provider_that_lists_pinned_files_on_a_host_with_no_builder_is_refused_before_launch(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    host = pinned_freecad_host(tmp_path, files_server, BUILT_COMMAND)
    outcome = solved_by(host, tmp_path)
    assert outcome.failure is not None
    assert codes(outcome.failure) == ENVIRONMENT_FAILED
    assert outcome.failure.message == (
        "kindly lists pinned files and this host has no environment builder, so it isn't started"
    )
    assert files_server.requests == []


def test_freecad_provider_under_the_default_locator_on_a_machine_without_freecad_gives_unknown_hooks_with_the_lookups_reason(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (tmp_path / "bin").mkdir()
    bare = FreeCADHost(
        system="linux",
        machine="x86_64",
        home=home,
        environ={"PATH": str(tmp_path / "bin"), "HOME": str(home)},
        data_dir=home / ".local" / "share" / "benchhand",
    )
    monkeypatch.setattr(FreeCADHost, "current", classmethod(lambda cls: bare))
    host = kind_host(tmp_path, "freecad", BUILT_COMMAND, files=(files_server.pin("ccx.bin", UPSTREAM),))
    outcome = solved_by(host, tmp_path)  # the guard of no_build fails the test if a process starts
    assert outcome.coverage == "unknown"
    failure = outcome.failure
    assert failure is not None
    assert (failure.diagnostic, failure.code, failure.infrastructure) == (
        "external-missing",
        "provider.external_missing",
        False,
    )
    assert failure.message == (
        "No FreeCAD was found: FREECADCMD is not set, and neither benchhand's managed install, PATH nor "
        "the usual install places have one."
    )
    assert failure.fix == "run `benchhand setup` to install FreeCAD, or set FREECADCMD to a supported FreeCAD"
    assert outcome.reason == failure.message
    assert files_server.requests == []  # nothing is downloaded for a provider that can't run


def test_freecad_provider_whose_cache_folder_is_a_regular_file_gives_environment_failed_naming_the_manifest(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    builder = builder_in(tmp_path)
    builder.cache.write_text("not a folder")
    host = pinned_freecad_host(tmp_path, files_server, FREECAD_COMMAND, builder=builder)
    outcome = solved_by(host, tmp_path)  # the guard of no_build fails the test if a process starts
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert codes(outcome.failure) == ENVIRONMENT_FAILED
    assert outcome.failure.message.startswith(
        "the environment of the manifest kindly can't be built, so it isn't started: "
    )
    assert files_server.requests == []
    assert builder.cache.read_text() == "not a folder"


def test_freecad_provider_the_launch_check_refuses_looks_for_no_freecad_and_downloads_nothing(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    looked: list[str] = []

    class RecordingFreeCAD(FoundFreeCAD):
        def find(self) -> FreeCADInterpreter | FreeCADNotFound:
            looked.append("find")
            return super().find()

    builder = builder_in(tmp_path)
    host = pinned_freecad_host(
        tmp_path,
        files_server,
        FREECAD_COMMAND,
        builder=builder,
        freecad=RecordingFreeCAD(Path(sys.executable)),
    )
    failure = refused_outside_root(host, tmp_path)  # the guard of no_build fails the test if a process starts
    assert (
        failure.message == "the manifest of kindly leaves its root through .., so the provider isn't started"
    )
    assert looked == []
    assert files_server.requests == []
    assert not builder.cache.exists()


def deadline_threads(before: set[threading.Thread]) -> list[threading.Thread]:
    return [
        each for each in threading.enumerate() if each.name == "provider-deadlines" and each not in before
    ]


def test_closing_the_host_during_a_pinned_file_download_starts_no_provider_and_ends_the_deadline_thread(
    tmp_path: Path, files_server: PinnedServer
) -> None:
    files_server.stall_before_the_answer("ccx.bin")
    builder = builder_in(tmp_path)
    host = pinned_freecad_host(tmp_path, files_server, FREECAD_COMMAND, builder=builder)
    host.discover()
    before = set(threading.enumerate())
    leased: list[ProviderLease] = []
    leasing = threading.Thread(target=lambda: leased.append(call_lease(host, "kindly")), daemon=True)
    leasing.start()
    assert files_server.reached.wait(30)
    closing = threading.Thread(target=host.close, daemon=True)
    closing.start()
    closing.join(10)  # the server holds the download until the test ends, so only a cancel can end it
    assert not closing.is_alive(), "the close waited for the stalled download instead of cancelling it"
    assert not files_server.release.is_set()  # the download was still stalled when the close returned
    leasing.join(10)
    assert not leasing.is_alive()
    (lease,) = leased
    assert lease.identity is None  # the guard of no_build fails the test if a process starts
    assert_closed_by_host(lease)
    assert deadline_threads(before) == []
    assert leftovers(builder, "ccx.bin") == []
    assert partial_folders(builder) == []


def test_a_close_that_comes_as_the_pinned_files_are_ready_spawns_no_provider(
    tmp_path: Path, files_server: PinnedServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    files_server.serve("ccx.bin", UPSTREAM)
    builder = builder_in(tmp_path)
    host = pinned_freecad_host(tmp_path, files_server, FREECAD_COMMAND, builder=builder)
    build = EnvironmentBuilder.build_resolved
    closer: list[threading.Thread] = []

    def built_then_closed(self: EnvironmentBuilder, resolved: ResolvedBuild, **options: Any) -> Any:
        finished = build(self, resolved, **options)
        closer.append(threading.Thread(target=host.close, daemon=True))
        closer[0].start()
        assert options["cancel"].wait(10)  # the close reached the start, which has its files
        return finished

    monkeypatch.setattr(EnvironmentBuilder, "build_resolved", built_then_closed)
    lease = call_lease(host, "kindly")  # the guard of no_build fails the test if a process starts
    closer[0].join(10)
    assert not closer[0].is_alive()
    assert lease.identity is None
    assert_closed_by_host(lease)
    assert files_server.requests == ["/ccx.bin"]


UV_ENVIRONMENT = ('requires-python = ">=3.12"', 'dependencies = ["synthpkg"]')


UV_COMMAND = ["python", str(BUILT_PROVIDER), "synthpkg"]
"""A ``uv`` manifest's command: its program is the environment's ``python``, which imports the synthetic package."""


def uv_host(
    tmp_path: Path, builder: EnvironmentBuilder | None, command: list[str] | None = None
) -> ProviderHost:
    return kind_host(tmp_path, "uv", command or UV_COMMAND, builder=builder, environment=UV_ENVIRONMENT)


def test_uv_provider_starts_in_its_built_environment(tmp_path: Path, wheels: Path) -> None:
    builder = builder_in(tmp_path)
    outcome = solved_by(uv_host(tmp_path, builder), tmp_path)
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    (folder,) = [path for path in environments_folder(builder.cache).iterdir() if path.suffix != ".lock"]
    assert outcome.result["output"]["version"] == "1.0"  # synthpkg, which only the environment has
    assert Path(outcome.result["output"]["prefix"]).resolve() == folder.resolve()
    assert outcome.result["output"]["env_key"] == folder.name
    assert outcome.result["output"]["files"] is None


def test_uv_provider_whose_program_is_not_in_its_environment_is_refused_after_the_build(
    tmp_path: Path, wheels: Path
) -> None:
    builder = builder_in(tmp_path)
    outcome = solved_by(uv_host(tmp_path, builder, ["not-installed", "provider.py"]), tmp_path)
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert codes(outcome.failure) == ENVIRONMENT_FAILED
    assert outcome.failure.message == (
        "the command of kindly must name a program in its environment's bin folder, "
        "such as python or an installed script, so it isn't started"
    )


def test_uv_provider_with_a_program_path_is_refused_not_run_outside_its_environment(
    tmp_path: Path, wheels: Path
) -> None:
    outcome = solved_by(
        uv_host(tmp_path, builder_in(tmp_path), [sys.executable, str(BUILT_PROVIDER)]), tmp_path
    )
    assert outcome.failure is not None
    assert codes(outcome.failure) == ENVIRONMENT_FAILED
    assert outcome.failure.message.startswith("the command of kindly must name a program in its environment")


def test_uv_provider_the_launch_check_refuses_builds_nothing(tmp_path: Path, wheels: Path) -> None:
    builder = builder_in(tmp_path)
    host = uv_host(tmp_path, builder)
    refused_outside_root(host, tmp_path)
    assert not builder.cache.exists()


def test_closing_the_host_during_a_uv_build_starts_no_provider_and_stops_the_build(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    fake_uv.set(FAKE_UV_SLOW="venv", FAKE_UV_SLOW_SECONDS="30")
    builder = builder_in(tmp_path, fake_uv.path)
    host = uv_host(tmp_path, builder)
    host.discover()
    leased: list[ProviderLease] = []
    leasing = threading.Thread(target=lambda: leased.append(call_lease(host, "kindly")), daemon=True)
    leasing.start()
    assert wait_until(lambda: "venv" in fake_uv.commands(), WAIT_SECONDS)  # the build is under way
    closing = threading.Thread(target=host.close, daemon=True)
    closing.start()
    closing.join(10)  # the fake uv holds `venv` for 30 s, so only a cancel can end the build sooner
    assert not closing.is_alive(), "the close waited for the build instead of stopping it"
    leasing.join(10)
    assert not leasing.is_alive()
    (lease,) = leased
    assert lease.identity is None
    assert_closed_by_host(lease)
    assert_no_build_process(fake_uv)
    assert partial_folders(builder) == []
    assert fake_uv.commands() == ["python find", "pip compile", "venv"]  # no sync: the provider never started


@pytest.fixture
def commands_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder at the front of ``PATH`` that holds the program ``kindly-system-provider``, which runs the built
    provider under this interpreter."""
    folder = tmp_path / "bin"
    folder.mkdir()
    program = folder / "kindly-system-provider"
    program.write_text(f"#!/bin/sh\nexec {sys.executable} {BUILT_PROVIDER} json\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return folder


@pytest.mark.usefixtures("process_allowed", "commands_on_path")
def test_system_provider_runs_its_command_from_path_and_builds_no_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("an environment was built")

    for method in ("build", "resolve", "build_resolved", "resolve_files_only"):
        monkeypatch.setattr(EnvironmentBuilder, method, forbidden, raising=False)
    host = kind_host(
        tmp_path,
        "system",
        ["kindly-system-provider"],
        freecad=FoundFreeCAD(Path("/nowhere/freecadcmd")),
        builder=builder_in(tmp_path),
    )
    outcome = solved_by(host, tmp_path)
    assert outcome.coverage == "pass", outcome.reason
    assert outcome.result is not None
    assert outcome.result["output"]["freecadcmd"] is None
    assert outcome.result["output"]["files"] is None
    assert outcome.result["output"]["env_key"] is None
    assert not (tmp_path / "cache").exists()


@pytest.mark.usefixtures("process_allowed", "commands_on_path")
def test_a_provider_keeps_its_stderr_in_the_ring_and_tail_the_host_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sizes: list[tuple[int, int] | None] = []
    spawn = calls.ProviderProcess

    def recorded(*args: Any, stderr_sizes: tuple[int, int] | None = None, **kwargs: Any) -> Any:
        sizes.append(stderr_sizes)
        return spawn(*args, stderr_sizes=stderr_sizes, **kwargs)

    monkeypatch.setattr(calls, "ProviderProcess", recorded)
    limits = {"providers.stderr_ring_bytes": 131072, "providers.stderr_tail_bytes": 1024}
    host = kind_host(tmp_path, "system", ["kindly-system-provider"], cli_limits=limits)

    outcome = solved_by(host, tmp_path)

    assert outcome.coverage == "pass", outcome.reason
    assert sizes == [(131072, 1024)]


@pytest.mark.usefixtures("process_allowed")
def test_system_provider_whose_command_is_not_on_path_gives_spawn_failed_naming_it(tmp_path: Path) -> None:
    host = kind_host(tmp_path, "system", ["kindly-no-such-program", "--serve"])
    outcome = solved_by(host, tmp_path)
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert codes(outcome.failure) == ("provider-spawn-failed", "infra.provider.spawn_failed")
    assert outcome.failure.message.startswith("can't start the provider 'kindly-no-such-program': ")


# ---- whether a supported FreeCAD serves cad-app/document-export (design-v8.7 §22, No FreeCAD; M4.21) -------------


class SelectedFreeCAD:
    """A test locator that selects ``freecadcmd`` at ``status``, as the lookup reports a FreeCAD it found, and counts
    the lookups."""

    def __init__(self, status: str | None, version: str | None = "1.1.4") -> None:
        self.status = status
        self.version = version
        self.finds = 0

    def find(self) -> FreeCADInterpreter | FreeCADNotFound:
        self.finds += 1
        return FreeCADInterpreter(
            Path("/opt/freecad/bin/freecadcmd"), status=self.status, version=self.version
        )


def document_host(
    tmp_path: Path, freecad: Any, *, hook: str = "document-export", kind: str = "freecad"
) -> ProviderHost:
    """A host over one listed provider named ``freecad`` of environment kind ``kind`` that declares the ``cad-app``
    hook ``hook``, and the locator ``freecad``."""
    user, project = tmp_path / "user", tmp_path / "project"
    (user / "freecad").mkdir(parents=True)
    project.mkdir()
    lines = [
        'name = "freecad"',
        'version = "1.0.0"',
        'kinds = ["cad-app"]',
        'command = ["/nonexistent/freecadcmd"]',
    ]
    lines += [
        "",
        "[protocol]",
        "min = 1",
        "max = 1",
        "",
        "[[hooks]]",
        'kind = "cad-app"',
        f'id = "{hook}"',
        "",
    ]
    lines += ["[environment]", f'kind = "{kind}"', ""]
    lines += ["[needs]", "freecad = true", "chromium = false", "network = false", ""]
    (user / "freecad" / MANIFEST_FILE).write_text("\n".join(lines))
    (user / "benchhand.toml").write_text('[providers]\nmanifests = ["freecad/benchhand-provider.toml"]\n')
    paths = ConfigPaths(
        user_file=user / "benchhand.toml", project_file=project / "benchhand.toml", home=tmp_path
    )
    (tmp_path / "builtin").mkdir()
    return ProviderHost(
        load_config(paths),
        project_root=project,
        builtin_root=tmp_path / "builtin",
        roots=[],
        freecad=freecad,
        input_roots=InputRoots(project=project, user_config=user, package=(tmp_path / "builtin",)),
    )


def unserved(host: ProviderHost) -> str | None:
    try:
        return host.freecad_unserved("freecad", "cad-app", "document-export")
    finally:
        host.close()


@pytest.mark.parametrize("status", ["supported", "deprecated"])
def test_a_listed_freecad_serves_the_document_export_and_nothing_starts(tmp_path: Path, status: str) -> None:
    locator = SelectedFreeCAD(status)

    assert unserved(document_host(tmp_path, locator)) is None
    assert locator.finds == 1


def test_no_freecad_the_locator_finds_is_why_the_hook_is_unserved(tmp_path: Path) -> None:
    found = unserved(document_host(tmp_path, AbsentFreeCAD()))

    assert found == "FreeCAD can't be located: a test machine without FreeCAD"


@pytest.mark.parametrize(
    ("status", "version", "why"),
    [
        ("unlisted", "0.21.2", "the FreeCAD found, 0.21.2, is unlisted, not a supported one"),
        (None, None, "the FreeCAD found, of an unknown version, is unlisted, not a supported one"),
    ],
    ids=["unlisted", "no status"],
)
def test_a_freecad_that_isnt_listed_doesnt_serve_the_hook(
    tmp_path: Path, status: str | None, version: str | None, why: str
) -> None:
    assert unserved(document_host(tmp_path, SelectedFreeCAD(status, version))) == why


def test_a_freecad_provider_that_doesnt_declare_the_hook_or_run_under_freecad_doesnt_serve_it(
    tmp_path: Path,
) -> None:
    locator = SelectedFreeCAD("supported")

    undeclared = unserved(document_host(tmp_path / "hook", locator, hook="unfold"))
    system = unserved(document_host(tmp_path / "kind", locator, kind="system"))

    assert undeclared == "the provider freecad doesn't declare the hook cad-app/document-export"
    assert system == "the provider freecad doesn't run under FreeCAD"
    assert locator.finds == 0


def test_a_host_with_no_freecad_provider_says_so(tmp_path: Path) -> None:
    host = kind_host(tmp_path, "system", ["/nonexistent/kindly"], freecad=SelectedFreeCAD("supported"))

    found = unserved(host)

    assert found == "no runnable provider is named freecad"
