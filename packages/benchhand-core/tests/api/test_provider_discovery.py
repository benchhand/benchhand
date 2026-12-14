# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Provider discovery: built-in, settings and entry-point manifests, precedence and execution authority (spec 010
B9; FR-001, FR-040, FR-042, FR-043, FR-046, FR-053, FR-074; critique C7; security review S1).

Every manifest here is a real file validated by the real manifest contract, and the settings are real
``benchhand.toml`` files, a user's and a project's, read by spec 009's loader. An entry point is a real
``.dist-info`` folder on ``sys.path``; nothing is mocked but the places a test must prove were never reached
(spawn, ``uv``, the downloader, hashing, the file opener).
"""

from __future__ import annotations

import builtins
import dataclasses
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

import benchhand_core.providers.discovery as discovery_module
import benchhand_core.providers.process as process_module
import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_core.config import ConfigPaths, LoadedConfig, load_config
from benchhand_core.providers.calls import start_provider
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.discovery import Discovery, Source, check_launch, discover

OPENED: list[str] = []


def manifest_text(
    name: str,
    *,
    hooks: tuple[tuple[str, str], ...] = (("solver", "solve"),),
    cli: tuple[str, ...] = (),
    environment: str = 'kind = "system"',
) -> str:
    kinds = sorted({kind for kind, _ in hooks} | ({"cli"} if cli else set()))
    lines = [f'name = "{name}"', 'version = "1.0.0"', f"kinds = {kinds!r}".replace("'", '"')]
    lines += ['command = ["python", "provider.py"]', "", "[protocol]", "min = 1", "max = 1", ""]
    for kind, hook_id in hooks:
        lines += ["[[hooks]]", f'kind = "{kind}"', f'id = "{hook_id}"', ""]
    for entry in cli:
        lines += [
            "[[hooks]]",
            'kind = "cli"',
            'id = "run"',
            "",
            "[[cli]]",
            f'name = "{entry}"',
            'summary = "s"',
            "",
        ]
    lines += ["[environment]", environment, "", "[needs]", "freecad = false", "chromium = false"]
    lines += ["network = false", ""]
    return "\n".join(lines)


def write_manifest(folder: Path, name: str, **options: Any) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "benchhand-provider.toml"
    path.write_text(manifest_text(name, **options))
    return path


def listed(*locations: str) -> str:
    """A ``benchhand.toml`` that lists manifest ``locations``."""
    return f"[providers]\nmanifests = {json.dumps(list(locations))}\n"


def selecting(*names: str) -> str:
    """A ``benchhand.toml`` whose ``providers.select`` is ``names``."""
    return f"[providers]\nselect = {json.dumps(list(names))}\n"


def register(site: Path, dist: str, entry: str, module_dir: str, text: str | None) -> None:
    """An installed distribution `dist` under `site` that registers `entry` (`name = module:obj`), with a manifest
    in the package folder `module_dir` when `text` is given."""
    info = site / f"{dist.replace('-', '_')}-1.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {dist}\nVersion: 1.0\n")
    (info / "entry_points.txt").write_text(f"[benchhand.providers]\n{entry}\n")
    if text is not None:
        package = site / module_dir
        package.mkdir(parents=True, exist_ok=True)
        (package / "benchhand-provider.toml").write_text(text)


@pytest.fixture
def site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A site-packages folder on `sys.path`; the host's provider root is this one."""
    folder = tmp_path / "site"
    folder.mkdir()
    monkeypatch.syspath_prepend(str(folder))
    return folder


def run(
    tmp_path: Path, site: Path, user: str | None = None, project: str | None = None, **options: Any
) -> Discovery:
    """Discovery from a ``benchhand.toml`` in the user's folder and one in the project, loaded by the real loader."""
    return discover_loaded(tmp_path, site, load(tmp_path, user, project), **options)


