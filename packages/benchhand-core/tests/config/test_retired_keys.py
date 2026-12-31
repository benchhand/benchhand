# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Retired keys of ``benchhand.toml``: a key that was a setting once warns with ``settings.retired_key`` and is
ignored, so an older file keeps loading; a key that never was a setting is still ``settings.unknown_key`` (ADR-0024
amendment; ADR-0026)."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_core.config import (
    BENCHHAND_CONFIG_SCHEMA_ID,
    REGISTRY,
    SETTINGS_RETIRED_KEY,
    SETTINGS_UNKNOWN_KEY,
    ConfigPaths,
    limit_refusals,
    load_config,
    resolve_limits,
)
from benchhand_core.config.load import RETIRED_KEYS

USER_DISPLAY = "~/.config/benchhand/benchhand.toml"


def _paths(tmp_path: Path, *, user: str | None = None, project: str | None = None) -> ConfigPaths:
    home = tmp_path / "home"
    user_file = home / ".config" / "benchhand" / "benchhand.toml"
    project_file = tmp_path / "project" / "benchhand.toml"
    for file, text in ((user_file, user), (project_file, project)):
        if text is not None:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")
    return ConfigPaths(user_file=user_file, project_file=project_file, home=home)


def _only(findings: tuple[Finding, ...]) -> Finding:
    assert len(findings) == 1, findings
    return findings[0]


def test_a_retired_key_in_a_project_file_warns_and_is_ignored(tmp_path: Path) -> None:
    project = "[jobs]\nmax_running_jobs = 4\n# old\nresult_max_bytes = 123456789\n"

    loaded = load_config(_paths(tmp_path, project=project), limit_paths=REGISTRY.key_paths())

    finding = _only(loaded.findings)
    assert (finding.code, finding.severity, finding.path, finding.line, finding.pointer) == (
        SETTINGS_RETIRED_KEY,
        Severity.warning,
        "benchhand.toml",
        4,
        "/jobs/result_max_bytes",
    )
    assert finding.message == (
        "benchhand.toml line 4: jobs.result_max_bytes is retired, so its value is ignored: "
        "a job's result is capped at a fixed 8 MiB"
    )
    assert finding.action == "remove the key"
    assert "123456789" not in finding.message
    assert loaded.unusable == ()
    assert loaded.config.jobs is not None
    assert loaded.config.jobs.max_running_jobs == 4, "the file's other keys still apply"
    assert loaded.layers[0].values == {"jobs": {"max_running_jobs": 4}}
    assert loaded.layers[0].refusals == (), "a retired key refuses no reader of a limit"


def test_a_retired_key_in_the_user_file_warns_at_its_line(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, user="[jobs]\nmax_arguments_bytes = 1\n"))

    finding = _only(loaded.findings)
    assert (finding.code, finding.severity, finding.host_path) == (
        SETTINGS_RETIRED_KEY,
        Severity.warning,
        USER_DISPLAY,
    )
    assert finding.message == (
        f"{USER_DISPLAY} line 2: jobs.max_arguments_bytes is retired, so its value is ignored: "
        "the chain's argument bound applies (spec 011, FR-069)"
    )
    assert loaded.config == BenchhandConfig()


def test_a_retired_key_leaves_every_limit_readable(tmp_path: Path) -> None:
    """A retired key is never a refused value, so the shared limit gate refuses no reader over it."""
    project = "[jobs]\nresult_max_bytes = 5\nmax_arguments_bytes = 5\njournal_max_rows = 10\n"

    loaded = load_config(_paths(tmp_path, project=project), limit_paths=REGISTRY.key_paths())
    resolved = resolve_limits(loaded.layers)
    names = [entry.name for entry in REGISTRY.entries()]

    assert [finding.code for finding in loaded.findings] == [SETTINGS_RETIRED_KEY, SETTINGS_RETIRED_KEY]
    assert limit_refusals(loaded.layers, resolved, names) == ()
    assert resolved.values["jobs.journal_max_rows"].value == 10
    assert not {"jobs.result_max_bytes", "jobs.max_arguments_bytes"} & set(names)


