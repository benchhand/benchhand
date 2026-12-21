# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""CEL, on the host adapter (cel-expr-python, in process): loading benchhand's four shipped rule lists, which the host
judges against their shipped bundles, and evaluating one. The compile tool (Go) is not run."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path

from benchhand_core.cel.bundle import Origin, RuleListSource
from benchhand_core.cel.host import CelHost
from benchhand_core.cel.rule_lists import RuleLoadReport, evaluate_rule_list, load_rule_lists
from benchhand_core.flow.cel import ScopeSlot
from benchhand_core.flow.definition import RuleListKind
from pytest_codspeed import BenchmarkFixture

_DATA = Path(str(files("benchhand_core.flow") / "data"))
_SCOPES = {ScopeSlot(kind.value): f"rule_list.{kind.value}" for kind in RuleListKind}


def _sources() -> list[RuleListSource]:
    return [
        RuleListSource(Origin.benchhand, kind, f"{kind.value.replace('_', '-')}.celpolicy", _DATA)
        for kind in RuleListKind
    ]


def _load(host: CelHost) -> RuleLoadReport:
    return load_rule_lists(host, _sources())


def test_cel_load_shipped_rule_lists(benchmark: BenchmarkFixture) -> None:
    """Each round loads the four lists on a fresh host, so the host's scope caches start empty."""

    def setup() -> tuple[tuple[CelHost], dict[str, object]]:
        return (CelHost(_SCOPES),), {}

    report = _load(CelHost(_SCOPES))
    assert report.findings == ()
    assert len(report.lists) == len(RuleListKind)
    benchmark.pedantic(_load, setup=setup, rounds=10, iterations=1)


def test_cel_evaluate_dispatch_rule_list(benchmark: BenchmarkFixture) -> None:
    host = CelHost(_SCOPES)
    report = _load(host)
    [dispatch] = [loaded for loaded in report.lists if loaded.source.kind is RuleListKind.dispatch]
    activation = {
        "obligation": {
            "id": "process@product",
            "family": "process",
            "subject": {"PN": "LMP-0002"},
            "level": "process_planned",
            "stage": "parts",
            "basis": "b",
        },
        "operation": {"kind": "fdm"},
    }
    assert evaluate_rule_list(host, dispatch, activation).value == "unknown"
    benchmark(evaluate_rule_list, host, dispatch, activation)
