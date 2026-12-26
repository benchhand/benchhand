# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Execution authority: a location only a project names is never started, the unauthorized list, and the selection that makes providers inert (FR-046, security review S1)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from .support import PROJECT_ONLY, finding, listed, names, record_opens, run, selecting, write_manifest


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
    opened = record_opens(monkeypatch)
    found = run(tmp_path, site, listed("ok/benchhand-provider.toml"), PROJECT_ONLY)
    monkeypatch.undo()
    assert names(found) == ["ok"]
    assert any(path.endswith("ok/benchhand-provider.toml") for path in opened)
    assert not [path for path in opened if os.path.realpath(path) == str(evil.resolve())]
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
