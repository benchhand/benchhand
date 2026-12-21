# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The limit registry: plain precedence over the four layers, the range check at each, the loader's minimum rule
for registered limits, and the ceilings derived from the two constants (spec 009, FR-071 to FR-073; ADR-0024;
ADR-0026).

``BenchhandConfig`` 0.1.0 has no tables yet, so the files load against the ``provider/settings`` contract, the
future ``providers`` table, and each layer is placed under that table. The entries are declared by an owner of
the test's own, in a ``LimitRegistry`` of its own, so the module's ``REGISTRY`` holds no test entry."""

from __future__ import annotations

import itertools
import sys
import types
from dataclasses import replace
from pathlib import Path

import pytest
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.config.benchhand_schema import AssemblySettings
from benchhand_contracts.models.provider.settings_schema import ProviderSettings
from benchhand_core.config import (
    SETTINGS_INVALID_VALUE,
    SETTINGS_LIMIT_OUT_OF_RANGE,
    SETTINGS_LIMIT_UNKNOWN,
    ConfigLayer,
    ConfigPaths,
    LimitEntry,
    LimitRegistry,
    LimitSource,
    LimitUnit,
    LimitValue,
    ResolvedLimits,
    limit_refusals,
    load_config,
    resolve_limits,
)
from benchhand_core.config import limits as limits_module
from benchhand_core.record.finding import Severity

SETTINGS_ID = "https://benchhand.github.io/benchhand/contracts/provider/settings.schema.json"
CONFIG_ID = "https://benchhand.github.io/benchhand/contracts/config/benchhand.schema.json"
USER_DISPLAY = "~/.config/benchhand/benchhand.toml"

HOOK = LimitEntry(
    name="providers.hook_timeout_s",
    owner="010",
    settings=ProviderSettings,
    unit=LimitUnit.seconds,
)
"""Default 300 and minimum 1 from the generated field, so the derived ceiling is 4800."""
ASSEMBLY_DEPTH = LimitEntry(
    name="assembly.max_depth",
    owner="006",
    settings=AssemblySettings,
    unit=LimitUnit.levels,
)
"""A depth entry: default 32 and minimum 1 from the generated field, so the derived ceiling is the depth ceiling."""


def _registry(*entries: LimitEntry) -> LimitRegistry:
    """A registry over one owner of the test's own that declares ``entries``, published before it returns, so
    the owner module leaves ``sys.modules`` again."""
    name = f"_test_limit_owner_{next(_OWNER_NUMBERS)}"
    owner = types.ModuleType(name)
    owner.LIMITS = tuple(entries or (HOOK,))  # type: ignore[attr-defined]
    sys.modules[name] = owner
    try:
        registry = LimitRegistry((name,))
        registry.entries()
    finally:
        del sys.modules[name]
    return registry


_OWNER_NUMBERS = itertools.count()


def _paths(tmp_path: Path, user: str | None = None, project: str | None = None) -> ConfigPaths:
    home = tmp_path / "home"
    user_file = home / ".config" / "benchhand" / "benchhand.toml"
    project_file = tmp_path / "project" / "benchhand.toml"
    for file, text in ((user_file, user), (project_file, project)):
        if text is not None:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
    return ConfigPaths(user_file=user_file, project_file=project_file, home=home)


def _resolve(
    tmp_path: Path,
    user: str | None = None,
    project: str | None = None,
    cli: dict[str, int] | None = None,
    registry: LimitRegistry | None = None,
) -> tuple[tuple[Finding, ...], ResolvedLimits]:
    """Load the files as the ``providers`` table, then resolve: the loader's findings and the resolution."""
    registry = registry or _registry()
    limit_paths = [(field,) for table, field in registry.key_paths() if table == "providers"]
    loaded = load_config(
        _paths(tmp_path, user, project),
        schema_id=SETTINGS_ID,
        model=ProviderSettings,
        limit_paths=limit_paths,
    )
    layers = [_as_providers_table(layer) for layer in loaded.layers]
    return loaded.findings, resolve_limits(layers, cli, registry=registry)


