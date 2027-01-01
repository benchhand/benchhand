# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``machine.new``, ``machine.edit``, ``machine.list`` and ``machine.show`` tool bodies (design-v8.7 §7; bead
bhn-gp6tx.6).

``machine.new`` and ``machine.edit`` write the user's library under its lock, through the one-path write: the start
is the sha256 of the bytes the call read, so a save an editor made to ``machines.toml`` meanwhile is a
``write.conflict`` that keeps its bytes, answered ``refused`` with the same call as the retry. ``machine.new`` with
a required field missing is the guided flow of design-v4 §7: ``refused`` with each missing field, and nothing
written. ``machine.list`` and ``machine.show`` read the library with the open project's overrides. A project with a
made part and no machine for its process gets ``machine.missing`` and the next action ``machine.new``, and a machine
it names that neither the library nor its ``machines.toml`` holds gets ``machine.not_found`` and ``machine.new``
with that id. A machine it names for a process that is of another process, a printer as its ``sheet`` machine, is
``machine.process_mismatch`` and never resolves for that process. ``machine.list`` calls an entry calibrated only when
it is a usable machine, and names the rule a broken entry breaks. ``machine.list`` and ``machine.show`` give the
findings of each machine in use's resolution, such as ``machine.invalid`` for one that doesn't resolve or the warning
``machine.bend_stale`` for a bend row it left out. While the project's ``machines.toml`` fails to load,
no machine resolves. A write's reply carries the
warnings of any interrupted write it recovered first, which say where the recovered bytes are kept.

The library folder is :func:`~benchhand_core.machines.library.library_dir` of the run's environment and home."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.server.machine_tools_schema import (
    MachineEditInput,
    MachineNewInput,
    MachineShowInput,
)

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.machines.edit import EXISTS, Planned, plan_edit, plan_new
from benchhand_core.machines.fields import MissingField, calibrated, missing_fields, unset_fields
from benchhand_core.machines.library import Library, busy_finding, open_library, write_library
from benchhand_core.machines.project import (
    PROCESSES,
    MachineView,
    load_machine_view,
    missing_machine,
    resolve_id,
    resolve_in_use,
)
from benchhand_core.machines.resolve import (
    MISSING,
    NOT_FOUND,
    ResolvedMachine,
    entry_findings,
)
from benchhand_core.middleware import CallState, Envelope, ProjectSession, ToolBody
from benchhand_core.project.onepath import CONFLICT
from benchhand_core.storage.lock import StorageBusyError, hold_library_lock

__all__ = [
    "FIELD_MISSING",
    "LIBRARY_UNAVAILABLE",
    "NO_PROJECT",
    "machine_edit_body",
    "machine_list_body",
    "machine_new_body",
    "machine_show_body",
]

LIBRARY_UNAVAILABLE = "machine.library_unavailable"
FIELD_MISSING = "machine.field_missing"
FIELD_UNSET = "machine.field_unset"
NO_PROJECT = "machine.no_project"
NEW, EDIT = "machine.new", "machine.edit"
Directory = Callable[[], Path | None]
"""Where the library is, asked once per call."""


def _action(tool: str, arguments: dict[str, object], reason: str) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=tool, arguments=arguments, reason=reason, needs_user=False)


def _error(findings: Sequence[Finding]) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=list(findings)))


def _refused(
    reason: str, action: EnvelopeNextAction, findings: Sequence[Finding] = (), payload: Any = None
) -> Envelope:
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            findings=list(findings),
            payload=payload,
            reason=reason,
            next_actions=[action],
        )
    )


def _ok(
    payload: Mapping[str, Any], findings: Sequence[Finding] = (), actions: Sequence[EnvelopeNextAction] = ()
) -> Envelope:
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            payload=dict(payload),
            findings=list(findings),
            next_actions=list(actions),
        )
    )


def _unavailable() -> Envelope:
    message = "benchhand knows no home folder here, so it can't find the machine library"
    return _error(
        [
            Finding(
                code=LIBRARY_UNAVAILABLE, severity=Severity.error, subject="machine library", message=message
            )
        ]
    )


