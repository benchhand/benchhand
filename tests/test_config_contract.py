# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The config/benchhand contract, the shape of benchhand.toml (spec 009, plan Contracts 1; FR-062)."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import benchhand_contracts
import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from pydantic import ValidationError

CONFIG_ID = "https://benchhand.dev/contracts/config/benchhand.schema.json"
REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG_SCHEMA = Path(benchhand_contracts.__file__).parent / "schemas" / "config" / "benchhand.schema.json"


def test_an_empty_config_is_valid() -> None:
    assert violations(CONFIG_ID, {}) == []
    BenchhandConfig.model_validate({})


@pytest.mark.parametrize("key", ["audits", "container"])
def test_an_unknown_top_level_key_is_refused(key: str) -> None:
    found = violations(CONFIG_ID, {key: {}})
    assert [violation.pointer for violation in found] == [""]
    assert key in str(found[0])
    with pytest.raises(ValidationError, match=key):
        BenchhandConfig.model_validate({key: {}})


@pytest.mark.parametrize("table", ["doctor", "setup", "rules"])
def test_a_table_of_a_retired_spec_009_setting_is_refused(table: str) -> None:
    """Spec 009's probe and download bounds are fixed constants and its walk has no bound (security cut S24), so the
    contract has no table for them."""
    instance = tomllib.loads(f"[{table}]\nmax_widgets = 1\n")

    assert [violation.pointer for violation in violations(CONFIG_ID, instance)] == [""]
    with pytest.raises(ValidationError, match=table):
        BenchhandConfig.model_validate(instance)


def test_the_jobs_table_accepts_the_retention_of_spec_004() -> None:
    instance = tomllib.loads("[jobs]\njournal_retention_days = 14\n")

    assert violations(CONFIG_ID, instance) == []
    config = BenchhandConfig.model_validate(instance)
    assert config.jobs is not None
    assert config.jobs.journal_retention_days == 14
    assert config.jobs.journal_max_rows == 20000, "a key the table leaves out keeps spec 004's default"


def test_the_jobs_table_refuses_an_unknown_key() -> None:
    instance = tomllib.loads("[jobs]\njournal_retention_days = 14\nretention_days = 3\n")

    found = violations(CONFIG_ID, instance)
    assert [violation.pointer for violation in found] == ["/jobs"]
    assert "retention_days" in str(found[0])
    with pytest.raises(ValidationError, match="retention_days"):
        BenchhandConfig.model_validate(instance)


def test_the_jobs_table_refers_to_spec_004_and_copies_no_field() -> None:
    schema = json.loads(
        (
            REPO_ROOT
            / "packages/benchhand-contracts/src/benchhand_contracts/schemas/config/benchhand.schema.json"
        ).read_text(encoding="utf-8")
    )

    assert schema["properties"]["jobs"]["$ref"] == "../jobs/job.schema.json#/$defs/JobSettings"
    assert "journal_retention_days" not in json.dumps(schema)
    assert "JobSettings" not in schema.get("$defs", {})


def test_the_audit_table_accepts_retention_days() -> None:
    instance = tomllib.loads("[audit]\nretention_days = 7\n")

    assert violations(CONFIG_ID, instance) == []
    audit = BenchhandConfig.model_validate(instance).audit
    assert audit is not None
    assert audit.retention_days == 7


def test_an_unknown_key_inside_the_audit_table_is_refused() -> None:
    instance = tomllib.loads("[audit]\nretention_days = 7\nmax_widgets = 1\n")

    found = violations(CONFIG_ID, instance)
    assert [violation.pointer for violation in found] == ["/audit"]
    assert "max_widgets" in str(found[0])
    with pytest.raises(ValidationError, match="max_widgets"):
        BenchhandConfig.model_validate(instance)


def test_the_audit_table_is_a_reference_to_spec_011s_audit_settings_with_no_copied_field() -> None:
    property_schema = json.loads(CONFIG_SCHEMA.read_text(encoding="utf-8"))["properties"]["audit"]

    assert property_schema["$ref"] == "../tool/audit.schema.json#/$defs/AuditSettings"
    assert {"properties", "type", "additionalProperties"}.isdisjoint(property_schema)


def test_the_versioning_entry_leads_with_the_published_config_version() -> None:
    """The generated history page of config/benchhand has one entry that opens with a version, the published one."""
    version = json.loads(CONFIG_SCHEMA.read_text(encoding="utf-8"))["x-version"]
    entries = [
        line
        for line in (REPO_ROOT / "docs" / "contract" / "generated" / "versions" / "config" / "benchhand.md")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.startswith("`config/benchhand.schema.json` (version ")
    ]

    assert [entry.split("`")[3] for entry in entries] == [version]


