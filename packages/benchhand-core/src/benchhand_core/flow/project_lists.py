# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A project's rule lists, judged before a condition reads them (design-v8.7 section 5, Rule lists; spec 001,
FR-005; spec 002, FR-013, FR-046; ADR-0033).

``load_project_rule_lists`` reads the ``[rules.<name>]`` tables of flow.toml. A table's ``path`` names a list under
the project's ``rules/`` folder, and its name is the list's kind, which sets the type of its output, so a condition
reads it as ``rules.outputs.<name>``. Each list is judged with ``cel.rule_lists.load_rule_lists``, one list to a
call so that every refusal is reported, and the host's compile tool: a list whose bundle isn't valid is compiled once
there, as ``benchhand rules compile`` would, and the bundle it wrote beside the list is judged again. A list that
isn't there, a name that is no kind, a path outside ``rules/`` and a list whose bundle still isn't valid refuse the
whole load with the findings of every list. The list's bytes are the ones the load read once and judged.

The compile tool is the one ``cel.compile.find_celcheck`` finds: the installed distribution or the
``BENCHHAND_CELCHECK`` development build. No ``benchhand.toml`` setting selects one (ADR-0026, FR-052)."""

from __future__ import annotations

import tomllib
from collections.abc import Iterator
from pathlib import Path

from benchhand_contracts.models.cel.bundle_schema import RuleListKind

from benchhand_core.cel.bundle import (
    BUNDLE_MISSING,
    LIST_SUFFIX,
    PATH_OUTSIDE_ROOT,
    PROJECT_LISTS,
    BundleFile,
    BundleRefused,
    Compiler,
    LoadedBundle,
    Opener,
    Origin,
    RuleListSource,
    _finding,
)
from benchhand_core.cel.compile import compile_rule_list
from benchhand_core.cel.host import CelHost
from benchhand_core.cel.rule_lists import load_rule_lists
from benchhand_core.record.finding import Finding

__all__ = ["KIND_UNKNOWN", "load_project_rule_lists"]

KIND_UNKNOWN = "rules.compile.kind_unknown"
MISSING_ACTION = "Write the list flow.toml names, or name the list that is there."
_FOLDER = f"{PROJECT_LISTS}/"


def _named_lists(flow_source: bytes) -> Iterator[tuple[str, str]]:
    """Each ``[rules.<name>]`` table of flow.toml with a text ``path``, in the order the file has them. A flow.toml
    that doesn't parse, and an entry that is no table with a ``path``, give nothing: ``load_flow`` reports them and
    refuses the flow."""
    try:
        document = tomllib.loads(flow_source.decode("utf-8"))
    except (ValueError, RecursionError):
        return
    rules = document.get("rules")
    for name, entry in rules.items() if isinstance(rules, dict) else ():
        path = entry.get("path") if isinstance(entry, dict) else None
        if isinstance(path, str):
            yield name, path


def _source(name: str, path: str, project: Path) -> RuleListSource | Finding:
    """The source of a list the flow names, or the finding that refuses it before anything is read."""
    try:
        kind = RuleListKind(name)
    except ValueError:
        kinds = ", ".join(kind.value for kind in RuleListKind)
        message = f"rules.{name}: a rule list's name is its kind, one of {kinds}"
        return Finding.model_validate(
            {"code": KIND_UNKNOWN, "severity": "error", "subject": "flow.toml", "message": message}
        )
    if not path.startswith(_FOLDER) or not path.endswith(LIST_SUFFIX):
        message = f"rules.{name}: the list {path} isn't a {LIST_SUFFIX} file under {_FOLDER}"
        return Finding.model_validate(
            {
                "code": PATH_OUTSIDE_ROOT,
                "severity": "error",
                "subject": f"rule_list.{kind.value}",
                "message": message,
            }
        )
    return RuleListSource(Origin.project, kind, path.removeprefix(_FOLDER), project)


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
) -> dict[RuleListKind, LoadedBundle]:
    """The verified list of each ``[rules.<name>]`` table of flow.toml (``flow_source``), read from ``rules/`` in
    ``project``.

    ``host`` types the scopes ``rule_list.<kind>``. ``opener`` is the step interface's (spec 011's
    ``ToolReport.open_input``) and reads the lists and bundles; ``compiler`` compiles a list whose bundle isn't
    valid. Raises one ``BundleRefused`` holding the findings of every list that refused, in the order flow.toml
    names them."""
    verified: dict[RuleListKind, LoadedBundle] = {}
    findings: list[Finding] = []
    reads: list[BundleFile] = []
    for name, path in _named_lists(flow_source):
        source = _source(name, path, project)
        if isinstance(source, Finding):
            findings.append(source)
            continue
        try:
            report = load_rule_lists(host, [source], opener=opener, compiler=compiler)
        except FileNotFoundError:
            findings.extend(_missing(source).findings)
            continue
        reads.extend(report.read)
        findings.extend(report.findings)
        if not report.refused:
            verified[source.kind] = report.lists[0]
    if findings:
        raise BundleRefused(findings, reads)
    return verified