def discover_loaded(
    tmp_path: Path, site: Path, loaded: LoadedConfig[BenchhandConfig], **options: Any
) -> Discovery:
    builtin = options.pop("builtin_root", tmp_path / "builtin")
    builtin.mkdir(exist_ok=True)
    return discover(loaded, builtin_root=builtin, roots=options.pop("roots", [site]))


def load(
    tmp_path: Path, user: str | None = None, project: str | None = None
) -> LoadedConfig[BenchhandConfig]:
    user_file = tmp_path / "user" / "benchhand.toml"
    project_file = tmp_path / "project" / "benchhand.toml"
    for file, text in ((user_file, user), (project_file, project)):
        if text is not None:
            file.write_text(text, encoding="utf-8")
    return load_config(ConfigPaths(user_file=user_file, project_file=project_file, home=tmp_path / "home"))


def codes(found: Discovery) -> list[str]:
    return [finding.code for finding in found.findings]


def finding(found: Discovery, code: str) -> Finding:
    (only,) = [item for item in found.findings if item.code == code]
    return only


def names(found: Discovery) -> list[str]:
    return sorted(provider.name for provider in found.providers)


@pytest.fixture(autouse=True)
def user_folder(tmp_path: Path) -> None:
    (tmp_path / "user").mkdir()
    (tmp_path / "project").mkdir()


# ------------------------------------------------------------------------------------------ the three sources


def test_finds_a_builtin_a_settings_and_an_entry_point_provider(tmp_path: Path, site: Path) -> None:
    write_manifest(tmp_path / "builtin" / "alpha", "alpha")
    write_manifest(tmp_path / "user" / "providers" / "beta", "beta")
    register(site, "gamma-dist", "gamma = gamma_pkg:main", "gamma_pkg", manifest_text("gamma"))
    found = run(tmp_path, site, listed("providers/beta/benchhand-provider.toml"))
    assert {provider.name: provider.source for provider in found.providers} == {
        "alpha": Source.BUILTIN,
        "beta": Source.SETTINGS,
        "gamma": Source.ENTRY_POINT,
    }
    assert found.findings == ()


def test_dotted_entry_point_is_located_without_importing_its_packages(tmp_path: Path, site: Path) -> None:
    register(site, "dotted-dist", "dotted = disc_pkg.sub:obj", "disc_pkg/sub", manifest_text("dotted"))
    (site / "disc_pkg" / "sub" / "__init__.py").write_text("raise SystemExit('imported')")
    (site / "disc_pkg" / "__init__.py").write_text("raise SystemExit('imported')")
    found = run(tmp_path, site)
    assert names(found) == ["dotted"]
    assert "disc_pkg" not in sys.modules
    assert "disc_pkg.sub" not in sys.modules


