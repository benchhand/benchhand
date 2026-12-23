# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The machine side of a project: which machine each process uses and the project's overrides (design-v8.7 §7;
bead bhn-gp6tx.6).

:func:`load_machine_view` reads only ``benchhand.toml``'s ``[machines]`` table, ``machines.toml`` and the processes
of the made parts, so a bad file elsewhere in the project never hides a machine. A file that is absent is empty, and
one that is invalid is a finding with nothing taken from it. :func:`resolve_in_use` resolves the machine a process
uses, or says the project has none: ``machine.missing`` with the next action ``machine.new``."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.machines.library import Library
from benchhand_core.machines.resolve import MISSING, ResolvedMachine, resolve
from benchhand_core.project.checks.loaded import load_project

__all__ = ["MachineView", "load_machine_view", "missing_machine", "resolve_in_use"]

RECORD_MISSING = "record.missing"
PROCESSES = ("fdm",)
"""The processes that have a machine kind: ``sheet`` joins with M3.23."""


@dataclass(frozen=True)
class MachineView:
    """The project's machine facts: ``picked`` is ``[machines]`` (process to machine id), ``overrides`` the
    entries of ``machines.toml`` by id, ``needed`` the processes of its made parts that have a machine kind, and
    ``findings`` what stops a file from being read."""

    picked: dict[str, str] = field(default_factory=dict)
    overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    needed: tuple[str, ...] = ()
    findings: tuple[Finding, ...] = ()


def load_machine_view(root: Path) -> MachineView:
    """The machine view of the project folder ``root``. It never raises and never writes."""
    loaded = load_project(root)
    found: list[Finding] = list(loaded.settings.findings)
    picked = dict(loaded.settings.model.machines or {}) if loaded.settings.model is not None else {}
    overrides: dict[str, dict[str, Any]] = {}
    if loaded.machines.model is not None:
        overrides = dict(loaded.machines.document or {})
    elif not _absent(loaded.machines.findings):
        found.extend(loaded.machines.findings)
    processes = {each.model.process for each in loaded.parts.values() if each.model is not None}
    needed = tuple(process for process in PROCESSES if process in processes)
    return MachineView(picked, overrides, needed, tuple(found))


def _absent(findings: tuple[Finding, ...]) -> bool:
    return len(findings) == 1 and findings[0].code == RECORD_MISSING


def missing_machine(process: str) -> Finding:
    """``machine.missing``: the project names no machine for ``process``."""
    message = (
        f"the project's benchhand.toml names no machine for {process} in [machines], so its {process} checks "
        "are unknown"
    )
    return Finding(code=MISSING, severity=Severity.warning, subject=f"machine {process}", message=message)


def resolve_in_use(
    view: MachineView, library: Library, process: str
) -> ResolvedMachine | tuple[Finding, ...]:
    """The machine the project uses for ``process``, or the findings that say why none resolves: ``machine.missing``
    when ``[machines]`` names none, else the resolver's."""
    machine_id = view.picked.get(process)
    if machine_id is None:
        return (missing_machine(process),)
    return resolve(machine_id, library.entries.get(machine_id), view.overrides.get(machine_id))
