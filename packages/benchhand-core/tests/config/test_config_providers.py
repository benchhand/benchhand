# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``providers`` table of ``benchhand.toml`` and the project authority rule: a project's file selects among the
manifest locations the user's file authorized, and can't register one by itself (spec 009, FR-061 and FR-062;
spec 010, FR-074; security S1). These tests stop at the loader's handoff; the launch-side check through spec
010's discovery is ``bhn-mol-rk7c.7``."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import UnknownSchemaError, violations
from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.provider.settings_schema import (
    BenchhandProviderSettingsProvisional,
    PinnedManifest,
)
from benchhand_core.config import (
    BENCHHAND_CONFIG_SCHEMA_ID,
    SETTINGS_INVALID_VALUE,
    SETTINGS_OUTSIDE_ROOTS,
    SETTINGS_PARSE_ERROR,
    SETTINGS_PROVIDER_OUTSIDE_ROOT,
    SETTINGS_PROVIDER_PIN_IGNORED,
    SETTINGS_PROVIDER_UNAUTHORIZED,
    SETTINGS_PROVIDER_UNRESOLVED,
    SETTINGS_UNKNOWN_KEY,
    SETTINGS_UNREADABLE,
    AuthorizedLocation,
    ConfigLayer,
    ConfigPaths,
    LoadedConfig,
    ProviderLocations,
    UnauthorizedLocation,
    UnauthorizedReason,
    load_config,
)
from benchhand_core.config.lines import Position
from benchhand_core.config.load import PROVIDER_SETTINGS_SCHEMA_ID
from benchhand_core.config.providers import _PIN_NOTICED, layer_selection
from benchhand_core.record.finding import Severity

PIN = "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a"
OTHER_PIN = "f" * 64
MANIFEST = "benchhand-provider.toml"


@pytest.fixture(autouse=True)
def _fresh_process_pin_notices() -> None:
    """Each test starts as a new process, so no earlier test has used up a pin notice."""
    _PIN_NOTICED.clear()


def _user_file(tmp_path: Path) -> Path:
    return tmp_path / "home" / ".config" / "benchhand" / "benchhand.toml"


def _project_file(tmp_path: Path) -> Path:
    return tmp_path / "project" / "benchhand.toml"


def _paths(tmp_path: Path, user: str | None = None, project: str | None = None) -> ConfigPaths:
    home = tmp_path / "home"
    user_file = _user_file(tmp_path)
    project_file = _project_file(tmp_path)
    for file, text in ((user_file, user), (project_file, project)):
        file.parent.mkdir(parents=True, exist_ok=True)
        if text is not None:
            file.write_text(text, encoding="utf-8")
    return ConfigPaths(user_file=user_file, project_file=project_file, home=home)


def _manifest(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / MANIFEST
    file.write_text('name = "solver-casadi"\n', encoding="utf-8")
    return file


def _assert_no_location_quoted(loaded: LoadedConfig[Any], *texts: str) -> None:
    for finding in loaded.findings:
        dumped = finding.model_dump_json()
        # A one- or two-character location, such as ".", would match any message, so only longer ones are checked.
        assert all(text not in dumped for text in texts if len(text) > 2), dumped


def test_the_table_loads_a_path_a_pin_and_deadline_overrides(tmp_path: Path) -> None:
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    pinned = _manifest(tmp_path / "providers" / "solver-casadi")
    _manifest(user_dir / "providers" / "kernel-local")
    user = (
        "[providers]\n"
        f'manifests = ["providers/kernel-local/{MANIFEST}", {{ path = "{pinned}", sha256 = "{PIN}" }}]\n'
        "hook_timeout_s = 600\n"
        '[providers.timeouts]\n"solver/solve" = 7200\n"solver-casadi:solver/solve" = 1800\n'
    )

    loaded = load_config(_paths(tmp_path, user=user))

    assert [(f.code, f.severity) for f in loaded.findings] == [(SETTINGS_PROVIDER_PIN_IGNORED, Severity.info)]
    providers = loaded.config.providers
    assert providers is not None
    assert providers.manifests == [
        f"providers/kernel-local/{MANIFEST}",
        PinnedManifest(path=str(pinned), sha256=PIN),
    ]
    assert providers.timeouts == {"solver/solve": 7200, "solver-casadi:solver/solve": 1800}
    assert (providers.hook_timeout_s, providers.long_hook_timeout_s) == (600, 3600)


def test_the_closed_table_refuses_a_bad_entry_per_file(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, project='[providers]\nmanifests = ["/abs.toml"]\nunknown = 1\n'))

    assert sorted((finding.code, finding.pointer) for finding in loaded.findings) == [
        (SETTINGS_INVALID_VALUE, "/providers/manifests/0"),
        ("settings.unknown_key", "/providers/unknown"),
    ]
    assert loaded.providers == ProviderLocations()


