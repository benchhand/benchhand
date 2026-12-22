# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The extension proofs on cel-expr-python (spec 002, FR-042, SC-011): every enabled extension's functions check
and evaluate through the host, or the run fails with ``cel.conformance.extension_failed`` naming the extension, its
version and the engine. ``task cel-extensions`` runs this file and the cel-go half in ``tools/celcheck/``
(``extensions_test.go``) over the same cases in ``tests/fixtures/cel/extensions/``."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_core.cel import CelHost, host
from benchhand_core.cel.host import HOST_ENGINE, PACKAGED_PROFILES

from .conftest import GATE, REPO_ROOT

CASES_DIR = REPO_ROOT / "tests" / "fixtures" / "cel" / "extensions"
SLOT = ScopeSlot.gate_requirement
EXTENSION_FAILED = "cel.conformance.extension_failed"
OWNER_ACTION = (
    "Tell the owner. The extension leaves the profile only by the owner's decision (FR-042): don't drop the "
    "extension or the case."
)
FIRST_PROFILE = [("math", 2), ("optional", 1), ("lists", 2), ("sets", 0)]
"""The extensions the first profile enables, in cel-go's numbering (research R5)."""
FUNCTION_COUNTS = {"math": 18, "optional": 13, "lists": 7, "sets": 3}

type Cases = dict[str, list[dict[str, str]]]


def load_cases() -> dict[str, dict[str, Any]]:
    """Each extension's case file, by extension name."""
    files = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(CASES_DIR.glob("*.json"))]
    return {file["extension"]: file for file in files}


def _failure(cel_host: CelHost, case: dict[str, str]) -> str | None:
    """Why ``case`` fails on the host, or ``None`` when it checks and evaluates to true."""
    checked = cel_host.check(SLOT, case["expression"])
    if checked.program is None:
        return "doesn't check"
    if cel_host.constant(SLOT, checked.program).value is not True:
        return "doesn't evaluate to true"
    return None


def _finding(extension: str, version: int, failures: list[str]) -> Finding:
    message = f"{extension} version {version} fails on {HOST_ENGINE.value}: {', '.join(failures)}"
    return Finding(
        code=EXTENSION_FAILED,
        severity=Severity.error,
        subject=extension,
        message=message,
        action=OWNER_ACTION,
    )


def extension_findings(cel_host: CelHost, cases: Cases) -> list[Finding]:
    """One finding for each extension the ``GATE`` manifest enables that fails a case of ``cases`` on the host.
    An enabled extension without cases raises ``KeyError``: it is never a pass."""
    findings = []
    for extension in cel_host.load(GATE).manifest.extensions:
        failures: list[str] = []
        for case in cases[extension.name.value]:
            reason = _failure(cel_host, case)
            text = f"{case['function']} {reason}"
            if reason and text not in failures:
                failures.append(text)
        if failures:
            findings.append(_finding(extension.name.value, extension.version, failures))
    return findings


def _cases() -> Cases:
    return {name: file["cases"] for name, file in load_cases().items()}


def _report(findings: list[Finding]) -> str:
    return "\n".join(f"{finding.code}: {finding.message}" for finding in findings)


def test_each_function_of_the_four_extensions_has_a_case() -> None:
    files = load_cases()
    assert {name: len(file["functions"]) for name, file in files.items()} == FUNCTION_COUNTS
    for name, file in files.items():
        covered = {case["function"] for case in file["cases"]}
        assert covered == set(file["functions"]), name


def test_the_profile_manifests_enable_exactly_the_four_extensions() -> None:
    manifests = sorted(Path(str(PACKAGED_PROFILES)).glob("*.profile.json"))
    assert manifests
    for path in manifests:
        enabled = [(item["name"], item["version"]) for item in json.loads(path.read_text())["extensions"]]
        assert enabled == FIRST_PROFILE, path.name


def test_each_enabled_extension_checks_and_evaluates_its_functions_on_cel_expr_python() -> None:
    findings = extension_findings(CelHost({SLOT: GATE}), _cases())
    assert findings == [], _report(findings)


def test_an_engine_without_one_extension_fails_with_the_named_finding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = host.env_config

    def without_sets(manifest: Any) -> str:
        kept = manifest.model_copy(deep=True)
        kept.extensions = [item for item in kept.extensions if item.name.value != "sets"]
        return real(kept)

    monkeypatch.setattr(host, "env_config", without_sets)
    findings = extension_findings(CelHost({SLOT: GATE}), _cases())
    assert [(finding.code, finding.subject, finding.message) for finding in findings] == [
        (
            EXTENSION_FAILED,
            "sets",
            "sets version 0 fails on cel-expr-python: sets.contains doesn't check, "
            "sets.equivalent doesn't check, sets.intersects doesn't check",
        )
    ]
    assert findings[0].action == OWNER_ACTION


def test_a_case_that_evaluates_to_false_is_a_failure_not_a_pass() -> None:
    cases = _cases() | {"math": [{"function": "math.abs", "expression": "math.abs(-3) == 4"}]}
    findings = extension_findings(CelHost({SLOT: GATE}), cases)
    assert [finding.message for finding in findings] == [
        "math version 2 fails on cel-expr-python: math.abs doesn't evaluate to true"
    ]


def test_an_enabled_extension_without_cases_is_no_pass() -> None:
    cases = {name: file for name, file in _cases().items() if name != "lists"}
    with pytest.raises(KeyError, match=re.escape("lists")):
        extension_findings(CelHost({SLOT: GATE}), cases)
