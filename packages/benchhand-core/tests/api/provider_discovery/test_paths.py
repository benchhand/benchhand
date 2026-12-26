# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A manifest's location: `..` and links refused at discovery and at launch, what discovery hashes, and the default roots (security review S1)."""

from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path
from typing import Any

import benchhand_core.providers.discovery as discovery_module
import pytest
from benchhand_core.providers.calls import start_provider
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.discovery import check_launch

from .support import (
    codes,
    discover_loaded,
    finding,
    listed,
    load,
    manifest_text,
    names,
    register,
    run,
    spawns,
    write_manifest,
)


def launch(provider: discovery_module.DiscoveredProvider) -> object:
    """The real launch path: `start_provider` with the discovered provider."""
    return start_provider(
        provider.manifest, ["no-such-program"], project_root=Path.cwd(), discovered=provider
    )


def test_a_location_with_dot_dot_is_refused_at_discovery_and_at_launch(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = spawns(monkeypatch)
    write_manifest(tmp_path / "outside", "away")
    found = run(tmp_path, site, listed("../outside/benchhand-provider.toml"))
    assert found.providers == ()
    assert [(item.location, item.reason.value) for item in found.unauthorized] == [
        ("../outside/benchhand-provider.toml", "outside-root")
    ]
    write_manifest(tmp_path / "user" / "in", "inside")
    (inside,) = run(tmp_path, site, listed("in/benchhand-provider.toml")).providers
    assert check_launch(inside) is None
    moved = dataclasses.replace(inside, location="in/../../outside/benchhand-provider.toml")
    refusal = launch(moved)
    assert isinstance(refusal, ProviderFailure)
    assert refusal.code == "infra.provider.outside_root"
    assert "inside" in refusal.message
    assert str(tmp_path) not in refusal.message
    assert attempts == []
    assert isinstance(launch(inside), ProviderFailure)
    assert attempts == [["no-such-program"]]


def test_a_path_that_climbs_out_and_comes_back_is_checked_where_it_ends(tmp_path: Path, site: Path) -> None:
    write_manifest(tmp_path / "user" / "in", "inside")
    found = run(tmp_path, site, listed("in/../in/benchhand-provider.toml"))
    assert names(found) == ["inside"]


def test_a_dot_dot_after_a_link_reads_the_collapsed_path_that_was_checked(tmp_path: Path, site: Path) -> None:
    """The check collapses `..` in the text; the read must open that same path, not the one the link leads to."""
    write_manifest(tmp_path / "user" / "in", "collapsed")
    write_manifest(tmp_path / "elsewhere" / "deep" / "in", "through-the-link")
    write_manifest(tmp_path / "elsewhere" / "in", "elsewhere")
    (tmp_path / "user" / "link").symlink_to(tmp_path / "elsewhere" / "deep")
    found = run(tmp_path, site, listed("link/../in/benchhand-provider.toml"))
    assert names(found) == ["collapsed"]
    assert found.providers[0].path == (tmp_path / "user" / "in" / "benchhand-provider.toml").resolve()
    assert codes(found) == []
    # The loader deduplicates in the same order: collapse `..`, then follow links. The first entry's real file is
    # `user/in`; the second reaches `elsewhere/in` through another link (the schema bars an absolute spelling, and
    # a link out is the user's to list, FR-074). With one name in both, both are refused (FR-043), not the second
    # dropped as a copy of what the loader had resolved the first to.
    write_manifest(tmp_path / "elsewhere" / "in", "collapsed")
    (tmp_path / "user" / "away").symlink_to(tmp_path / "elsewhere")
    found = run(
        tmp_path, site, listed("link/../in/benchhand-provider.toml", "away/in/benchhand-provider.toml")
    )
    assert found.providers == ()
    collision = finding(found, "provider.name_collision")
    assert collision.severity.value == "error"
    assert "providers.manifests link/../in/benchhand-provider.toml" in collision.message
    assert "providers.manifests away/in/benchhand-provider.toml" in collision.message


def test_a_dot_dot_that_collapses_inside_the_root_is_read_and_one_that_escapes_is_refused(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "user" / "b", "bee")
    (tmp_path / "user" / "a").mkdir()
    write_manifest(tmp_path / "outside", "away")
    found = run(
        tmp_path, site, listed("a/../b/benchhand-provider.toml", "a/../../outside/benchhand-provider.toml")
    )
    assert names(found) == ["bee"]
    assert [(item.location, item.reason.value) for item in found.unauthorized] == [
        ("a/../../outside/benchhand-provider.toml", "outside-root")
    ]


def test_an_entry_point_manifest_is_resolved_once_and_that_target_is_read(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link that changes between two resolutions must not move the read out of site-packages."""
    register(site, "gamma-dist", "gamma = gamma_pkg:main", "gamma_pkg", manifest_text("gamma"))
    write_manifest(tmp_path / "away", "away")
    inside = site / "gamma_pkg" / "benchhand-provider.toml"
    outside = tmp_path / "away" / "benchhand-provider.toml"

    class Flipping(type(Path())):  # type: ignore[misc]
        """Resolves to the checked target the first time and out of the root the next."""

        calls = 0

        def resolve(self, strict: bool = False) -> Path:
            type(self).calls += 1
            return inside.resolve() if type(self).calls == 1 else outside

    monkeypatch.setattr(discovery_module, "_registered_manifest", lambda _point: Flipping(inside))
    found = run(tmp_path, site)
    assert names(found) == ["gamma"]
    assert codes(found) == []


def test_the_root_itself_and_an_absolute_path_with_dot_dot_are_refused(tmp_path: Path) -> None:
    holder = tmp_path / "user"
    assert not discovery_module.inside_root(".", holder)
    assert not discovery_module.inside_root("x/..", holder)
    assert not discovery_module.inside_root(str(holder / "a" / ".." / "b.toml"), holder)
    assert discovery_module.inside_root(str(holder / "a" / "b.toml"), holder)


def test_a_link_out_of_the_root_after_load_is_followed_not_refused(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-074 (ADR-0026): a link is followed, even to a target outside the root; only `..` leaves it."""
    write_manifest(tmp_path / "user" / "in", "inside")
    (inside,) = run(tmp_path, site, listed("in/benchhand-provider.toml")).providers
    elsewhere = tmp_path / "elsewhere"
    write_manifest(elsewhere, "inside")
    (tmp_path / "user" / "in" / "benchhand-provider.toml").unlink()
    (tmp_path / "user" / "in" / "benchhand-provider.toml").symlink_to(elsewhere / "benchhand-provider.toml")
    attempts = spawns(monkeypatch)
    result = launch(inside)
    assert isinstance(result, ProviderFailure)
    assert result.code == "infra.provider.spawn_failed"
    assert len(attempts) == 1


def test_discovery_hashes_only_the_manifest_bytes_and_no_hash_is_computed_before_a_spawn(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = spawns(monkeypatch)

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("discovery hashed something")

    paths = [
        write_manifest(tmp_path / "builtin" / "alpha", "alpha"),
        write_manifest(tmp_path / "user" / "beta", "beta"),
        write_manifest(tmp_path / "user" / "broken", "broken"),
    ]
    paths[2].write_text("name = [")  # read whole, refused as TOML: its bytes are hashed too (FR-066)
    register(site, "gamma-dist", "gamma = gamma_pkg:main", "gamma_pkg", manifest_text("gamma"))
    paths.append(site / "gamma_pkg" / "benchhand-provider.toml")
    manifests = {path.read_bytes() for path in paths}
    pinned = (
        f'[providers]\nmanifests = [{{ path = "beta/benchhand-provider.toml", sha256 = "{"1" * 64}" }}, '
        '"broken/benchhand-provider.toml"]\n'
    )
    loaded = load(tmp_path, pinned)  # the loader hashes the file it reads
    real_sha256 = hashlib.sha256
    hashed: list[bytes] = []

    def manifest_bytes_only(*args: Any, **kwargs: Any) -> Any:
        if len(args) != 1 or kwargs or bytes(args[0]) not in manifests:
            raise AssertionError("discovery hashed something other than the bytes of a manifest")
        hashed.append(bytes(args[0]))
        return real_sha256(args[0])

    for algorithm in ("sha1", "md5", "sha512", "blake2b", "new", "file_digest"):
        monkeypatch.setattr(hashlib, algorithm, forbidden)
    monkeypatch.setattr(hashlib, "sha256", manifest_bytes_only)
    found = discover_loaded(tmp_path, site, loaded)
    assert sorted(hashed) == sorted(manifests)  # each manifest's bytes once, and nothing else
    monkeypatch.setattr(hashlib, "sha256", forbidden)
    assert names(found) == ["alpha", "beta", "gamma"]
    assert {provider.name: provider.sha256 for provider in found.providers} == {
        path.parent.name.removesuffix("_pkg"): real_sha256(path.read_bytes()).hexdigest()
        for path in paths
        if path.parent.name != "broken"
    }
    for provider in found.providers:
        result = launch(provider)
        assert isinstance(result, ProviderFailure)
        assert result.code == "infra.provider.spawn_failed"
    assert len(attempts) == 3


def test_the_default_roots_are_the_server_environments_site_packages() -> None:
    import sysconfig

    assert Path(sysconfig.get_paths()["purelib"]).resolve() in discovery_module.provider_roots()
