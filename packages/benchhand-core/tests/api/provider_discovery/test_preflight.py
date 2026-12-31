# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The preflight accessor (spec 016): a locked provider's key and resolved distributions, and what it builds or installs (nothing)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import benchhand_core.providers.discovery as discovery_module
import benchhand_core.providers.process as process_module
import pytest
from benchhand_core.providers import PinnedDistribution, ProviderHost
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.environments.builder import (
    PYTHON_INSTALL_LOCK,
    BuildRequest,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
)
from benchhand_core.providers.environments.store import environments_folder
from benchhand_core.providers.environments.warmer import EnvironmentWarmer

from api.wheel_support import FakeUv, lock_for

from .support import UV, host_of, install_synthetic_providers, settings_text, write_manifest

# ------------------------------------------------------------- the preflight accessor and the dispatch seam (spec 016)

INDEX = "https://index.test/simple"


WHEEL_ONE, WHEEL_TWO = "1" * 64, "2" * 64


def lock_of(wheel: str) -> str:
    return f"--index-url {INDEX}\nsynthpkg==1.0 \\\n    --hash=sha256:{wheel}\n"


@pytest.fixture
def offline_uv(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real ``uv``, which finds an interpreter and reaches nothing else: a locked resolution needs no index."""
    for name in [name for name in os.environ if name.startswith("UV_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("UV_NO_CONFIG", "1")
    monkeypatch.setenv("UV_PYTHON_DOWNLOADS", "never")


def locked_host(tmp_path: Path, site: Path, locks: dict[str, str | None]) -> ProviderHost:
    """A host of uv providers, one per name, whose build request carries that name's lock (None: no uv kind)."""
    for name in locks:
        write_manifest(tmp_path / "user" / name, name, environment=UV)
    listing = tuple(f"{name}/benchhand-provider.toml" for name in locks)

    def request_of(provider: discovery_module.DiscoveredProvider) -> BuildRequest | None:
        lock = locks[provider.name]
        return None if lock is None else BuildRequest(provider.name, ">=3.12", ("synthpkg",), lock)

    warmer = EnvironmentWarmer(EnvironmentBuilder(str(shutil.which("uv")), tmp_path / "cache"), request_of)
    return host_of(tmp_path, site, settings_text(listing), warmer=warmer)


@pytest.mark.usefixtures("offline_uv")
def test_preflight_gives_a_locked_providers_key_and_resolved_distributions_and_builds_nothing(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = locked_host(tmp_path, site, {"beta": lock_of(WHEEL_ONE), "gamma": lock_of(WHEEL_TWO)})

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a provider was started or an environment built")

    monkeypatch.setattr(process_module.ProviderProcess, "__init__", forbidden)
    monkeypatch.setattr(EnvironmentBuilder, "build_resolved", forbidden)
    try:
        beta, gamma = host.preflight("beta"), host.preflight("gamma")
        assert host.preflight("beta") == beta  # the key is the same each time it is asked
    finally:
        host.close()
    assert (beta.provider, gamma.provider) == ("beta", "gamma")
    assert beta.command == ("python", "provider.py")  # the manifest's launch, which the key doesn't cover
    assert len(beta.key.digest) == 64
    assert beta.key != gamma.key  # equal versions and another wheel hash: another key (FR-030)
    assert beta.distributions == (PinnedDistribution("synthpkg", "1.0", (WHEEL_ONE,)),)
    assert gamma.distributions == (PinnedDistribution("synthpkg", "1.0", (WHEEL_TWO,)),)
    assert list(environments_folder(tmp_path / "cache").iterdir()) == []  # no folder, partial or lock


@pytest.mark.usefixtures("offline_uv")
def test_preflight_key_is_the_key_the_builder_resolves_for_the_same_request(
    tmp_path: Path, site: Path
) -> None:
    host = locked_host(tmp_path, site, {"beta": lock_of(WHEEL_ONE)})
    try:
        asked = host.preflight("beta")
    finally:
        host.close()
    builder = EnvironmentBuilder(str(shutil.which("uv")), tmp_path / "other-cache")
    resolved = builder.resolve(BuildRequest("beta", ">=3.12", ("synthpkg",), lock_of(WHEEL_ONE)))
    assert asked.key == resolved.key
    assert asked.distributions == tuple(
        PinnedDistribution(each.name, each.version, each.sha256) for each in resolved.distributions
    )


def test_preflight_of_a_provider_the_host_builds_no_environment_for_gives_no_key(
    tmp_path: Path, site: Path
) -> None:
    host = locked_host(tmp_path, site, {"beta": None})
    try:
        with pytest.raises(ProviderFailure) as refused:
            host.preflight("beta")
    finally:
        host.close()
    assert refused.value.code == "infra.provider.environment_failed"
    assert refused.value.message == "beta has no environment key: the host builds no environment for it"


def test_preflight_without_a_warmer_gives_no_key(tmp_path: Path, site: Path) -> None:
    write_manifest(tmp_path / "user" / "beta", "beta", environment=UV)
    host = host_of(tmp_path, site, settings_text(("beta/benchhand-provider.toml",)))
    try:
        with pytest.raises(ProviderFailure) as refused:
            host.preflight("beta")
    finally:
        host.close()
    assert refused.value.code == "infra.provider.environment_failed"


def test_preflight_of_an_unselected_or_unknown_name_or_after_the_close_gives_no_key(
    tmp_path: Path, site: Path
) -> None:
    install_synthetic_providers(tmp_path, site)
    user = settings_text(
        ("beta/benchhand-provider.toml", "delta/benchhand-provider.toml"), select=("alpha", "beta", "gamma")
    )
    host = host_of(tmp_path, site, user)
    with pytest.raises(ProviderFailure, match="providers.select doesn't name it"):
        host.preflight("delta")
    with pytest.raises(ProviderFailure, match="no runnable provider is named nobody"):
        host.preflight("nobody")
    host.close()
    with pytest.raises(ProviderFailure, match="the host closed the provider beta"):
        host.preflight("beta")


@pytest.mark.usefixtures("offline_uv")
def test_preflight_of_a_provider_whose_interpreter_cant_be_found_raises_and_gives_no_key(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "user" / "beta", "beta", environment=UV)

    def request_of(provider: discovery_module.DiscoveredProvider) -> BuildRequest:
        return BuildRequest(provider.name, ">=99", ("synthpkg",), lock_of(WHEEL_ONE))

    warmer = EnvironmentWarmer(EnvironmentBuilder(str(shutil.which("uv")), tmp_path / "cache"), request_of)
    host = host_of(tmp_path, site, settings_text(("beta/benchhand-provider.toml",)), warmer=warmer)
    try:
        with pytest.raises(EnvironmentBuildFailure) as failed:
            host.preflight("beta")
    finally:
        host.close()
    assert failed.value.code == "infra.provider.environment_failed"


def test_preflight_on_a_host_without_the_locks_python_installs_nothing_and_a_build_of_it_installs_it(
    tmp_path: Path, site: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """A preflight installs and downloads nothing: with no installed CPython that matches, it fails naming ``uv
    python install``, runs only ``uv python find``, and leaves no install or install lock. The build of the same
    request, the warmer's job, installs it."""
    mark = tmp_path / "managed-python"
    fake_uv.set(FAKE_UV_PYTHON_MARK=str(mark))
    write_manifest(tmp_path / "user" / "beta", "beta", environment=UV)
    wanted = BuildRequest("beta", ">=3.12", ("synthpkg",), lock_for(wheels, "1.0"))
    warmer = EnvironmentWarmer(EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache"), lambda _: wanted)
    host = host_of(tmp_path, site, settings_text(("beta/benchhand-provider.toml",)), warmer=warmer)
    envs = environments_folder(tmp_path / "cache")
    try:
        with pytest.raises(EnvironmentBuildFailure) as failed:
            host.preflight("beta")
        assert (failed.value.code, failed.value.state, failed.value.message) == (
            "infra.provider.environment_failed",
            "finished",
            "no supported CPython (3.12 to 3.14) satisfies '>=3.12,<3.15': run "
            "`uv python install '>=3.12,<3.15'`, then start the provider again",
        )
        assert fake_uv.commands() == ["python find"]
        assert not mark.exists()
        assert not (envs / PYTHON_INSTALL_LOCK).exists()
        built = warmer.environment(wanted)
    finally:
        host.close()
    assert fake_uv.commands()[:4] == ["python find", "python find", "python find", "python install"]
    assert mark.exists()
    assert built.built
    assert built.path.is_dir()


@pytest.mark.usefixtures("offline_uv")
def test_preflight_gives_no_source_location_of_a_distribution(tmp_path: Path, site: Path) -> None:
    private = "https://reader:s3cret@private.test/simple"
    lock = (
        f"--index-url {private}\n--find-links /home/someone/wheels\n"
        f"synthpkg==1.0 \\\n    --hash=sha256:{WHEEL_ONE}\n"
        f"directpkg @ https://token@files.test/directpkg-2.0-py3-none-any.whl \\\n    --hash=sha256:{WHEEL_TWO}\n"
    )
    host = locked_host(tmp_path, site, {"beta": lock})
    try:
        asked = host.preflight("beta")
    finally:
        host.close()
    assert asked.distributions == (
        PinnedDistribution("directpkg", "", (WHEEL_TWO,)),
        PinnedDistribution("synthpkg", "1.0", (WHEEL_ONE,)),
    )
    assert [(each.name, each.version) for each in asked.resolved] == [("directpkg", ""), ("synthpkg", "1.0")]
    assert asked.target is not None
    shown = repr(asked)
    for secret in ("s3cret", "private.test", "/home/someone", "token@", "files.test"):
        assert secret not in shown


def test_preflight_of_a_provider_with_no_lock_refuses_and_resolves_nothing(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_manifest(tmp_path / "user" / "beta", "beta", environment=UV)

    def request_of(provider: discovery_module.DiscoveredProvider) -> BuildRequest:
        return BuildRequest(
            provider.name, ">=3.12", ("synthpkg",), None
        )  # no lock: a compile would resolve it

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the preflight resolved a provider that has no lock outside the build pool")

    monkeypatch.setattr(EnvironmentBuilder, "resolve", forbidden)
    warmer = EnvironmentWarmer(EnvironmentBuilder(str(shutil.which("uv")), tmp_path / "cache"), request_of)
    host = host_of(tmp_path, site, settings_text(("beta/benchhand-provider.toml",)), warmer=warmer)
    try:
        with pytest.raises(ProviderFailure) as refused:
            host.preflight("beta")
    finally:
        host.close()
    assert refused.value.code == "infra.provider.environment_failed"
    assert "beta has no lock" in refused.value.message
