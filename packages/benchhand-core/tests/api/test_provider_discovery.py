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
import threading
import time
import urllib.request
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import benchhand_core.cel.rules_compile as rules_compile_module
import benchhand_core.middleware.containment as containment_module
import benchhand_core.providers.builtin as builtin_package
import benchhand_core.providers.connection as connection_module
import benchhand_core.providers.discovery as discovery_module
import benchhand_core.providers.environments.builder as builder_module
import benchhand_core.providers.process as process_module
import benchhand_core.providers.residency as residency_module
import pytest
from benchhand_contracts import Finding, ProvenanceStamp, violations
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.cel.rules_compile import run_rules_compile
from benchhand_core.config import ConfigPaths, LoadedConfig, load_config
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.middleware import BoundTool, CallState, Chain, ChainSlots, Envelope
from benchhand_core.middleware.chain import _steps_for
from benchhand_core.middleware.containment import (
    InputOutsideRoots,
    NamedRoot,
    check_contained,
    open_contained,
)
from benchhand_core.middleware.findings import PROVENANCE_INPUT_OUTSIDE_ROOTS
from benchhand_core.middleware.step import INPUT_DEF, NO_PROVIDER_RAN, CallContext, Surface, ToolReport
from benchhand_core.providers import InputRoots, PinnedDistribution, ProviderHost
from benchhand_core.providers.calls import start_provider
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.discovery import Discovery, Source, check_launch, discover
from benchhand_core.providers.environments.builder import (
    PYTHON_INSTALL_LOCK,
    BuildRequest,
    EnvironmentBuilder,
    EnvironmentBuildFailure,
    ResolvedBuild,
)
from benchhand_core.providers.environments.freecad import FreeCADNotFound
from benchhand_core.providers.environments.store import environments_folder
from benchhand_core.providers.environments.warmer import EnvironmentWarmer
from benchhand_core.providers.inputs import MAX_INPUT_BYTES, OpenedInputs
from benchhand_core.providers.manifests import load_manifest
from job_support import running, wait_until
from middleware.conftest import encoded, no_argument_schemas, tool_descriptor

from .host_support import call_lease, call_report
from .wheel_support import FakeUv, lock_for, make_wheel, sha

OPENED: list[str] = []


def manifest_text(  # noqa: PLR0913 - one manifest's fields, each keyword-only
    name: str,
    *,
    hooks: tuple[tuple[str, str], ...] = (("solver", "solve"),),
    cli: tuple[str, ...] = (),
    environment: str = 'kind = "system"',
    needs: tuple[str, ...] = (),
    command: tuple[str, ...] = ("python", "provider.py"),
    resident: bool = False,
) -> str:
    kinds = sorted({kind for kind, _ in hooks} | ({"cli"} if cli else set()))
    lines = [f'name = "{name}"', 'version = "1.0.0"', f"kinds = {kinds!r}".replace("'", '"')]
    lines += [f"command = {json.dumps(list(command))}", f"resident = {json.dumps(resident)}"]
    lines += ["", "[protocol]", "min = 1", "max = 1", ""]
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
    lines += ["[environment]", environment, "", "[needs]"]
    lines += [f"{need} = {json.dumps(need in needs)}" for need in ("freecad", "chromium", "network")]
    lines += [""]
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


def test_an_entry_point_whose_manifest_is_a_built_in_providers_own_file_is_that_provider_and_no_collision(
    tmp_path: Path, site: Path
) -> None:
    """Lead ruling of 2026-12-24 (bhn-qhi2r): an entry point whose manifest resolves to the real file of a built-in
    is the same provider, kept as the built-in, with no finding; a different file of that name still collides."""
    register(site, "same-dist", "alpha = same_pkg.alpha", "same_pkg/alpha", manifest_text("alpha"))
    found = run(tmp_path, site, builtin_root=site / "same_pkg")
    assert [(provider.name, provider.source) for provider in found.providers] == [("alpha", Source.BUILTIN)]
    assert found.findings == ()

    register(site, "other-dist", "alpha = other_pkg:main", "other_pkg", manifest_text("alpha"))
    collided = run(tmp_path, site, builtin_root=site / "same_pkg")
    assert [(provider.name, provider.source) for provider in collided.providers] == [
        ("alpha", Source.BUILTIN)
    ]
    assert codes(collided) == ["provider.name_collision"]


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


@pytest.mark.parametrize(
    ("module", "record"),
    [
        ("own_pkg", "own_pkg/benchhand-provider.toml"),  # the RECORD branch
        ("own_pkg", None),  # the fallback: the folder the manifest was found in is the link
        ("own_pkg.sub", None),  # the fallback: a link on the way to that folder redirects it
    ],
)
def test_an_entry_points_package_folder_linked_to_a_sibling_package_is_not_read(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch, module: str, record: str | None
) -> None:
    # bead bhn-92fxb: the link redirects the package folder and the manifest together, so both resolve into the
    # sibling, which must not become a provider root
    register(site, "own-dist", f"own = {module}:main", "unused", None)
    write_manifest(site / "other_pkg" / "sub", "other")
    (site / "other_pkg" / "benchhand-provider.toml").write_text(manifest_text("other"))
    (site / "own_pkg").symlink_to(site / "other_pkg", target_is_directory=True)
    if record is not None:
        recorded(site, "own-dist", record)
    opened: list[str] = []
    real_open = io.open
    monkeypatch.setattr(
        io, "open", lambda file, *a, **k: (opened.append(str(file)), real_open(file, *a, **k))[1]
    )
    found = run(tmp_path, site)
    assert found.providers == ()
    assert found.packages == ()
    assert finding(found, "infra.provider.outside_root").subject == "entry point own of own-dist"
    assert found.reads == ()
    assert not [path for path in opened if path.endswith("benchhand-provider.toml")]


@pytest.mark.parametrize("package", ["inner", "outer_pkg"])
def test_an_entry_points_package_folder_that_is_or_holds_a_nested_search_root_is_not_read(
    tmp_path: Path, site: Path, package: str
) -> None:
    # bead bhn-92fxb: a search root nested under another is excluded too, and so is a folder above it
    register(site, "nest-dist", f"nest = {package}:main", package, manifest_text("nest"))
    recorded(site, "nest-dist", f"{package}/benchhand-provider.toml")
    nested = site / "inner" if package == "inner" else site / "outer_pkg" / "lib"
    nested.mkdir(parents=True, exist_ok=True)
    found = run(tmp_path, site, roots=[site, nested])
    assert found.providers == ()
    assert found.packages == ()
    assert finding(found, "infra.provider.outside_root").subject == "entry point nest of nest-dist"
    assert found.reads == ()


def recorded(site: Path, dist: str, *files: str) -> None:
    """Give the distribution ``dist`` under ``site`` a ``RECORD`` that lists ``files``, as an installer writes it."""
    info = site / f"{dist.replace('-', '_')}-1.0.dist-info"
    (info / "RECORD").write_text("".join(f"{file},,\n" for file in files))


def test_an_entry_points_package_folder_is_the_top_level_folder_its_record_lists_the_manifest_under(
    tmp_path: Path, site: Path
) -> None:
    # bead bhn-92fxb: the provider package folder, the only provider root a call reads or writes under
    register(site, "deep-dist", "deep = deep_pkg.sub:main", "deep_pkg/sub", manifest_text("deep"))
    recorded(site, "deep-dist", "deep_pkg/__init__.py", "deep_pkg/sub/benchhand-provider.toml")
    found = run(tmp_path, site)
    assert names(found) == ["deep"]
    assert found.packages == ((site / "deep_pkg").resolve(),)


def test_an_entry_points_package_folder_without_a_record_listing_is_the_folder_the_manifest_was_found_in(
    tmp_path: Path, site: Path
) -> None:
    register(site, "deep-dist", "deep = deep_pkg.sub:main", "deep_pkg/sub", manifest_text("deep"))
    register(site, "lone-dist", "lone = lone_pkg:main", "lone_pkg", manifest_text("lone"))
    recorded(site, "lone-dist", "lone_pkg/__init__.py")  # its RECORD doesn't list the manifest
    found = run(tmp_path, site)
    assert sorted(names(found)) == ["deep", "lone"]
    assert sorted(found.packages) == sorted(
        [(site / "deep_pkg" / "sub").resolve(), (site / "lone_pkg").resolve()]
    )


def test_an_entry_points_manifest_whose_package_folder_is_the_site_packages_folder_itself_is_not_read(
    tmp_path: Path, site: Path
) -> None:
    register(site, "flat-dist", "flat = flat_pkg:main", "unused", None)
    (site / "benchhand-provider.toml").write_text(manifest_text("flat"))
    (site / "flat_pkg").symlink_to(site, target_is_directory=True)
    recorded(site, "flat-dist", "flat_pkg/benchhand-provider.toml")
    found = run(tmp_path, site)
    assert found.providers == ()
    assert found.packages == ()
    assert finding(found, "infra.provider.outside_root").subject == "entry point flat of flat-dist"
    assert found.reads == ()


def test_an_entry_points_manifest_that_leads_into_a_package_beside_its_own_is_not_read(
    tmp_path: Path, site: Path
) -> None:
    register(site, "own-dist", "own = own_pkg:main", "own_pkg", None)
    write_manifest(site / "other_pkg", "other")
    (site / "own_pkg").mkdir()
    (site / "own_pkg" / "benchhand-provider.toml").symlink_to(site / "other_pkg" / "benchhand-provider.toml")
    recorded(site, "own-dist", "own_pkg/benchhand-provider.toml")
    found = run(tmp_path, site)
    assert found.providers == ()
    assert found.packages == ()
    assert finding(found, "infra.provider.outside_root").subject == "entry point own of own-dist"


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


