# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The machine side of a project: which machine each process uses and the project's overrides (design-v8.7 §7;
bead bhn-gp6tx.6).

:func:`load_machine_view` reads only ``benchhand.toml``'s ``[machines]`` table, ``machines.toml`` and the processes
of the made parts, so a bad file elsewhere in the project never hides a machine. A ``machines.toml`` that is absent
holds no overrides. One that can't be read or breaks its contract is a finding, and the view says so: an override
it holds, such as a lower bed limit, is unknown, so no machine resolves from the library alone while it stands.
:func:`resolve_in_use` resolves the machine a process uses, or says the project has none: ``machine.missing`` with
the next action ``machine.new``. A machine of another process, such as a printer that ``[machines] sheet`` names, is
``machine.process_mismatch`` naming ``machines.<process>``, and never the process's machine."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.machines.library import Library
from benchhand_core.machines.resolve import MISSING, PROCESS_MISMATCH, ResolvedMachine, resolve
from benchhand_core.project.checks.loaded import load_project

__all__ = ["MachineView", "load_machine_view", "missing_machine", "resolve_id", "resolve_in_use"]

RECORD_MISSING = "record.missing"
PROCESSES = ("fdm", "sheet")
"""The processes that have a machine kind."""


@dataclass(frozen=True)
class MachineView:
    """The project's machine facts: ``picked`` is ``[machines]`` (process to machine id), ``overrides`` the
    entries of ``machines.toml`` by id, ``needed`` the processes of its made parts that have a machine kind, and
    ``findings`` what stops a file from being read. ``overrides_failed`` says ``machines.toml`` exists and failed to
    load, so its overrides are unknown."""

    picked: dict[str, str] = field(default_factory=dict)
    overrides: dict[str, dict[str, Any]] = field(default_factory=dict)
    needed: tuple[str, ...] = ()
    findings: tuple[Finding, ...] = ()
    overrides_failed: bool = False


def load_machine_view(root: Path) -> MachineView:
    """The machine view of the project folder ``root``. It never raises and never writes."""
    loaded = load_project(root)
    found: list[Finding] = list(loaded.settings.findings)
    picked = dict(loaded.settings.model.machines or {}) if loaded.settings.model is not None else {}
    overrides: dict[str, dict[str, Any]] = {}
    failed = False
    if loaded.machines.model is not None:
        overrides = dict(loaded.machines.document or {})
    elif not _absent(loaded.machines.findings):
        found.extend(loaded.machines.findings)
        failed = True
    processes = {each.model.process for each in loaded.parts.values() if each.model is not None}
    needed = tuple(process for process in PROCESSES if process in processes)
    return MachineView(picked, overrides, needed, tuple(found), failed)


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
    when ``[machines]`` names none, ``machine.process_mismatch`` when it names a machine of another process, else the
    resolver's."""
    machine_id = view.picked.get(process)
    if machine_id is None:
        return (missing_machine(process),)
    resolved = resolve_id(view, library, machine_id)
    if isinstance(resolved, ResolvedMachine) and resolved.process != process:
        message = (
            f"benchhand.toml: machines.{process}: names the machine {machine_id}, which is a {resolved.process} "
            f"machine, not a {process} one"
        )
        finding = Finding(
            code=PROCESS_MISMATCH, severity=Severity.error, subject=f"machine {machine_id}", message=message
        )
        return (finding,)
    return resolved


def resolve_id(view: MachineView, library: Library, machine_id: str) -> ResolvedMachine | tuple[Finding, ...]:
    """The machine ``machine_id`` as the project resolves it, or the findings that say why it doesn't: the view's
    own findings when ``machines.toml`` failed to load, since an override it holds is unknown, else the
    resolver's."""
    if view.overrides_failed:
        return view.findings
    return resolve(machine_id, library.entries.get(machine_id), view.overrides.get(machine_id))