def test_project_only_manifest_location_not_handed_to_discovery(tmp_path: Path) -> None:
    project_dir = tmp_path / "project"
    plain = _manifest(project_dir / "providers" / "local")
    pinned = _manifest(tmp_path / "elsewhere" / "solver")
    written = f"./providers/x/../local/{MANIFEST}"
    project = (
        "[providers]\n"
        "manifests = [\n"
        f'  "{written}",\n'
        f'  {{ path = "{pinned}", sha256 = "{PIN}" }},\n'
        "]\n"
        '[providers.timeouts]\n"solver/solve" = 60\n'
    )
    paths = _paths(tmp_path, user="", project=project)

    loaded = load_config(paths)

    assert loaded.providers.authorized == ()
    # The list reaches the handoff unchanged: each location as the project's file wrote it.
    assert loaded.providers.unauthorized == (
        UnauthorizedLocation(
            written, _project_file(tmp_path), "benchhand.toml", UnauthorizedReason.PROJECT_ONLY
        ),
        UnauthorizedLocation(
            str(pinned), _project_file(tmp_path), "benchhand.toml", UnauthorizedReason.PROJECT_ONLY
        ),
    )
    assert [(f.code, f.severity, f.line, f.pointer) for f in loaded.findings] == [
        (SETTINGS_PROVIDER_UNAUTHORIZED, Severity.warning, 3, "/providers/manifests/0"),
        (SETTINGS_PROVIDER_UNAUTHORIZED, Severity.warning, 4, "/providers/manifests/1"),
    ]
    assert all("add its path to providers.manifests" in finding.message for finding in loaded.findings)
    assert all("provider trust" not in finding.message for finding in loaded.findings)
    _assert_no_location_quoted(loaded, written, str(pinned), str(plain), str(tmp_path))
    # The project's list never reaches the merged config; its deadline override does.
    assert loaded.config.providers is not None
    assert loaded.config.providers.manifests is None
    assert loaded.config.providers.timeouts == {"solver/solve": 60}


def test_user_authorized_location_handed_over(tmp_path: Path) -> None:
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    relative = _manifest(user_dir / "providers" / "kernel-local")
    pinned = _manifest(tmp_path / "providers" / "solver-casadi")
    user = (
        "[providers]\n"
        f'manifests = ["providers/kernel-local/{MANIFEST}", {{ path = "{pinned}", sha256 = "{PIN}" }}]\n'
    )
    # The project names the pinned provider too; that authorizes nothing and changes nothing.
    project = f'[providers]\nmanifests = [{{ path = "{pinned}", sha256 = "{OTHER_PIN}" }}]\n'
    paths = _paths(tmp_path, user=user, project=project)

    loaded = load_config(paths)

    assert [f.code for f in loaded.findings] == [SETTINGS_PROVIDER_PIN_IGNORED]
    assert loaded.providers == ProviderLocations(
        authorized=(
            AuthorizedLocation(
                f"providers/kernel-local/{MANIFEST}",
                _user_file(tmp_path),
                user_dir.resolve(),
                relative.resolve(),
            ),
            AuthorizedLocation(str(pinned), _user_file(tmp_path), pinned.parent.resolve(), pinned.resolve()),
        ),
    )
    assert loaded.config.providers is not None
    assert loaded.config.providers.manifests == [
        f"providers/kernel-local/{MANIFEST}",
        PinnedManifest(path=str(pinned), sha256=PIN),
    ]


def test_a_repeated_user_location_is_handed_over_once(tmp_path: Path) -> None:
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    manifest = _manifest(user_dir / "p")
    user = f'[providers]\nmanifests = ["p/{MANIFEST}", "./p/{MANIFEST}", "{manifest}"]\n'

    loaded = load_config(_paths(tmp_path, user=user))

    assert [location.location for location in loaded.providers.authorized] == [f"p/{MANIFEST}"]


def test_locations_through_a_link_are_one_provider_at_its_real_path(tmp_path: Path) -> None:
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    target = _manifest(tmp_path / "outside")
    user_dir.mkdir(parents=True)
    (user_dir / "dir").symlink_to(tmp_path / "outside", target_is_directory=True)
    user = f'[providers]\nmanifests = ["dir/{MANIFEST}", {{ path = "{target}", sha256 = "{PIN}" }}]\n'

    loaded = load_config(_paths(tmp_path, user=user))

    assert [f.code for f in loaded.findings] == [SETTINGS_PROVIDER_PIN_IGNORED]
    (authorized,) = loaded.providers.authorized
    assert authorized.path == target.resolve()


def test_a_config_path_with_dotdot_still_finds_its_own_provider(tmp_path: Path) -> None:
    paths = _paths(tmp_path, user=f'[providers]\nmanifests = ["{MANIFEST}"]\n')
    user_file = _user_file(tmp_path)
    target = _manifest(user_file.parent)
    (tmp_path / "work").mkdir()
    roundabout = tmp_path / "work" / ".." / user_file.relative_to(tmp_path)

    loaded = load_config(replace(paths, user_file=roundabout))

    assert loaded.findings == ()
    (authorized,) = loaded.providers.authorized
    assert authorized.path == target.resolve()


def _escape_by_dotdot(tmp_path: Path, user_dir: Path) -> str:
    _manifest(tmp_path / "outside")
    return f"../../../outside/{MANIFEST}"


def _absolute_with_dotdot(tmp_path: Path, user_dir: Path) -> str:
    _manifest(tmp_path / "outside")
    (tmp_path / "a").mkdir()
    return str(tmp_path / "a" / ".." / "outside" / MANIFEST)


def _the_root_itself(tmp_path: Path, user_dir: Path) -> str:
    return "."