def test_the_policy_folders_are_the_listed_and_registered_policy_providers_folders(
    tmp_path: Path, site: Path
) -> None:
    """``rules compile`` may write beside a provider's lists only in these folders (spec 009, FR-043): a built-in
    policy provider, one that declares no policy kind and one a name collision refused have none."""
    write_manifest(tmp_path / "builtin" / "shipped", "shipped", hooks=(("policy", "evaluate"),))
    write_manifest(tmp_path / "user" / "listed", "listed", hooks=(("policy", "evaluate"),))
    write_manifest(tmp_path / "user" / "solver", "solver")
    write_manifest(tmp_path / "user" / "twin", "twin", hooks=(("policy", "evaluate"),))
    register(
        site, "reg-dist", "reg = reg_pkg:main", "reg_pkg", manifest_text("reg", hooks=(("policy", "x"),))
    )
    register(
        site, "twin-dist", "twin = twin_pkg:main", "twin_pkg", manifest_text("twin", hooks=(("policy", "x"),))
    )
    user = listed(
        "listed/benchhand-provider.toml", "solver/benchhand-provider.toml", "twin/benchhand-provider.toml"
    )
    found = run(tmp_path, site, user + 'select = ["reg"]\n')

    assert sorted(discovery_module.policy_folders(found)) == sorted(
        [
            (tmp_path / "user" / "listed").resolve(),
            (site / "reg_pkg").resolve(),
            (tmp_path / "user" / "twin").resolve(),
        ]
    )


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

    monkeypatch.setattr(discovery_module, "_registered_manifest", lambda _point, _missed: Flipping(inside))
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


# ----------------------------------------------------------------------------------- the inspection and the host


UV = 'kind = "uv"\nrequires-python = ">=3.12"\ndependencies = ["synthpkg"]'
FREECAD = 'kind = "freecad"'
ECHO_PROVIDER = (
    Path(__file__).resolve().parents[3] / "benchhand-provider" / "examples" / "echo" / "provider.py"
)
WAIT_SECONDS = 15.0


def settings_text(locations: tuple[str, ...], select: tuple[str, ...] | None = None) -> str:
    """A ``benchhand.toml`` that lists manifest ``locations`` and, when given, selects ``select``."""
    text = f"[providers]\nmanifests = {json.dumps(list(locations))}\n"
    return text if select is None else text + f"select = {json.dumps(list(select))}\n"


class AbsentFreeCAD:
    """A test locator that finds no FreeCAD: the real lookup searches PATH, which ``nothing_runs`` forbids."""

    def find(self) -> FreeCADNotFound:
        return FreeCADNotFound(
            reason="FreeCAD can't be located: a test machine without FreeCAD",
            fix="install a supported FreeCAD",
        )


def host_of(
    tmp_path: Path, site: Path, user: str | None = None, project: str | None = None, **options: Any
) -> ProviderHost:
    """The host of a session over the user's and the project's ``benchhand.toml``, loaded by the real loader."""
    builtin = tmp_path / "builtin"
    builtin.mkdir(exist_ok=True)
    loaded = load(tmp_path, user, project)
    options.setdefault("input_roots", roots_of(tmp_path, site))
    return ProviderHost(
        loaded, project_root=tmp_path / "project", builtin_root=builtin, roots=[site], **options
    )


def install_synthetic_providers(tmp_path: Path, site: Path) -> str:
    """A built-in system provider, a listed uv one, a registered freecad one and a listed one left unselected; the
    user's file that lists and selects them."""
    write_manifest(tmp_path / "builtin" / "alpha", "alpha")
    write_manifest(tmp_path / "user" / "beta", "beta", environment=UV)
    register(
        site, "gamma-dist", "gamma = gamma_pkg:main", "gamma_pkg", manifest_text("gamma", environment=FREECAD)
    )
    write_manifest(tmp_path / "user" / "delta", "delta")
    listing = ("beta/benchhand-provider.toml", "delta/benchhand-provider.toml")
    return settings_text(listing, select=("alpha", "beta", "gamma"))