def test_each_retired_storage_key_warns_while_the_neighbouring_tables_still_apply(tmp_path: Path) -> None:
    """Security cut S18: the storage table lost its last key, so a file that still sets both keys loads."""
    project = "[storage]\nmax_git_file_bytes = 1\nmax_path_bytes = 1000\n[assembly]\nmax_depth = 8\n"

    loaded = load_config(_paths(tmp_path, project=project), limit_paths=REGISTRY.key_paths())
    resolved = resolve_limits(loaded.layers)

    assert [(f.code, f.severity, f.pointer) for f in loaded.findings] == [
        (SETTINGS_RETIRED_KEY, Severity.warning, "/storage/max_git_file_bytes"),
        (SETTINGS_RETIRED_KEY, Severity.warning, "/storage/max_path_bytes"),
    ]
    assert loaded.unusable == ()
    assert resolved.values["assembly.max_depth"].value == 8
    assert not {entry.name for entry in REGISTRY.entries() if entry.name.startswith("storage.")}


def test_each_retired_assembly_count_warns_while_the_depth_limit_beside_it_applies(tmp_path: Path) -> None:
    project = (
        "[assembly]\nmax_occurrences = 1\nmax_subassemblies = 1\nmax_steps = 1\n"
        "max_retained_by_ids = 1\nmax_depth = 8\n"
    )

    loaded = load_config(_paths(tmp_path, project=project), limit_paths=REGISTRY.key_paths())
    resolved = resolve_limits(loaded.layers)

    assert [(f.code, f.severity, f.pointer) for f in loaded.findings] == [
        (SETTINGS_RETIRED_KEY, Severity.warning, f"/assembly/{key}")
        for key in ("max_occurrences", "max_subassemblies", "max_steps", "max_retained_by_ids")
    ]
    assert loaded.unusable == ()
    assert resolved.values["assembly.max_depth"].value == 8


@pytest.mark.parametrize("key", ["budget_bytes", "lock_wait_ms"])
def test_each_retired_audit_key_warns_while_the_audit_limits_beside_it_apply(
    tmp_path: Path, key: str
) -> None:
    project = f"[audit]\n{key} = 5\nrotate_bytes = 4096\nretention_days = 7\n"

    loaded = load_config(_paths(tmp_path, project=project), limit_paths=REGISTRY.key_paths())
    resolved = resolve_limits(loaded.layers)

    finding = _only(loaded.findings)
    assert (finding.code, finding.severity, finding.line, finding.pointer) == (
        SETTINGS_RETIRED_KEY,
        Severity.warning,
        2,
        f"/audit/{key}",
    )
    assert loaded.unusable == ()
    assert resolved.values["audit.rotate_bytes"].value == 4096
    assert resolved.values["audit.retention_days"].value == 7
    assert f"audit.{key}" not in {entry.name for entry in REGISTRY.entries()}


def test_each_retired_cel_key_warns_while_the_neighbouring_tables_still_apply(tmp_path: Path) -> None:
    keys = (
        "max_source_bytes",
        "max_artifact_bytes",
        "max_json_depth",
        "max_expression_depth",
        "compile_timeout_seconds",
        "max_output_bytes",
        "max_error_bytes",
        "max_authored_text_bytes",
    )
    project = "[cel]\n" + "".join(f"{key} = 1\n" for key in keys) + "[assembly]\nmax_depth = 8\n"

    loaded = load_config(_paths(tmp_path, project=project), limit_paths=REGISTRY.key_paths())
    resolved = resolve_limits(loaded.layers)

    assert [(f.code, f.severity, f.pointer) for f in loaded.findings] == [
        (SETTINGS_RETIRED_KEY, Severity.warning, f"/cel/{key}") for key in keys
    ]
    assert loaded.unusable == ()
    assert resolved.values["assembly.max_depth"].value == 8
    assert not {entry.name for entry in REGISTRY.entries() if entry.name.startswith("cel.")}


