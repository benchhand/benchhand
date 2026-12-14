# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider authority rule at launch, from ``benchhand.toml`` files through spec 010's real discovery and
host (spec 009, FR-061; spec 010, FR-074; security S1). ``test_config_providers.py`` stops at the loader's
handoff; here the handoff goes to ``discover()`` and a runnable provider goes to ``start_provider``, which runs the
launch check and spawns a real process (the synthetic provider of ``fixtures/``).

A spawn record wraps ``ProviderProcess.__init__`` and records each command before the real process starts.

A link is followed at launch, even to a target outside its configured root (spec 010, FR-074; ADR-0026, which
removed the link checks), so a location swapped to a link after the configuration loaded starts the provider at the
link's target. ``..`` is the only escape the launch check refuses.
"""

from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import benchhand_core.providers.process as process_module
import pytest
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.provider.settings_schema import ProviderSettings
from benchhand_core.config import ConfigPaths, LoadedConfig, load_config
from benchhand_core.providers import Connection, ProviderFailure, start_provider
from benchhand_core.providers.discovery import DiscoveredProvider, Discovery, discover

SYNTHETIC = Path(__file__).resolve().parent.parent / "fixtures" / "synthetic_provider.py"
MANIFEST = "benchhand-provider.toml"
MANIFEST_TEXT = """\
name = "synthetic"
version = "1.0.0"
kinds = ["kernel"]
command = ["python", "synthetic_provider.py"]

[protocol]
min = 1
max = 1

[[hooks]]
kind = "kernel"
id = "build"

[environment]
kind = "system"

[needs]
freecad = false
chromium = false
network = false
"""


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """The host's spawn record: the command of every process it starts, in order."""
    record: list[list[str]] = []
    real_init = process_module.ProviderProcess.__init__

    def recording(self: process_module.ProviderProcess, command: list[str], **kwargs: object) -> None:
        record.append(command)
        real_init(self, command, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(process_module.ProviderProcess, "__init__", recording)
    return record


def _manifest(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / MANIFEST
    file.write_text(MANIFEST_TEXT, encoding="utf-8")
    return file


def _user_dir(tmp_path: Path) -> Path:
    return tmp_path / "home" / ".config" / "benchhand"


def _load(
    tmp_path: Path, *, user: str | None = None, project: str | None = None
) -> LoadedConfig[BenchhandConfig]:
    user_file = _user_dir(tmp_path) / "benchhand.toml"
    project_file = tmp_path / "project" / "benchhand.toml"
    for file, text in ((user_file, user), (project_file, project)):
        file.parent.mkdir(parents=True, exist_ok=True)
        if text is not None:
            file.write_text(text, encoding="utf-8")
    return load_config(ConfigPaths(user_file=user_file, project_file=project_file, home=tmp_path / "home"))


def _discover(tmp_path: Path, loaded: LoadedConfig[BenchhandConfig]) -> Discovery:
    """Spec 010's discovery, handed what the loader hands it: the merged settings (the user's manifests alone), the
    unauthorized list and the selection, with no built-in provider and no site-packages."""
    (tmp_path / "builtin").mkdir(exist_ok=True)
    (tmp_path / "site").mkdir(exist_ok=True)
    return discover(
        loaded.config.providers or ProviderSettings(),
        loaded.providers.unauthorized,
        holder=_user_dir(tmp_path),
        selected=loaded.providers.selected,
        builtin_root=tmp_path / "builtin",
        roots=[tmp_path / "site"],
    )


def _launch(tmp_path: Path, provider: DiscoveredProvider) -> Connection | ProviderFailure:
    command = [sys.executable, str(SYNTHETIC), json.dumps({"log": str(tmp_path / "received.log")})]
    return start_provider(provider.manifest, command, project_root=tmp_path, discovered=provider)


def _start_every_runnable(tmp_path: Path, found: Discovery) -> list[Connection | ProviderFailure]:
    return [_launch(tmp_path, provider) for provider in found.providers]


def _ready(result: Connection | ProviderFailure) -> Connection:
    assert isinstance(result, Connection), result
    return result


def test_project_only_location_never_started(tmp_path: Path, spawned: list[list[str]]) -> None:
    _manifest(tmp_path / "project" / "providers" / "solver")
    project = f'[providers]\nmanifests = ["providers/solver/{MANIFEST}"]\n'

    loaded = _load(tmp_path, project=project)
    found = _discover(tmp_path, loaded)

    assert [f.code for f in loaded.findings] == ["settings.provider_unauthorized"]
    assert found.providers == ()
    assert [(item.location, item.reason.value) for item in found.unauthorized] == [
        (f"providers/solver/{MANIFEST}", "project-only")
    ]
    assert _start_every_runnable(tmp_path, found) == []
    outcome = found.unserved_hook("kernel", "build")
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.unauthorized"
    assert spawned == []


def test_user_authorized_location_started(tmp_path: Path, spawned: list[list[str]]) -> None:
    _manifest(_user_dir(tmp_path) / "providers" / "solver")
    user = f'[providers]\nmanifests = ["providers/solver/{MANIFEST}"]\n'

    loaded = _load(tmp_path, user=user)
    found = _discover(tmp_path, loaded)

    assert [provider.name for provider in found.providers] == ["synthetic"]
    (result,) = _start_every_runnable(tmp_path, found)
    connection = _ready(result)
    try:
        assert len(spawned) == 1
        assert connection.negotiated.hooks == {("kernel", "build")}
    finally:
        connection.close()


def test_authorized_location_swapped_to_link_followed_at_launch(
    tmp_path: Path, spawned: list[list[str]]
) -> None:
    """Spec 010 FR-074 (ADR-0026): a link is followed even out of the root, so the swap starts the link's target.
    The bead asked for a refusal; the owner's security cut removed the link check (reported, not built)."""
    inside = _manifest(_user_dir(tmp_path) / "providers" / "solver")
    user = f'[providers]\nmanifests = ["providers/solver/{MANIFEST}"]\n'
    loaded = _load(tmp_path, user=user)
    assert [location.location for location in loaded.providers.authorized] == [f"providers/solver/{MANIFEST}"]

    away = _manifest(tmp_path / "away" / "solver")
    inside.unlink()
    inside.parent.rmdir()
    inside.parent.symlink_to(away.parent)
    found = _discover(tmp_path, loaded)

    assert [provider.path for provider in found.providers] == [away.resolve()]
    (result,) = _start_every_runnable(tmp_path, found)
    _ready(result).close()
    assert len(spawned) == 1


def test_authorized_location_dotdot_refused_at_launch(tmp_path: Path, spawned: list[list[str]]) -> None:
    _manifest(_user_dir(tmp_path) / "providers" / "solver")
    _manifest(tmp_path / "outside")
    user = f'[providers]\nmanifests = ["providers/solver/{MANIFEST}"]\n'
    loaded = _load(tmp_path, user=user)
    (authorized,) = _discover(tmp_path, loaded).providers
    assert authorized.location == f"providers/solver/{MANIFEST}"

    # The location as launch reads it now climbs out of the configured root.
    moved = dataclasses.replace(authorized, location=f"providers/../../../../outside/{MANIFEST}")
    refusal = _launch(tmp_path, moved)

    assert isinstance(refusal, ProviderFailure)
    assert refusal.code == "infra.provider.outside_root"
    assert refusal.message == (
        "the manifest of synthetic leaves its root through .., so the provider isn't started"
    )
    assert spawned == []
