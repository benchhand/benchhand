# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``env.warm`` tool through the real chain over a real provider host (spec 009, FR-024, FR-058; bead
bhn-mol-rk7c.1). The manifests are real files the real loader reads, and the environments are built by the real
warmer and builder with the stand-in for ``uv`` (``fake_uv``), offline from one wheel.

The three cases of the prototype's ``test_preflight.py`` that FR-024 ports: ``:310``, the warm-up's state is one of
missing, running, stopped or finished and the report shows it; ``:328``, the warm-up starts and the call returns
once it runs; ``:380``, a warm-up that already runs is reused, not started twice."""

from __future__ import annotations

import hashlib
import json
import sys
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from api.wheel_support import FakeUv, lock_for
from benchhand_contracts import Envelope, Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.env.warm_schema import WarmReport
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.freecad import workspace
from benchhand_core.middleware import (
    CallContext,
    CallState,
    ChainSlots,
    JobServicePort,
    NoJobService,
    OneShotSession,
    ProjectSession,
    Surface,
)
from benchhand_core.middleware.build import build_chain
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.providers import ProviderHost
from benchhand_core.providers import builtin as builtin_providers
from benchhand_core.providers import host as host_module
from benchhand_core.providers.discovery import DiscoveredProvider
from benchhand_core.providers.environments.builder import (
    BuildRequest,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
    ResolvedBuild,
)
from benchhand_core.providers.environments.warmer import POOL_SIZE, QUEUE_KEYS
from benchhand_core.providers.inputs import InputRoots
from repo_support import CHECKOUT

from env.provider_support import SYSTEM, UV, Session, manifest_text, session, write_provider

WAIT = 30.0

FLAGS_FILE = CHECKOUT / "packages" / "benchhand" / "src" / "benchhand" / "flags.json"


@dataclass(frozen=True)
class RunInputs:
    """A run's inputs as a body factory sees them, with the project's provider host, which the wiring binds
    ``env.warm`` to."""

    project_root: Path | None = None
    config_files: tuple[ConfigRead, ...] = ()
    session: ProjectSession = field(default_factory=lambda: OneShotSession(None))
    jobs: JobServicePort = field(default_factory=NoJobService)
    home: Path | None = None
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)
    providers: ProviderHost | None = None

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


@dataclass
class Machine:
    """A session and the chain over its host."""

    live: Session
    chain: Any
    package_root: Path

    def warm(self, call_id: str = "call") -> Envelope:
        """``env.warm`` on the cli surface. The provider root is read at the call, once discovery has run."""
        context = CallContext(
            project_root=self.live.project,
            session_id="session",
            call_id=call_id,
            benchhand_version="0.0.0",
            surface=Surface.cli,
            user_config_root=self.live.user,
            package_roots=(self.package_root,),
            provider_roots=self.live.host.input_roots.provider,
        )
        return self.chain.call("env.warm", b"{}", context)

    def finish(self) -> None:
        """Let a running warm-up end, then close the host."""
        assert self.live.host.wait_warm(WAIT)
        self.live.host.close()


def machine_of(live: Session, tmp_path: Path) -> Machine:
    inputs = RunInputs(project_root=live.project, providers=live.host)
    _registry, chain = build_chain(
        inputs,
        defined_flags=defined_flags(FLAGS_FILE),
        enabled_flags=(),
        slots=ChainSlots(providers=live.host),
    )
    return Machine(live, chain, tmp_path / "builtin")


@pytest.fixture
def machines(tmp_path: Path, wheels: Path, fake_uv: FakeUv) -> Iterator[Any]:
    """Makes a machine over providers (name to environment text), and closes its host at the test's end."""
    made: list[Machine] = []

    def make(providers: dict[str, str], **options: Any) -> Machine:
        live = session(tmp_path, wheels, fake_uv, providers, **options)
        made.append(machine_of(live, tmp_path))
        return made[-1]

    yield make
    for each in made:
        each.live.host.close()


def report_of(envelope: Envelope) -> dict[str, Any]:
    assert envelope.status.value == "ok", envelope.findings
    assert envelope.payload is not None
    report = WarmReport.model_validate(envelope.payload).model_dump(mode="json", exclude_none=True)
    for each in report["environments"]:
        each["warm"].pop(
            "progress", None
        )  # the build tool's last line is timing: running has one or none yet
    return report