@pytest.mark.parametrize(
    "escape",
    [
        _escape_by_dotdot,
        _absolute_with_dotdot,
        _the_root_itself,
    ],
)
def test_authorized_location_outside_root_refused(tmp_path: Path, escape) -> None:  # noqa: ANN001
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    user_dir.mkdir(parents=True)
    location = escape(tmp_path, user_dir)
    paths = _paths(tmp_path, user=f'[providers]\nmanifests = [{{ path = "{location}", sha256 = "{PIN}" }}]\n')

    loaded = load_config(paths)

    assert loaded.providers.authorized == ()
    assert loaded.providers.unauthorized == (
        UnauthorizedLocation(
            location,
            _user_file(tmp_path),
            "~/.config/benchhand/benchhand.toml",
            UnauthorizedReason.OUTSIDE_ROOT,
        ),
    )
    (finding,) = loaded.findings
    assert (finding.code, finding.severity) == (SETTINGS_PROVIDER_OUTSIDE_ROOT, Severity.error)
    assert finding.message.startswith("~/.config/benchhand/benchhand.toml line 2: providers.manifests[0] ")
    _assert_no_location_quoted(loaded, location, str(tmp_path))


def test_a_relative_config_path_still_refuses_a_climbing_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    user_dir.mkdir(parents=True)
    location = _escape_by_dotdot(tmp_path, user_dir)
    paths = _paths(tmp_path, user=f'[providers]\nmanifests = [{{ path = "{location}", sha256 = "{PIN}" }}]\n')
    monkeypatch.chdir(user_dir)

    loaded = load_config(replace(paths, user_file=Path("benchhand.toml")))

    assert loaded.providers.authorized == ()
    (finding,) = loaded.findings
    assert finding.code == SETTINGS_PROVIDER_OUTSIDE_ROOT


def test_a_location_that_cannot_be_resolved_is_refused_with_its_errno(tmp_path: Path) -> None:
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    user_dir.mkdir(parents=True)
    (user_dir / "loop").symlink_to(user_dir / "loop")
    user = f'[providers]\nmanifests = ["missing/{MANIFEST}", "loop"]\n'

    loaded = load_config(_paths(tmp_path, user=user))

    assert loaded.providers.authorized == ()
    assert [location.reason for location in loaded.providers.unauthorized] == [
        UnauthorizedReason.UNRESOLVED
    ] * 2
    assert [(finding.code, finding.message.split(": ", 1)[1]) for finding in loaded.findings] == [
        (
            SETTINGS_PROVIDER_UNRESOLVED,
            "providers.manifests[0] can't be resolved (ENOENT), so the provider stays unstarted",
        ),
        (
            SETTINGS_PROVIDER_UNRESOLVED,
            "providers.manifests[1] can't be resolved (ELOOP), so the provider stays unstarted",
        ),
    ]
    _assert_no_location_quoted(loaded, str(tmp_path))


def test_a_missing_user_location_does_not_block_the_others(tmp_path: Path) -> None:
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    first = _manifest(user_dir / "first")
    last = _manifest(tmp_path / "providers" / "last")
    missing = tmp_path / "providers" / "gone" / MANIFEST
    user = (
        "[providers]\nmanifests = [\n"
        f'  "first/{MANIFEST}",\n'
        f'  {{ path = "{missing}", sha256 = "{PIN}" }},\n'
        f'  {{ path = "{last}", sha256 = "{PIN}" }},\n'
        "]\n"
    )

    loaded = load_config(_paths(tmp_path, user=user))

    assert [location.path for location in loaded.providers.authorized] == [first.resolve(), last.resolve()]
    assert loaded.providers.unauthorized == (
        UnauthorizedLocation(
            str(missing),
            _user_file(tmp_path),
            "~/.config/benchhand/benchhand.toml",
            UnauthorizedReason.UNRESOLVED,
        ),
    )
    finding, _notice = sorted(loaded.findings, key=lambda f: f.severity != Severity.error)
    assert (finding.code, finding.severity) == (SETTINGS_PROVIDER_UNRESOLVED, Severity.error)
    assert finding.message == (
        "~/.config/benchhand/benchhand.toml line 4: providers.manifests[1] can't be resolved (ENOENT), "
        "so the provider stays unstarted"
    )


def test_a_relative_user_entry_resolves_against_the_user_file_directory(tmp_path: Path) -> None:
    # The contract's rule: a relative manifest path is relative to the file that holds it. The same relative path
    # in the project folder, or in the working directory, is never read for the user's entry.
    project_copy = _manifest(tmp_path / "project" / "providers" / "p")
    user = f'[providers]\nmanifests = ["providers/p/{MANIFEST}"]\n'

    loaded = load_config(_paths(tmp_path, user=user, project=""))
    assert loaded.providers.authorized == ()
    assert [location.reason for location in loaded.providers.unauthorized] == [UnauthorizedReason.UNRESOLVED]

    user_dir = tmp_path / "home" / ".config" / "benchhand"
    user_copy = _manifest(user_dir / "providers" / "p")
    loaded = load_config(_paths(tmp_path, user=user, project=""))
    (authorized,) = loaded.providers.authorized
    assert (authorized.root, authorized.path) == (user_dir.resolve(), user_copy.resolve())
    assert authorized.path != project_copy.resolve()


def test_a_finding_after_a_refused_item_points_at_its_own_line(tmp_path: Path) -> None:
    project = f'[providers]\nmanifests = [\n  7,\n  "p/{MANIFEST}",\n]\n'

    loaded = load_config(_paths(tmp_path, user="", project=project))

    assert [(f.code, f.line, f.pointer) for f in loaded.findings] == [
        (SETTINGS_INVALID_VALUE, 3, "/providers/manifests/0"),
        (SETTINGS_PROVIDER_UNAUTHORIZED, 4, "/providers/manifests/1"),
    ]
    # The message names the index the file wrote, as the pointer and the line do.
    assert loaded.findings[1].message.startswith("benchhand.toml line 4: providers.manifests[1] names ")
    assert [location.location for location in loaded.providers.unauthorized] == [f"p/{MANIFEST}"]


