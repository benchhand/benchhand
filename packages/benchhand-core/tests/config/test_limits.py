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
from benchhand_contracts.models.config.benchhand_schema import (
    AssemblySettings,
    BenchhandConfig,
    ServerSettings,
)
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


def test_the_units_are_the_six_of_adr_0024_and_the_two_the_moved_limits_count() -> None:
    """``attempts`` for ``flow.escalate_after_attempts`` and ``chars`` for the excerpt and quote lengths, which
    ADR-0024's list of six lacks."""
    assert set(LimitUnit) == {
        LimitUnit.bytes,
        LimitUnit.entries,
        LimitUnit.levels,
        LimitUnit.seconds,
        LimitUnit.milliseconds,
        LimitUnit.days,
        LimitUnit.attempts,
        LimitUnit.chars,
    }


def test_an_entry_takes_its_default_and_minimum_from_the_owner_field() -> None:
    assert (HOOK.default, HOOK.minimum, HOOK.ceiling) == (300, 1, 4800)
    assert (ASSEMBLY_DEPTH.default, ASSEMBLY_DEPTH.minimum, ASSEMBLY_DEPTH.ceiling) == (32, 1, 256)
    assert replace(HOOK, stated_ceiling=1000).ceiling == 1000


def test_the_derived_ceilings_move_with_the_constants(monkeypatch: pytest.MonkeyPatch) -> None:
    stated = replace(HOOK, stated_ceiling=1000)
    monkeypatch.setattr(limits_module, "DEFAULT_CEILING_FACTOR", 4)
    monkeypatch.setattr(limits_module, "DEPTH_CEILING", 128)

    assert (HOOK.ceiling, ASSEMBLY_DEPTH.ceiling, stated.ceiling) == (1200, 128, 1000)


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


MOVED_LIMITS = {
    # spec 001, research R19
    "flow.max_issues": (100, 1, 1600, LimitUnit.entries),
    "flow.excerpt_max_chars": (200, 1, 3200, LimitUnit.chars),
    "flow.escalate_after_attempts": (3, 1, 48, LimitUnit.attempts),
    "flow.max_view_packets": (200, 1, 3200, LimitUnit.entries),
    # spec 004, research R21
    "jobs.journal_retention_days": (30, 1, 480, LimitUnit.days),
    "jobs.journal_max_rows": (20_000, 1, 320_000, LimitUnit.entries),
    "jobs.max_running_jobs": (8, 1, 128, LimitUnit.entries),
    "jobs.log_max_bytes": (16_777_216, 1, 268_435_456, LimitUnit.bytes),
    "jobs.writer_wait_ms": (5000, 1, 80_000, LimitUnit.milliseconds),
    "jobs.writer_hold_ms": (2000, 1, 32_000, LimitUnit.milliseconds),
    # spec 006, research R21
    "assembly.max_depth": (32, 1, 256, LimitUnit.levels),
    # spec 007, research R16
    "record.quote_max_chars": (120, 1, 1920, LimitUnit.chars),
    "record.yaml_max_bytes": (1_048_576, 1024, 4_194_304, LimitUnit.bytes),
    # spec 007, FR-044; research R16
    "evidence.job_threshold_packets": (200, 1, 3_200, LimitUnit.entries),
    "evidence.job_threshold_bytes": (268_435_456, 1, 4_294_967_296, LimitUnit.bytes),
    # spec 008, research R19
    "envelope.result_bound_bytes": (20_000, 16_384, 320_000, LimitUnit.bytes),
    "envelope.store_max_result_bytes": (16_777_216, 1, 268_435_456, LimitUnit.bytes),
    "envelope.store_max_session_bytes": (67_108_864, 1, 1_073_741_824, LimitUnit.bytes),
    "envelope.store_max_session_results": (256, 1, 4096, LimitUnit.entries),
    "envelope.handle_retention_days": (14, 1, 224, LimitUnit.days),
    "envelope.handle_max_rows": (1_000, 1, 16_000, LimitUnit.entries),
    # spec 010, research R9
    "providers.hook_timeout_s": (300, 1, 4800, LimitUnit.seconds),
    "providers.long_hook_timeout_s": (3600, 1, 57_600, LimitUnit.seconds),
    "providers.initialize_timeout_s": (60, 1, 960, LimitUnit.seconds),
    "providers.shutdown_timeout_s": (5, 1, 80, LimitUnit.seconds),
    "providers.stderr_ring_bytes": (65_536, 65_536, 1_048_576, LimitUnit.bytes),
    "providers.stderr_tail_bytes": (4_096, 1, 65_536, LimitUnit.bytes),
    "providers.build_timeout_s": (900, 1, 14_400, LimitUnit.seconds),
    "providers.build_lock_wait_s": (900, 1, 14_400, LimitUnit.seconds),
    "providers.download_timeout_s": (600, 1, 9_600, LimitUnit.seconds),
    "providers.download_max_bytes": (2_147_483_648, 1, 34_359_738_368, LimitUnit.bytes),
    "providers.warm_pool_size": (4, 1, 64, LimitUnit.entries),
    "providers.build_queue_keys": (16, 1, 256, LimitUnit.entries),
    "providers.request_queue_length": (64, 1, 1_024, LimitUnit.entries),
    # spec 011, research R21
    "chain.max_arguments_bytes": (1_048_576, 1, 16_777_216, LimitUnit.bytes),
    "chain.max_arguments_depth": (64, 1, 256, LimitUnit.levels),
    "audit.retention_days": (30, 1, 480, LimitUnit.days),
    "audit.rotate_bytes": (8_388_608, 1, 134_217_728, LimitUnit.bytes),
    # spec 014, data-model.md ServerSettings
    "server.max_request_bytes": (2_097_152, 1_048_576, 33_554_432, LimitUnit.bytes),
    "server.max_in_flight_calls": (8, 1, 64, LimitUnit.entries),
    "server.max_waiting_calls": (64, 0, 1_024, LimitUnit.entries),
    "server.shutdown_grace_s": (10, 1, 160, LimitUnit.seconds),
    "server.roots_discovery_timeout_s": (2, 1, 32, LimitUnit.seconds),
    # spec 015, FR-040
    "freecad.version_read_timeout_s": (15, 1, 240, LimitUnit.seconds),
    "freecad.probe_timeout_s": (120, 1, 1_920, LimitUnit.seconds),
    "freecad.addon_fetch_timeout_s": (600, 1, 9_600, LimitUnit.seconds),
    # spec 016, FR-051
    "kernel.build_workers": (4, 1, 64, LimitUnit.entries),
    "kernel.diff_time_budget_s": (30, 1, 480, LimitUnit.seconds),
    "kernel.diff_reply_headroom_s": (5, 1, 80, LimitUnit.seconds),
}
"""The limits moved into the registry from the constants marked before it existed (bead bhn-ektj): each one's
default, minimum, ceiling and unit, from its owner's limits table, spec 010's other host limits (bead
bhn-mol-psm3.7, research R9), spec 014's server table (bead bhn-mjk9u), spec 015's freecad table (bead
bhn-pcv2o) and spec 016's kernel table (bead bhn-gykz4). The minimum is 1 for each but the stderr ring's,
64 KiB, the server request bound's, 1 MiB, and the waiting calls', 0, each held by its contract field."""