def _as_providers_table(layer: ConfigLayer) -> ConfigLayer:
    positions = {("providers", *parts): position for parts, position in layer.positions.items()}
    return replace(layer, values={"providers": layer.values}, positions=positions)


def _only(findings: tuple[Finding, ...]) -> Finding:
    assert len(findings) == 1, findings
    return findings[0]


def test_each_layer_overrides_the_ones_below(tmp_path: Path) -> None:
    user, project = "hook_timeout_s = 600\n", "hook_timeout_s = 450\n"
    cases = [
        ({}, LimitValue(HOOK.name, 300, LimitSource.default)),
        ({"user": user}, LimitValue(HOOK.name, 600, LimitSource.user, USER_DISPLAY)),
        (
            {"user": user, "project": project},
            LimitValue(HOOK.name, 450, LimitSource.project, "benchhand.toml"),
        ),
        (
            {"user": user, "project": project, "cli": {HOOK.name: 900}},
            LimitValue(HOOK.name, 900, LimitSource.cli),
        ),
    ]
    for index, (layers, expected) in enumerate(cases):
        found, resolved = _resolve(tmp_path / str(index), **layers)
        assert found == ()
        assert resolved.findings == ()
        assert resolved.values == {HOOK.name: expected}


@pytest.mark.parametrize("value", [4801, -5], ids=["over the ceiling", "under the minimum"])
def test_a_user_value_out_of_range_refuses_a_reader_of_the_limit(tmp_path: Path, value: int) -> None:
    """FR-073 (owner ruling REFUSE, 2026-12-05): the finding refuses every reader of the limit through
    ``limit_refusals``; the default resolved under it is only what a reporter shows."""
    found, resolved = _resolve(tmp_path, user=f"# timeouts\nhook_timeout_s = {value}\n")

    assert resolved.values[HOOK.name] == LimitValue(HOOK.name, 300, LimitSource.default)
    finding = _only(found + resolved.findings)
    assert limit_refusals((), resolved, [HOOK.name], registry=_registry()) == (finding,)
    assert (finding.code, finding.severity, finding.host_path) == (
        SETTINGS_LIMIT_OUT_OF_RANGE,
        Severity.error,
        USER_DISPLAY,
    )
    assert finding.message == (
        f"{USER_DISPLAY} line 2: providers.hook_timeout_s is out of range: it must be 1 to 4800 seconds"
    )
    assert str(value) not in finding.message


@pytest.mark.parametrize("value", [4801, -5], ids=["over the ceiling", "under the minimum"])
def test_a_project_value_out_of_range_refuses_a_reader_of_the_limit(tmp_path: Path, value: int) -> None:
    """FR-073: as for the user's file; the user's value resolved under it is only what a reporter shows."""
    found, resolved = _resolve(
        tmp_path, user="hook_timeout_s = 600\n", project=f"\nhook_timeout_s = {value}\n"
    )

    assert resolved.values[HOOK.name] == LimitValue(HOOK.name, 600, LimitSource.user, USER_DISPLAY)
    finding = _only(found + resolved.findings)
    assert limit_refusals((), resolved, [HOOK.name], registry=_registry()) == (finding,)
    assert (finding.code, finding.path, finding.line, finding.pointer) == (
        SETTINGS_LIMIT_OUT_OF_RANGE,
        "benchhand.toml",
        2,
        "/providers/hook_timeout_s",
    )
    assert (
        finding.message
        == "benchhand.toml line 2: providers.hook_timeout_s is out of range: it must be 1 to 4800 seconds"
    )
    assert str(value) not in finding.message