def test_a_refused_user_item_keeps_the_next_finding_on_its_written_index(tmp_path: Path) -> None:
    user = f'[providers]\nmanifests = [\n  7,\n  "missing/{MANIFEST}",\n]\n'

    loaded = load_config(_paths(tmp_path, user=user))

    finding = loaded.findings[1]
    assert (finding.code, finding.message) == (
        SETTINGS_PROVIDER_UNRESOLVED,
        "~/.config/benchhand/benchhand.toml line 4: providers.manifests[1] can't be resolved (ENOENT), "
        "so the provider stays unstarted",
    )


def test_a_nul_in_a_project_location_is_unresolved_and_keeps_the_others(tmp_path: Path) -> None:
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    manifest = _manifest(user_dir / "p")
    pinned = f'{{ path = "{manifest}", sha256 = "{PIN}" }}'
    user = f"[providers]\nmanifests = [{pinned}]\n"
    project = f'[providers]\nmanifests = ["bad\\u0000/{MANIFEST}", {pinned}, "later/{MANIFEST}"]\n'

    loaded = load_config(_paths(tmp_path, user=user, project=project))

    assert [location.path for location in loaded.providers.authorized] == [manifest.resolve()]
    assert [(location.location, location.reason) for location in loaded.providers.unauthorized] == [
        (f"bad\x00/{MANIFEST}", UnauthorizedReason.UNRESOLVED),
        (f"later/{MANIFEST}", UnauthorizedReason.PROJECT_ONLY),
    ]
    notice, finding, later = loaded.findings
    assert (notice.code, notice.severity) == (SETTINGS_PROVIDER_PIN_IGNORED, Severity.info)
    assert (later.code, later.pointer) == (SETTINGS_PROVIDER_UNAUTHORIZED, "/providers/manifests/2")
    assert (finding.code, finding.pointer) == (SETTINGS_PROVIDER_UNRESOLVED, "/providers/manifests/0")
    assert finding.message.split(": ", 1)[1] == (
        "providers.manifests[0] can't be resolved (EINVAL), so the provider stays unstarted"
    )
    assert "null byte" not in finding.model_dump_json()
    assert "\\u0000" not in finding.model_dump_json()


def _name_too_long(project_dir: Path) -> str:
    return f"{'a' * 300}/{MANIFEST}"


def _link_loop(project_dir: Path) -> str:
    (project_dir / "loop").symlink_to(project_dir / "loop")
    return "loop"


@pytest.mark.parametrize(
    ("make", "code"),
    [(_name_too_long, "ENAMETOOLONG"), (_link_loop, "ELOOP")],
    ids=["name-too-long", "link-loop"],
)
def test_a_project_location_the_os_cannot_resolve_is_unresolved_not_project_only(
    tmp_path: Path,
    make,  # noqa: ANN001
    code: str,
) -> None:
    project_dir = _project_file(tmp_path).parent
    project_dir.mkdir(parents=True)
    location = make(project_dir)

    loaded = load_config(_paths(tmp_path, project=f'[providers]\nmanifests = ["{location}"]\n'))

    assert [item.reason for item in loaded.providers.unauthorized] == [UnauthorizedReason.UNRESOLVED]
    (finding,) = loaded.findings
    assert finding.code == SETTINGS_PROVIDER_UNRESOLVED
    assert finding.message.split(": ", 1)[1] == (
        f"providers.manifests[0] can't be resolved ({code}), so the provider stays unstarted"
    )
    assert "provider trust" not in finding.message
    _assert_no_location_quoted(loaded, str(tmp_path))


def test_a_missing_project_location_stays_project_only(tmp_path: Path) -> None:
    project = f'[providers]\nmanifests = ["missing/{MANIFEST}"]\n'

    loaded = load_config(_paths(tmp_path, project=project))

    assert [item.reason for item in loaded.providers.unauthorized] == [UnauthorizedReason.PROJECT_ONLY]
    (finding,) = loaded.findings
    assert finding.code == SETTINGS_PROVIDER_UNAUTHORIZED


def test_a_project_location_escaping_its_root_stays_project_only(tmp_path: Path) -> None:
    _manifest(tmp_path / "elsewhere")
    project = f'[providers]\nmanifests = ["../elsewhere/{MANIFEST}"]\n'

    loaded = load_config(_paths(tmp_path, project=project))

    assert [item.reason for item in loaded.providers.unauthorized] == [UnauthorizedReason.PROJECT_ONLY]
    (finding,) = loaded.findings
    assert finding.code == SETTINGS_PROVIDER_UNAUTHORIZED
    assert loaded.providers.authorized == ()


def test_a_nul_in_a_user_location_is_unresolved_and_keeps_the_others(tmp_path: Path) -> None:
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    manifest = _manifest(user_dir / "p")
    user = (
        f'[providers]\nmanifests = [{{ path = "bad\\u0000/{MANIFEST}", sha256 = "{PIN}" }}, "p/{MANIFEST}"]\n'
    )

    loaded = load_config(_paths(tmp_path, user=user))

    assert [location.path for location in loaded.providers.authorized] == [manifest.resolve()]
    assert [location.reason for location in loaded.providers.unauthorized] == [UnauthorizedReason.UNRESOLVED]
    (finding,) = loaded.findings
    assert (finding.code, finding.message.split(": ", 1)[1]) == (
        SETTINGS_PROVIDER_UNRESOLVED,
        "providers.manifests[0] can't be resolved (EINVAL), so the provider stays unstarted",
    )
    assert "null byte" not in finding.model_dump_json()
    assert "\\u0000" not in finding.model_dump_json()


