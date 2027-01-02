# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The probe report helpers: the verdict follows the needs, and a report can't pass with a need that is missing or
that nothing checked (beads bhn-sdf1k, bhn-3ed7c)."""

from __future__ import annotations

import importlib.metadata
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import CliRunParams, HookResultBase, Status
from benchhand_contracts.schema_ids import contract_id
from benchhand_provider import InputUnsupported, probe

REPORT = contract_id("provider/probe.schema.json")


def output_of(result: HookResultBase) -> dict[str, Any]:
    """The probe's report, which every result of ``probe_result`` carries."""
    assert isinstance(result.output, dict)
    return result.output


def test_every_need_found_and_no_finding_is_ready_and_passes() -> None:
    result = probe.probe_result("p-one", [probe.found("tool", version="1.2")])
    assert result.coverage.status is Status.pass_
    assert output_of(result)["verdict"] == "ready"
    assert violations(REPORT, output_of(result)) == []


def test_a_missing_need_is_missing_and_fails_with_its_named_finding() -> None:
    result = probe.probe_result(
        "p-one",
        [probe.found("a"), probe.missing("b")],
        [probe.named("p.b_missing", "b isn't there.", "Install b.")],
    )
    assert result.coverage.status is Status.fail
    assert result.coverage.reason == "b isn't there."
    assert output_of(result)["verdict"] == "missing"
    assert output_of(result)["findings"][0] == {
        "code": "p.b_missing",
        "message": "b isn't there.",
        "fix": "Install b.",
    }
    assert violations(REPORT, output_of(result)) == []


def test_an_unverified_need_is_never_ready() -> None:
    result = probe.probe_result(
        "p-one", [probe.unverified("tool")], [probe.named("probe.unverified", "Nothing ran it.")]
    )
    assert result.coverage.status is Status.unknown
    assert output_of(result)["verdict"] == "unknown"


def test_a_finding_keeps_a_found_need_from_being_ready() -> None:
    result = probe.probe_result("p-one", [probe.found("tool")], [probe.named("p.note", "Look at this.")])
    assert output_of(result)["verdict"] == "unknown"


def test_a_report_that_isnt_ready_without_a_finding_is_refused() -> None:
    with pytest.raises(ValueError, match="names a finding"):
        probe.report("p-one", [probe.missing("b")])
    with pytest.raises(ValueError, match="names a finding"):
        probe.report("p-one", [])


def test_python_module_finds_an_importable_module_and_its_version() -> None:
    need = probe.python_module("pydantic")
    assert need.state.value == "found"
    assert need.version


def test_python_module_reports_a_module_that_doesnt_import_as_missing() -> None:
    need = probe.python_module("no_such_module_benchhand")
    assert (need.name, need.state.value, need.version) == (
        "python-module:no_such_module_benchhand",
        "missing",
        None,
    )


def test_a_module_that_imports_with_no_distribution_metadata_is_unverified_never_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PR #1816 review r1, P2: an import whose version nothing records doesn't count as found, so the report can't
    be ready on it, and its finding says what is unknown."""

    def no_metadata(_name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(_name)

    monkeypatch.setattr(probe.importlib.metadata, "version", no_metadata)
    need = probe.python_module("pydantic")
    finding = probe.module_finding("sdk", need)
    answer = probe.report("echo", [need], [finding])

    assert (need.state.value, need.version) == ("unverified", None)
    assert (finding.code, answer.verdict.value) == ("sdk.pydantic_unversioned", "unknown")


def test_a_module_that_doesnt_import_gets_the_missing_finding() -> None:
    finding = probe.module_finding("sdk", probe.python_module("no_such_module_benchhand"))

    assert finding.code == "sdk.no_such_module_benchhand_missing"


def test_shown_writes_the_home_folder_as_a_tilde() -> None:
    assert probe.shown(Path.home() / "a" / "b") == "~/a/b"
    assert probe.shown("/opt/x") == "/opt/x"


def _params(*words: str) -> CliRunParams:
    return CliRunParams.model_validate(
        {"projectRoot": "/p", "outDir": "/p/out", "input": {"command": "probe", "args": list(words)}}
    )


def test_a_probe_given_no_words_is_served() -> None:
    probe.no_arguments(_params())


def test_a_probe_given_words_refuses_them_as_an_input_it_doesnt_serve() -> None:
    with pytest.raises(InputUnsupported, match="takes no words"):
        probe.no_arguments(_params("--verbose"))