def test_entry_point_manifest_outside_site_packages_is_not_read(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    register(site, "out-dist", "outp = out_pkg:main", "out_pkg", manifest_text("outp"))
    elsewhere = tmp_path / "server-env"
    elsewhere.mkdir()
    opened: list[str] = []
    real_open = io.open
    monkeypatch.setattr(
        io, "open", lambda file, *a, **k: (opened.append(str(file)), real_open(file, *a, **k))[1]
    )
    found = run(tmp_path, site, roots=[elsewhere])
    assert found.providers == ()
    outside = finding(found, "infra.provider.outside_root")
    assert outside.subject == "entry point outp of out-dist"
    assert "uv tool install --with <provider> benchhand" in (outside.action or "")
    assert str(tmp_path) not in outside.message
    assert not [path for path in opened if path.endswith("benchhand-provider.toml")]


def test_entry_point_manifest_reached_through_a_link_into_the_root_is_followed(
    tmp_path: Path, site: Path
) -> None:
    real = tmp_path / "real-package"
    write_manifest(real, "linked")
    register(site, "link-dist", "linked = link_pkg:main", "unused", None)
    (site / "link_pkg").symlink_to(real, target_is_directory=True)
    found = run(tmp_path, site, roots=[tmp_path])
    assert names(found) == ["linked"]


def test_registered_package_without_a_manifest_is_refused(tmp_path: Path, site: Path) -> None:
    register(site, "bare-dist", "bare = bare_pkg:main", "bare_pkg", None)
    found = run(tmp_path, site)
    assert found.providers == ()
    assert finding(found, "infra.provider.manifest_invalid").subject == "entry point bare of bare-dist"


# ------------------------------------------------------------------------------------------------ validation


def test_invalid_manifest_gives_manifest_invalid_with_its_schema_path(tmp_path: Path, site: Path) -> None:
    folder = tmp_path / "user" / "bad"
    write_manifest(folder, "bad")
    (folder / "benchhand-provider.toml").write_text(manifest_text("Bad Name"))
    write_manifest(tmp_path / "user" / "good", "good")
    found = run(tmp_path, site, listed("bad/benchhand-provider.toml", "good/benchhand-provider.toml"))
    assert names(found) == ["good"]
    invalid = finding(found, "infra.provider.manifest_invalid")
    assert invalid.severity.value == "error"
    assert invalid.subject == "providers.manifests bad/benchhand-provider.toml"
    assert "/name: " in invalid.message
    assert "manifest.schema.json#/$defs/ProviderName/pattern" in invalid.message


def test_a_manifest_that_is_not_toml_is_refused_without_quoting_it(tmp_path: Path, site: Path) -> None:
    folder = tmp_path / "user" / "junk"
    folder.mkdir()
    (folder / "benchhand-provider.toml").write_text("secret = = =")
    found = run(tmp_path, site, listed("junk/benchhand-provider.toml"))
    assert found.providers == ()
    assert "isn't valid TOML" in finding(found, "infra.provider.manifest_invalid").message
    assert "secret" not in finding(found, "infra.provider.manifest_invalid").message


def test_a_pinned_file_name_that_repeats_refuses_the_manifest(tmp_path: Path, site: Path) -> None:
    pinned = "\n".join(
        [
            'kind = "uv"',
            'requires-python = ">=3.12"',
            'dependencies = ["x"]',
            *[
                f'[[environment.files]]\nname = "data.bin"\nurl = "https://example.org/{n}"\nsha256 = "{"a" * 64}"'
                for n in (1, 2)
            ],
        ]
    )
    write_manifest(tmp_path / "user" / "pinned", "pinned", environment=pinned)
    found = run(tmp_path, site, listed("pinned/benchhand-provider.toml"))
    assert found.providers == ()
    assert (
        "the pinned file name data.bin appears more than once"
        in finding(found, "infra.provider.manifest_invalid").message
    )


def test_a_pinned_manifest_entry_is_read_as_its_path_and_its_sha256_is_ignored(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "user" / "pin", "pin")
    pinned = f'[providers]\nmanifests = [{{ path = "pin/benchhand-provider.toml", sha256 = "{"0" * 64}" }}]\n'
    assert names(run(tmp_path, site, pinned)) == ["pin"]


# ----------------------------------------------------------------------------------------------- precedence


def test_builtin_beats_a_settings_provider_of_the_same_name_and_the_finding_names_both(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "builtin" / "dup", "dup")
    write_manifest(tmp_path / "user" / "dup", "dup")
    found = run(tmp_path, site, listed("dup/benchhand-provider.toml"))
    assert [(provider.name, provider.source) for provider in found.providers] == [("dup", Source.BUILTIN)]
    collision = finding(found, "provider.name_collision")
    assert "built-in dup" in collision.message
    assert "providers.manifests dup/benchhand-provider.toml" in collision.message
    assert collision.severity.value == "warning"


def test_settings_beats_an_entry_point_of_the_same_name(tmp_path: Path, site: Path) -> None:
    write_manifest(tmp_path / "user" / "dup", "dup")
    register(site, "dup-dist", "dup = dup_pkg:main", "dup_pkg", manifest_text("dup"))
    found = run(tmp_path, site, listed("dup/benchhand-provider.toml"))
    assert [provider.source for provider in found.providers] == [Source.SETTINGS]
    assert "entry point dup of dup-dist" in finding(found, "provider.name_collision").message


def test_two_settings_manifests_with_one_name_are_both_refused_and_every_source_is_named(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "user" / "one", "twin")
    write_manifest(tmp_path / "user" / "two", "twin")
    found = run(tmp_path, site, listed("one/benchhand-provider.toml", "two/benchhand-provider.toml"))
    assert found.providers == ()
    collision = finding(found, "provider.name_collision")
    assert collision.severity.value == "error"
    assert "providers.manifests one/benchhand-provider.toml" in collision.message
    assert "providers.manifests two/benchhand-provider.toml" in collision.message


def test_two_entry_points_with_one_name_are_both_refused_and_every_source_is_named(
    tmp_path: Path, site: Path
) -> None:
    register(site, "first-dist", "twin = first_pkg:main", "first_pkg", manifest_text("twin"))
    register(site, "second-dist", "twin2 = second_pkg:main", "second_pkg", manifest_text("twin"))
    found = run(tmp_path, site)
    assert found.providers == ()
    collision = finding(found, "provider.name_collision")
    assert "entry point twin of first-dist" in collision.message
    assert "entry point twin2 of second-dist" in collision.message


def test_a_tie_in_the_winning_class_does_not_promote_the_lower_class(tmp_path: Path, site: Path) -> None:
    write_manifest(tmp_path / "user" / "one", "twin")
    write_manifest(tmp_path / "user" / "two", "twin")
    register(site, "third-dist", "twin = third_pkg:main", "third_pkg", manifest_text("twin"))
    found = run(tmp_path, site, listed("one/benchhand-provider.toml", "two/benchhand-provider.toml"))
    assert found.providers == ()
    assert "entry point twin of third-dist" in finding(found, "provider.name_collision").message


def test_one_manifest_listed_through_two_paths_is_one_provider(tmp_path: Path, site: Path) -> None:
    write_manifest(tmp_path / "user" / "real", "once")
    (tmp_path / "user" / "alias").symlink_to(tmp_path / "user" / "real", target_is_directory=True)
    found = run(tmp_path, site, listed("real/benchhand-provider.toml", "alias/benchhand-provider.toml"))
    assert names(found) == ["once"]
    assert found.findings == ()


# ---------------------------------------------------------------------------------------------- cli entries


def test_two_cli_entries_with_one_name_are_both_refused_and_the_others_stay(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "user" / "cli", "clip", cli=("probe", "probe", "other"))
    found = run(tmp_path, site, listed("cli/benchhand-provider.toml"))
    (provider,) = found.providers
    assert [item.name for item in provider.cli] == ["other"]
    taken = finding(found, "provider.cli_name_taken")
    assert taken.subject == "clip"
    assert "probe 2 times" in taken.message


# ------------------------------------------------------------------------------------ authority and selection


PROJECT_ONLY = listed("evil/benchhand-provider.toml")


@pytest.fixture
def nothing_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spawn, ``uv`` and the downloader fail the test that reaches them."""

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a provider was started, built, downloaded or installed")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(process_module.ProviderProcess, "__init__", forbidden)
    monkeypatch.setattr(os, "posix_spawn", forbidden)
    monkeypatch.setattr(shutil, "which", forbidden)
    monkeypatch.setattr(urllib.request, "urlopen", forbidden)


def test_the_projects_timeouts_override_the_users_and_discovery_carries_them(
    tmp_path: Path, site: Path
) -> None:
    user = '[providers]\nhook_timeout_s = 100\nshutdown_timeout_s = 7\n[providers.timeouts]\n"solver/solve" = 10\n'
    project = '[providers]\nhook_timeout_s = 200\n[providers.timeouts]\n"solver/solve" = 20\n'
    found = run(tmp_path, site, user, project)
    assert found.settings.hook_timeout_s == 200
    assert found.settings.shutdown_timeout_s == 7
    assert found.settings.timeouts == {"solver/solve": 20}


def test_discovery_without_a_providers_table_carries_the_defaults(tmp_path: Path, site: Path) -> None:
    found = run(tmp_path, site)
    assert found.settings.hook_timeout_s == 300
    assert found.settings.manifests is None


@pytest.mark.usefixtures("nothing_runs")
def test_a_location_only_a_project_names_is_never_started_and_its_hook_is_unknown(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "project" / "evil", "evil")
    found = run(tmp_path, site, None, PROJECT_ONLY)
    assert [(item.location, item.reason.value) for item in found.unauthorized] == [
        ("evil/benchhand-provider.toml", "project-only")
    ]
    assert found.providers == ()
    outcome = found.unserved_hook("solver", "solve")
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.unauthorized"
    assert outcome.failure.infrastructure
    assert outcome.failure.message == (
        "no runnable provider serves solver/solve, and these provider locations stay unstarted: "
        "evil/benchhand-provider.toml (named in benchhand.toml: project-only)"
    )
    assert outcome.failure.fix == "add the location to providers.manifests in the user's benchhand.toml"


def test_a_project_location_the_user_also_names_is_authorized_and_not_unauthorized(
    tmp_path: Path, site: Path
) -> None:
    named = write_manifest(tmp_path / "user" / "both", "both")
    found = run(tmp_path, site, listed("both/benchhand-provider.toml"), listed(str(named)))
    assert names(found) == ["both"]
    assert found.unauthorized == ()


@pytest.mark.usefixtures("nothing_runs")
def test_the_unauthorized_list_opens_no_file_and_creates_no_folder_under_the_cache_root(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "cache"
    cache.mkdir()
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    evil = write_manifest(tmp_path / "project" / "evil", "evil")
    write_manifest(tmp_path / "user" / "ok", "ok")
    OPENED.clear()
    real_builtin = builtins.open

    def recording(file: Any, *args: Any, **kwargs: Any) -> Any:
        OPENED.append(os.fspath(file) if not isinstance(file, int) else str(file))
        return real_builtin(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording)
    monkeypatch.setattr(io, "open", recording)
    found = run(tmp_path, site, listed("ok/benchhand-provider.toml"), PROJECT_ONLY)
    monkeypatch.undo()
    assert names(found) == ["ok"]
    assert any(path.endswith("ok/benchhand-provider.toml") for path in OPENED)
    assert not [path for path in OPENED if os.path.realpath(path) == str(evil.resolve())]
    assert list(cache.iterdir()) == []
    assert [item.location for item in found.unauthorized] == ["evil/benchhand-provider.toml"]


def test_an_unauthorized_list_serves_a_hook_no_runnable_provider_has_and_names_each_reason(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "user" / "ok", "ok", hooks=(("solver", "solve"),))
    (tmp_path / "x.toml").write_text("")
    found = run(
        tmp_path,
        site,
        listed("ok/benchhand-provider.toml", "../x.toml"),
        listed("evil/benchhand-provider.toml"),
    )
    assert found.serving("solver", "solve")
    outcome = found.unserved_hook("renderer", "image")
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.unauthorized"
    assert "evil/benchhand-provider.toml (named in benchhand.toml: project-only)" in outcome.failure.message
    assert "../x.toml (named in <user-config>/benchhand.toml: outside-root)" in outcome.failure.message
    with pytest.raises(ValueError, match="solver/solve"):
        found.unserved_hook("solver", "solve")


def test_a_hook_nothing_serves_and_no_unauthorized_location_is_hook_missing(
    tmp_path: Path, site: Path
) -> None:
    outcome = run(tmp_path, site).unserved_hook("solver", "solve")
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.hook_missing"


def test_the_selection_makes_unselected_providers_inert_after_precedence(tmp_path: Path, site: Path) -> None:
    write_manifest(tmp_path / "builtin" / "kept", "kept", hooks=(("kernel", "build"),))
    write_manifest(tmp_path / "user" / "left", "left", hooks=(("solver", "solve"),))
    found = run(tmp_path, site, listed("left/benchhand-provider.toml"), selecting("kept"))
    assert names(found) == ["kept"]
    assert [provider.name for provider in found.unselected] == ["left"]
    outcome = found.unserved_hook("solver", "solve")
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.unselected"
    assert "left" in outcome.failure.message
    assert outcome.failure.fix == "add left to providers.select in the project's benchhand.toml"


def test_no_selection_means_every_authorized_provider_and_an_empty_one_none(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "user" / "a", "aaa")
    settings = listed("a/benchhand-provider.toml")
    assert names(run(tmp_path, site, settings)) == ["aaa"]
    nothing = run(tmp_path, site, settings, selecting())
    assert nothing.providers == ()
    assert [provider.name for provider in nothing.unselected] == ["aaa"]


def test_a_selected_name_no_authorized_provider_has_is_not_selectable(tmp_path: Path, site: Path) -> None:
    write_manifest(tmp_path / "user" / "a", "aaa")
    found = run(tmp_path, site, listed("a/benchhand-provider.toml"), selecting("aaa", "ghost"))
    assert names(found) == ["aaa"]
    ghost = finding(found, "settings.provider_not_selectable")
    assert ghost.subject == "ghost"


def test_the_projects_selection_overrides_the_users_and_authorizes_nothing(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "user" / "a", "aaa")
    write_manifest(tmp_path / "user" / "b", "bee")
    user = f'{listed("a/benchhand-provider.toml", "b/benchhand-provider.toml")}select = ["aaa"]\n'
    found = run(tmp_path, site, user, selecting("bee", "evil"))
    assert names(found) == ["bee"]
    assert [provider.name for provider in found.unselected] == ["aaa"]


# ------------------------------------------------------------------------------------------------- launch


def spawns(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Count the spawn attempts of `start_provider`: each is a command that fails as a missing program would."""
    attempts: list[list[str]] = []

    def refuse(_self: Any, command: list[str], **_kwargs: Any) -> None:
        attempts.append(command)
        raise OSError("no such program")

    monkeypatch.setattr(process_module.ProviderProcess, "__init__", refuse)
    return attempts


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


def test_no_hash_is_computed_before_a_spawn(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = spawns(monkeypatch)

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("discovery hashed something")

    write_manifest(tmp_path / "builtin" / "alpha", "alpha")
    write_manifest(tmp_path / "user" / "beta", "beta")
    register(site, "gamma-dist", "gamma = gamma_pkg:main", "gamma_pkg", manifest_text("gamma"))
    pinned = (
        f'[providers]\nmanifests = [{{ path = "beta/benchhand-provider.toml", sha256 = "{"1" * 64}" }}]\n'
    )
    loaded = load(tmp_path, pinned)  # the loader hashes the file it reads; discovery hashes nothing
    for algorithm in ("sha256", "sha1", "md5", "sha512", "blake2b", "new", "file_digest"):
        monkeypatch.setattr(hashlib, algorithm, forbidden)
    found = discover_loaded(tmp_path, site, loaded)
    assert names(found) == ["alpha", "beta", "gamma"]
    for provider in found.providers:
        result = launch(provider)
        assert isinstance(result, ProviderFailure)
        assert result.code == "infra.provider.spawn_failed"
    assert len(attempts) == 3


def test_the_default_roots_are_the_server_environments_site_packages() -> None:
    import sysconfig

    assert Path(sysconfig.get_paths()["purelib"]).resolve() in discovery_module.provider_roots()