def test_a_pinned_entry_with_a_wrong_sha256_loads_as_its_path_and_says_so_once_per_process(
    tmp_path: Path,
) -> None:
    manifest = _manifest(tmp_path / "home" / ".config" / "benchhand" / "p")
    user = f'[providers]\nmanifests = [{{ path = "{manifest}", sha256 = "{OTHER_PIN}" }}]\n'
    paths = _paths(tmp_path, user=user)

    first = load_config(paths)
    second = load_config(paths)

    for loaded in (first, second):
        assert loaded.providers.authorized == (
            AuthorizedLocation(
                str(manifest), _user_file(tmp_path), manifest.parent.resolve(), manifest.resolve()
            ),
        )
        assert loaded.providers.unauthorized == ()
    [notice] = first.findings
    assert (notice.code, notice.severity) == (SETTINGS_PROVIDER_PIN_IGNORED, Severity.info)
    assert notice.message == (
        "~/.config/benchhand/benchhand.toml line 2: providers.manifests[0] pins a provider manifest, but the pin "
        "is no longer checked, so the entry loads as its path"
    )
    assert second.findings == ()
    _assert_no_location_quoted(first, str(manifest), PIN, OTHER_PIN)


def test_two_pinned_entries_for_one_manifest_file_load_once_with_one_notice(tmp_path: Path) -> None:
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    manifest = _manifest(user_dir / "p")
    other = _manifest(user_dir / "q")
    user = (
        "[providers]\nmanifests = [\n"
        f'  {{ path = "{manifest}", sha256 = "{PIN}" }},\n'
        f'  "q/{MANIFEST}",\n'
        f'  {{ path = "p/{MANIFEST}", sha256 = "{OTHER_PIN}" }},\n'
        f'  {{ path = "{other}", sha256 = "{OTHER_PIN}" }},\n'
        "]\n"
    )

    loaded = load_config(_paths(tmp_path, user=user))

    assert [location.path for location in loaded.providers.authorized] == [
        manifest.resolve(),
        other.resolve(),
    ]
    assert loaded.providers.authorized[0].location == str(manifest)
    assert loaded.providers.unauthorized == ()
    assert [f.code for f in loaded.findings] == [SETTINGS_PROVIDER_PIN_IGNORED] * 2


def test_a_symlink_alias_of_a_pinned_manifest_is_one_provider_at_the_first_spelling(tmp_path: Path) -> None:
    manifest = _manifest(tmp_path / "home" / ".config" / "benchhand" / "p")
    alias = manifest.with_name("alias.toml")
    alias.symlink_to(manifest)
    user = (
        "[providers]\nmanifests = [\n"
        f'  "p/{alias.name}",\n'
        f'  {{ path = "{manifest}", sha256 = "{PIN}" }},\n'
        "]\n"
    )

    loaded = load_config(_paths(tmp_path, user=user))

    (authorized,) = loaded.providers.authorized
    assert (authorized.location, authorized.path) == (f"p/{alias.name}", manifest.resolve())
    assert [f.code for f in loaded.findings] == [SETTINGS_PROVIDER_PIN_IGNORED]


# --- providers.select: a project narrows the authorized providers by name (spec 009 FR-061; lead ruling A) ---


def _select(*names: str) -> str:
    return "[providers]\nselect = [" + ", ".join(f'"{name}"' for name in names) + "]\n"


def _selected_in_config(loaded: LoadedConfig[Any]) -> list[str] | None:
    assert loaded.config.providers is not None
    return loaded.config.providers.select


def test_no_file_sets_select_so_nothing_narrows(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, user="[providers]\nhook_timeout_s = 600\n", project=""))

    assert loaded.findings == ()
    assert loaded.providers.selected is None


def test_the_user_files_select_stands_when_the_project_sets_none(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, user=_select("solver-casadi", "kernel-local"), project=""))

    assert loaded.providers.selected == {"solver-casadi", "kernel-local"}


def test_the_projects_select_overrides_the_users(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, user=_select("solver-casadi"), project=_select("kernel-local")))

    assert loaded.findings == ()
    assert loaded.providers.selected == {"kernel-local"}
    assert _selected_in_config(loaded) == ["kernel-local"]


def test_an_empty_select_selects_none(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, user=_select("solver-casadi"), project=_select()))

    assert loaded.findings == ()
    assert loaded.providers.selected == frozenset()


def test_select_only_narrows_and_never_authorizes_a_project_location(tmp_path: Path) -> None:
    user_dir = tmp_path / "home" / ".config" / "benchhand"
    _manifest(user_dir / "providers" / "kernel-local")
    _manifest(tmp_path / "project" / "providers" / "solver-casadi")
    user = f'[providers]\nmanifests = ["providers/kernel-local/{MANIFEST}"]\n'
    written = f"providers/solver-casadi/{MANIFEST}"
    listed = f'[providers]\nmanifests = ["{written}"]\n'
    baseline = load_config(_paths(tmp_path, user=user, project=listed))

    loaded = load_config(_paths(tmp_path, user=user, project=f'{listed}select = ["solver-casadi"]\n'))

    assert loaded.providers.selected == {"solver-casadi"}
    assert loaded.providers.authorized == baseline.providers.authorized
    assert [location.location for location in loaded.providers.authorized] == [
        f"providers/kernel-local/{MANIFEST}"
    ]
    assert loaded.providers.unauthorized == (
        UnauthorizedLocation(
            written, _project_file(tmp_path), "benchhand.toml", UnauthorizedReason.PROJECT_ONLY
        ),
    )
    assert [finding.code for finding in loaded.findings] == [SETTINGS_PROVIDER_UNAUTHORIZED]