def test_each_moved_limit_has_the_values_of_its_owners_table() -> None:
    registered = {entry.name: entry for entry in limits_module.REGISTRY.entries() if entry.owner != "009"}

    assert set(registered) == set(MOVED_LIMITS)
    for name, expected in MOVED_LIMITS.items():
        entry = registered[name]
        assert (entry.default, entry.minimum, entry.ceiling, entry.unit) == expected, name


SERVER_LIMITS = {
    "server.max_request_bytes": ("014", LimitUnit.bytes, 2 * 1024 * 1024, 1024 * 1024, 32 * 1024 * 1024),
    "server.max_in_flight_calls": ("014", LimitUnit.entries, 8, 1, 64),
    "server.max_waiting_calls": ("014", LimitUnit.entries, 64, 0, 1024),
    "server.shutdown_grace_s": ("014", LimitUnit.seconds, 10, 1, 160),
    "server.roots_discovery_timeout_s": ("014", LimitUnit.seconds, 2, 1, 32),
}
"""Spec 014's five entries, data-model.md's ServerSettings table: owner, unit, default, minimum and ceiling."""


def test_the_server_table_registers_spec_014_s_five_limits() -> None:
    """bhn-mjk9u (FR-006, FR-026, FR-038 to FR-040): the shipped registry holds the five server.* entries with the
    values of data-model.md, and server.max_in_flight_calls states 64, not the derived 128."""
    registered = {
        entry.name: (entry.owner, entry.unit, entry.default, entry.minimum, entry.ceiling)
        for entry in limits_module.REGISTRY.entries()
        if entry.key_path[0] == "server"
    }

    assert registered == SERVER_LIMITS
    [in_flight] = [e for e in limits_module.REGISTRY.entries() if e.name == "server.max_in_flight_calls"]
    assert (in_flight.stated_ceiling, in_flight.default * limits_module.DEFAULT_CEILING_FACTOR) == (64, 128)


def test_the_generated_config_carries_the_optional_server_table() -> None:
    """C3: BenchhandConfig 0.18.0 widens with the optional, closed server table, whose defaults are the entries'."""
    assert BenchhandConfig().server is None
    config = BenchhandConfig.model_validate({"server": {"max_in_flight_calls": 4}})
    assert config.server == ServerSettings(max_in_flight_calls=4)
    assert ServerSettings().model_dump() == {
        "max_request_bytes": 2_097_152,
        "max_in_flight_calls": 8,
        "max_waiting_calls": 64,
        "shutdown_grace_s": 10,
        "roots_discovery_timeout_s": 2,
    }
    assert violations(CONFIG_ID, {"server": {"shutdown_grace_s": 30}}) == []
    assert violations(CONFIG_ID, {"server": {"max_calls": 4}}) != []
    assert violations(CONFIG_ID, {"server": {"max_request_bytes": 1_048_575}}) != []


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
    default = MOVED_LIMITS[name][0]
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
