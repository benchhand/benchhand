# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The machine resolver (design-v8.7 §7, Resolution; design-v4 §7; bead bhn-gp6tx.6).

The project's ``benchhand.toml`` picks one machine per process, ``[machines] fdm = "h2d"``. The machine is the
library's entry of that id with the project's ``machines.toml`` entry of the same id laid over it, field by field:
a table, such as ``calibrated`` or a press brake's ``rules``, merges field by field, and any other value, a list
included, is replaced whole. One ``source`` labels every figure of ``rules``, so a project's ``rules`` that gives
another source while keeping a figure of the library's is ``machine.rules_relabel``
(:func:`~benchhand_core.machines.sheet_rules.relabel_findings`), and nothing is resolved. A project's ``punches`` or
``dies`` that give a tool of the library's another geometry under the same name, while it keeps the library's bend
rows, leave each row that names the tool measured on another tool: the machine resolves without the row, and with the
warning ``machine.bend_stale`` (:func:`~benchhand_core.machines.sheet_rules.stale_bends`), so a coupon row of the old
tool never makes it calibrated.
An id the library lacks must be complete in the project's file, so a collaborator without the library can still
build.

:func:`merge` gives the merged values and the source of each field, ``library`` or ``project``, keyed by the field's
name, or ``calibrated.<field>`` for a field of a table. The merged machine is judged against the machine contract as
a whole, so an override that leaves it incomplete or breaks a rule across fields, such as ``chamber_max_c`` without
``heated_chamber``, is ``machine.invalid`` naming the field, and nothing is resolved. The sanity rules the contract
can't state, such as a ``layer_max_mm`` the largest nozzle can't print, are judged after it
(:mod:`~benchhand_core.machines.rules`)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.process.fdm_schema import FdmMachine
from benchhand_contracts.models.process.sheet_schema import SheetMachine
from pydantic import ValidationError

from benchhand_core.machines.rules import rule_findings
from benchhand_core.machines.sheet_rules import relabel_findings, stale_bends, stale_findings
from benchhand_core.record.errors import described

__all__ = [
    "INVALID",
    "LIBRARY_SCHEMA",
    "MISSING",
    "NOT_FOUND",
    "PROCESS_MISMATCH",
    "ResolvedMachine",
    "entry_findings",
    "invalid_findings",
    "merge",
    "resolve",
]

INVALID = "machine.invalid"
NOT_FOUND = "machine.not_found"
MISSING = "machine.missing"
PROCESS_MISMATCH = "machine.process_mismatch"
LIBRARY_SCHEMA = "https://benchhand.dev/contracts/config/machine-library.schema.json"
PROCESS_SCHEMAS = {
    "fdm": "https://benchhand.dev/contracts/process/fdm.schema.json#/$defs/FdmMachine",
    "sheet": "https://benchhand.dev/contracts/process/sheet.schema.json#/$defs/SheetMachine",
}
"""The contract of each process's complete machine."""
SOURCE_LIBRARY = "library"
SOURCE_PROJECT = "project"
MODELS: Mapping[str, type[FdmMachine] | type[SheetMachine]] = {"fdm": FdmMachine, "sheet": SheetMachine}
"""The typed machine of each process."""


@dataclass(frozen=True)
class ResolvedMachine:
    """A machine as the project uses it: its id and process, the merged ``values`` (the JSON a snapshot holds),
    the source of each field, and the typed model the process plugin takes. ``findings`` are the warnings of the
    resolution, such as ``machine.bend_stale`` for a bend row it left out."""

    id: str
    process: str
    values: Mapping[str, Any]
    provenance: Mapping[str, str]
    model: FdmMachine | SheetMachine
    findings: tuple[Finding, ...] = ()


def _lay(
    base: Mapping[str, Any], over: Mapping[str, Any], source: str, prefix: str, sources: dict[str, str]
) -> dict[str, Any]:
    """``base`` with ``over`` laid on it: tables merge, anything else replaces. ``sources`` takes the source of each
    field ``over`` sets."""
    merged = dict(base)
    for key, value in over.items():
        name = f"{prefix}{key}"
        held = merged.get(key)
        if isinstance(value, dict) and isinstance(held, dict):
            merged[key] = _lay(held, value, source, f"{name}.", sources)
        else:
            merged[key] = value
            _forget(sources, name)
            _note(sources, name, value, source)
    return merged


def _note(sources: dict[str, str], name: str, value: Any, source: str) -> None:
    if isinstance(value, dict):
        for key, inner in value.items():
            _note(sources, f"{name}.{key}", inner, source)
    else:
        sources[name] = source


def _forget(sources: dict[str, str], name: str) -> None:
    for key in [each for each in sources if each == name or each.startswith(f"{name}.")]:
        del sources[key]