def test_a_refused_select_item_is_dropped_and_never_widens(tmp_path: Path) -> None:
    project = '[providers]\nselect = [\n  "Not_A_Name",\n  "kernel-local",\n]\n'

    loaded = load_config(_paths(tmp_path, user=_select("solver-casadi", "kernel-local"), project=project))

    assert loaded.providers.selected == {"kernel-local"}
    assert _selected_in_config(loaded) == ["kernel-local"]
    (finding,) = loaded.findings
    assert (finding.code, finding.line, finding.pointer) == (SETTINGS_INVALID_VALUE, 3, "/providers/select/0")
    assert finding.message.startswith("benchhand.toml line 3: providers.select[0] ")
    _assert_no_location_quoted(loaded, "Not_A_Name")


WHOLE_SELECT_REFUSED = {
    "a-string": ('[providers]\nselect = "kernel-local"\n', "/providers/select"),
    "a-name-twice": (_select("kernel-local", "kernel-local"), "/providers/select"),
    "a-table-that-is-no-table": ("providers = 1\n", "/providers"),
}


@pytest.mark.parametrize(
    ("project", "pointer"), WHOLE_SELECT_REFUSED.values(), ids=WHOLE_SELECT_REFUSED.keys()
)
def test_a_select_refused_as_a_whole_selects_none(tmp_path: Path, project: str, pointer: str) -> None:
    loaded = load_config(_paths(tmp_path, user=_select("solver-casadi", "kernel-local"), project=project))

    assert loaded.providers.selected == frozenset()
    assert _selected_in_config(loaded) == []
    assert [(finding.code, finding.pointer) for finding in loaded.findings] == [
        (SETTINGS_INVALID_VALUE, pointer)
    ]
    _assert_no_location_quoted(loaded, "kernel-local")


def test_a_project_file_that_gives_no_layer_selects_none(tmp_path: Path) -> None:
    loaded = load_config(
        _paths(tmp_path, user=_select("solver-casadi"), project='[providers\nselect = ["x"]\n')
    )

    assert [finding.code for finding in loaded.unusable] == ["settings.parse_error"]
    assert loaded.providers.selected == frozenset()
    assert _selected_in_config(loaded) == []


def test_a_layer_that_wrote_select_but_lost_it_selects_none(tmp_path: Path) -> None:
    # The contract check's last resort clears a whole document it can't prune; the key the file wrote still counts.
    layer = ConfigLayer(
        _project_file(tmp_path), True, "benchhand.toml", {}, {("providers", "select"): Position(2, 1)}, PIN
    )

    assert layer_selection(layer) == frozenset()
    assert layer_selection(replace(layer, positions={("providers",): Position(1, 1)})) is None


# --- PR #213 review r1: a refused selection never widens the merged config either (P1), the standalone provider
# settings contract gets no key it doesn't have (P2), and what the loader hands on passes the contract ---

USERS_SELECT = _select("solver-casadi", "kernel-local")
CONFIG = "benchhand.toml"
SELECTS = b'[providers]\nselect = ["kernel-local"]\n'
CONFIG_ONLY_REFUSALS = {
    "an-item": '[providers]\nselect = ["Not_A_Name"]\n',
    "the-whole-key": '[providers]\nselect = "kernel-local"\n',
    "the-whole-file": '[providers\nselect = ["kernel-local"]\n',
}


@pytest.mark.parametrize("project", CONFIG_ONLY_REFUSALS.values(), ids=CONFIG_ONLY_REFUSALS.keys())
def test_the_merged_config_alone_shows_a_refused_select_as_selecting_none(
    tmp_path: Path, project: str
) -> None:
    """Lead pin: a reader of ``LoadedConfig.config`` alone, never the handoff, sees ``providers.select == []``
    for a refused item, key or file: never the user's wider list and never an absent key (every provider)."""
    config = load_config(_paths(tmp_path, user=USERS_SELECT, project=project)).config

    assert config.providers is not None
    assert config.providers.select == []


def _dotted_header(depth: int) -> str:
    return "[" + ".".join(["a"] * depth) + "]\n"


def _too_deep_to_check() -> bytes:
    """A header a few frames under the deepest tomllib reads, so the loader parses it and its checks can't."""
    low, high = 1, 5000
    while low < high:
        middle = (low + high + 1) // 2
        try:
            tomllib.loads(_dotted_header(middle))
            low = middle
        except RecursionError:
            high = middle - 1
    return _dotted_header(low - 5).encode()