@pytest.mark.parametrize("value", [4801, -5], ids=["over the ceiling", "under the minimum"])
def test_a_cli_value_out_of_range_refuses_a_reader_of_the_limit(tmp_path: Path, value: int) -> None:
    """FR-073 and FR-064: a ``--limit`` out of range refuses as well; the project's value resolved under it is
    only what a reporter shows."""
    found, resolved = _resolve(tmp_path, project="hook_timeout_s = 200\n", cli={HOOK.name: value})

    assert found == ()
    assert resolved.values[HOOK.name] == LimitValue(HOOK.name, 200, LimitSource.project, "benchhand.toml")
    finding = _only(resolved.findings)
    assert limit_refusals((), resolved, [HOOK.name], registry=_registry()) == (finding,)
    assert (finding.code, finding.subject, finding.path, finding.host_path) == (
        SETTINGS_LIMIT_OUT_OF_RANGE,
        "--limit",
        None,
        None,
    )
    assert (
        finding.message == "--limit: providers.hook_timeout_s is out of range: it must be 1 to 4800 seconds"
    )


def test_a_project_value_raises_a_limit_over_the_user_value_and_the_default(tmp_path: Path) -> None:
    """Plain precedence (ADR-0026): a project's file overrides the layers below it, above them as well as below,
    within the entry's range."""
    _, over_user = _resolve(
        tmp_path / "user", user="hook_timeout_s = 600\n", project="hook_timeout_s = 900\n"
    )
    _, over_default = _resolve(tmp_path / "default", project="hook_timeout_s = 301\n")

    assert over_user.findings == over_default.findings == ()
    assert over_user.values[HOOK.name] == LimitValue(HOOK.name, 900, LimitSource.project, "benchhand.toml")
    assert over_default.values[HOOK.name] == LimitValue(HOOK.name, 301, LimitSource.project, "benchhand.toml")


def test_the_user_file_and_the_cli_raise_up_to_the_ceiling(tmp_path: Path) -> None:
    _, by_user = _resolve(tmp_path / "user", user="hook_timeout_s = 4800\n")
    _, by_cli = _resolve(tmp_path / "cli", project="hook_timeout_s = 100\n", cli={HOOK.name: 4800})

    assert by_user.findings == by_cli.findings == ()
    assert by_user.values[HOOK.name] == LimitValue(HOOK.name, 4800, LimitSource.user, USER_DISPLAY)
    assert by_cli.values[HOOK.name] == LimitValue(HOOK.name, 4800, LimitSource.cli)


@pytest.mark.parametrize("layer", ["user", "project"])
def test_an_under_minimum_file_value_gives_one_range_finding_and_no_contract_finding(
    tmp_path: Path, layer: str
) -> None:
    text = "hook_timeout_s = 0\n"
    found, resolved = _resolve(tmp_path, user=text) if layer == "user" else _resolve(tmp_path, project=text)

    assert found == (), "the loader leaves a registered limit's minimum to the registry"
    assert _only(resolved.findings).code == SETTINGS_LIMIT_OUT_OF_RANGE


def test_an_under_minimum_limit_never_reaches_the_merged_config(tmp_path: Path) -> None:
    loaded = load_config(
        _paths(tmp_path, user="hook_timeout_s = 0\n"),
        schema_id=SETTINGS_ID,
        model=ProviderSettings,
        limit_paths=[("hook_timeout_s",)],
    )

    assert loaded.config.hook_timeout_s == 300
    assert loaded.layers[0].values == {"hook_timeout_s": 0}


def test_a_key_that_is_no_limit_keeps_its_contract_finding_under_its_minimum(tmp_path: Path) -> None:
    found, resolved = _resolve(tmp_path, project="long_hook_timeout_s = 0\n")

    assert _only(found).code == SETTINGS_INVALID_VALUE
    assert resolved.findings == ()


