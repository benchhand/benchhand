# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where a provider is found: built-in, settings, entry-point and CLI manifests, a manifest's validity and the precedence between sources (spec 010 B9; FR-001, FR-040, FR-042, FR-043)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import benchhand_core.providers.discovery as discovery_module
import pytest
from benchhand_core.providers.discovery import Source

from .support import codes, finding, listed, manifest_text, names, record_opens, register, run, write_manifest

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


def test_an_entry_point_installed_after_a_scan_is_found_when_the_site_folder_keeps_its_modification_time(
    tmp_path: Path, site: Path
) -> None:
    """``importlib.metadata`` caches a folder's listing by its modification time, which the file system rounds to a
    tick of a few milliseconds: a distribution installed within the tick of an earlier scan was never seen
    (bead bhn-0rek3). The time is put back here instead of waiting for a tick."""
    register(site, "first-dist", "first = first_pkg:main", "first_pkg", manifest_text("first"))
    assert names(run(tmp_path, site)) == ["first"]
    scanned = site.stat().st_mtime_ns
    register(site, "second-dist", "second = second_pkg:main", "second_pkg", manifest_text("second"))
    os.utime(site, ns=(scanned, scanned))
    assert names(run(tmp_path, site)) == ["first", "second"]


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
    opened = record_opens(monkeypatch)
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
    opened = record_opens(monkeypatch)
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


def test_a_requires_python_that_is_not_a_pep_440_specifier_refuses_the_manifest_and_names_the_field(
    tmp_path: Path, site: Path
) -> None:
    """uv takes a bare ``3.12``, but the host intersects the field with the supported range, which a bare version
    breaks (bhn-yy42e): the manifest is refused when it is read, and a specifier set beside it still loads."""
    bare = 'kind = "uv"\nrequires-python = "3.12"\ndependencies = ["x"]'
    ranged = 'kind = "uv"\nrequires-python = "~=3.12"\ndependencies = ["x"]'
    write_manifest(tmp_path / "user" / "bare", "bare", environment=bare)
    write_manifest(tmp_path / "user" / "ranged", "ranged", environment=ranged)
    found = run(tmp_path, site, listed("bare/benchhand-provider.toml", "ranged/benchhand-provider.toml"))
    assert names(found) == ["ranged"]
    invalid = finding(found, "infra.provider.manifest_invalid")
    assert invalid.subject == "providers.manifests bare/benchhand-provider.toml"
    assert "/environment/requires-python: isn't a PEP 440 version specifier" in invalid.message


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
