# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of ``harness.install`` (spec 009, FR-003; spec 41, FR-003; bead bhn-dvcjf.9). It is an admin operation that
only ``benchhand install`` runs, through the chain.

It finds the host's file (``hosts``), makes the ``benchhand`` entry from the installed program's absolute path
(``benchhand_executable``) and merges it in (``install``). The merge and the result it reports are worked out and
validated before the file is written, so nothing can fail once it is: an entry it replaced whose ``command`` and
``args`` the result can't hold, such as an empty command, is left out of ``previous``. A run that changes the file,
or reports the change under ``dry_run``, is ``ok`` with the change; one that finds nothing to change is ``ok`` with
``unchanged``. A refusal is a ``refused`` envelope with its finding, and writes nothing: a project registration with
no project, no program to register, a host file with no folder, a Pi project file whose folder is a link out of the project, or a file that is a link or can't be read, parsed,
kept exactly or written. For Claude Code the bootstrap skill (``harness.skill``) is planned with the registration
and written after it; a skill that refuses once the registration is written says that the registration stays, and
the skill write's warnings, such as a slot that kept an editor's save, go on the ``ok`` envelope."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.harness.install_schema import (
    Harness,
    InstalledSkill,
    InstallInput,
    InstallResult,
    Registration,
    Scope,
)
from pydantic import ValidationError

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.guide.bootstrap import render_skill
from benchhand_core.harness.hosts import (
    HostPlaces,
    benchhand_executable,
    config_file,
    desired_entry,
    entry_command,
    file_label,
    skill_file,
)
from benchhand_core.harness.install import Merge, Refused, plan_install, publish, refusal
from benchhand_core.harness.skill import SkillPlan, plan_skill, publish_skill
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import RunInputs

__all__ = ["harness_install_body"]

_TOOL = "harness.install"
_NO_PROJECT = "harness.no_project"
_NO_PROGRAM = "harness.executable_missing"
_NO_FOLDER = "harness.no_config_folder"
_OUTSIDE = "harness.config_outside_project"

_NO_FOLDER_MESSAGE = (
    "The host's configuration file has no folder to lie in: the home folder is unknown, or "
    "CLAUDE_CONFIG_DIR or PI_CODING_AGENT_DIR isn't an absolute path."
)
_NO_FOLDER_FIX = "Set HOME, or CLAUDE_CONFIG_DIR or PI_CODING_AGENT_DIR to an absolute path, then run benchhand install again."
_TRUST_REASON = (
    "Pi reads a project's .pi/mcp.json only after you trust the project: start Pi in it and answer the trust "
    "prompt, or run /trust, then /reload, and /mcp shows benchhand."
)

Executable = Callable[[], Path | None]
"""How the body finds the installed program: ``benchhand_executable``, or a test's stand-in."""


def harness_install_body(inputs: RunInputs, executable: Executable = benchhand_executable) -> ToolBody:
    """The body of ``harness.install`` over the run's home and environment."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, InstallInput):
            raise TypeError("harness.install runs only on its validated arguments")
        try:
            result, warnings = _install(inputs, call, arguments, executable)
            return _ok(result, warnings, _next_actions(arguments))
        except Refused as refused:
            return _refused(refused.finding)

    return body


def _install(
    inputs: RunInputs, call: CallState, arguments: InstallInput, executable: Executable
) -> tuple[InstallResult, tuple[Finding, ...]]:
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
            _NO_FOLDER_MESSAGE,
            _NO_FOLDER_FIX,
        )
    label = file_label(file, inputs.home)
    if arguments.harness is Harness.pi and project is not None:
        file = _inside(file, label, project)
    plan = plan_install(file, label, desired_entry(program, project, serve=arguments.serve))
    skill = _skill_plan(arguments, places)
    result = _result(arguments, label, plan.merge, skill)
    if arguments.dry_run:
        return result, ()
    publish(plan)
    return result, () if skill is None else _publish_skill(skill, label if plan.data is not None else None)


def _inside(file: Path, label: str, project: Path) -> Path:
    """``file`` in its folder with the links followed, which is the path planning and publishing use, or a refusal
    when that folder leaves the project: ``plan_install`` follows a link at the folder, so a linked ``.pi`` would
    otherwise write a shared or user Pi file."""
    folder = Path(os.path.realpath(file.parent))
    if folder.is_relative_to(Path(os.path.realpath(project))):
        return folder / file.name
    raise refusal(
        _OUTSIDE,
        label,
        f"{label} lies in a folder that is a link to {folder}, outside the project, so install wrote nothing.",
        f"Replace the link {file.parent} with a folder inside the project, or register by hand, then run benchhand install again.",
    )


def _publish_skill(skill: SkillPlan, registered: str | None) -> tuple[Finding, ...]:
    """``publish_skill``, once the registration is in place. A refusal after the install wrote the registration
    file ``registered`` says so, since that file stays written."""
    try:
        return publish_skill(skill)
    except Refused as refused:
        if registered is None:
            raise
        finding = refused.finding
        message = f"{finding.message} {registered} was written already, and stays."
        raise Refused(finding.model_copy(update={"message": message})) from refused


def _skill_plan(arguments: InstallInput, places: HostPlaces) -> SkillPlan | None:
    """The bootstrap skill's plan for a Claude Code install, or None for a host that gets no skill. Planned before
    anything is written, so a skill file that can't be used refuses the whole install."""
    if arguments.harness is not Harness.claude_code:
        return None
    file = skill_file(arguments.harness, arguments.scope, places)
    if file is None:
        raise refusal(_NO_FOLDER, "SKILL.md", _NO_FOLDER_MESSAGE, _NO_FOLDER_FIX)
    # A project install writes only in the project; a user install only in the user's skills folder.
    root = places.project_root if arguments.scope is Scope.project else None
    return plan_skill(file, file_label(file, places.home), render_skill(), root or file.parent.parent)


def _registration(entry: object) -> Registration | None:
    """The command and arguments of ``entry`` as the result reports them, or None when they can't be: not a text
    and a list of texts, or an empty command."""
    command = entry_command(entry) if isinstance(entry, dict) else None
    if command is None:
        return None
    try:
        return Registration(command=command[0], args=command[1])
    except ValidationError:
        return None


def _result(arguments: InstallInput, label: str, merge: Merge, skill: SkillPlan | None) -> InstallResult:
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
        removed_keys=list(merge.removed) or None,
        skill=None if skill is None else InstalledSkill(file=skill.label, change=skill.change),
    )


def _next_actions(arguments: InstallInput) -> list[EnvelopeNextAction]:
    """What follows an install that can't take effect by itself: a Pi project registration is read only once the
    user trusts the project, so the result says so. ``env.doctor`` checks the registration afterwards."""
    if arguments.harness is not Harness.pi or arguments.scope is not Scope.project or arguments.dry_run:
        return []
    return [EnvelopeNextAction(tool="env.doctor", arguments={}, reason=_TRUST_REASON, needs_user=True)]


def _ok(
    result: InstallResult, warnings: tuple[Finding, ...], next_actions: list[EnvelopeNextAction]
) -> Envelope:
    return build(
        ResultParts(
            status=EnvelopeStatus.ok,
            findings=warnings,
            next_actions=next_actions,
            payload=result.model_dump(mode="json", by_alias=True, exclude_none=True),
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