def _plain(value: Any) -> Any:
    """``value`` with each whole number a float field holds written as an integer, so ``350`` is never written as
    ``350.0``: the contract reads both as the same number."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return [_plain(each) for each in value]
    if isinstance(value, dict):
        return {key: _plain(each) for key, each in value.items()}
    return value


def _dumped(model: Any) -> dict[str, Any]:
    """The fields a call's model holds, as JSON values."""
    return _plain(model.model_dump(mode="json", exclude_none=True))


def _values(machine: ResolvedMachine) -> dict[str, Any]:
    return machine.model.model_dump(mode="json", exclude_none=True)


def _also(library: Library, findings: Sequence[Finding]) -> list[Finding]:
    """``findings`` after the library's own, such as the warnings of a write it recovered when it was opened."""
    return [*library.findings, *findings]


def _written(
    library: Library,
    planned: Planned,
    retry: EnvelopeNextAction,
    payload: Callable[[], dict[str, Any]],
    unset: Sequence[Finding] = (),
) -> Envelope:
    """Write ``planned`` and answer: ok with ``payload`` and the warnings ``unset`` of the fields a check would miss
    when the file holds the goal, ``refused`` with the call as its retry on a ``write.conflict``, an error for any
    other refusal."""
    assert planned.goal is not None
    result = write_library(library, planned.goal)
    if result.written:
        return _ok(payload(), [*_also(library, result.findings), *unset])
    if any(each.code == CONFLICT for each in result.findings):
        reason = "machines.toml changed since it was read, so nothing was written; its bytes stay as they are"
        return _refused(reason, retry, _also(library, result.findings))
    return _error(_also(library, result.findings))


def _with_library(directory: Directory, run: Callable[[Library], Envelope]) -> Envelope:
    """``run`` over the library read under its lock, after any interrupted write is recovered."""
    folder = directory()
    if folder is None:
        return _unavailable()
    try:
        with hold_library_lock(folder):
            library = open_library(folder, held=True)
            if not library.usable:
                return _error(library.findings)
            return run(library)
    except StorageBusyError:
        return _error([busy_finding()])


def _read(directory: Directory) -> Library | Envelope:
    """The library for a read, or the error that stops it: no home folder, a lock held past the bound, or a
    library that can't be used."""
    folder = directory()
    if folder is None:
        return _unavailable()
    try:
        library = open_library(folder)
    except StorageBusyError:
        return _error([busy_finding()])
    return library if library.usable else _error(library.findings)