def test_the_freecad_table_accepts_its_three_waits() -> None:
    instance = tomllib.loads(
        "[freecad]\nversion_read_timeout_s = 30\nprobe_timeout_s = 240\naddon_fetch_timeout_s = 900\n"
    )

    assert violations(CONFIG_ID, instance) == []
    freecad = BenchhandConfig.model_validate(instance).freecad
    assert freecad is not None
    assert (freecad.version_read_timeout_s, freecad.probe_timeout_s, freecad.addon_fetch_timeout_s) == (
        30,
        240,
        900,
    )
    defaults = BenchhandConfig.model_validate(tomllib.loads("[freecad]\n")).freecad
    assert defaults is not None
    assert (defaults.version_read_timeout_s, defaults.probe_timeout_s, defaults.addon_fetch_timeout_s) == (
        15,
        120,
        600,
    )


def test_the_freecad_table_has_no_addon_byte_cap() -> None:
    """The addon fetch's byte cap is the fixed constant ``ADDON_FETCH_MAX_BYTES`` (ADR-0026), not a key."""
    instance = tomllib.loads("[freecad]\naddon_fetch_max_bytes = 1024\n")

    found = violations(CONFIG_ID, instance)
    assert [violation.pointer for violation in found] == ["/freecad"]
    assert "addon_fetch_max_bytes" in str(found[0])
    with pytest.raises(ValidationError, match="addon_fetch_max_bytes"):
        BenchhandConfig.model_validate(instance)


def test_a_freecad_wait_below_one_second_is_refused() -> None:
    found = violations(CONFIG_ID, tomllib.loads("[freecad]\nprobe_timeout_s = 0\n"))

    assert [violation.pointer for violation in found] == ["/freecad/probe_timeout_s"]


def test_the_kernel_table_accepts_its_three_limits_and_defaults_the_rest() -> None:
    instance = tomllib.loads(
        "[kernel]\nbuild_workers = 8\ndiff_time_budget_s = 60\ndiff_reply_headroom_s = 10\n"
    )

    assert violations(CONFIG_ID, instance) == []
    kernel = BenchhandConfig.model_validate(instance).kernel
    assert kernel is not None
    assert (kernel.build_workers, kernel.diff_time_budget_s, kernel.diff_reply_headroom_s) == (8, 60, 10)
    defaults = BenchhandConfig.model_validate(tomllib.loads("[kernel]\n")).kernel
    assert defaults is not None
    assert (defaults.build_workers, defaults.diff_time_budget_s, defaults.diff_reply_headroom_s) == (4, 30, 5)


def test_the_kernel_table_refuses_an_unknown_key_and_a_value_below_one() -> None:
    unknown = violations(CONFIG_ID, tomllib.loads("[kernel]\nmax_artifact_bytes = 1024\n"))
    below = violations(CONFIG_ID, tomllib.loads("[kernel]\nbuild_workers = 0\n"))

    assert [violation.pointer for violation in unknown] == ["/kernel"]
    assert [violation.pointer for violation in below] == ["/kernel/build_workers"]


def test_the_evidence_table_accepts_its_two_job_thresholds_and_defaults_the_rest() -> None:
    instance = tomllib.loads("[evidence]\njob_threshold_packets = 50\njob_threshold_bytes = 1024\n")

    assert violations(CONFIG_ID, instance) == []
    evidence = BenchhandConfig.model_validate(instance).evidence
    assert evidence is not None
    assert (evidence.job_threshold_packets, evidence.job_threshold_bytes) == (50, 1024)
    defaults = BenchhandConfig.model_validate(tomllib.loads("[evidence]\n")).evidence
    assert defaults is not None
    assert (defaults.job_threshold_packets, defaults.job_threshold_bytes) == (200, 268_435_456)


def test_the_evidence_table_refuses_an_unknown_key_and_a_threshold_below_one() -> None:
    unknown = violations(CONFIG_ID, tomllib.loads("[evidence]\nyaml_aliases = 10\n"))
    below = violations(CONFIG_ID, tomllib.loads("[evidence]\njob_threshold_packets = 0\n"))

    assert [violation.pointer for violation in unknown] == ["/evidence"]
    assert [violation.pointer for violation in below] == ["/evidence/job_threshold_packets"]
