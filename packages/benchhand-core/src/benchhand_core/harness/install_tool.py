# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``harness.install`` (spec 009, FR-003; spec 41, FR-003; bead bhn-dvcjf.9). It is an admin operation that
only ``benchhand install`` runs, through the chain.

It finds the host's file (``hosts``), makes the ``benchhand`` entry from the installed program's absolute path
(``benchhand_executable``) and merges it in (``install``). A run that changes the file, or reports the change under
``dry_run``, is ``ok`` with the change; one that finds nothing to change is ``ok`` with ``unchanged``. A refusal is a
``refused`` envelope with its finding, and writes nothing: a project registration with no project, no program to
register, a host file with no folder, or a file that can't be read, parsed or written."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.harness.install_schema import (
    InstallInput,
    InstallResult,
    Registration,
    Scope,
)

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.harness.hosts import (
    HostPlaces,
    benchhand_executable,
    config_file,
    desired_entry,
    entry_command,
    file_label,
)
from benchhand_core.harness.install import Merge, Refused, install_entry, refusal
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import RunInputs

__all__ = ["harness_install_body"]

_TOOL = "harness.install"
_NO_PROJECT = "harness.no_project"
_NO_PROGRAM = "harness.executable_missing"
_NO_FOLDER = "harness.no_config_folder"

Executable = Callable[[], Path | None]
"""How the body finds the installed program: ``benchhand_executable``, or a test's stand-in."""


def harness_install_body(inputs: RunInputs, executable: Executable = benchhand_executable) -> ToolBody:
    """The body of ``harness.install`` over the run's home and environment."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, InstallInput):
            raise TypeError("harness.install runs only on its validated arguments")
        try:
            return _ok(_install(inputs, call, arguments, executable))
        except Refused as refused:
            return _refused(refused.finding)

    return body


def _install(
    inputs: RunInputs, call: CallState, arguments: InstallInput, executable: Executable
) -> InstallResult:
    project = call.context.project_root if arguments.scope is Scope.project else None
    if arguments.scope is Scope.project and project is None:
        raise refusal(
            _NO_PROJECT,
            "--project",
            "A project registration needs a project folder, one with a benchhand.toml.",
            "Run benchhand install with --project DIR, naming a folder that holds a benchhand.toml.",
        )
    program = executable()
    if program is None:
        raise refusal(
            _NO_PROGRAM,
            "benchhand",
            "The installed benchhand program was not found beside this Python, so there is nothing to register.",
            "Install benchhand with uv tool install benchhand, then run benchhand install again.",
        )
    places = HostPlaces(inputs.home, inputs.environ, project)
    file = config_file(arguments.harness, arguments.scope, places)
    if file is None:
        raise refusal(
            _NO_FOLDER,
            arguments.harness.value,
            "The host's configuration file has no folder to lie in: the home folder is unknown.",
            "Set HOME, then run benchhand install again.",
        )
    label = file_label(file, inputs.home)
    merge = install_entry(file, label, desired_entry(program, project), dry_run=arguments.dry_run)
    return _result(arguments, label, merge)


def _registration(entry: object) -> Registration | None:
    command = entry_command(entry) if isinstance(entry, dict) else None
    return None if command is None else Registration(command=command[0], args=command[1])


def _result(arguments: InstallInput, label: str, merge: Merge) -> InstallResult:
    after = merge.document["mcpServers"]["benchhand"]
    registration = _registration(after)
    assert registration is not None  # the merge sets a command and its arguments
    previous = _registration(merge.previous) if merge.change.value == "updated" else None
    return InstallResult(
        harness=arguments.harness,
        config_file=label,
        change=merge.change,
        dry_run=arguments.dry_run,
        registration=registration,
        previous=previous,
    )


def _ok(result: InstallResult) -> Envelope:
    return build(
        ResultParts(
            status=EnvelopeStatus.ok, payload=result.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
    )


def _refused(finding: Finding) -> Envelope:
    again = EnvelopeNextAction(
        tool=_TOOL,
        arguments={},
        reason="Fix what the finding names, then run the install again.",
        needs_user=True,
    )
    return build(
        ResultParts(
            status=EnvelopeStatus.refused,
            findings=[finding],
            reason=finding.message,
            next_actions=[again],
        )
    )
