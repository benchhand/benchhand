# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rule lists the smoke loads, and the compiler it loads them with.

benchhand's four lists load from `flow/data/` by their shipped bundles, with origin `benchhand`. The project's list
is the one the smoke writes under `design/rules/`, named by a flow `rules` table, and loads through spec 001's
loader (`gateflow.project_lists.load_project_rule_lists`) with the host's compile tool. `CountingCompiler` is
`compile_rule_list` with a record of each call: its reason, its time and the bytes each tool run wrote."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from unittest.mock import patch

import benchhand_core.cel.compile as compile_module
from benchhand_contracts.models.cel.bundle_schema import CompileReason, RuleListCompile, RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel.bundle import Origin, RuleListSource
from benchhand_core.cel.profile import ScopeProfile

from .measure import packaged_cel

STEMS = {
    RuleListKind.checks_by_iteration: "checks-by-iteration",
    RuleListKind.dispatch: "dispatch",
    RuleListKind.fidelity: "fidelity",
    RuleListKind.rigor: "rigor",
}
RULE_LIST_SCOPES = {ScopeSlot(kind.value): f"rule_list.{kind.value}" for kind in STEMS}

PROJECT_KIND = RuleListKind.fidelity
PROJECT_FILE = "fidelity.celpolicy"
PROJECT_LIST = """\
# Written by the cel-smoke dev tool (tools/cel_smoke) into a temporary copy of a record.
name: cel_smoke.fidelity
rule:
  match:
    - condition: stage_order.entries[stage] >= stage_order.entries["detail"]
      output: '"F3"'
    - output: '"F0"'
"""
"""The project's list: one rule and its no-match value, in the shipped lists' format."""
PROJECT_FLOW = f"rules:\n  {PROJECT_KIND.value}: {{file: {PROJECT_FILE}, rules_version: 1}}\n".encode()
"""A flow `rules` table naming the project's list only, for `load_project_rule_lists`."""


def shipped_data() -> Path:
    """benchhand's rule lists and their bundles: the flow's package data."""
    return Path(str(files("benchhand_core.flow").joinpath("data")))


def shipped_sources() -> list[RuleListSource]:
    data = shipped_data()
    return [RuleListSource(Origin.benchhand, kind, f"{stem}.celpolicy", data) for kind, stem in STEMS.items()]


def project_source(project: Path) -> RuleListSource:
    return RuleListSource(Origin.project, PROJECT_KIND, PROJECT_FILE, project)


def scope_names() -> list[str]:
    """Every packaged scope, by its manifest's name."""
    return sorted(path.name.removesuffix(".profile.json") for path in packaged_cel().glob("*.profile.json"))


@dataclass
class Compiled:
    """One compile the load asked for: its reason, the compile record it returned and its time in seconds."""

    reason: str
    record: RuleListCompile | None
    seconds: float


@dataclass
class CountingCompiler:
    """`compile_rule_list`, counted and timed. `outputs` holds the bytes each compile tool run wrote to its output,
    the version query's included."""

    calls: list[Compiled] = field(default_factory=list)
    outputs: list[int] = field(default_factory=list)

    def __call__(
        self, source: RuleListSource, text: bytes, reason: CompileReason, profile: ScopeProfile
    ) -> RuleListCompile:
        run = compile_module._run

        def measured(argv: list[str], stdin: bytes, work: Path) -> compile_module._Ran:
            ran = run(argv, stdin, work)
            self.outputs.append(len(ran.stdout))
            return ran

        started = time.perf_counter()
        record: RuleListCompile | None = None
        try:
            with patch.object(compile_module, "_run", measured):
                record = compile_module.compile_rule_list(source, text, reason, profile)
            return record
        finally:
            self.calls.append(Compiled(reason.value, record, time.perf_counter() - started))