def test_warm_starts_the_warm_up_and_returns_while_it_runs(machines: Any, fake_uv: FakeUv) -> None:
    """Ports ``test_preflight.py:328`` (FR-024): the call returns once the warm-up runs, before any build ends."""
    fake_uv.set(FAKE_UV_SLOW="venv", FAKE_UV_SLOW_SECONDS="3")
    machine = machines({"alpha": UV, "beta": UV}, select=("alpha", "beta"))

    envelope = machine.warm()

    assert report_of(envelope) == {
        "environments": [
            {"environment": "alpha", "warm": {"state": "running"}, "reused": False},
            {"environment": "beta", "warm": {"state": "running"}, "reused": False},
        ]
    }
    fake_uv.set(FAKE_UV_SLOW="")
    machine.finish()
    assert {each: machine.live.warmer.state(each).warm_up for each in ("alpha", "beta")} == {
        "alpha": "finished",
        "beta": "finished",
    }
    assert sorted(machine.live.requested) == ["alpha", "beta"]


def test_warm_reuses_a_warm_up_that_already_runs(machines: Any, fake_uv: FakeUv) -> None:
    """Ports ``test_preflight.py:380`` (FR-024): a second call finds the warm-up running, starts no second one and
    reports each environment as reused."""
    fake_uv.set(FAKE_UV_SLOW="venv", FAKE_UV_SLOW_SECONDS="3")
    machine = machines({"alpha": UV}, select=("alpha",))

    first = report_of(machine.warm("one"))
    second = report_of(machine.warm("two"))

    assert [each["reused"] for each in first["environments"]] == [False]
    assert second == {
        "environments": [{"environment": "alpha", "warm": {"state": "running"}, "reused": True}]
    }
    fake_uv.set(FAKE_UV_SLOW="")
    machine.finish()
    assert machine.live.requested == ["alpha"]
    assert fake_uv.commands().count("venv") == 1


def states(machine: Machine) -> dict[str, str]:
    return {each.name: each.environment.warm_up for each in machine.live.host.inspect().providers}


def test_warm_reports_each_warm_up_state_the_host_holds(machines: Any, fake_uv: FakeUv) -> None:
    """Ports ``test_preflight.py:310`` (FR-024): the four states are told apart. Before a warm-up an environment reads
    missing; the call finds it running; a warm-up that ended reads finished, and one the close cut short stopped. A
    provider that builds no environment has no entry."""
    fake_uv.set(FAKE_UV_SLOW="venv", FAKE_UV_SLOW_SECONDS="3")
    machine = machines({"alpha": UV, "plain": SYSTEM}, select=("alpha", "plain"))
    assert states(machine) == {"alpha": "missing", "plain": "missing"}

    running = report_of(machine.warm())
    assert running == {
        "environments": [{"environment": "alpha", "warm": {"state": "running"}, "reused": False}]
    }
    assert states(machine)["alpha"] == "running"
    machine.live.host.close()
    assert states(machine)["alpha"] == "stopped"


def test_warm_reports_a_warm_up_that_ended_as_finished(machines: Any) -> None:
    machine = machines({"alpha": UV}, select=("alpha",))
    first = report_of(machine.warm())
    assert machine.live.host.wait_warm(WAIT)

    assert [each["environment"] for each in first["environments"]] == ["alpha"]
    assert states(machine) == {"alpha": "finished"}
    assert machine.live.warmer.state("alpha").availability == "ready"
    machine.finish()


