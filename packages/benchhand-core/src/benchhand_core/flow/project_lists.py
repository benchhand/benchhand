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
whole load with the findings of every list. The list's bytes are the ones the load read once and judged. The
declarations come from the flow loader's judgement of flow.toml (``project.load.judge``): a flow.toml past its cap,
that doesn't parse or that breaks its contract, such as a ``path`` that isn't text, refuses the load with that
judgement's findings before any list is read.

The compile tool is the one ``cel.compile.find_celcheck`` finds: the installed distribution or the
``BENCHHAND_CELCHECK`` development build. No ``benchhand.toml`` setting selects one (ADR-0026, FR-052)."""

from __future__ import annotations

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
from benchhand_core.project.load import FLOW, FLOW_FILE, judge
from benchhand_core.project.read import TOML_CAP_BYTES, decode, empty_finding, too_large_finding
from benchhand_core.record.finding import Finding

__all__ = ["KIND_UNKNOWN", "load_project_rule_lists"]

KIND_UNKNOWN = "rules.compile.kind_unknown"
MISSING_ACTION = "Write the list flow.toml names, or name the list that is there."
_FOLDER = f"{PROJECT_LISTS}/"


def _named_lists(flow_source: bytes) -> list[tuple[str, str]]:
    """Each ``[rules.<name>]`` table of flow.toml with its ``path``, in the order the file has them, from the flow
    loader's judgement of the bytes: under the project-file cap, not empty, UTF-8, TOML, and the ``project/flow``
    contract. A flow.toml that fails any of them refuses the load with the loader's findings, so a bad declaration
    never reads as no list at all."""
    if len(flow_source) > TOML_CAP_BYTES:
        raise BundleRefused([too_large_finding(FLOW_FILE)], [])
    if not flow_source:
        raise BundleRefused([empty_finding(FLOW_FILE)], [])
    text = decode(FLOW_FILE, flow_source)
    if isinstance(text, Finding):
        raise BundleRefused([text], [])
    loaded = judge(FLOW_FILE, text, FLOW)
    if loaded.model is None:
        raise BundleRefused(list(loaded.findings), [])
    return [(name, entry.path) for name, entry in (loaded.model.rules or {}).items()]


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
    names them; a flow.toml the flow loader refuses gives its findings, before any list is read."""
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