def machine_new_body(directory: Directory) -> ToolBody:
    """The body of ``machine.new`` over the library at ``directory()``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, MachineNewInput):
            raise TypeError("machine.new runs only on its validated arguments")
        given = _dumped(arguments.fields) if arguments.fields else {}
        given.pop("process", None)
        missing = missing_fields(arguments.process.value, given)
        unset = _unset(arguments.id, unset_fields(arguments.process.value, given))
        if missing:
            return _missing_answer(arguments, missing, unset)  # before the library is read or its lock taken
        return _with_library(directory, lambda library: _new(library, arguments, given, unset))

    return body


def _unset(name: str, unset: Sequence[MissingField]) -> list[Finding]:
    """A warning for each recommended field a new machine leaves out, naming the check it leaves unknown or
    warning and an example, so the agent asks the user for it (bead bhn-cx23l)."""
    return [
        Finding(
            code=FIELD_UNSET,
            severity=Severity.warning,
            subject=f"machine {name}",
            message=f"fields.{each.field} is unset: {each.help}",
            action=f"Ask the user, or read the spec sheet, then call machine.edit with fields.{each.field}, "
            f"such as {json.dumps(each.example)}" + ("" if each.unit is None else f" ({each.unit})"),
        )
        for each in unset
    ]


def _new(
    library: Library, arguments: MachineNewInput, given: dict[str, Any], unset: Sequence[Finding] = ()
) -> Envelope:
    name = arguments.id
    planned = plan_new(library, name, arguments.process.value, given)
    echo = _dumped(arguments)
    if planned.goal is None:
        if any(each.code == EXISTS for each in planned.findings):
            reason = f"the machine library already holds {name}"
            action = _action(EDIT, {"id": name}, "set fields of the machine that exists")
            return _refused(reason, action, _also(library, planned.findings))
        return _error(_also(library, planned.findings))
    retry = _action(NEW, echo, "make the call again on the library as it is now")
    return _written(
        library, planned, retry, lambda: _new_payload(name, arguments.process.value, planned), unset
    )


def _missing_answer(
    arguments: MachineNewInput, missing: Sequence[Any], unset: Sequence[Finding] = ()
) -> Envelope:
    """``refused`` with each required field the call left out, the warnings ``unset`` of the recommended ones, and
    the call to make again: nothing was read or written."""
    name = arguments.id
    payload = {
        "id": name,
        "process": arguments.process.value,
        "written": False,
        "missing": [_missing(each) for each in missing],
    }
    reason = f"machine {name} needs {', '.join(each.field for each in missing)}"
    action = _action(NEW, _dumped(arguments), "call again with the missing fields added to fields")
    findings = [
        Finding(
            code=FIELD_MISSING,
            severity=Severity.error,
            subject=f"machine {name}",
            message=f"fields.{each.field} is required: {each.help}",
        )
        for each in missing
    ]
    return _refused(reason, action, [*findings, *unset], payload)


def _missing(each: Any) -> dict[str, Any]:
    found = {"field": each.field, "type": each.type, "help": each.help, "example": each.example}
    return found | ({} if each.unit is None else {"unit": each.unit})


def _new_payload(name: str, process: str, planned: Planned) -> dict[str, Any]:
    return {
        "id": name,
        "process": process,
        "written": True,
        "machine": dict(planned.values or {}),
        "missing": [],
    }


def machine_edit_body(directory: Directory) -> ToolBody:
    """The body of ``machine.edit`` over the library at ``directory()``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, MachineEditInput):
            raise TypeError("machine.edit runs only on its validated arguments")
        return _with_library(directory, lambda library: _edit(library, arguments))

    return body


def _edit(library: Library, arguments: MachineEditInput) -> Envelope:
    name = arguments.id
    echo = _dumped(arguments)
    planned = plan_edit(library, name, _dumped(arguments.fields))
    if planned.goal is None:
        return _error(_also(library, planned.findings))
    payload = {
        "id": name,
        "process": (planned.values or {}).get("process", "fdm"),
        "machine": dict(planned.values or {}),
        "changed": list(planned.changed),
    }
    retry = _action(EDIT, echo, "make the call again on the library as it is now")
    return _written(library, planned, retry, lambda: payload)


def machine_list_body(directory: Directory, session: ProjectSession) -> ToolBody:
    """The body of ``machine.list``: the library, the open project's entries and the machine each process uses."""

    def body(_call: CallState) -> Envelope:
        library = _read(directory)
        if isinstance(library, Envelope):
            return library
        binding = session.binding()
        view = MachineView() if binding is None else load_machine_view(binding.root)
        return _listed(library, view)

    return body


def _not_found(process: str, machine_id: str) -> EnvelopeNextAction:
    """``machine.new`` for the machine ``machine_id`` that the project names and no source holds."""
    return _action(
        NEW,
        {"process": process, "id": machine_id},
        f"add the machine {machine_id} to the library for {process}",
    )


def _in_use(
    library: Library, view: MachineView
) -> tuple[list[dict[str, Any]], list[Finding], list[EnvelopeNextAction]]:
    """The machine each process uses and whether it resolves, with the findings of its resolution: why it doesn't
    resolve, or the warnings of one that does, such as ``machine.bend_stale``. Only a machine that no source holds,
    ``machine.not_found``, gets the next action ``machine.new``. While ``machines.toml`` fails to load, the view's
    own findings say why, and are not repeated."""
    rows: list[dict[str, Any]] = []
    found: list[Finding] = []
    actions: list[EnvelopeNextAction] = []
    for process, name in sorted(view.picked.items()):
        if process not in PROCESSES:
            continue
        resolved = resolve_in_use(view, library, process)
        rows.append({"process": process, "id": name, "resolved": isinstance(resolved, ResolvedMachine)})
        if isinstance(resolved, ResolvedMachine):
            found.extend(resolved.findings)
        elif not view.overrides_failed:
            found.extend(resolved)
            if any(each.code == NOT_FOUND for each in resolved):
                actions.append(_not_found(process, name))
    return rows, found, actions


