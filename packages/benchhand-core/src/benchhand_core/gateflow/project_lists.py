# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A project's rule lists, loaded as the verified lists `load_flow` takes (spec 001, FR-005; spec 002, FR-046).

`load_project_rule_lists` reads flow.yaml's `rules` table for the list each kind names, builds a `RuleListSource`
of origin `project` for each, and judges it with `cel.rule_lists.load_rule_lists` (one list per call, so every refusal is reported) and the host's
compile tool. A list whose bundle isn't valid is compiled once there, as `benchhand rules compile` would; a list
that isn't there, or whose bundle still isn't valid, refuses the whole load with the findings of the load. The
list's bytes are the ones the load read once and judged, so the loader reads no list a second time.

The compile tool is the one `cel.compile.find_celcheck` finds: the installed distribution or the
`BENCHHAND_CELCHECK` development build. No `benchhand.toml` setting selects one (ADR-0026, FR-052), so there is
no settings value to pass.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from benchhand_contracts import violations

from benchhand_core.cel.bundle import (
    BUNDLE_MISSING,
    BundleFile,
    BundleRefused,
    Compiler,
    Opener,
    Origin,
    RuleListSource,
    _finding,
)
from benchhand_core.cel.compile import compile_rule_list
from benchhand_core.cel.host import CelHost
from benchhand_core.cel.rule_lists import load_rule_lists
from benchhand_core.flow.definition import RuleListKind, VerifiedRuleList
from benchhand_core.gateflow.definition import RULE_LIST_FILE
from benchhand_core.record.finding import Finding
from benchhand_core.record.formats import parse_yaml

MISSING_ACTION = "Write the list flow.yaml names, or name the list that is there."


def _named_lists(flow_source: bytes) -> Iterator[tuple[RuleListKind, str]]:
    """Each list flow.yaml names, by kind, in kind order. A flow.yaml that doesn't parse, and an entry that isn't a
    well-formed rule-list path, give nothing: `load_flow` reports them, and refuses the flow."""
    try:
        document = parse_yaml(flow_source.decode("utf-8"))
    except ValueError:
        return
    rules = document.get("rules") if isinstance(document, dict) else None
    for kind in RuleListKind:
        entry = rules.get(kind.value) if isinstance(rules, dict) else None
        file = entry.get("file") if isinstance(entry, dict) else None
        if isinstance(file, str) and not violations(RULE_LIST_FILE, file):
            yield kind, file


def _missing(source: RuleListSource) -> BundleRefused:
    place = source.list_place
    message = f"{place.name}: the list isn't there"
    return BundleRefused([_finding(source, place, BUNDLE_MISSING, message, MISSING_ACTION)], [])


def load_project_rule_lists(
    host: CelHost,
    project: Path,
    flow_source: bytes,
    *,
    opener: Opener | None = None,
    compiler: Compiler = compile_rule_list,
) -> dict[RuleListKind, VerifiedRuleList]:
    """The verified rule list of each list flow.yaml (`flow_source`) names, read from `design/rules/` in `project`.

    `host` types the scopes `rule_list.<kind>`. `opener` is the step interface's (spec 011's
    `ToolReport.open_input`) and reads the lists and bundles; `compiler` compiles a list whose bundle isn't valid.
    Raises one `BundleRefused` holding the findings of every list that refused, in kind order."""
    verified: dict[RuleListKind, VerifiedRuleList] = {}
    findings: list[Finding] = []
    reads: list[BundleFile] = []
    for kind, file in _named_lists(flow_source):
        source = RuleListSource(Origin.project, kind, file, project)
        try:
            report = load_rule_lists(host, [source], opener=opener, compiler=compiler)
        except FileNotFoundError:
            refused = _missing(source)
            findings.extend(refused.findings)
            continue
        reads.extend(report.read)
        findings.extend(report.findings)
        if not report.refused:
            loaded = report.lists[0]
            verified[kind] = VerifiedRuleList(kind, loaded.text, loaded.bundle)
    if findings:
        raise BundleRefused(findings, reads)
    return verified
