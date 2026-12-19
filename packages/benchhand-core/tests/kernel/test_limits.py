# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 016's limits in spec 009's registry (FR-018, FR-040, FR-051; research R11; ADR-0026): the three entries of
the ``kernel`` table, resolved through the production loader and the module's ``REGISTRY``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from benchhand_core.config import (
    SETTINGS_LIMIT_OUT_OF_RANGE,
    SETTINGS_UNKNOWN_KEY,
    ConfigPaths,
    LimitSource,
    LimitUnit,
    LimitValue,
    LoadedConfig,
    ResolvedLimits,
    limit_refusals,
    load_config,
    resolve_limits,
)
from benchhand_core.config import limits as limits_module
from benchhand_core.config.limit_owners import LIMIT_OWNERS

NAMES = ("kernel.build_workers", "kernel.diff_time_budget_s", "kernel.diff_reply_headroom_s")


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


def test_the_module_is_a_listed_limit_owner() -> None:
    assert "benchhand_core.kernel.limits" in LIMIT_OWNERS


def test_the_registry_holds_the_three_kernel_entries_with_their_defaults_minimums_and_ceilings() -> None:
    entries = {e.name: e for e in limits_module.REGISTRY.entries() if e.name.startswith("kernel.")}

    assert {name: (e.owner, e.default, e.minimum, e.ceiling, e.unit) for name, e in entries.items()} == {
        "kernel.build_workers": ("016", 4, 1, 64, LimitUnit.entries),
        "kernel.diff_time_budget_s": ("016", 30, 1, 480, LimitUnit.seconds),
        "kernel.diff_reply_headroom_s": ("016", 5, 1, 80, LimitUnit.seconds),
    }


def test_the_fixed_caps_are_no_registry_entries() -> None:
    kernel = {e.name for e in limits_module.REGISTRY.entries() if e.name.startswith("kernel.")}

    assert kernel == set(NAMES)


def test_with_no_file_each_kernel_limit_has_its_default(tmp_path: Path) -> None:
    loaded, resolved = _resolve(tmp_path)

    assert loaded.findings == ()
    assert [resolved.values[name] for name in NAMES] == [
        LimitValue("kernel.build_workers", 4, LimitSource.default),
        LimitValue("kernel.diff_time_budget_s", 30, LimitSource.default),
        LimitValue("kernel.diff_reply_headroom_s", 5, LimitSource.default),
    ]


def test_a_project_value_below_the_default_wins(tmp_path: Path) -> None:
    loaded, resolved = _resolve(tmp_path, "[kernel]\nbuild_workers = 1\ndiff_time_budget_s = 10\n")

    assert loaded.findings == ()
    assert resolved.findings == ()
    assert resolved.values["kernel.build_workers"] == LimitValue(
        "kernel.build_workers", 1, LimitSource.project, "benchhand.toml"
    )
    assert resolved.values["kernel.diff_time_budget_s"] == LimitValue(
        "kernel.diff_time_budget_s", 10, LimitSource.project, "benchhand.toml"
    )
    assert resolved.values["kernel.diff_reply_headroom_s"].source is LimitSource.default


def test_a_project_value_at_the_ceiling_is_used(tmp_path: Path) -> None:
    _, resolved = _resolve(tmp_path, "[kernel]\nbuild_workers = 64\n")

    assert resolved.findings == ()
    assert resolved.values["kernel.build_workers"].value == 64


def test_a_project_value_above_a_ceiling_is_refused_with_its_key(tmp_path: Path) -> None:
    loaded, resolved = _resolve(
        tmp_path, "[kernel]\nbuild_workers = 65\ndiff_time_budget_s = 481\ndiff_reply_headroom_s = 81\n"
    )

    assert sorted((f.code, f.pointer) for f in resolved.findings) == [
        (SETTINGS_LIMIT_OUT_OF_RANGE, "/kernel/build_workers"),
        (SETTINGS_LIMIT_OUT_OF_RANGE, "/kernel/diff_reply_headroom_s"),
        (SETTINGS_LIMIT_OUT_OF_RANGE, "/kernel/diff_time_budget_s"),
    ]
    assert not any(value in f.message for f in resolved.findings for value in ("65", "481", "81"))
    refused = limit_refusals(loaded.layers, resolved, list(NAMES))
    assert len(refused) == 3
    assert [resolved.values[name].source for name in NAMES] == [LimitSource.default] * 3


def test_a_value_below_the_minimum_is_refused(tmp_path: Path) -> None:
    loaded, resolved = _resolve(tmp_path, "[kernel]\nbuild_workers = 0\n")

    assert loaded.findings == ()
    assert [(f.code, f.pointer) for f in resolved.findings] == [
        (SETTINGS_LIMIT_OUT_OF_RANGE, "/kernel/build_workers")
    ]
    assert resolved.values["kernel.build_workers"].source is LimitSource.default


def test_a_fixed_cap_is_not_a_key_of_the_kernel_table(tmp_path: Path) -> None:
    loaded, _ = _resolve(tmp_path, "[kernel]\nmax_artifact_bytes = 1024\n")

    assert [(f.code, f.pointer) for f in loaded.findings] == [
        (SETTINGS_UNKNOWN_KEY, "/kernel/max_artifact_bytes")
    ]