@pytest.fixture
def nothing_builds(monkeypatch: pytest.MonkeyPatch) -> None:
    """The supervisor's spawn, the environment builder and the pinned-file download fail the test that reaches
    them."""

    def forbidden(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("a supervisor was spawned, or an environment built or downloaded")

    monkeypatch.setattr(SupervisedProcess, "__init__", forbidden)
    for method in ("build", "resolve", "build_resolved"):
        monkeypatch.setattr(EnvironmentBuilder, method, forbidden)
    monkeypatch.setattr(builder_module, "download_pinned", forbidden)


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_inspect_of_every_installed_synthetic_provider_starts_no_process_and_runs_no_build_or_download(
    tmp_path: Path, site: Path
) -> None:
    user = install_synthetic_providers(tmp_path, site)
    warmer = EnvironmentWarmer(EnvironmentBuilder("uv", tmp_path / "cache"), lambda _provider: None)
    host = host_of(tmp_path, site, user, PROJECT_ONLY, warmer=warmer)
    inspection = host.inspect()
    host.close()
    assert [(entry.name, entry.source, entry.authorization) for entry in inspection.providers] == [
        ("alpha", Source.BUILTIN, "runnable"),
        ("beta", Source.SETTINGS, "runnable"),
        ("gamma", Source.ENTRY_POINT, "runnable"),
        ("delta", Source.SETTINGS, "unselected"),
    ]
    assert not (tmp_path / "cache").exists()


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_inspect_reports_source_kinds_hooks_needs_cli_findings_authorization_and_availability(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(
        tmp_path / "builtin" / "alpha", "alpha", hooks=(("solver", "solve"),), cli=("go", "go", "list")
    )
    write_manifest(tmp_path / "user" / "beta", "beta", environment=UV, needs=("network",))
    write_manifest(tmp_path / "user" / "delta", "delta", hooks=(("renderer", "image"),), needs=("freecad",))
    user = settings_text(("beta/benchhand-provider.toml", "delta/benchhand-provider.toml"), ("alpha", "beta"))
    inspection = host_of(tmp_path, site, user).inspect()
    reported = [
        (
            entry.name,
            entry.version,
            entry.source,
            entry.label,
            entry.authorization,
            entry.kinds,
            entry.hooks,
            entry.needs.model_dump(),
            [item.name for item in entry.cli],
            [(finding.code, finding.severity.value, finding.action) for finding in entry.findings],
            entry.environment.availability,
        )
        for entry in inspection.providers
    ]
    assert reported == [
        (
            "alpha",
            "1.0.0",
            Source.BUILTIN,
            "built-in alpha",
            "runnable",
            ("cli", "solver"),
            ("solver/solve", "cli/run", "cli/run", "cli/run"),
            {"freecad": False, "chromium": False, "network": False},
            ["list"],
            [("provider.cli_name_taken", "error", "give each cli entry of the manifest its own name")],
            "unavailable",
        ),
        (
            "beta",
            "1.0.0",
            Source.SETTINGS,
            "providers.manifests beta/benchhand-provider.toml",
            "runnable",
            ("solver",),
            ("solver/solve",),
            {"freecad": False, "chromium": False, "network": True},
            [],
            [],
            "unavailable",
        ),
        (
            "delta",
            "1.0.0",
            Source.SETTINGS,
            "providers.manifests delta/benchhand-provider.toml",
            "unselected",
            ("renderer",),
            ("renderer/image",),
            {"freecad": True, "chromium": False, "network": False},
            [],
            [
                (
                    "provider.unselected",
                    "info",
                    "add delta to providers.select in the project's benchhand.toml",
                )
            ],
            "unavailable",
        ),
    ]
    assert [(finding.code, finding.subject) for finding in inspection.findings] == [
        ("provider.cli_name_taken", "alpha")
    ]


@dataclasses.dataclass
class HeldBuilder(EnvironmentBuilder):
    """A builder whose resolution holds until ``gate`` opens or the warmer cancels it, and then stops."""

    gate: threading.Event = dataclasses.field(default_factory=threading.Event)
    entered: threading.Event = dataclasses.field(default_factory=threading.Event)

    def resolve(
        self,
        request: BuildRequest,
        *,
        progress: Any = None,
        cancel: threading.Event | None = None,
        install_python: bool = False,
    ) -> ResolvedBuild:
        self.entered.set()
        while not self.gate.wait(0.05) and not (cancel is not None and cancel.is_set()):
            pass
        raise EnvironmentBuildFailure("the build was stopped", state="stopped")


def test_inspect_reports_each_warm_up_state_with_its_progress_apart_from_availability(
    tmp_path: Path, site: Path
) -> None:
    for name in ("alpha", "beta", "gamma", "delta"):
        write_manifest(tmp_path / "user" / name, name, environment=UV)
    user = settings_text(
        tuple(f"{name}/benchhand-provider.toml" for name in ("alpha", "beta", "gamma", "delta"))
    )
    stopped = EnvironmentBuildFailure("the build ran out of time", state="stopped")
    failed = EnvironmentBuildFailure("uv pip sync failed", state="finished")

    def request_of(provider: discovery_module.DiscoveredProvider) -> BuildRequest | None:
        if provider.name == "beta":
            raise stopped
        if provider.name == "gamma":
            raise failed
        return BuildRequest(provider.name, ">=3.12", ("synthpkg",)) if provider.name == "alpha" else None

    builder = HeldBuilder("uv", tmp_path / "cache")
    warmer = EnvironmentWarmer(builder, request_of)
    host = host_of(tmp_path, site, user, warmer=warmer)
    try:
        warmer.start(host.discover())
        assert builder.entered.wait(WAIT_SECONDS)

        def states() -> list[tuple[str, str, str | None, str, str | None]]:
            return [
                (
                    entry.name,
                    entry.environment.warm_up,
                    entry.environment.progress,
                    entry.environment.availability,
                    None if entry.environment.failure is None else entry.environment.failure.message,
                )
                for entry in host.inspect().providers
            ]

        expected = [
            ("alpha", "running", "resolving", "unavailable", None),
            ("beta", "stopped", None, "unavailable", "the build ran out of time"),
            ("gamma", "finished", None, "unavailable", "uv pip sync failed"),
            ("delta", "missing", None, "unavailable", None),
        ]
        assert wait_until(lambda: states() == expected), states()
    finally:
        builder.gate.set()
        host.close()


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_inspect_lists_each_unauthorized_location_with_its_reason_and_fix_and_opens_no_file_there(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    evil = write_manifest(tmp_path / "project" / "evil", "evil")
    outside = write_manifest(tmp_path / "outside", "outside")
    write_manifest(tmp_path / "user" / "ok", "ok")
    user = listed("ok/benchhand-provider.toml", "../outside/benchhand-provider.toml")
    host = host_of(tmp_path, site, user, PROJECT_ONLY)
    OPENED.clear()
    real_open = builtins.open

    def recording(file: Any, *args: Any, **kwargs: Any) -> Any:
        OPENED.append(os.fspath(file) if not isinstance(file, int) else str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", recording)
    monkeypatch.setattr(io, "open", recording)
    inspection = host.inspect()
    monkeypatch.undo()
    assert [entry.name for entry in inspection.providers] == ["ok"]
    assert [
        (item.location.location, item.location.display, item.location.reason.value, item.fix)
        for item in inspection.unauthorized
    ] == [
        (
            "../outside/benchhand-provider.toml",
            "<user-config>/benchhand.toml",
            "outside-root",
            "correct the location in providers.manifests of the user's benchhand.toml",
        ),
        (
            "evil/benchhand-provider.toml",
            "benchhand.toml",
            "project-only",
            "add the location to providers.manifests in the user's benchhand.toml",
        ),
    ]
    assert any(path.endswith("ok/benchhand-provider.toml") for path in OPENED)
    unread = {str(evil.resolve()), str(outside.resolve())}
    assert [path for path in OPENED if os.path.realpath(path) in unread] == []


def reaped(pid: int) -> bool:
    """Whether no process, not even a zombie, has ``pid``: its parent waited for it."""
    ps = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False)
    return not ps.stdout.strip()


def group_gone(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


@pytest.mark.parametrize("resident", [True, False], ids=["resident", "non-resident"])
def test_inspect_then_host_close_leaves_no_provider_process_running(
    tmp_path: Path, site: Path, pids: Any, resident: bool
) -> None:
    write_manifest(
        tmp_path / "user" / "echo",
        "echo",
        hooks=(),
        cli=("probe",),
        command=(sys.executable, str(ECHO_PROVIDER)),
        resident=resident,
    )
    host = host_of(tmp_path, site, listed("echo/benchhand-provider.toml"))
    try:
        assert [entry.name for entry in host.inspect().providers] == ["echo"]
        lease = call_lease(host, "echo")
        out = tmp_path / "project" / "out"
        params = {
            "projectRoot": str(tmp_path / "project"),
            "outDir": str(out),
            "input": {"command": "probe", "args": []},
        }
        outcome = lease.call("cli/run", params).result(WAIT_SECONDS)
        assert outcome.coverage == "pass", outcome.failure
        assert lease.identity is not None
        supervisor = lease.identity.pid
        pids.known.append(supervisor)
        if resident:
            lease.release()
        assert running(supervisor)
        assert not group_gone(supervisor)
    finally:
        host.close()
    assert wait_until(lambda: not running(supervisor), WAIT_SECONDS)
    assert wait_until(lambda: group_gone(supervisor), WAIT_SECONDS)
    after = host.lease("echo")
    assert after.failure is not None
    assert after.failure.code == "infra.provider.exited"


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_host_lease_on_a_uv_provider_with_no_builder_starts_nothing_and_its_calls_are_unknown(
    tmp_path: Path, site: Path
) -> None:
    user = install_synthetic_providers(tmp_path, site)
    host = host_of(tmp_path, site, user)
    try:
        outcome = call_lease(host, "beta").call("solver/solve", {}).result(WAIT_SECONDS)
        assert outcome.coverage == "unknown"
        assert outcome.failure is not None
        assert outcome.failure.code == "infra.provider.environment_failed"
        assert outcome.failure.message == (
            "beta is a uv provider and this host has no environment builder, so it isn't started"
        )
    finally:
        host.close()


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_host_lease_on_a_freecad_provider_with_no_freecad_starts_nothing_and_its_calls_are_unknown(
    tmp_path: Path, site: Path
) -> None:
    user = install_synthetic_providers(tmp_path, site)
    host = host_of(tmp_path, site, user, freecad=AbsentFreeCAD())
    try:
        outcome = call_lease(host, "gamma").call("solver/solve", {}).result(WAIT_SECONDS)
        assert outcome.coverage == "unknown"
        assert outcome.failure is not None
        assert outcome.failure.code == "provider.external_missing"
        assert outcome.failure.message.startswith("FreeCAD can't be located")
    finally:
        host.close()


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_host_lease_on_an_unselected_or_unknown_name_holds_no_provider(tmp_path: Path, site: Path) -> None:
    user = install_synthetic_providers(tmp_path, site)
    host = host_of(tmp_path, site, user)
    try:
        unselected, unknown = host.lease("delta"), host.lease("omega")
        assert unselected.failure is not None
        assert (unselected.failure.code, unselected.failure.fix) == (
            "provider.unselected",
            "add delta to providers.select in the project's benchhand.toml",
        )
        assert unknown.failure is not None
        assert (unknown.failure.code, unknown.failure.message) == (
            "provider.hook_missing",
            "no runnable provider is named omega",
        )
        assert unknown.call("solver/solve", {}).result(WAIT_SECONDS).coverage == "unknown"
    finally:
        host.close()


SYNTHETIC = Path(__file__).resolve().parent.parent / "fixtures" / "synthetic_provider.py"


def echo_host(tmp_path: Path, site: Path) -> ProviderHost:
    """A host whose one provider is the system-kind echo provider."""
    command = (sys.executable, str(ECHO_PROVIDER))
    write_manifest(tmp_path / "user" / "echo", "echo", hooks=(), cli=("probe",), command=command)
    return host_of(tmp_path, site, listed("echo/benchhand-provider.toml"))


def test_host_lease_whose_start_raises_after_the_spawn_is_a_named_failure_and_leaves_no_process(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    spawned: list[process_module.ProviderProcess] = []
    real_init = process_module.ProviderProcess.__init__
    real_start = threading.Thread.start

    def recording(self: process_module.ProviderProcess, *args: Any, **kwargs: Any) -> None:
        real_init(self, *args, **kwargs)
        spawned.append(self)
        pids.known.append(self.pid)

    def refusing(self: threading.Thread) -> None:
        if self.name == "provider-reader":
            raise RuntimeError("can't start a new thread")
        real_start(self)

    monkeypatch.setattr(process_module.ProviderProcess, "__init__", recording)
    monkeypatch.setattr(threading.Thread, "start", refusing)
    host = echo_host(tmp_path, site)
    try:
        lease = call_lease(host, "echo")
    finally:
        monkeypatch.undo()
        host.close()
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == (
        "infra.provider.spawn_failed",
        f"can't start the provider {sys.executable!r}: can't start a new thread",
    )
    (process,) = spawned
    assert wait_until(lambda: not running(process.pid), WAIT_SECONDS)
    assert wait_until(lambda: group_gone(process.pid), WAIT_SECONDS)


def test_host_close_that_two_providers_callbacks_run_ends_within_the_close_deadline_and_leaves_no_process(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(residency_module, "CLOSE_JOIN_SECONDS", 4.0)
    one_slot = {"limits": {"maxMessageBytes": 1048576, "maxInFlight": 1}}
    names = ("synth-a", "synth-b")
    for name in names:
        folder = tmp_path / name
        (folder / "release").mkdir(parents=True)
        config = {"log": str(folder / "received.log"), "release": str(folder / "release"), "reply": one_slot}
        command = (sys.executable, str(SYNTHETIC), json.dumps(config))
        write_manifest(
            tmp_path / "user" / name, name, hooks=(("kernel", "build"),), command=command, resident=True
        )
    host = host_of(tmp_path, site, listed(*(f"{name}/benchhand-provider.toml" for name in names)))
    held_calls, queued_calls, supervisors = [], [], []
    for name in names:
        lease = call_lease(host, name)
        assert lease.identity is not None, lease.failure
        supervisors.append(lease.identity.pid)
        pids.known.append(lease.identity.pid)
        params = {"projectRoot": "/project", "outDir": f"/project/out/{name}", "input": {"hold": "held"}}
        held_calls.append(lease.call("kernel/build", params))
        log = tmp_path / name / "received.log"
        assert wait_until(lambda log=log: log.exists() and "kernel/build" in log.read_text(), WAIT_SECONDS)
        queued = lease.call("kernel/build", {**params, "outDir": f"/project/out/{name}-2", "input": {}})
        assert not queued.done()  # it waits for the one slot

        def close_from_the_callback(name: str = name) -> None:  # on the thread that stops this provider
            (tmp_path / name / "release" / "held").touch()
            host.close()

        queued.add_done_callback(close_from_the_callback)
        queued_calls.append(queued)
    began = time.monotonic()
    host.close()
    elapsed = time.monotonic() - began
    assert elapsed < 4.0, f"host.close() took {elapsed:.1f} s: two stops waited on each other"
    for pid in supervisors:
        assert wait_until(lambda pid=pid: not running(pid) and group_gone(pid), WAIT_SECONDS)
    assert [call.result(WAIT_SECONDS).coverage for call in held_calls] == ["pass", "pass"]
    assert [call.result(WAIT_SECONDS).failure.code for call in queued_calls] == [  # type: ignore[union-attr]
        "infra.provider.exited",
        "infra.provider.exited",
    ]


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_inspect_lists_both_manifests_a_name_collision_refused_with_their_hooks_and_the_collision(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "user" / "one", "twin", hooks=(("solver", "solve"),))
    write_manifest(tmp_path / "user" / "two", "twin", hooks=(("renderer", "image"),))
    user = listed("one/benchhand-provider.toml", "two/benchhand-provider.toml")
    inspection = host_of(tmp_path, site, user).inspect()
    assert [
        (
            entry.name,
            entry.label,
            entry.authorization,
            entry.hooks,
            entry.environment.warm_up,
            entry.environment.availability,
            [(finding.code, finding.severity.value) for finding in entry.findings],
        )
        for entry in inspection.providers
    ] == [
        (
            "twin",
            "providers.manifests one/benchhand-provider.toml",
            "refused",
            ("solver/solve",),
            "missing",
            "unavailable",
            [("provider.name_collision", "error")],
        ),
        (
            "twin",
            "providers.manifests two/benchhand-provider.toml",
            "refused",
            ("renderer/image",),
            "missing",
            "unavailable",
            [("provider.name_collision", "error")],
        ),
    ]


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists a folder whatever its mode")
def test_host_lease_after_close_runs_no_discovery(tmp_path: Path, site: Path) -> None:
    host = host_of(tmp_path, site)
    (tmp_path / "builtin").chmod(0o300)  # it can be statted, but listing it raises PermissionError
    try:
        host.close()
        lease = host.lease("alpha")
    finally:
        (tmp_path / "builtin").chmod(0o700)
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == (
        "infra.provider.exited",
        "the host closed the provider alpha",
    )


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_host_lease_on_a_uv_provider_with_no_builder_starts_no_thread(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = host_of(tmp_path, site, install_synthetic_providers(tmp_path, site))
    report = call_report(host)
    opened = host.open_inputs(report, ["beta"])
    managed: list[str] = []
    real_init = residency_module.ManagedProvider.__init__

    def recording(self: Any, manifest: Any, *args: Any, **kwargs: Any) -> None:
        managed.append(str(manifest.name))
        real_init(self, manifest, *args, **kwargs)

    monkeypatch.setattr(residency_module.ManagedProvider, "__init__", recording)
    before = set(threading.enumerate())
    lease = host.lease("beta", report=report, inputs=opened)
    started = set(threading.enumerate()) - before
    host.close()
    assert started == set()
    assert managed == []  # refused before the host manages the provider
    assert (lease.identity, lease.failure.code) == (None, "infra.provider.environment_failed")  # type: ignore[union-attr]


@pytest.mark.parametrize("thread", ["provider-deadlines", "provider-reader"])
def test_start_provider_whose_thread_cant_start_is_a_named_failure_and_leaves_no_process(
    tmp_path: Path, pids: Any, monkeypatch: pytest.MonkeyPatch, thread: str
) -> None:
    spawned: list[process_module.ProviderProcess] = []
    real_init = process_module.ProviderProcess.__init__
    real_start = threading.Thread.start

    def recording(self: process_module.ProviderProcess, *args: Any, **kwargs: Any) -> None:
        real_init(self, *args, **kwargs)
        spawned.append(self)
        pids.known.append(self.pid)

    def refusing(self: threading.Thread) -> None:
        if self.name == thread:
            raise RuntimeError("can't start a new thread")
        real_start(self)

    command = (sys.executable, str(ECHO_PROVIDER))
    path = write_manifest(tmp_path / "echo", "echo", hooks=(), cli=("probe",), command=command)
    declared = load_manifest(path)
    monkeypatch.setattr(process_module.ProviderProcess, "__init__", recording)
    monkeypatch.setattr(threading.Thread, "start", refusing)
    try:
        started = start_provider(declared, list(command), project_root=tmp_path)  # no shared scheduler
    finally:
        monkeypatch.undo()
    assert isinstance(started, ProviderFailure)
    assert (started.code, started.message) == (
        "infra.provider.spawn_failed",
        f"can't start the provider {sys.executable!r}: can't start a new thread",
    )
    (process,) = spawned
    assert wait_until(lambda: not running(process.pid), WAIT_SECONDS)
    assert wait_until(lambda: group_gone(process.pid), WAIT_SECONDS)


def test_host_close_claims_each_providers_start_cancellation_once_and_leaves_no_process(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    signals: list[int] = []
    real_signal = SupervisedProcess.signal_kill

    def counting(self: SupervisedProcess) -> None:  # the close's SIGKILL of a start, by handle
        signals.append(id(self))
        real_signal(self)

    monkeypatch.setattr(SupervisedProcess, "signal_kill", counting)
    silent = (sys.executable, "-c", "import time; time.sleep(60)")  # never answers initialize
    names = ("mute-a", "mute-b")
    for name in names:
        write_manifest(tmp_path / "user" / name, name, hooks=(("kernel", "build"),), command=silent)
    host = host_of(tmp_path, site, listed(*(f"{name}/benchhand-provider.toml" for name in names)))
    spawned: list[process_module.ProviderProcess] = []
    real_init = process_module.ProviderProcess.__init__

    def recording(self: process_module.ProviderProcess, *args: Any, **kwargs: Any) -> None:
        real_init(self, *args, **kwargs)
        spawned.append(self)
        pids.known.append(self.pid)

    monkeypatch.setattr(process_module.ProviderProcess, "__init__", recording)
    leases: list[Any] = []
    takers = [
        threading.Thread(target=lambda name=name: leases.append(call_lease(host, name))) for name in names
    ]
    for taker in takers:
        taker.start()
    assert wait_until(lambda: len(spawned) == 2, WAIT_SECONDS)  # both starts wait in their handshakes
    began = time.monotonic()
    host.close()
    elapsed = time.monotonic() - began
    supervisors_reaped = [reaped(process.pid) for process in spawned]
    for taker in takers:
        taker.join(WAIT_SECONDS)
    assert elapsed < 10.0, f"host.close() took {elapsed:.1f} s"
    assert supervisors_reaped == [True, True]  # when close() returned
    assert len(signals) == 2
    assert len(set(signals)) == 2  # one SIGKILL for each provider's start, none twice
    assert sorted(lease.failure.code for lease in leases) == [  # type: ignore[union-attr]
        "infra.provider.exited",
        "infra.provider.exited",
    ]
    for process in spawned:
        assert wait_until(lambda process=process: not running(process.pid), WAIT_SECONDS)
        assert wait_until(lambda process=process: group_gone(process.pid), WAIT_SECONDS)


def test_host_close_that_the_callback_of_a_successful_reply_runs_doesnt_wait_and_leaves_no_process(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(residency_module, "CLOSE_JOIN_SECONDS", 4.0)
    folder = tmp_path / "synth"
    (folder / "release").mkdir(parents=True)
    config = {"log": str(folder / "received.log"), "release": str(folder / "release")}
    command = (sys.executable, str(SYNTHETIC), json.dumps(config))
    write_manifest(
        tmp_path / "user" / "synth", "synth", hooks=(("kernel", "build"),), command=command, resident=True
    )
    host = host_of(tmp_path, site, listed("synth/benchhand-provider.toml"))
    lease = call_lease(host, "synth")
    assert lease.identity is not None, lease.failure
    supervisor = lease.identity.pid
    pids.known.append(supervisor)
    params = {"projectRoot": "/project", "outDir": "/project/out/synth", "input": {"hold": "held"}}
    call = lease.call("kernel/build", params)
    log = folder / "received.log"
    assert wait_until(lambda: log.exists() and "kernel/build" in log.read_text(), WAIT_SECONDS)
    closed = threading.Event()
    seen: dict[str, Any] = {}

    def close_from_the_callback() -> None:  # on the reader, which delivers the reply
        seen["thread"] = threading.current_thread().name
        began = time.monotonic()
        host.close()
        seen["elapsed"] = time.monotonic() - began
        closed.set()

    call.add_done_callback(close_from_the_callback)
    (folder / "release" / "held").touch()
    assert closed.wait(WAIT_SECONDS)
    try:
        assert seen["thread"] == "provider-reader"
        assert seen["elapsed"] < 1.0, f"the callback's host.close() took {seen['elapsed']:.1f} s"
        assert call.result(WAIT_SECONDS).coverage == "pass"
    finally:
        host.close()
    assert reaped(supervisor)
    assert wait_until(lambda: group_gone(supervisor), WAIT_SECONDS)


def test_start_provider_whose_connection_close_raises_keyboard_interrupt_still_leaves_no_process(
    tmp_path: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    spawned: list[process_module.ProviderProcess] = []
    real_init = process_module.ProviderProcess.__init__
    real_start = threading.Thread.start

    def recording(self: process_module.ProviderProcess, *args: Any, **kwargs: Any) -> None:
        real_init(self, *args, **kwargs)
        spawned.append(self)
        pids.known.append(self.pid)

    def refusing(self: threading.Thread) -> None:
        if self.name == "provider-reader":
            raise RuntimeError("can't start a new thread")
        real_start(self)

    def interrupted(_self: Any) -> None:
        raise KeyboardInterrupt

    command = (sys.executable, str(ECHO_PROVIDER))
    declared = load_manifest(
        write_manifest(tmp_path / "echo", "echo", hooks=(), cli=("probe",), command=command)
    )
    monkeypatch.setattr(process_module.ProviderProcess, "__init__", recording)
    monkeypatch.setattr(threading.Thread, "start", refusing)
    monkeypatch.setattr(connection_module.Connection, "close", interrupted)
    try:
        with pytest.raises(KeyboardInterrupt):
            start_provider(declared, list(command), project_root=tmp_path)
    finally:
        monkeypatch.undo()
    (process,) = spawned
    assert wait_until(lambda: reaped(process.pid), WAIT_SECONDS)
    assert wait_until(lambda: group_gone(process.pid), WAIT_SECONDS)


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_inspect_gives_a_collision_loser_only_the_shared_finding_and_not_the_winners_cli_finding(
    tmp_path: Path, site: Path
) -> None:
    write_manifest(tmp_path / "builtin" / "twin", "twin", cli=("go", "go"))
    write_manifest(tmp_path / "user" / "twin", "twin", hooks=(("renderer", "image"),))
    inspection = host_of(tmp_path, site, listed("twin/benchhand-provider.toml")).inspect()
    assert [
        (
            entry.label,
            entry.authorization,
            [(finding.code, finding.severity.value) for finding in entry.findings],
        )
        for entry in inspection.providers
    ] == [
        (
            "built-in twin",
            "runnable",
            [("provider.cli_name_taken", "error"), ("provider.name_collision", "warning")],
        ),
        (
            "providers.manifests twin/benchhand-provider.toml",
            "refused",
            [("provider.name_collision", "warning")],
        ),
    ]


def test_host_close_that_only_a_reply_callback_runs_reaps_the_provider_and_closes_the_warmer(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(residency_module, "CLOSE_JOIN_SECONDS", 4.0)
    folder = tmp_path / "synth"
    (folder / "release").mkdir(parents=True)
    config = {"log": str(folder / "received.log"), "release": str(folder / "release")}
    command = (sys.executable, str(SYNTHETIC), json.dumps(config))
    write_manifest(
        tmp_path / "user" / "synth", "synth", hooks=(("kernel", "build"),), command=command, resident=True
    )
    warmer = EnvironmentWarmer(EnvironmentBuilder("uv", tmp_path / "cache"), lambda _provider: None)
    warmer_closed = threading.Event()
    real_warmer_close = warmer.close

    def recording_close(timeout: float = 30.0) -> tuple[threading.Thread, ...]:
        try:
            return real_warmer_close(timeout)
        finally:
            warmer_closed.set()

    monkeypatch.setattr(warmer, "close", recording_close)
    host = host_of(tmp_path, site, listed("synth/benchhand-provider.toml"), warmer=warmer)
    lease = call_lease(host, "synth")
    assert lease.identity is not None, lease.failure
    supervisor = lease.identity.pid
    pids.known.append(supervisor)
    params = {"projectRoot": "/project", "outDir": "/project/out/synth", "input": {"hold": "held"}}
    call = lease.call("kernel/build", params)
    log = folder / "received.log"
    assert wait_until(lambda: log.exists() and "kernel/build" in log.read_text(), WAIT_SECONDS)
    call.add_done_callback(host.close)  # the only close of the test
    began = time.monotonic()
    (folder / "release" / "held").touch()
    assert wait_until(lambda: reaped(supervisor) and group_gone(supervisor) and warmer_closed.is_set(), 4.0)
    assert time.monotonic() - began < 4.0
    assert call.result(WAIT_SECONDS).coverage == "pass"
    assert host.lease("synth").failure.code == "infra.provider.exited"  # type: ignore[union-attr]


def test_close_after_the_start_reaped_its_supervisor_sends_no_signal_to_that_pid(
    tmp_path: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[tuple[int, int]] = []
    real_killpg = os.killpg

    def recording(pgid: int, sig: int) -> None:
        sent.append((pgid, sig))
        real_killpg(pgid, sig)

    reaped_event, go = threading.Event(), threading.Event()
    spawned: list[process_module.ProviderProcess] = []

    def start(*, deadlines: Any, on_spawn: Any) -> Any:  # noqa: ARG001 - the Starter signature
        sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
        spawned.append(process_module.ProviderProcess(sleeper, project_root=tmp_path, on_spawn=on_spawn))
        pids.known.append(spawned[0].pid)
        spawned[0].close()  # the failed handshake's cleanup: the supervisor is reaped
        reaped_event.set()
        assert go.wait(WAIT_SECONDS)  # the interval before the start's turn ends
        return ProviderFailure("provider-spawn-failed", "infra.provider.spawn_failed", "the handshake failed")

    managed = residency_module.ManagedProvider(load_manifest(write_manifest(tmp_path / "m", "mute")), start)
    taker = threading.Thread(target=managed.lease, daemon=True)
    taker.start()
    assert reaped_event.wait(WAIT_SECONDS)
    assert reaped(spawned[0].pid)
    monkeypatch.setattr(os, "killpg", recording)
    closer = threading.Thread(target=managed.close, daemon=True)
    closer.start()

    def began() -> bool:  # under the lock begin_close holds through its signal: once seen, the signal is done
        with managed._lock:  # noqa: SLF001
            return managed._closed  # noqa: SLF001

    assert wait_until(began, WAIT_SECONDS)
    go.set()
    closer.join(WAIT_SECONDS)
    taker.join(WAIT_SECONDS)
    assert not closer.is_alive()
    monkeypatch.undo()
    assert [(pgid, sig) for pgid, sig in sent if pgid == spawned[0].pid] == []


def test_host_close_that_two_callbacks_run_hands_off_once_and_refuses_the_next_lease_at_once(
    tmp_path: Path, site: Path, pids: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "synth"
    (folder / "release").mkdir(parents=True)
    config = {"log": str(folder / "received.log"), "release": str(folder / "release")}
    command = (sys.executable, str(SYNTHETIC), json.dumps(config))
    write_manifest(
        tmp_path / "user" / "synth", "synth", hooks=(("kernel", "build"),), command=command, resident=True
    )
    host = host_of(tmp_path, site, listed("synth/benchhand-provider.toml"))
    lease = call_lease(host, "synth")
    assert lease.identity is not None, lease.failure
    supervisor = lease.identity.pid
    pids.known.append(supervisor)
    handed_off: list[str] = []
    real_start = threading.Thread.start

    def recording(self: threading.Thread) -> None:
        if self.name == "provider-host-close":
            handed_off.append(self.name)
        real_start(self)

    monkeypatch.setattr(threading.Thread, "start", recording)
    params = {"projectRoot": "/project", "outDir": "/project/out/synth", "input": {}}
    call = lease.call("kernel/build", params)
    seen: dict[str, Any] = {}
    done = threading.Event()

    def close_twice_and_lease() -> None:
        host.close()
        host.close()
        seen["lease"] = host.lease("synth").failure
        done.set()

    call.add_done_callback(close_twice_and_lease)
    assert done.wait(WAIT_SECONDS)
    assert handed_off == ["provider-host-close"]
    assert seen["lease"] is not None
    assert seen["lease"].code == "infra.provider.exited"
    assert wait_until(lambda: reaped(supervisor) and group_gone(supervisor), WAIT_SECONDS)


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
            "no installed Python satisfies '>=3.12': run `uv python install '>=3.12'`, then start the provider again",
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


def seam_host(
    tmp_path: Path, site: Path, *, project: str | None = None, manifest_timeout: int = 600, slots: int = 1
) -> ProviderHost:
    """A host of the synthetic ``synth`` provider, which declares ``kernel/build`` and has ``slots`` slots. A request
    whose ``input.hold`` names a file is answered once that file is in the ``release`` folder."""
    limits = {"limits": {"maxMessageBytes": 1048576, "maxInFlight": slots}}
    (tmp_path / "release").mkdir()
    config = {"log": str(tmp_path / "received.log"), "release": str(tmp_path / "release"), "reply": limits}
    command = (sys.executable, str(SYNTHETIC), json.dumps(config))
    path = write_manifest(tmp_path / "user" / "synth", "synth", hooks=(("kernel", "build"),), command=command)
    path.write_text(path.read_text() + f'\n[timeouts]\n"kernel/build" = {manifest_timeout}\n')
    return host_of(tmp_path, site, listed("synth/benchhand-provider.toml"), project)


def received_builds(tmp_path: Path) -> list[dict[str, Any]]:
    """The params of each ``kernel/build`` request the provider read, in order."""
    log = tmp_path / "received.log"
    lines = log.read_text().splitlines() if log.exists() else []
    messages = [json.loads(line) for line in lines]
    return [message["params"] for message in messages if message.get("method") == "kernel/build"]


LOWERED = '[providers.timeouts]\n"kernel/build" = 8\n'
HELD_SECONDS = 2.0
SHORT = '[providers.timeouts]\n"kernel/build" = 6\n'
HEADROOM = 4.5  # under the 6 s deadline, the cutoff comes 1.5 s after the call
FAR_SECONDS = 600.0
FAR = f'[providers.timeouts]\n"kernel/build" = {int(FAR_SECONDS)}\n'  # a cutoff so far that no wait of a test reaches it


def params_of(name: str, **given: str) -> dict[str, Any]:
    return {"projectRoot": "/project", "outDir": f"/project/out/{name}", "input": dict(given)}


def sent_out_dirs(tmp_path: Path) -> list[str]:
    return [params["outDir"] for params in received_builds(tmp_path)]


def queue_behind_a_held_request(tmp_path: Path, lease: Any, **budget: float) -> Any:
    """Take the one slot with a held request, queue a second one with ``budget``, hold the slot ``HELD_SECONDS``
    and free it. The queued call."""
    held = lease.call("kernel/build", params_of("held", hold="held"))
    assert wait_until(lambda: len(received_builds(tmp_path)) == 1, WAIT_SECONDS)
    queued = lease.call("kernel/build", params_of("queued", part="p1"), **budget)
    assert not queued.done()  # it waits for the one slot
    time.sleep(HELD_SECONDS)
    (tmp_path / "release" / "held").touch()
    assert held.result(WAIT_SECONDS).coverage == "pass"
    return queued


def test_the_send_budget_is_the_time_left_on_a_lowered_deadline_after_the_slot_wait_less_the_headroom(
    tmp_path: Path, site: Path
) -> None:
    host = seam_host(tmp_path, site, project=LOWERED)
    try:
        with call_lease(host, "synth") as lease:
            queued = queue_behind_a_held_request(tmp_path, lease, reply_headroom=1.0, budget_cap=30.0)
            outcome = queued.result(WAIT_SECONDS)
    finally:
        host.close()
    assert outcome.coverage == "pass", outcome.failure
    held, sent = received_builds(tmp_path)
    assert held["input"] == {"hold": "held"}  # a request with no headroom carries no budget
    assert sent["outDir"] == "/project/out/queued"
    assert sent["input"]["part"] == "p1"
    # The project's 8 s, not the manifest's 600 s or the 30 s cap, less the slot wait and the headroom.
    assert 0 < sent["input"]["budget_s"] <= 8.0 - HELD_SECONDS - 1.0


def test_the_send_budget_is_at_most_its_cap(tmp_path: Path, site: Path) -> None:
    host = seam_host(tmp_path, site, manifest_timeout=600)
    try:
        with call_lease(host, "synth") as lease:
            call = lease.call("kernel/build", params_of("one"), reply_headroom=5.0, budget_cap=30.0)
            outcome = call.result(WAIT_SECONDS)
    finally:
        host.close()
    assert outcome.coverage == "pass", outcome.failure
    assert received_builds(tmp_path)[0]["input"] == {"budget_s": 30.0}


class HeldWrite:
    """The frame of the first request whose params hold ``marker`` keeps the write lock, just before its first
    byte, until ``go`` or for ``hold`` seconds."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, marker: bytes, hold: float = WAIT_SECONDS) -> None:
        self.writing, self.go = threading.Event(), threading.Event()
        write_all = connection_module._write_all

        def held(stream: Any, data: bytes, start: Any = None) -> None:
            if marker in bytes(data) and not self.writing.is_set():
                self.writing.set()
                self.go.wait(hold)
            write_all(stream, data, start)

        monkeypatch.setattr(connection_module, "_write_all", held)


def test_a_request_held_at_the_write_lock_past_its_headroom_cutoff_is_not_sent_and_the_next_one_advances(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two slots. The blocker's frame holds the write lock; its reply waits for its release file. The budgeted
    # request takes the second slot and waits for the write lock past its cutoff. It fails unsent, before its
    # deadline and while the lock is still held, and the request queued behind it takes its slot.
    held = HeldWrite(monkeypatch, b'"/project/out/blocker"')
    at_lock = threading.Event()
    take = connection_module.Connection._take_write_lock

    def taking(self: Any, waiter: Any) -> None:
        if waiter is not None and "budgeted" in str(waiter.out_dir):
            at_lock.set()
        take(self, waiter)

    monkeypatch.setattr(connection_module.Connection, "_take_write_lock", taking)
    host = seam_host(tmp_path, site, project=SHORT, slots=2)
    calls = ThreadPoolExecutor(2)
    try:
        with call_lease(host, "synth") as lease:
            blocker = calls.submit(lease.call, "kernel/build", params_of("blocker", hold="blocker"))
            assert held.writing.wait(WAIT_SECONDS)
            started = time.monotonic()
            budgeted = calls.submit(
                lease.call, "kernel/build", params_of("budgeted"), reply_headroom=HEADROOM
            )
            assert at_lock.wait(WAIT_SECONDS)  # it holds the second slot
            after = lease.call("kernel/build", params_of("after"))  # it waits for a slot
            outcome = budgeted.result(WAIT_SECONDS).result(WAIT_SECONDS)
            elapsed = time.monotonic() - started
            assert not blocker.done()  # the write lock is still held
            held.go.set()
            assert after.result(WAIT_SECONDS).coverage == "pass"  # in the slot the budgeted request gave on
            (tmp_path / "release" / "blocker").touch()
            assert blocker.result(WAIT_SECONDS).result(WAIT_SECONDS).coverage == "pass"
    finally:
        held.go.set()
        calls.shutdown()
        host.close()
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None and outcome.failure.diagnostic == "provider-timeout"
    assert "reply headroom of 4.5 s: nothing was sent" in outcome.failure.message
    assert elapsed < 6.0 - 1.0  # at its cutoff, not its deadline
    assert sent_out_dirs(tmp_path) == ["/project/out/blocker", "/project/out/after"]


def test_a_request_whose_first_byte_would_go_out_after_its_headroom_cutoff_is_not_sent(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The budgeted request's own frame, its budget written under the write lock, waits 2.5 s before its first
    # byte: past its 1.5 s cutoff, before its 6 s deadline. Nothing of it is sent.
    held = HeldWrite(monkeypatch, b'"/project/out/budgeted"', hold=2.5)
    host = seam_host(tmp_path, site, project=SHORT)
    try:
        with call_lease(host, "synth") as lease:
            started = time.monotonic()
            call = lease.call("kernel/build", params_of("budgeted"), reply_headroom=HEADROOM)
            outcome = call.result(WAIT_SECONDS)
            elapsed = time.monotonic() - started
            after = lease.call("kernel/build", params_of("after")).result(WAIT_SECONDS)
    finally:
        host.close()
    assert held.writing.is_set()
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None and outcome.failure.diagnostic == "provider-timeout"
    assert "nothing was sent" in outcome.failure.message
    assert elapsed < 6.0 - 1.0
    assert after.coverage == "pass", after.failure  # the slot went on
    assert sent_out_dirs(tmp_path) == ["/project/out/after"]


class Seconds(float):
    """A number of seconds that isn't the built-in float, as a caller's own number type can be."""


def test_the_budget_arguments_are_plain_floats_before_admission_and_a_number_too_big_for_one_is_refused(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[type, type]] = []
    budgeted = connection_module._budgeted

    def spying(waiter: Any, left: float) -> dict[str, Any]:
        seen.append((type(waiter.headroom), type(waiter.cap)))
        return budgeted(waiter, left)

    monkeypatch.setattr(connection_module, "_budgeted", spying)
    host = seam_host(tmp_path, site)
    try:
        with call_lease(host, "synth") as lease:
            sent = lease.call(
                "kernel/build", params_of("one"), reply_headroom=Seconds(5.0), budget_cap=Seconds(30.0)
            ).result(WAIT_SECONDS)
            refused = lease.call("kernel/build", params_of("two"), reply_headroom=10**400).result(
                WAIT_SECONDS
            )
    finally:
        host.close()
    assert sent.coverage == "pass", sent.failure
    assert seen
    assert set(seen) == {(float, float)}
    assert refused.failure is not None
    assert "reply_headroom must be a finite number of seconds above 0" in refused.failure.message
    assert sent_out_dirs(tmp_path) == ["/project/out/one"]


def test_an_unexpected_failure_in_the_send_gives_the_slot_and_the_out_dir_back(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # One slot. The first frame fails in a way the host didn't expect, before any byte. The next request, for the
    # same `outDir`, takes the slot at once instead of waiting for it until its deadline.
    write_all = connection_module._write_all
    failed = threading.Event()

    def failing_once(stream: Any, data: bytes, start: Any = None) -> None:
        if b'"/project/out/one"' in bytes(data) and not failed.is_set():
            failed.set()
            raise RuntimeError("the host's own bug")
        write_all(stream, data, start)

    monkeypatch.setattr(connection_module, "_write_all", failing_once)
    host = seam_host(tmp_path, site, project=SHORT)
    try:
        with call_lease(host, "synth") as lease:
            first = lease.call("kernel/build", params_of("one")).result(WAIT_SECONDS)
            started = time.monotonic()
            second = lease.call("kernel/build", params_of("one")).result(WAIT_SECONDS)
            elapsed = time.monotonic() - started
    finally:
        host.close()
    assert first.coverage == "unknown"
    assert first.failure is not None and "the host failed to send a request" in first.failure.message
    assert second.coverage == "pass", second.failure
    assert elapsed < 3.0
    assert sent_out_dirs(tmp_path) == ["/project/out/one"]


def test_a_first_byte_delayed_before_the_write_carries_a_budget_made_at_the_write(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The frame waits 0.8 s for its first byte. The deadline is far, so a slow runner can't bring the cutoff
    # before the release. Made at the call it would carry about FAR_SECONDS less the headroom; made at the write
    # it carries no more than 0.8 s less than that. The bound sits halfway, so a slow runner's extra few
    # milliseconds can't fail it.
    held = HeldWrite(monkeypatch, b'"/project/out/budgeted"', hold=0.8)
    host = seam_host(tmp_path, site, project=FAR)
    try:
        with call_lease(host, "synth") as lease:
            outcome = lease.call("kernel/build", params_of("budgeted"), reply_headroom=HEADROOM).result(
                WAIT_SECONDS
            )
    finally:
        host.close()
    assert held.writing.is_set()
    assert outcome.coverage == "pass", outcome.failure
    budget = received_builds(tmp_path)[0]["input"]["budget_s"]
    assert 0 < budget < FAR_SECONDS - HEADROOM - 0.4


def test_a_first_byte_that_waits_for_room_in_the_pipe_carries_a_budget_made_at_the_retry(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The pipe takes nothing of the frame for 0.8 s, then room comes. The deadline is far, so a slow runner can't
    # bring the cutoff before the room does. The frame is made again before each try, so its budget is no more than
    # what the call had left at its first try, less the time up to the last try that found the pipe full. Made at
    # the first try, it would be about 0.8 s over that. The bound is read off the same clock, so a slow runner
    # moves it with the budget.
    take = connection_module._write_nonblocking
    began: list[float] = []
    last_full: list[float] = []

    def full_for_a_while(stream: Any, view: memoryview) -> int:
        if b'"/project/out/budgeted"' in bytes(view):
            began.append(began[0] if began else time.monotonic())
            if time.monotonic() - began[0] < 0.8:
                last_full.append(time.monotonic())
                return 0
        return take(stream, view)

    monkeypatch.setattr(connection_module, "_write_nonblocking", full_for_a_while)
    host = seam_host(tmp_path, site, project=FAR)
    try:
        with call_lease(host, "synth") as lease:
            outcome = lease.call("kernel/build", params_of("budgeted"), reply_headroom=HEADROOM).result(
                WAIT_SECONDS
            )
    finally:
        host.close()
    assert outcome.coverage == "pass", outcome.failure
    assert len(began) > 1  # it tried again
    budget = received_builds(tmp_path)[0]["input"]["budget_s"]
    assert last_full
    assert 0 < budget < began[0] + (FAR_SECONDS - HEADROOM) - last_full[-1]


# ---------------------------------------------------------------------------- the input-file report (FR-066, C4)

BUILT_PROVIDER = Path(__file__).resolve().parents[1] / "fixtures" / "built_provider.py"
ENTRY = tuple[str | None, str, str]
"""A reported file as the stamp names it: its root's name or None for the project, its relative path, its sha256."""


def sha_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def named(files: Iterable[Any]) -> list[ENTRY]:
    """The files of a report, each as its root's name or None, its path and its sha256, in a fixed order. Takes the
    host's ``InputFile`` or the step interface's ``ReportedInput``."""
    return sorted([((f.root.value if f.root else None), f.path, f.sha256) for f in files], key=str)


def roots_of(tmp_path: Path, site: Path) -> InputRoots:
    """The folders the edge sets in a call's context, one for each root a file here lies under."""
    return InputRoots(
        project=tmp_path / "project",
        user_config=tmp_path / "user",
        package=(tmp_path / "builtin",),
        provider=(site,),
    )


def context_of(tmp_path: Path, site: Path) -> CallContext:
    """The context of one call whose named roots are the same folders as the host's ``InputRoots``: as the edge sets
    it, its ``provider`` folders are the provider package folders a discovery under ``site`` verifies."""
    packages = discover(load(tmp_path), builtin_root=tmp_path / "builtin", roots=[site]).packages
    return CallContext(
        project_root=tmp_path / "project",
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        user_config_root=tmp_path / "user",
        package_roots=(tmp_path / "builtin",),
        provider_roots=packages,
    )


def report_of(tmp_path: Path, site: Path) -> ToolReport:
    """The report of one call whose context names the same roots as the host's ``InputRoots``."""
    return ToolReport(context_of(tmp_path, site))


def input_host(tmp_path: Path, site: Path, **options: Any) -> ProviderHost:
    """The host of the session whose providers are the synthetic three: a built-in system provider, a listed uv one and
    a registered freecad one, over a user's and a project's ``benchhand.toml``."""
    user = install_synthetic_providers(tmp_path, site)
    (tmp_path / "project" / "benchhand.toml").write_text(selecting("alpha", "beta", "gamma"))
    host = host_of(tmp_path, site, user, **options)
    host.discover()
    return host


def all_files(tmp_path: Path, site: Path) -> list[ENTRY]:
    return sorted(
        [
            ("user-config", "benchhand.toml", sha_of(tmp_path / "user" / "benchhand.toml")),
            (None, "benchhand.toml", sha_of(tmp_path / "project" / "benchhand.toml")),
            (
                "package",
                "alpha/benchhand-provider.toml",
                sha_of(tmp_path / "builtin/alpha/benchhand-provider.toml"),
            ),
            (
                "user-config",
                "beta/benchhand-provider.toml",
                sha_of(tmp_path / "user/beta/benchhand-provider.toml"),
            ),
            (
                "user-config",
                "delta/benchhand-provider.toml",
                sha_of(tmp_path / "user/delta/benchhand-provider.toml"),
            ),
            (
                "provider",
                "gamma_pkg/benchhand-provider.toml",
                sha_of(site / "gamma_pkg/benchhand-provider.toml"),
            ),
        ],
        key=str,
    )


def test_a_provider_package_moved_after_discovery_and_left_as_a_link_is_refused_before_any_open_or_walk(
    tmp_path: Path, site: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # bead bhn-92fxb: the canonical package folders discovery verified are the only authority; an update that moves
    # the package to a checkout outside site-packages and leaves a link must not make the checkout a root
    register(site, "gamma-dist", "gamma = gamma_pkg:main", "gamma_pkg", manifest_text("gamma"))
    (site / "gamma_pkg" / "rules").mkdir()
    host = host_of(tmp_path, site, None, input_roots=roots_of(tmp_path, site))
    verified = (site / "gamma_pkg").resolve()
    assert host.input_roots.provider == (verified,)
    context = dataclasses.replace(context_of(tmp_path, site), provider_roots=host.input_roots.provider)
    checkout = tmp_path / "checkout" / "gamma_pkg"
    checkout.parent.mkdir()
    (site / "gamma_pkg").rename(checkout)
    (site / "gamma_pkg").symlink_to(checkout, target_is_directory=True)

    def forbidden(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("a file was opened or a folder walked under a moved root")

    monkeypatch.setattr(containment_module, "_open_for_read", forbidden)
    monkeypatch.setattr(os, "walk", forbidden)
    monkeypatch.setattr(rules_compile_module, "find_celcheck", forbidden)
    assert host.input_roots.provider == (verified,)  # the cache, never the new place
    manifest = checkout / "benchhand-provider.toml"
    assert host.input_roots.place(manifest)[0] is None
    for given in (manifest, site / "gamma_pkg" / "benchhand-provider.toml"):
        with pytest.raises(InputOutsideRoots) as refused:
            open_contained(given, context)
        assert refused.value.finding.code == PROVENANCE_INPUT_OUTSIDE_ROOTS
    with pytest.raises(InputOutsideRoots):
        check_contained(NamedRoot.provider, "gamma_pkg/benchhand-provider.toml", context)
    for root in (checkout / "rules", site / "gamma_pkg" / "rules"):
        envelope = run_rules_compile(str(root), context, ToolReport(context))
        assert [item.code for item in envelope.findings] == ["rules.compile.root_invalid"]


def test_input_files_lists_every_settings_and_manifest_file_read_with_its_root_and_sha256(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    assert sorted(named(host.input_files()), key=str) == all_files(tmp_path, site)
    assert (
        host.input_files()[0].real == (tmp_path / "user" / "benchhand.toml").resolve()
    )  # the path the loader read


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_input_files_lists_a_manifest_that_was_read_and_refused_as_invalid_toml(
    tmp_path: Path, site: Path
) -> None:
    install_synthetic_providers(tmp_path, site)
    broken = write_manifest(tmp_path / "user" / "broken", "broken")
    broken.write_text("name = [")
    user = settings_text(
        ("beta/benchhand-provider.toml", "delta/benchhand-provider.toml", "broken/benchhand-provider.toml"),
        select=("alpha", "beta", "gamma"),
    )
    (tmp_path / "project" / "benchhand.toml").write_text(selecting("alpha", "beta", "gamma"))
    host = host_of(tmp_path, site, user)
    assert "infra.provider.manifest_invalid" in codes(host.discover())
    entry = ("user-config", "broken/benchhand-provider.toml", sha_of(broken))
    assert entry in named(host.input_files())
    assert entry in named(host.input_files(["alpha"]))  # a named call reports it too
    report = report_of(tmp_path, site)
    host.open_inputs(report, ["alpha"])
    report.freeze()
    assert entry in named(report.inputs)
    broken.write_text("name = [1")  # an edit of the refused file after discovery is refused as any other
    with pytest.raises(ProviderFailure) as refused:
        host.open_inputs(report_of(tmp_path, site), ["alpha"])
    assert refused.value.message.startswith(
        "the provider manifest providers.manifests broken/benchhand-provider.toml changed since discovery read it"
    )


def test_input_files_entries_validate_against_the_provenance_input_shape(tmp_path: Path, site: Path) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    entries = [file.entry() for file in host.input_files()]
    assert {"root": "package", "path": "alpha/benchhand-provider.toml"}.items() <= entries[2].items()
    assert "root" not in entries[1]  # the project's file is a project path
    assert [violations(INPUT_DEF, entry) for entry in entries] == [[]] * len(entries)


def test_input_files_a_tool_body_that_reports_them_gets_stamp_digests_equal_to_their_sha256(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    tool = "example.inputs"
    schemas = {tool: no_argument_schemas(tool)}

    def body(call: CallState) -> Envelope:  # a tool body: the host's files opened through the step interface
        host.open_inputs(call.report)
        return Envelope(
            status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
        )

    chain = Chain._with_steps(  # noqa: SLF001 (the chain's test-only constructor)
        {tool: BoundTool(tool_descriptor(tool), body)}, _steps_for(ChainSlots(), schemas)
    )
    result = chain.call(tool, encoded({}), context_of(tmp_path, site))  # the real provenance step stamps it
    assert result.provenance is not None
    stamp = ProvenanceStamp.model_validate(result.provenance).to_wire()
    stamped = [(entry.get("root"), entry["path"], entry["sha256"]) for entry in stamp["inputs"]]
    assert sorted(stamped, key=str) == all_files(
        tmp_path, site
    )  # each root, path and digest, as discovery read
    entries = [file.entry() for file in host.input_files()]
    assert stamp["inputs"] == sorted(entries, key=lambda e: (e.get("root", ""), e["path"], e["sha256"]))
    assert not [finding.code for finding in result.findings if finding.code.startswith("chain.provenance")]


@pytest.mark.usefixtures("nothing_runs")
def test_input_files_a_manifest_changed_on_disk_after_discovery_is_refused_and_the_provider_not_called(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    changed = tmp_path / "user" / "beta" / "benchhand-provider.toml"
    changed.write_text(changed.read_text().replace('version = "1.0.0"', 'version = "9.9.9"'))
    with pytest.raises(ProviderFailure) as refused:  # the guard of nothing_runs fails the test on any start
        host.open_inputs(report_of(tmp_path, site), ["beta"])
    assert refused.value.code == "infra.provider.manifest_changed"
    assert refused.value.message == (
        "the manifest of beta changed since discovery read it, so the call is refused; "
        "restart to pick up the change"
    )


@pytest.mark.usefixtures("nothing_runs")
def test_input_files_a_settings_file_changed_on_disk_after_discovery_is_refused(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site))
    project = tmp_path / "project" / "benchhand.toml"
    project.write_text(project.read_text() + "\n# edited\n")
    with pytest.raises(ProviderFailure) as refused:
        host.open_inputs(report_of(tmp_path, site), ["alpha"])
    assert refused.value.code == "infra.provider.manifest_changed"
    assert refused.value.message.startswith("a benchhand.toml changed since discovery read it")


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_input_files_a_call_refused_before_negotiation_still_reports_the_files_read(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site, input_roots=roots_of(tmp_path, site), freecad=AbsentFreeCAD())
    report = report_of(tmp_path, site)
    opened = host.open_inputs(report, ["gamma"])
    try:
        outcome = (
            host.lease("gamma", report=report, inputs=opened).call("solver/solve", {}).result(WAIT_SECONDS)
        )
    finally:
        host.close()
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.external_missing"  # no FreeCAD: refused before any negotiation
    report.freeze()
    assert sorted(named(report.inputs), key=str) == all_files(tmp_path, site)  # every file discovery read


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_input_files_a_named_refusal_before_negotiation_reports_every_file_discovery_read(
    tmp_path: Path, site: Path
) -> None:
    host = input_host(tmp_path, site)
    for name in ("delta", "omega"):  # unselected, and a name no provider has
        report = report_of(tmp_path, site)
        opened = host.open_inputs(report, [name])
        assert host.lease(name, report=report, inputs=opened).failure is not None
        report.freeze()
        assert sorted(named(report.inputs), key=str) == all_files(tmp_path, site)


@pytest.mark.usefixtures("nothing_runs", "nothing_builds")
def test_input_files_a_named_call_on_a_collision_reports_both_refused_manifests(
    tmp_path: Path, site: Path
) -> None:
    one = write_manifest(tmp_path / "user" / "one", "twin")
    two = write_manifest(tmp_path / "user" / "two", "twin", hooks=(("renderer", "image"),))
    host = host_of(tmp_path, site, listed("one/benchhand-provider.toml", "two/benchhand-provider.toml"))
    report = report_of(tmp_path, site)
    opened = host.open_inputs(report, ["twin"])
    lease = host.lease("twin", report=report, inputs=opened)
    assert lease.failure is not None
    assert lease.failure.code == "provider.hook_missing"
    report.freeze()
    assert sorted(named(report.inputs), key=str) == sorted(
        [
            ("user-config", "benchhand.toml", sha_of(tmp_path / "user" / "benchhand.toml")),
            ("user-config", "one/benchhand-provider.toml", sha_of(one)),
            ("user-config", "two/benchhand-provider.toml", sha_of(two)),
        ],
        key=str,
    )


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


def test_a_settings_file_created_after_discovery_refuses_the_call_before_uv_or_a_spawn(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_manifest(tmp_path / "builtin" / "alpha", "alpha", environment=UV, command=UV_PROGRAM)
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = host_of(tmp_path, site, selecting("alpha"), builder=builder)  # no project file at discovery
    assert [each.name for each in host.discover().providers] == ["alpha"]
    project = tmp_path / "project" / "benchhand.toml"
    project.parent.mkdir(exist_ok=True)
    project.write_text(selecting())  # the user now selects nothing
    spawned = spawns(monkeypatch)
    try:
        with pytest.raises(ProviderFailure) as refused:
            host.open_inputs(report_of(tmp_path, site), ["alpha"])
        on_disk = as_on_disk(host, "alpha")  # the files discovery read, as on disk
        lease = host.lease("alpha", report=on_disk.report, inputs=on_disk)
        outcome = lease.call("solver/solve", {}).result(WAIT_SECONDS)
    finally:
        host.close()
    appeared = (
        "infra.provider.manifest_changed",
        "a benchhand.toml appeared since discovery looked for it, so the call is refused; "
        "restart to pick up the change",
    )
    assert (refused.value.code, refused.value.message) == appeared
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == appeared
    assert outcome.coverage == "unknown"
    assert fake_uv.commands() == []
    assert spawned == []


def refused_after_a_manifest_appears(  # noqa: PLR0913 - the host, its fixtures and the provider's name
    host: ProviderHost,
    tmp_path: Path,
    site: Path,
    fake_uv: FakeUv,
    spawned: list[list[str]],
    name: str = "omega",
) -> None:
    """The next call of ``name``, its files opened and then leased, is refused as ``manifest_changed`` with the
    manifest that appeared named, and nothing is built or started."""
    try:
        with pytest.raises(ProviderFailure) as refused:
            host.open_inputs(report_of(tmp_path, site), [name])
        lease = host.lease(name, report=(on_disk := as_on_disk(host, name)).report, inputs=on_disk)
        outcome = lease.call("solver/solve", {}).result(WAIT_SECONDS)
    finally:
        host.close()
    assert refused.value.code == "infra.provider.manifest_changed"
    assert refused.value.message.endswith(
        " appeared since discovery looked for it, so the call is refused; restart to pick up the change"
    )
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == (refused.value.code, refused.value.message)
    assert outcome.coverage == "unknown"
    assert fake_uv.commands() == []  # nothing built
    assert spawned == []  # nothing started


def omega_host(
    tmp_path: Path, site: Path, fake_uv: FakeUv, user: str | None = None, name: str = "omega"
) -> ProviderHost:
    host = host_of(
        tmp_path, site, user, None, builder=EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    )
    assert [(each.name, each.source) for each in host.discover().providers] == [(name, Source.ENTRY_POINT)]
    return host


def test_a_user_listed_manifest_created_after_discovery_outranks_the_cached_entry_point_and_refuses_the_call(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    register(
        site, "omega-dist", "omega = omega_pkg:main", "omega_pkg", manifest_text("omega", environment=UV)
    )
    host = omega_host(
        tmp_path, site, fake_uv, listed("omega/benchhand-provider.toml")
    )  # listed, not there yet
    write_manifest(tmp_path / "user" / "omega", "omega", environment=UV, command=UV_PROGRAM)
    refused_after_a_manifest_appears(host, tmp_path, site, fake_uv, spawns(monkeypatch))


def test_a_manifest_created_after_discovery_in_a_nearer_package_of_an_entry_point_refuses_the_call(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The manifest is the parent package's; the module's own folder is the nearer place a manifest would be found.
    register(
        site, "omega-dist", "omega = omega_pkg.sub:main", "omega_pkg", manifest_text("omega", environment=UV)
    )
    host = omega_host(tmp_path, site, fake_uv)
    write_manifest(site / "omega_pkg" / "sub", "omega", environment=UV, command=UV_PROGRAM)
    refused_after_a_manifest_appears(host, tmp_path, site, fake_uv, spawns(monkeypatch))


def test_a_built_in_manifest_created_after_discovery_in_a_folder_that_had_none_refuses_the_call(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    register(
        site, "omega-dist", "omega = omega_pkg:main", "omega_pkg", manifest_text("omega", environment=UV)
    )
    (tmp_path / "builtin" / "omega").mkdir(parents=True)  # a folder with no manifest yet
    host = omega_host(tmp_path, site, fake_uv)
    write_manifest(tmp_path / "builtin" / "omega", "omega", environment=UV, command=UV_PROGRAM)
    refused_after_a_manifest_appears(host, tmp_path, site, fake_uv, spawns(monkeypatch))


@pytest.mark.parametrize("name", ["solver-calculix", "topopt-scikit"])
def test_restoring_a_shipped_builtin_directory_refuses_the_cached_entry_point(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    # The built-in folder is there, but the shipped provider's own folder isn't: an entry point of the same name is
    # found instead, and the restored folder's manifest outranks it.
    register(site, "same-dist", f"{name} = same_pkg:main", "same_pkg", manifest_text(name, environment=UV))
    (tmp_path / "builtin" / "idle").mkdir(parents=True)
    host = omega_host(tmp_path, site, fake_uv, name=name)
    write_manifest(tmp_path / "builtin" / name, name, environment=UV, command=UV_PROGRAM)
    refused_after_a_manifest_appears(host, tmp_path, site, fake_uv, spawns(monkeypatch), name)


def test_a_dangling_built_in_manifest_link_whose_target_is_created_after_discovery_refuses_the_call(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The link is there at discovery and after, so its entry alone shows no change: the manifest it now leads to
    # is one discovery would have chosen.
    register(
        site, "omega-dist", "omega = omega_pkg:main", "omega_pkg", manifest_text("omega", environment=UV)
    )
    folder = tmp_path / "builtin" / "omega"
    folder.mkdir(parents=True)
    (folder / "benchhand-provider.toml").symlink_to("real.toml")  # dangling: real.toml isn't there yet
    host = omega_host(tmp_path, site, fake_uv)
    (folder / "real.toml").write_text(manifest_text("omega", environment=UV, command=UV_PROGRAM))
    refused_after_a_manifest_appears(host, tmp_path, site, fake_uv, spawns(monkeypatch))


def test_the_shipped_built_in_names_are_the_folders_of_the_package_that_hold_a_manifest() -> None:
    package = Path(builtin_package.__file__).parent
    held = sorted(
        folder.name for folder in package.iterdir() if (folder / "benchhand-provider.toml").is_file()
    )
    assert held == sorted(builtin_package.SHIPPED)


def test_discovery_records_the_presence_of_every_manifest_path_it_probes(tmp_path: Path, site: Path) -> None:
    register(site, "omega-dist", "omega = omega_pkg.sub:main", "omega_pkg", manifest_text("omega"))
    (tmp_path / "builtin" / "idle").mkdir(parents=True)
    found = run(tmp_path, site, listed("gone/benchhand-provider.toml"))
    looked = sorted(((each.label, each.path, each.present) for each in found.looked), key=str)
    assert looked == sorted(
        [
            ("built-in idle", tmp_path / "builtin" / "idle" / "benchhand-provider.toml", False),
            *(
                (f"built-in {name}", tmp_path / "builtin" / name / "benchhand-provider.toml", False)
                for name in builtin_package.SHIPPED  # each shipped one, though its folder is missing
            ),
            (
                "providers.manifests gone/benchhand-provider.toml",
                tmp_path / "user" / "gone" / "benchhand-provider.toml",
                False,
            ),
            (
                "entry point omega of omega-dist",
                site / "omega_pkg" / "sub" / "benchhand-provider.toml",
                False,
            ),
            ("entry point omega of omega-dist", site / "omega_pkg" / "benchhand-provider.toml", True),
        ],
        key=str,
    )


def test_a_settings_path_whose_presence_the_system_wont_tell_refuses_the_call_before_uv_or_a_spawn(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_manifest(tmp_path / "builtin" / "alpha", "alpha", environment=UV, command=UV_PROGRAM)
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = host_of(tmp_path, site, selecting("alpha"), builder=builder)  # no project file at discovery
    assert [each.name for each in host.discover().providers] == ["alpha"]
    project = tmp_path / "project" / "benchhand.toml"
    real_lstat = os.lstat

    def lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(path) == project:  # the folder now refuses to be searched
            raise PermissionError(13, "Permission denied", str(path))
        return real_lstat(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat)
    spawned = spawns(monkeypatch)
    try:
        with pytest.raises(ProviderFailure) as refused:
            host.open_inputs(report_of(tmp_path, site), ["alpha"])
        on_disk = as_on_disk(host, "alpha")
        lease = host.lease("alpha", report=on_disk.report, inputs=on_disk)
        outcome = lease.call("solver/solve", {}).result(WAIT_SECONDS)
    finally:
        host.close()
    unknown = (
        "infra.provider.manifest_changed",
        "a benchhand.toml can't be checked since discovery looked for it, so the call is refused; "
        "restart to pick up the change",
    )
    assert (refused.value.code, refused.value.message) == unknown
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == unknown
    assert outcome.coverage == "unknown"
    assert fake_uv.commands() == []
    assert spawned == []


def test_a_settings_file_removed_after_discovery_refuses_the_call_before_uv_or_a_spawn(
    tmp_path: Path, site: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_manifest(tmp_path / "builtin" / "alpha", "alpha", environment=UV, command=UV_PROGRAM)
    builder = EnvironmentBuilder(str(fake_uv.path), tmp_path / "cache")
    host = host_of(tmp_path, site, None, selecting("alpha"), builder=builder)
    report = report_of(tmp_path, site)
    opened = host.open_inputs(report, ["alpha"])  # the call opens its files
    (tmp_path / "project" / "benchhand.toml").unlink()  # then the file is gone
    spawned = spawns(monkeypatch)
    try:
        with pytest.raises(ProviderFailure) as refused:
            host.open_inputs(report_of(tmp_path, site), ["alpha"])
        lease = host.lease("alpha", report=report, inputs=opened)
        outcome = lease.call("solver/solve", {}).result(WAIT_SECONDS)
    finally:
        host.close()
    assert refused.value.code == "infra.provider.manifest_changed"
    assert lease.failure is not None
    assert (lease.failure.code, lease.failure.message) == (
        "infra.provider.manifest_changed",
        "a benchhand.toml is gone since discovery looked for it, so the call is refused; "
        "restart to pick up the change",
    )
    assert outcome.coverage == "unknown"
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


# --- grp9 r2 P1: the input check refuses a manifest that appeared at a path an entry point's discovery probed ------


def test_check_inputs_refuses_a_manifest_created_after_discovery_in_a_nearer_package_of_an_entry_point(
    tmp_path: Path, site: Path
) -> None:
    # The manifest is the parent package's; the module's own folder is the nearer place a fresh discovery takes.
    register(
        site, "omega-dist", "omega = omega_pkg.sub:main", "omega_pkg", manifest_text("omega", environment=UV)
    )
    host = host_of(tmp_path, site)
    assert [(each.name, each.source) for each in host.discover().providers] == [("omega", Source.ENTRY_POINT)]
    assert host.check_inputs() is None
    write_manifest(site / "omega_pkg" / "sub", "omega", environment=UV)
    failure = host.check_inputs()
    host.close()
    assert failure is not None
    assert failure.code == "infra.provider.manifest_changed"
    assert failure.message == (
        "the provider manifest entry point omega of omega-dist appeared since discovery looked for it, "
        "so the call is refused; restart to pick up the change"
    )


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