def test_each_retired_flow_key_warns_while_the_flow_settings_beside_it_apply(tmp_path: Path) -> None:
    """Security cut S23: the file-size and depth bounds are fixed, and the activation-list and retention keys have
    no bound left. The flow table's other limits still load from the same table."""
    keys = ("max_file_bytes", "max_depth", "max_activation_entries", "settled_retention_days")
    project = (
        "[flow]\n" + "".join(f"{key} = 1\n" for key in keys) + "max_issues = 7\nexcerpt_max_chars = 50\n"
    )

    loaded = load_config(_paths(tmp_path, project=project), limit_paths=REGISTRY.key_paths())
    resolved = resolve_limits(loaded.layers)

    assert [(f.code, f.severity, f.line, f.pointer) for f in loaded.findings] == [
        (SETTINGS_RETIRED_KEY, Severity.warning, line, f"/flow/{key}")
        for line, key in enumerate(keys, start=2)
    ]
    assert loaded.unusable == ()
    assert resolved.values["flow.max_issues"].value == 7
    assert resolved.values["flow.excerpt_max_chars"].value == 50
    assert not {f"flow.{key}" for key in keys} & {entry.name for entry in REGISTRY.entries()}


def test_each_key_no_code_read_is_retired_and_warns_while_the_settings_beside_it_apply(
    tmp_path: Path,
) -> None:
    """Bead bhn-04j49: two registry entries that nothing read, and no setting did anything, are retired. A file that
    still sets one loads with a warning for it, and the settings beside it apply. The two ``kernel`` diff keys were
    retired with them and are settings again (M4.4, bead bhn-hdcaj.4), so they warn no more."""
    project = (
        "[flow]\nescalate_after_attempts = 2\nmax_view_packets = 10\nmax_issues = 7\n"
        "[kernel]\ndiff_time_budget_s = 9\ndiff_reply_headroom_s = 3\nbuild_workers = 2\n"
    )

    loaded = load_config(_paths(tmp_path, project=project), limit_paths=REGISTRY.key_paths())
    resolved = resolve_limits(loaded.layers)

    assert [(f.code, f.severity, f.pointer) for f in loaded.findings] == [
        (SETTINGS_RETIRED_KEY, Severity.warning, pointer)
        for pointer in (
            "/flow/escalate_after_attempts",
            "/flow/max_view_packets",
        )
    ]
    assert loaded.unusable == ()
    assert (
        resolved.values["flow.max_issues"].value,
        resolved.values["kernel.build_workers"].value,
        resolved.values["kernel.diff_time_budget_s"].value,
        resolved.values["kernel.diff_reply_headroom_s"].value,
    ) == (7, 2, 9, 3)
    assert not {"flow.escalate_after_attempts", "flow.max_view_packets"} & {
        entry.name for entry in REGISTRY.entries()
    }


SPEC_009_KEYS = {
    "doctor": ("probe_timeout_s", "probe_max_output_bytes"),
    "setup": ("download_timeout_s", "download_max_bytes", "extract_max_bytes", "extract_max_entries"),
    "rules": ("max_walk_entries", "max_walk_depth", "max_lists"),
}
"""The nine keys of the doctor, setup and rules tables that security cut S24 retired."""


def test_each_retired_spec_009_key_warns_while_the_neighbouring_tables_still_apply(tmp_path: Path) -> None:
    pairs = [(table, key) for table, keys in SPEC_009_KEYS.items() for key in keys]
    project = (
        "".join(
            f"[{table}]\n" + "".join(f"{key} = 1\n" for key in keys) for table, keys in SPEC_009_KEYS.items()
        )
        + "[assembly]\nmax_depth = 8\n"
    )

    loaded = load_config(_paths(tmp_path, project=project), limit_paths=REGISTRY.key_paths())
    resolved = resolve_limits(loaded.layers)

    assert len(pairs) == 9
    assert [(f.code, f.severity, f.pointer) for f in loaded.findings] == [
        (SETTINGS_RETIRED_KEY, Severity.warning, f"/{table}/{key}") for table, key in pairs
    ]
    assert loaded.unusable == ()
    assert resolved.values["assembly.max_depth"].value == 8
    assert not {entry.name for entry in REGISTRY.entries() if entry.name.split(".")[0] in SPEC_009_KEYS}