def test_warm_stamp_inputs(machines: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-058: the stamp lists the providers whose environments the warm-up builds, by name and version, and every
    manifest and settings file the host read, each with the digest of its bytes: a listed manifest under
    ``user-config`` and an installed provider's under the ``provider`` root."""
    machine = machines({"alpha": UV}, select=("alpha", "inst-prov"))
    site = tmp_path / "site"
    info = site / "inst_dist-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: inst-dist\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text("[benchhand.providers]\ninst-prov = inst_pkg:main\n")
    (site / "inst_pkg").mkdir()
    installed = site / "inst_pkg" / "benchhand-provider.toml"
    installed.write_text(manifest_text("inst-prov", UV).replace('version = "1.0.0"', 'version = "2.0.0"'))
    monkeypatch.syspath_prepend(str(site))

    envelope = machine.warm()
    machine.finish()

    stamp = envelope.provenance
    assert stamp is not None
    assert [(each.name, each.version) for each in stamp.providers] == [
        ("alpha", "1.0.0"),
        ("inst-prov", "2.0.0"),
    ]
    inputs = {(each.root.value if each.root else None, each.path): each.sha256 for each in stamp.inputs}
    alpha = (machine.live.user / "alpha" / "benchhand-provider.toml").read_bytes()
    assert inputs[("user-config", "alpha/benchhand-provider.toml")] == hashlib.sha256(alpha).hexdigest()
    assert (
        inputs[("provider", "inst_pkg/benchhand-provider.toml")]
        == hashlib.sha256(installed.read_bytes()).hexdigest()
    )
    assert ("user-config", "benchhand.toml") in inputs


def test_warm_builds_from_the_lock_the_call_opened_with_the_hosts_own_warmer(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """With no warmer given, the host makes its own over its builder, and builds a ``uv`` provider from the lock the
    warming call opened (spec 010, FR-036)."""
    lock = lock_for(wheels, "1.0")
    user, project = tmp_path / "user", tmp_path / "project"
    project.mkdir()
    folder = user / "alpha"
    write_provider(
        folder,
        "alpha",
        'kind = "uv"\nrequires-python = ">=3.12"\ndependencies = ["synthpkg"]\n\n[environment.lock]\n'
        f'path = "requirements.txt"\nsha256 = "{hashlib.sha256(lock.encode()).hexdigest()}"',
    )
    (folder / "requirements.txt").write_text(lock)
    (user / "benchhand.toml").write_text('[providers]\nmanifests = ["alpha/benchhand-provider.toml"]\n')
    (tmp_path / "builtin").mkdir()
    host = ProviderHost(
        load_config(
            ConfigPaths(user_file=user / "benchhand.toml", project_file=None, home=tmp_path / "home")
        ),
        project_root=project,
        builtin_root=tmp_path / "builtin",
        roots=[tmp_path / "site"],
        builder=EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache"),
    )
    live = Session(host, None, tmp_path / "cache", user, project)  # type: ignore[arg-type]
    machine = machine_of(live, tmp_path)

    envelope = machine.warm()
    assert host.wait_warm(WAIT)

    assert report_of(envelope)["environments"][0]["environment"] == "alpha"
    assert host.inspect().providers[0].environment.availability == "ready"
    assert "pip sync" in fake_uv.commands()
    host.close()


@dataclass
class HoldingBuilder(EnvironmentBuilder):
    """A builder that holds every resolution until ``release`` is set, and counts the ones held in ``entered``."""

    entered: threading.Semaphore = field(default_factory=lambda: threading.Semaphore(0))
    release: threading.Event = field(default_factory=threading.Event)

    def resolve(self, request: BuildRequest, **options: Any) -> ResolvedBuild:
        self.entered.release()
        assert self.release.wait(WAIT)
        return super().resolve(request, **options)


def full_queue_host(
    tmp_path: Path, wheels: Path, builder: EnvironmentBuilder
) -> tuple[ProviderHost, Path, list[str]]:
    """A host over more locked ``uv`` providers than the build pool and its queue hold, each built by ``builder``:
    the host, the user folder and the provider names."""
    lock = lock_for(wheels, "1.0")
    sha = hashlib.sha256(lock.encode()).hexdigest()
    user, project = tmp_path / "user", tmp_path / "project"
    project.mkdir()
    names = [f"p{number:02}" for number in range(POOL_SIZE + QUEUE_KEYS + 2)]
    for name in names:
        write_provider(
            user / name,
            name,
            'kind = "uv"\nrequires-python = ">=3.12"\ndependencies = ["synthpkg"]\n\n[environment.lock]\n'
            f'path = "requirements.txt"\nsha256 = "{sha}"',
        )
        (user / name / "requirements.txt").write_text(lock)
    listing = [f"{name}/benchhand-provider.toml" for name in names]
    (user / "benchhand.toml").write_text(f"[providers]\nmanifests = {json.dumps(listing)}\n")
    (tmp_path / "builtin").mkdir()
    host = ProviderHost(
        load_config(
            ConfigPaths(user_file=user / "benchhand.toml", project_file=None, home=tmp_path / "home")
        ),
        project_root=project,
        builtin_root=tmp_path / "builtin",
        roots=[tmp_path / "site"],
        builder=builder,
    )
    return host, user, names


def test_a_warm_call_that_reuses_a_running_warm_up_leaves_the_inputs_it_started_with(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """FR-024, FR-058: the warm-up keeps the lock bytes of the call that started it. The warm-up's workers all hold
    their resolution, its queue is full, and the warm-up waits to admit the one provider whose build request it
    hasn't asked for. A second call, whose opened lock of that provider was edited since the first, reuses the
    warm-up and doesn't replace its inputs: when the warm-up goes on it builds that provider from the lock the
    first call opened, and its hash still matches."""
    lock = lock_for(wheels, "1.0")
    builder = HoldingBuilder(str(fake_uv.path), tmp_path / "cache")
    host, user, names = full_queue_host(tmp_path, wheels, builder)
    machine = machine_of(Session(host, None, tmp_path / "cache", user, tmp_path / "project"), tmp_path)  # type: ignore[arg-type]
    try:
        first = report_of(machine.warm("one"))
        for _worker in range(POOL_SIZE):
            assert builder.entered.acquire(timeout=WAIT)  # every worker holds a resolution
        (user / names[-1] / "requirements.txt").write_text(lock + "# edited\n")
        second = report_of(machine.warm("two"))
        builder.release.set()
        assert host.wait_warm(WAIT)
        outcomes = {
            each.name: (each.environment.warm_up, each.environment.availability, each.environment.failure)
            for each in host.inspect().providers
        }
    finally:
        builder.release.set()
        host.close()

    assert [each["reused"] for each in first["environments"]] == [False] * len(names)
    assert [each["reused"] for each in second["environments"]] == [True] * len(names)
    assert outcomes == {name: ("finished", "ready", None) for name in names}


@dataclass
class StallingBuilder(EnvironmentBuilder):
    """A builder whose every resolution stalls until its job's cancel is set, and counts the ones that began in
    ``entered``. Only the host's close sets a job's cancel."""

    entered: threading.Semaphore = field(default_factory=lambda: threading.Semaphore(0))

    def resolve(self, request: BuildRequest, **options: Any) -> ResolvedBuild:
        self.entered.release()
        assert options["cancel"].wait(WAIT)
        raise EnvironmentBuildFailure("the build was cancelled", state="stopped")


def test_a_close_cuts_every_warm_up_short_as_stopped_including_the_providers_it_had_not_asked_for(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """FR-024: the warm-up waits to admit the providers past the pool and its queue; a close that comes then ends it,
    and every provider it covered, those with a running job, those queued and those it hadn't yet asked for, reads
    ``stopped``, none ``missing``."""
    builder = StallingBuilder(str(fake_uv.path), tmp_path / "cache")
    host, _user, names = full_queue_host(tmp_path, wheels, builder)
    live = Session(host, None, tmp_path / "cache", tmp_path / "user", tmp_path / "project")  # type: ignore[arg-type]
    machine = machine_of(live, tmp_path)
    try:
        report_of(machine.warm())
        for _worker in range(POOL_SIZE):
            assert builder.entered.acquire(timeout=WAIT)  # every worker holds a resolution
        host.close()
        outcomes = {each.name: each.environment.warm_up for each in host.inspect().providers}
    finally:
        host.close()

    assert outcomes == {name: "stopped" for name in names}


BUILTIN = Path(builtin_providers.__file__).resolve().parent


def test_the_warmed_environment_has_the_key_a_launch_builds(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The warm-up builds a built-in provider from the lock a normal launch builds from (``_workspace_locked``), not
    from the shipped lock with its placeholder pins, so the environment it warms is the one a launch finds. The
    shipped solver-calculix lock is the raw one; the workspace's wheels stand in for the checkout's here, and the
    launch's own preparation builds the second environment, whose key must be the warmed one."""
    prepared = lock_for(wheels, "1.0")
    seen: list[str] = []

    def with_wheels(_builder: Any, lock: str, _sha: str, **_options: Any) -> str:
        seen.append(lock)
        return prepared

    monkeypatch.setattr(workspace, "uv_lock_with_workspace_wheels", with_wheels)
    user, project = tmp_path / "user", tmp_path / "project"
    user.mkdir()
    project.mkdir()
    (user / "benchhand.toml").write_text('[providers]\nselect = ["solver-calculix"]\n')
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = ProviderHost(
        load_config(
            ConfigPaths(user_file=user / "benchhand.toml", project_file=None, home=tmp_path / "home")
        ),
        project_root=project,
        builtin_root=BUILTIN,
        roots=[],
        builder=builder,
        input_roots=InputRoots(project=project, package=(BUILTIN,)),
    )
    machine = machine_of(Session(host, None, tmp_path / "cache", user, project), tmp_path)  # type: ignore[arg-type]
    machine.package_root = BUILTIN
    try:
        machine.warm()
        assert host.wait_warm(WAIT)
        warmed = next(each for each in host.inspect().providers if each.name == "solver-calculix")
        assert warmed.environment.failure is None, warmed.environment.failure
        provider = host.provider("solver-calculix")
        assert isinstance(provider, DiscoveredProvider)
        inputs = host._warm_inputs  # noqa: SLF001 - the bytes the warming call opened, which a launch holds too
        assert inputs is not None
        launched = host_module._uv_environment(  # noqa: SLF001 - the launch's own build
            provider,
            host_module._Preparation(host._freecad, builder, threading.Event(), inputs, 1.0),  # noqa: SLF001
        )
    finally:
        host.close()

    assert len(seen) == 2  # the warm-up's preparation, then the launch's
    assert not isinstance(launched, Exception)
    assert warmed.environment.key == launched.key


def _only_unsupported_cpythons(tmp_path: Path, fake_uv: FakeUv) -> None:
    """A host whose uv has 3.15.0 and nothing else, so no provider that builds within ``>=3.12,<3.15`` has a CPython."""
    link = tmp_path / "python-3.15.0" / "bin" / "python"
    link.parent.mkdir(parents=True)
    link.symlink_to(sys.executable)
    fake_uv.set(FAKE_UV_PYTHONS=json.dumps({"3.15.0": str(link)}), FAKE_UV_DOWNLOADS="[]")


def test_an_unsupported_python_is_refused_before_the_warm_up_prepares_a_lock_or_builds_a_wheel(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A built-in provider's lock is prepared with wheels built from the checkout, and a host whose CPythons are all
    outside the supported range can't use it (bhn-yy42e): the warm-up fails with the range finding, before that
    build starts, and a launch of the provider does the same."""
    prepared: list[str] = []

    def with_wheels(_builder: Any, lock: str, _sha: str, **_options: Any) -> str:
        prepared.append(lock)
        return lock

    monkeypatch.setattr(workspace, "uv_lock_with_workspace_wheels", with_wheels)
    _only_unsupported_cpythons(tmp_path, fake_uv)
    user, project = tmp_path / "user", tmp_path / "project"
    user.mkdir()
    project.mkdir()
    (user / "benchhand.toml").write_text('[providers]\nselect = ["solver-calculix"]\n')
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = ProviderHost(
        load_config(
            ConfigPaths(user_file=user / "benchhand.toml", project_file=None, home=tmp_path / "home")
        ),
        project_root=project,
        builtin_root=BUILTIN,
        roots=[],
        builder=builder,
        input_roots=InputRoots(project=project, package=(BUILTIN,)),
    )
    machine = machine_of(Session(host, None, tmp_path / "cache", user, project), tmp_path)  # type: ignore[arg-type]
    machine.package_root = BUILTIN
    try:
        machine.warm()
        assert host.wait_warm(WAIT)
        warmed = next(each for each in host.inspect().providers if each.name == "solver-calculix")
        provider = host.provider("solver-calculix")
        assert isinstance(provider, DiscoveredProvider)
        inputs = host._warm_inputs  # noqa: SLF001 - the bytes the warming call opened, which a launch holds too
        assert inputs is not None
        launched = host_module._uv_environment(  # noqa: SLF001 - the launch's own build
            provider,
            host_module._Preparation(host._freecad, builder, threading.Event(), inputs, 1.0),  # noqa: SLF001
        )
        with pytest.raises(EnvironmentBuildFailure, match="requires an unsupported Python"):
            host._filled_request(  # noqa: SLF001 - the preflight's lock, for an installed release
                provider,
                host_module._uv_request(provider, "synthpkg==1.0 --hash=sha256:" + "1" * 64),  # noqa: SLF001
            )
    finally:
        host.close()

    assert warmed.environment.failure is not None
    assert warmed.environment.failure.message.startswith(
        "provider solver-calculix requires an unsupported Python"
    )
    assert isinstance(launched, EnvironmentBuildFailure)
    assert launched.message.startswith("provider solver-calculix requires an unsupported Python")
    assert prepared == []
    assert fake_uv.commands() == []