@pytest.mark.parametrize("text", ['"ten"', "4801.0", "600.0"], ids=["string", "float over", "float in range"])
def test_a_limit_of_the_wrong_type_keeps_its_contract_finding(tmp_path: Path, text: str) -> None:
    loaded = load_config(
        _paths(tmp_path, user=f"hook_timeout_s = {text}\n"),
        schema_id=SETTINGS_ID,
        model=ProviderSettings,
        limit_paths=[("hook_timeout_s",)],
    )
    found, resolved = _resolve(tmp_path, user=f"hook_timeout_s = {text}\n")

    finding = _only(found)
    assert finding.code == SETTINGS_INVALID_VALUE
    assert finding.message == f"{USER_DISPLAY} line 1: hook_timeout_s must be an integer"
    assert loaded.config.hook_timeout_s == 300, "the merge never coerces the refused value"
    assert loaded.layers[0].values == {}
    assert resolved.findings == ()
    assert resolved.values[HOOK.name].source is LimitSource.default


def test_only_a_minimum_is_left_to_the_registry(tmp_path: Path) -> None:
    loaded = load_config(
        _paths(tmp_path, user="manifests = 5\n"),
        schema_id=SETTINGS_ID,
        model=ProviderSettings,
        limit_paths=[("manifests",)],
    )

    assert _only(loaded.findings).code == SETTINGS_INVALID_VALUE, (
        "an integer that breaks its type stays refused"
    )
    assert loaded.layers[0].values == {}