def _judged_entries(library: Library) -> dict[str, tuple[Finding, ...]]:
    """What stops each library entry from being a usable machine, by id: a rule the library contract can't state,
    such as a bend row whose die the entry lacks. Only an entry with none may be called calibrated."""
    return {
        name: entry_findings(name, entry, "the machine library") for name, entry in library.entries.items()
    }


def _listed(library: Library, view: MachineView) -> Envelope:
    in_use, unfound, unfound_actions = _in_use(library, view)
    judged = _judged_entries(library)
    measured = {name: not judged[name] and calibrated(entry) for name, entry in library.entries.items()}
    payload = {
        "library": [
            {"id": name, "process": entry["process"], "calibrated": measured[name]}
            for name, entry in library.entries.items()
        ],
        "project": list(view.overrides),
        "in_use": in_use,
        "uncalibrated": [name for name in library.entries if not measured[name]],
    }
    lacking = [process for process in view.needed if process not in view.picked]
    findings = [
        *library.findings,
        *(finding for found in judged.values() for finding in found),
        *view.findings,
        *unfound,
        *(missing_machine(process) for process in lacking),
    ]
    actions = [
        *unfound_actions,
        *(
            _action(NEW, {"process": process}, f"add a machine for {process} to the library")
            for process in lacking
        ),
    ]
    return _ok(payload, findings, actions)


def machine_show_body(directory: Directory, session: ProjectSession) -> ToolBody:
    """The body of ``machine.show``: a machine as the open project resolves it, with the source of each field."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, MachineShowInput):
            raise TypeError("machine.show runs only on its validated arguments")
        library = _read(directory)
        if isinstance(library, Envelope):
            return library
        binding = session.binding()
        if arguments.id is None and binding is None:
            reason = "no project is open, so there is no machine in use to show"
            finding = Finding(code=NO_PROJECT, severity=Severity.error, subject="project", message=reason)
            return _refused(
                reason, _action("project.open", {}, "open the project whose machine to show"), [finding]
            )
        view = MachineView() if binding is None else load_machine_view(binding.root)
        return _shown(library, view, arguments.id, arguments.process.value if arguments.process else "fdm")

    return body


def _shown(library: Library, view: MachineView, machine_id: str | None, process: str) -> Envelope:
    """The answer of ``machine.show`` for ``machine_id``, or for the machine the project uses for ``process``."""
    if machine_id is None:
        resolved = resolve_in_use(view, library, process)
        machine_id = view.picked.get(process)
    else:
        resolved = resolve_id(view, library, machine_id)
    if isinstance(resolved, tuple):
        return _unresolved(library, view, resolved, machine_id, process)
    payload = {
        "id": resolved.id,
        "process": resolved.process,
        "machine": _values(resolved),
        "provenance": dict(resolved.provenance),
    }
    return _ok(payload, [*library.findings, *view.findings, *resolved.findings])


def _unresolved(
    library: Library, view: MachineView, found: tuple[Finding, ...], machine_id: str | None, process: str
) -> Envelope:
    """``machine.show`` when no machine resolves: ``refused`` with ``machine.new`` when the project names none, or
    names one that no source holds, else an error with the findings."""
    code = found[0].code if found else None
    if code == MISSING and machine_id is None:
        action = _action(NEW, {"process": process}, f"add a machine for {process}")
        return _refused(found[0].message, action, found)
    if code == NOT_FOUND and machine_id is not None and not view.overrides_failed:
        return _refused(found[0].message, _not_found(process, machine_id), found)
    return _error(_also(library, found))
