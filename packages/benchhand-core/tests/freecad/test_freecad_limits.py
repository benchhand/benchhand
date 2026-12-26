# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 015's limits in spec 009's registry (FR-040; research R12; ADR-0026): the three waits of the ``freecad``
table and the addon fetch's fixed byte cap, resolved through the production loader and the module's ``REGISTRY``."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from benchhand_core.config import (
    SETTINGS_LIMIT_OUT_OF_RANGE,
    SETTINGS_UNKNOWN_KEY,
    ConfigPaths,
    LimitSource,
    LimitUnit,
    LimitValue,
    LoadedConfig,
    ResolvedLimits,
    in_force,
    limit_refusals,
    load_config,
    resolve_limits,
)
from benchhand_core.config import limits as limits_module
from benchhand_core.freecad import install
from benchhand_core.freecad import limits as freecad_limits

WAITS = ("freecad.version_read_timeout_s", "freecad.probe_timeout_s", "freecad.addon_fetch_timeout_s")


def _paths(tmp_path: Path, project: str | None = None) -> ConfigPaths:
    home = tmp_path / "home"
    project_file = tmp_path / "project" / "benchhand.toml"
    if project is not None:
        project_file.parent.mkdir(parents=True)
        project_file.write_text(project, encoding="utf-8")
    return ConfigPaths(
        user_file=home / ".config" / "benchhand" / "benchhand.toml", project_file=project_file, home=home
    )


def _resolve(tmp_path: Path, project: str | None = None) -> tuple[LoadedConfig[Any], ResolvedLimits]:
    registry = limits_module.REGISTRY
    loaded = load_config(_paths(tmp_path, project), limit_paths=registry.key_paths())
    return loaded, resolve_limits(loaded.layers, registry=registry)


def test_the_registry_holds_the_three_freecad_waits_with_their_defaults_and_ceilings() -> None:
    entries = {e.name: e for e in limits_module.REGISTRY.entries() if e.name.startswith("freecad.")}

    assert {name: (e.owner, e.default, e.minimum, e.ceiling, e.unit) for name, e in entries.items()} == {
        "freecad.version_read_timeout_s": ("015", 15, 1, 240, LimitUnit.seconds),
        "freecad.probe_timeout_s": ("015", 120, 1, 1920, LimitUnit.seconds),
        "freecad.addon_fetch_timeout_s": ("015", 600, 1, 9600, LimitUnit.seconds),
    }


def test_the_addon_byte_cap_is_a_fixed_constant_and_no_registry_entry() -> None:
    assert freecad_limits.ADDON_FETCH_MAX_BYTES == 536_870_912
    names = {entry.name for entry in limits_module.REGISTRY.entries()}
    assert "freecad.addon_fetch_max_bytes" not in names


def test_with_no_file_each_wait_has_its_default(tmp_path: Path) -> None:
    loaded, resolved = _resolve(tmp_path)

    assert loaded.findings == ()
    assert [resolved.values[name] for name in WAITS] == [
        LimitValue("freecad.version_read_timeout_s", 15, LimitSource.default),
        LimitValue("freecad.probe_timeout_s", 120, LimitSource.default),
        LimitValue("freecad.addon_fetch_timeout_s", 600, LimitSource.default),
    ]


def test_a_project_probe_timeout_within_its_ceiling_is_used(tmp_path: Path) -> None:
    loaded, resolved = _resolve(tmp_path, "[freecad]\nprobe_timeout_s = 1900\n")

    assert loaded.findings == ()
    assert resolved.findings == ()
    assert resolved.values["freecad.probe_timeout_s"] == LimitValue(
        "freecad.probe_timeout_s", 1900, LimitSource.project, "benchhand.toml"
    )


def test_a_project_probe_timeout_above_its_ceiling_is_refused_with_its_key(tmp_path: Path) -> None:
    loaded, resolved = _resolve(tmp_path, "[freecad]\nprobe_timeout_s = 1921\n")

    assert [(f.code, f.pointer) for f in resolved.findings] == [
        (SETTINGS_LIMIT_OUT_OF_RANGE, "/freecad/probe_timeout_s")
    ]
    assert "1921" not in resolved.findings[0].message
    refused = limit_refusals(loaded.layers, resolved, ["freecad.probe_timeout_s"])
    assert [(f.code, f.pointer) for f in refused] == [
        (SETTINGS_LIMIT_OUT_OF_RANGE, "/freecad/probe_timeout_s")
    ]
    assert resolved.values["freecad.probe_timeout_s"] == LimitValue(
        "freecad.probe_timeout_s", 120, LimitSource.default
    )


def test_addon_fetch_max_bytes_is_not_a_key_of_the_freecad_table(tmp_path: Path) -> None:
    loaded, _ = _resolve(tmp_path, "[freecad]\naddon_fetch_max_bytes = 1024\n")

    assert [(f.code, f.pointer) for f in loaded.findings] == [
        (SETTINGS_UNKNOWN_KEY, "/freecad/addon_fetch_max_bytes")
    ]
    assert "freecad.addon_fetch_max_bytes" in loaded.findings[0].message


def test_the_install_check_reads_the_version_at_the_version_read_timeout_in_force(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The install's check is a --version read, so FR-040 gives it the version read's wait, never the probe's.
    seen: list[float] = []

    def run(plan: Any, _deadline: float, _notes: list[Any]) -> Any:
        seen.append(plan.probe.timeout_s)
        return None  # nothing installs: the plan is what is asked

    monkeypatch.setattr(install, "_run", run)
    cli = {"freecad.version_read_timeout_s": 7, "freecad.probe_timeout_s": 100}
    with in_force.in_force(resolve_limits([], cli)):
        install._install(cast(Any, None), "1.1.4", cast(Any, None), True, (None, None))

    assert seen == [7]