def test_a_cli_name_no_entry_has_is_unknown(tmp_path: Path) -> None:
    _, resolved = _resolve(tmp_path, cli={"providers.hook_timeout": 5, "not a name": 1})

    assert [(finding.code, finding.message) for finding in resolved.findings] == [
        (SETTINGS_LIMIT_UNKNOWN, "--limit: providers.hook_timeout is not a limit"),
        (SETTINGS_LIMIT_UNKNOWN, "--limit: the name given is not a limit"),
    ]


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"name": "hook_timeout_s"}, "isn't <table>.<field>"),
        ({"name": "providers.no_such_field"}, "has no field no_such_field"),
        ({"stated_ceiling": 299}, "minimum <= default <= ceiling"),
        ({"name": "providers.manifests"}, "has no integer minimum in its contract"),
    ],
)
def test_an_entry_that_breaks_its_shape_is_refused(changes: dict[str, object], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        replace(HOOK, **changes)


def test_the_derived_ceilings_move_with_the_constants(monkeypatch: pytest.MonkeyPatch) -> None:
    stated = replace(HOOK, stated_ceiling=1000)
    monkeypatch.setattr(limits_module, "DEFAULT_CEILING_FACTOR", 4)
    monkeypatch.setattr(limits_module, "DEPTH_CEILING", 128)

    assert (HOOK.ceiling, ASSEMBLY_DEPTH.ceiling, stated.ceiling) == (1200, 128, 1000)


def test_the_published_config_contract_refuses_an_unknown_server_key() -> None:
    assert violations(CONFIG_ID, {"server": {"max_calls": 4}}) != []


def test_a_project_value_of_a_server_limit_applies_within_its_ceiling(tmp_path: Path) -> None:
    """Plain precedence within each ceiling (spec 009 FR-074; ADR-0026): a project's file raises or lowers a server
    limit over the user's, --limit wins over both, and a value past the stated ceiling is refused."""
    registry = _registry(
        *(entry for entry in limits_module.REGISTRY.entries() if entry.key_path[0] == "server")
    )
    user = "[server]\nshutdown_grace_s = 5\nmax_in_flight_calls = 4\n"
    project = "[server]\nshutdown_grace_s = 30\nmax_in_flight_calls = 65\nmax_waiting_calls = 0\n"
    loaded = load_config(_paths(tmp_path, user, project), limit_paths=registry.key_paths())
    resolved = resolve_limits(loaded.layers, {"server.roots_discovery_timeout_s": 32}, registry=registry)

    assert [(f.code, f.pointer) for f in resolved.findings] == [
        (SETTINGS_LIMIT_OUT_OF_RANGE, "/server/max_in_flight_calls"),
    ]
    values = {name: (value.value, value.source) for name, value in resolved.values.items()}
    assert values == {
        "server.max_request_bytes": (2_097_152, LimitSource.default),
        "server.max_in_flight_calls": (4, LimitSource.user),
        "server.max_waiting_calls": (0, LimitSource.project),
        "server.shutdown_grace_s": (30, LimitSource.project),
        "server.roots_discovery_timeout_s": (32, LimitSource.cli),
    }


def test_moved_limits_resolve_from_their_tables_in_benchhand_toml(tmp_path: Path) -> None:
    moved = {entry.name: entry for entry in limits_module.REGISTRY.entries()}
    registry = _registry(
        *(
            moved[name]
            for name in (
                "flow.excerpt_max_chars",
                "flow.escalate_after_attempts",
                "record.quote_max_chars",
                "assembly.max_depth",
                "audit.rotate_bytes",
            )
        )
    )
    user = "[audit]\nrotate_bytes = 2000\n"
    project = (
        "[flow]\nexcerpt_max_chars = 400\nescalate_after_attempts = 5\n\n"
        "[record]\nquote_max_chars = 10\n\n[assembly]\nmax_depth = 257\n"
    )
    loaded = load_config(_paths(tmp_path, user, project), limit_paths=registry.key_paths())
    resolved = resolve_limits(loaded.layers, registry=registry)

    assert loaded.findings == ()
    assert [(f.code, f.pointer) for f in resolved.findings] == [
        (SETTINGS_LIMIT_OUT_OF_RANGE, "/assembly/max_depth"),
    ]
    values = resolved.values
    assert values["flow.excerpt_max_chars"] == LimitValue(
        "flow.excerpt_max_chars", 400, LimitSource.project, "benchhand.toml"
    )
    assert values["flow.escalate_after_attempts"].value == 5
    assert values["record.quote_max_chars"].value == 10
    assert values["assembly.max_depth"] == LimitValue("assembly.max_depth", 32, LimitSource.default)
    assert values["audit.rotate_bytes"] == LimitValue(
        "audit.rotate_bytes", 2000, LimitSource.user, USER_DISPLAY
    )


@pytest.mark.parametrize("name", ["record.quote_max_chars"])
def test_a_project_may_lower_or_raise_a_record_limit_within_its_range(tmp_path: Path, name: str) -> None:
    """Spec 007 FR-040's quote length under spec 009 FR-073 and plain precedence (ADR-0026): a project's value
    below or above the default takes effect, and one below the minimum of 1 is refused with
    settings.limit_out_of_range, which refuses a reader of the bound (``limit_refusals``). The default is what a
    reporter shows in the last case."""
    entry = next(entry for entry in limits_module.REGISTRY.entries() if entry.name == name)
    registry = _registry(entry)
    key = name.removeprefix("record.")
    default = 120
    cases = {
        "lower": (default - 1, [], LimitValue(name, default - 1, LimitSource.project, "benchhand.toml")),
        "raise": (default + 1, [], LimitValue(name, default + 1, LimitSource.project, "benchhand.toml")),
        "under": (0, [SETTINGS_LIMIT_OUT_OF_RANGE], LimitValue(name, default, LimitSource.default)),
    }
    for case, (value, codes, in_force) in cases.items():
        project = f"[record]\n{key} = {value}\n"
        loaded = load_config(_paths(tmp_path / case, None, project), limit_paths=registry.key_paths())
        resolved = resolve_limits(loaded.layers, registry=registry)

        assert loaded.findings == (), case
        assert [(f.code, f.pointer) for f in resolved.findings] == [
            (code, f"/record/{key}") for code in codes
        ], case
        assert resolved.values[name] == in_force, case
        refused = limit_refusals(loaded.layers, resolved, [name], registry=registry)
        assert [f.code for f in refused] == [c for c in codes if c == SETTINGS_LIMIT_OUT_OF_RANGE], case