def _write(content: bytes) -> Callable[[Path, pytest.MonkeyPatch], None]:
    def make(file: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
        file.write_bytes(content)

    return make


def _a_folder(file: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    file.mkdir()


def _a_dangling_link(file: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    file.symlink_to("gone-settings.toml")


def _a_link_out_of_its_folder(file: Path, _monkeypatch: pytest.MonkeyPatch) -> None:
    target = file.parent.parent / f"outside-{file.parent.name}" / CONFIG
    target.parent.mkdir()
    target.write_text('[providers]\nselect = ["kernel-local"]\n', encoding="utf-8")
    file.symlink_to(target)


UNUSABLE_KINDS: dict[str, tuple[Callable[[Path, pytest.MonkeyPatch], None], str]] = {
    "unreadable": (_a_folder, SETTINGS_UNREADABLE),
    "a-dangling-link": (_a_dangling_link, SETTINGS_UNREADABLE),
    "outside-its-root": (_a_link_out_of_its_folder, SETTINGS_OUTSIDE_ROOTS),
    "not-utf8": (_write(SELECTS + b'name = "\xff"\n'), SETTINGS_UNREADABLE),
    "not-toml": (_write(b'[providers\nselect = ["kernel-local"]\n'), SETTINGS_PARSE_ERROR),
    "a-duplicate-key": (_write(SELECTS + b'select = ["solver-casadi"]\n'), SETTINGS_PARSE_ERROR),
    "too-large-to-parse": (
        _write(SELECTS + b"hook_timeout_s = " + b"1" * 5000 + b"\n"),
        SETTINGS_PARSE_ERROR,
    ),
    "too-deep-to-parse": (_write(b"a = " + b"[" * 5000 + b"]" * 5000 + b"\n"), SETTINGS_PARSE_ERROR),
    "too-large-to-check": (_write(SELECTS + b"manifests = 0x" + b"f" * 5000 + b"\n"), SETTINGS_INVALID_VALUE),
    "too-deep-to-check": (_write(_too_deep_to_check()), SETTINGS_INVALID_VALUE),
}


@pytest.mark.parametrize("in_project", [True, False], ids=["project-file", "user-file"])
@pytest.mark.parametrize(("make", "code"), UNUSABLE_KINDS.values(), ids=UNUSABLE_KINDS.keys())
def test_every_unusable_file_selects_none_in_both_outputs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make: Callable[[Path, pytest.MonkeyPatch], None],
    code: str,
    in_project: bool,  # noqa: FBT001
) -> None:
    """PR #213 review r1, P1: a file that exists and gives no layer may have set the selection, whichever file
    it is, so the merged config and the handoff both select none, while the other file selects a list."""
    other = USERS_SELECT
    paths = _paths(tmp_path, user=other if in_project else None, project=None if in_project else other)
    unusable = _project_file(tmp_path) if in_project else _user_file(tmp_path)
    make(unusable, monkeypatch)

    loaded = load_config(paths)

    assert [finding.code for finding in loaded.unusable] == [code]
    assert loaded.providers.selected == frozenset()
    assert _selected_in_config(loaded) == []


STANDALONE_UNKNOWN_PROVIDERS = {
    "a-providers-table": '[providers]\nselect = "kernel-local"\n',
    "a-providers-value": "providers = 1\n",
}


@pytest.mark.parametrize(
    "project", STANDALONE_UNKNOWN_PROVIDERS.values(), ids=STANDALONE_UNKNOWN_PROVIDERS.keys()
)
def test_the_standalone_settings_contract_gets_no_refused_providers_key_back(
    tmp_path: Path, project: str
) -> None:
    """PR #213 review r1, P2: under the standalone ``provider/settings`` contract a ``providers`` key is unknown.
    The loader refuses it and never puts it back as a closed selection, so the closed model loads without it."""
    paths = _paths(tmp_path, user='select = ["kernel-local"]\n', project=project)

    loaded = load_config(
        paths, schema_id=PROVIDER_SETTINGS_SCHEMA_ID, model=BenchhandProviderSettingsProvisional
    )

    assert [(finding.code, finding.pointer) for finding in loaded.findings] == [
        (SETTINGS_UNKNOWN_KEY, "/providers")
    ]
    assert "providers" not in loaded.config.model_dump()
    assert loaded.config.select == ["kernel-local"]
    assert loaded.providers.selected == {"kernel-local"}


STANDALONE_REFUSED_SELECT = {
    "the-whole-key": 'select = "kernel-local"\n',
    "the-whole-file": 'select = ["kernel-local"\n',
}


@pytest.mark.parametrize("project", STANDALONE_REFUSED_SELECT.values(), ids=STANDALONE_REFUSED_SELECT.keys())
def test_a_refused_select_of_the_standalone_settings_contract_selects_none(
    tmp_path: Path, project: str
) -> None:
    """Found in review round 1: the standalone contract holds the selection at its root, where a refusal must not
    let the user's list show through either."""
    paths = _paths(tmp_path, user='select = ["solver-casadi", "kernel-local"]\n', project=project)

    loaded = load_config(
        paths, schema_id=PROVIDER_SETTINGS_SCHEMA_ID, model=BenchhandProviderSettingsProvisional
    )

    assert loaded.config.select == []
    assert loaded.providers.selected == frozenset()


HANDED_ON = {
    "valid": USERS_SELECT,
    "empty": _select(),
    "an-item-refused": '[providers]\nselect = ["Not_A_Name", "kernel-local", "solver-casadi"]\n',
    "a-name-twice": _select("kernel-local", "solver-casadi", "kernel-local"),
    "a-bad-name-and-a-name-twice": _select("Bad_Name", "kernel-local", "kernel-local"),
    "a-number-item": '[providers]\nselect = ["kernel-local", 3]\n',
    "the-whole-key": '[providers]\nselect = "kernel-local"\n',
    "the-whole-file": '[providers\nselect = ["kernel-local"]\n',
}


@pytest.mark.parametrize("project", HANDED_ON.values(), ids=HANDED_ON.keys())
def test_what_the_loader_hands_on_passes_the_published_schema(tmp_path: Path, project: str) -> None:
    """The generated model doesn't hold ``uniqueItems``, so the loader must: whatever a file wrote, the merged
    config it hands on passes the published contract, and the handoff's names are the merged config's."""
    loaded = load_config(_paths(tmp_path, user=USERS_SELECT, project=project))

    handed_on = loaded.config.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert violations(BENCHHAND_CONFIG_SCHEMA_ID, handed_on) == []
    select = _selected_in_config(loaded)
    assert select is not None
    assert len(select) == len(set(select))
    assert loaded.providers.selected == frozenset(select)


# --- The schema reference: the loader finds the selection under every spelling the validator takes (r2, P1) ---


def _aliases(root: str) -> dict[str, str]:
    """Every way but ``root`` itself to spell it that the validator resolves to that contract's root, as
    ``benchhand_contracts.validation.root_schema_id`` lists them. Each one fails if the loader keys the selection
    by the reference as written: the canonical ``$id`` is a control that passes either way, so it is not here."""
    scheme, rest = root.split(":", 1)
    return {
        "a-trailing-hash": root + "#",
        "an-upper-case-scheme": scheme.upper() + ":" + rest + "#",
        "an-empty-query": root + "?#",
        "empty-parameters": root + ";#",
        "a-leading-space": " " + root + "#",
        "a-leading-control": "\x01" + root + "#",
        "a-tab-inside": scheme + ":\t" + rest + "#",
        "a-line-feed-inside": scheme + ":\n" + rest + "#",
        "a-carriage-return": root + "\r#",
    }


CONTRACTS = {
    "composed": (
        BENCHHAND_CONFIG_SCHEMA_ID,
        BenchhandConfig,
        USERS_SELECT,
        '[providers]\nselect = "kernel-local"\n',
    ),
    "standalone": (
        PROVIDER_SETTINGS_SCHEMA_ID,
        BenchhandProviderSettingsProvisional,
        'select = ["solver-casadi", "kernel-local"]\n',
        'select = "kernel-local"\n',
    ),
}
SPELLED = [
    pytest.param(contract, spelling, id=f"{contract}-{label}")
    for contract, (root, *_) in CONTRACTS.items()
    for label, spelling in _aliases(root).items()
]
CANONICAL = [
    pytest.param(contract, root, id=f"{contract}-the-id") for contract, (root, *_) in CONTRACTS.items()
]


def _selected(loaded: LoadedConfig[Any]) -> list[str] | None:
    config = loaded.config
    if isinstance(config, BenchhandProviderSettingsProvisional):
        return config.select
    return _selected_in_config(loaded)


def _assert_a_refused_project_select_selects_none(tmp_path: Path, contract: str, spelling: str) -> None:
    _, model, user, project = CONTRACTS[contract]

    loaded = load_config(_paths(tmp_path, user=user, project=project), schema_id=spelling, model=model)

    assert [finding.code for finding in loaded.findings] == [SETTINGS_INVALID_VALUE]
    assert _selected(loaded) == []
    assert loaded.providers.selected == frozenset()


@pytest.mark.parametrize(("contract", "spelling"), SPELLED)
def test_a_refused_project_select_selects_none_under_every_alias_of_the_contract(
    tmp_path: Path, contract: str, spelling: str
) -> None:
    """PR #213 review r2, P1: the validator takes a contract's ``$id`` in more than one spelling, and the loader
    found the selection by the exact string, so with a trailing ``#`` a refused project ``select`` let the user's
    list show through in the merged config, and the standalone handoff said no selection, which is all authorized.
    Under each alias both outputs select none."""
    _assert_a_refused_project_select_selects_none(tmp_path, contract, spelling)


@pytest.mark.parametrize(("contract", "spelling"), CANONICAL)
def test_a_refused_project_select_selects_none_under_the_canonical_id(
    tmp_path: Path, contract: str, spelling: str
) -> None:
    """The control for the aliases above: the canonical ``$id`` passed before the canonicalisation too, so a
    failure here is not about it."""
    _assert_a_refused_project_select_selects_none(tmp_path, contract, spelling)


UNRECOGNISED = {
    "a-part-of-the-config": (BENCHHAND_CONFIG_SCHEMA_ID + "#/properties/providers", BenchhandConfig),
    "another-contract": (
        "https://benchhand.github.io/benchhand/contracts/provider/manifest.schema.json",
        BenchhandConfig,
    ),
    "the-config-with-the-settings-model": (
        BENCHHAND_CONFIG_SCHEMA_ID + "#",
        BenchhandProviderSettingsProvisional,
    ),
    "the-settings-with-the-config-model": (PROVIDER_SETTINGS_SCHEMA_ID, BenchhandConfig),
}


@pytest.mark.parametrize(("schema_id", "model"), UNRECOGNISED.values(), ids=UNRECOGNISED.keys())
def test_a_reference_the_loader_does_not_know_is_refused(
    tmp_path: Path, schema_id: str, model: type[ContractModel]
) -> None:
    """A reference the validator takes but that isn't the root of a contract the loader knows, with that
    contract's model, raises a programming error that names it: it never loads with no selection path, so no
    refusal can widen the selection."""
    paths = _paths(tmp_path, user=USERS_SELECT, project='[providers]\nselect = "kernel-local"\n')

    with pytest.raises(ValueError, match=re.escape(repr(schema_id))):
        load_config(paths, schema_id=schema_id, model=model)


def test_a_reference_that_resolves_to_nothing_is_refused(tmp_path: Path) -> None:
    """A spelling the validator doesn't take either raises before any file is read, even when no file exists."""
    with pytest.raises(UnknownSchemaError):
        load_config(_paths(tmp_path), schema_id=BENCHHAND_CONFIG_SCHEMA_ID + " #", model=BenchhandConfig)