def test_an_unknown_key_beside_a_retired_one_is_still_an_error(tmp_path: Path) -> None:
    project = "[jobs]\nresult_max_bytes = 5\nresult_max_byte = 5\n"

    loaded = load_config(_paths(tmp_path, project=project))

    assert [(f.code, f.severity, f.line) for f in loaded.findings] == [
        (SETTINGS_RETIRED_KEY, Severity.warning, 2),
        (SETTINGS_UNKNOWN_KEY, Severity.error, 3),
    ]


def test_a_retired_key_outside_its_table_is_an_unknown_key(tmp_path: Path) -> None:
    """A retired key is retired at its own path only: the same field name in another table was never a setting."""
    loaded = load_config(_paths(tmp_path, project="[flow]\nresult_max_bytes = 5\n"))

    finding = _only(loaded.findings)
    assert (finding.code, finding.pointer) == (SETTINGS_UNKNOWN_KEY, "/flow/result_max_bytes")


@pytest.mark.parametrize("parts", sorted(RETIRED_KEYS))
def test_each_retired_key_is_out_of_the_contract(parts: tuple[str, str]) -> None:
    """A retired key is taken out of the contract in the change that retires it, so no layer can set it. A table
    that lost its last key (`storage`, `cel`, `doctor`, `setup`, `rules`, `record`) is out of the contract too, so the refusal is
    at the document. The `evidence` table lost its last key and came back with others (config/benchhand 0.21.0), so
    its retired key is refused at the table."""
    table, key = parts
    refused_at = "" if table in {"storage", "cel", "doctor", "setup", "rules", "record"} else f"/{table}"
    found = violations(BENCHHAND_CONFIG_SCHEMA_ID, {table: {key: 1}})
    assert [violation.pointer for violation in found] == [refused_at]


def test_a_retired_key_of_a_removed_table_warns_and_leaves_the_file_loading(tmp_path: Path) -> None:
    """``storage.max_path_bytes`` was the last key of its table, which the contract no longer has: the empty table
    goes with it, so it is no unknown table."""
    loaded = load_config(
        _paths(tmp_path, project="[storage]\nmax_path_bytes = 5\n[assembly]\nmax_depth = 60\n")
    )

    finding = _only(loaded.findings)
    assert (finding.code, finding.severity, finding.pointer) == (
        SETTINGS_RETIRED_KEY,
        Severity.warning,
        "/storage/max_path_bytes",
    )
    assert loaded.unusable == ()
    assert loaded.config.assembly is not None
    assert loaded.config.assembly.max_depth == 60


def test_an_empty_table_of_a_removed_table_loads_without_a_finding(tmp_path: Path) -> None:
    """A file written when ``[storage]`` still existed may hold it empty: it says what a missing table does."""
    loaded = load_config(_paths(tmp_path, project="[storage]\n[assembly]\nmax_depth = 60\n"))

    assert loaded.findings == ()
    assert loaded.unusable == ()
    assert loaded.config.assembly is not None
    assert loaded.config.assembly.max_depth == 60


def test_a_table_of_a_removed_table_with_an_unknown_key_is_still_refused(tmp_path: Path) -> None:
    loaded = load_config(_paths(tmp_path, project="[storage]\nsomething_else = 1\n"))

    finding = _only(loaded.findings)
    assert finding.code == SETTINGS_UNKNOWN_KEY


def test_the_retired_key_of_the_evidence_table_warns_beside_its_job_thresholds(tmp_path: Path) -> None:
    """``evidence.yaml_aliases`` was retired with its table, which came back holding the job thresholds of
    ``evidence.assess``: the retired key still warns and is ignored, and the table's own keys load."""
    project = "[evidence]\nyaml_aliases = 5\njob_threshold_packets = 10\n"
    loaded = load_config(_paths(tmp_path, project=project))

    finding = _only(loaded.findings)
    assert (finding.code, finding.pointer) == (SETTINGS_RETIRED_KEY, "/evidence/yaml_aliases")
    assert loaded.unusable == ()
    assert loaded.config.evidence is not None
    assert loaded.config.evidence.job_threshold_packets == 10