def merge(
    library: Mapping[str, Any] | None, project: Mapping[str, Any] | None
) -> tuple[dict[str, Any], dict[str, str]]:
    """The library entry with the project's entry laid over it, and the source of each field of the result."""
    sources: dict[str, str] = {}
    merged: dict[str, Any] = {}
    for entry, source in ((library, SOURCE_LIBRARY), (project, SOURCE_PROJECT)):
        if entry is not None:
            merged = _lay(merged, entry, source, "", sources)
    return merged, sources


def invalid_findings(machine_id: str, values: Mapping[str, Any], path: str) -> tuple[Finding, ...]:
    """Each way ``values`` breaks the machine contract as machine ``machine_id``, as a finding at ``path``, a file
    or a call's subject. Empty when the machine is valid and complete. A machine whose ``process`` isn't one that
    has a machine contract is judged by that alone."""
    schema = PROCESS_SCHEMAS.get(str(values.get("process")))
    if schema is None:
        return (_invalid(machine_id, f"{path}: process: must be {' or '.join(PROCESS_SCHEMAS)}"),)
    return tuple(
        _invalid(machine_id, f"{path}: {_field(each.pointer, each.missing)}: {described(each, quoted=False)}")
        for each in violations(schema, dict(values))
    )


def entry_findings(machine_id: str, values: Mapping[str, Any], where: str) -> tuple[Finding, ...]:
    """Each way ``values`` fails as machine ``machine_id``: the machine contract's findings, or when it meets the
    contract, the sanity rules' (:func:`~benchhand_core.machines.rules.rule_findings`). Empty for a usable machine,
    the only kind whose fields, such as a coupon row, may be taken as evidence."""
    return invalid_findings(machine_id, values, where) or rule_findings(machine_id, values, where)


def _invalid(machine_id: str, message: str) -> Finding:
    return Finding(code=INVALID, severity=Severity.error, subject=f"machine {machine_id}", message=message)


def _field(pointer: str, missing: str | None) -> str:
    """The field a violation names, a JSON pointer into the machine as a dotted field name; a required field the
    machine lacks is named by its own name."""
    steps = [step.replace("~1", "/").replace("~0", "~") for step in pointer.split("/")[1:]]
    if missing is not None:
        steps.append(missing)
    return ".".join(steps) or "the machine"


def _without_stale(
    machine_id: str,
    entries: tuple[Mapping[str, Any] | None, Mapping[str, Any] | None],
    values: dict[str, Any],
    sources: dict[str, str],
) -> tuple[Finding, ...]:
    """Leave out of the merged ``values`` each bend row of the library's entry that the project's entry, ``entries``
    in that order, leaves stale, and give ``machine.bend_stale`` for each as a warning."""
    library, project = entries
    stale = () if project is None else stale_bends(library, project)
    if not stale:
        return ()
    dropped = {index for index, _field in stale}
    kept = [row for index, row in enumerate(values["bends"]) if index not in dropped]
    if kept:
        values["bends"] = kept
    else:
        del values["bends"]
        sources.pop("bends", None)
    return stale_findings(machine_id, stale, "the project's entry", Severity.warning)


def resolve(
    machine_id: str, library: Mapping[str, Any] | None, project: Mapping[str, Any] | None
) -> ResolvedMachine | tuple[Finding, ...]:
    """The machine ``machine_id`` from the library's entry and the project's, or the findings that say why it
    doesn't resolve: ``machine.not_found`` when neither holds it, ``machine.rules_relabel`` when the project's
    ``rules`` would relabel a figure of the library's, ``machine.invalid`` when the merge isn't a complete valid
    machine. A resolved machine carries the warnings of its resolution, such as ``machine.bend_stale``."""
    if library is None and project is None:
        message = f"neither the machine library nor the project's machines.toml holds a machine {machine_id}"
        return (
            Finding(
                code=NOT_FOUND, severity=Severity.error, subject=f"machine {machine_id}", message=message
            ),
        )
    relabelled = (
        () if project is None else relabel_findings(machine_id, library, project, "the project's entry")
    )
    if relabelled:
        return relabelled
    values, sources = merge(library, project)
    warnings = _without_stale(machine_id, (library, project), values, sources)
    if found := entry_findings(machine_id, values, "the merged machine"):
        return (*found, *warnings)
    try:
        model = MODELS[str(values["process"])].model_validate(values)
    except ValidationError:  # a gap between the contract and its model; never a wrong pass
        message = f"the merged machine {machine_id} isn't a machine its process reads"
        return (
            Finding(code=INVALID, severity=Severity.error, subject=f"machine {machine_id}", message=message),
        )
    return ResolvedMachine(machine_id, str(values["process"]), values, sources, model, warnings)
