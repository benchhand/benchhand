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
no existing folder, no program to register, a host file with no folder, a Pi project file whose folder is a link out of the project, or a file that is a link or can't be read, parsed,
kept exactly or written. For Claude Code, Codex, OpenCode and Kiro the bootstrap skill (``harness.skill``) is planned
with the registration and written after it, and Codex, OpenCode and Kiro also get one agent profile for each role
(``harness.agents``), written after the skill by the skill's recovery-backed writer (``harness.profiles``): a profile
that differs from what an earlier install wrote is refused before anything is written, unless ``force``, which replaces it
and keeps its old bytes; a skill or profile that refuses once the registration is written says
that the registration stays, and the skill write's warnings, such as a slot that kept an editor's save, go on the
``ok`` envelope. A project registration is for any existing folder: one that holds a ``benchhand.toml`` starts
``benchhand mcp --project DIR``, and any other, such as an empty one or a repository root whose projects lie in
subfolders, starts ``benchhand mcp`` alone, which binds to the project the agent opens. A project registration refuses a configuration folder that resolves outside the project, for every
host. A project registration owns the launch settings of the ``benchhand`` entry: ``command`` and ``args`` are
replaced, and a ``cwd`` that isn't the folder's absolute path is removed, since the host would start the server in
another project and ``project.open`` of the folder would then be refused; the result names it (``removed_keys``,
``removed_cwd``). The merge of each host's own file format is ``harness.shapes``."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.harness.install_schema import (
    Change,
    Harness,
    InstalledAgent,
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
    LAYOUTS,
    HostPlaces,
    agents_folder,
    benchhand_executable,
    config_file,
    file_label,
    holds_project,
    skill_file,
)
from benchhand_core.harness.install import Merge, Refused, plan_install, publish, refusal
from benchhand_core.harness.profiles import ProfilePlans, plan_profiles, publish_profiles
from benchhand_core.harness.shapes import Shape, shape_of
from benchhand_core.harness.skill import SkillPlan, plan_skill, publish_skill
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.build import RunInputs

__all__ = ["harness_install_body"]

_TOOL = "harness.install"
_NO_PROJECT = "harness.no_project"
_NO_PROGRAM = "harness.executable_missing"
_NO_FOLDER = "harness.no_config_folder"
_OUTSIDE = "harness.config_outside_project"

MAX_CWD = 4096
"""The longest ``cwd`` the result names, as the contract bounds ``removed_cwd``."""
_NO_FOLDER_MESSAGE = (
    "The host's configuration file has no folder to lie in: the home folder is unknown, or "
    "CLAUDE_CONFIG_DIR, PI_CODING_AGENT_DIR or CODEX_HOME isn't an absolute path."
)
_NO_FOLDER_FIX = (
    "Set HOME, or CLAUDE_CONFIG_DIR, PI_CODING_AGENT_DIR or CODEX_HOME to an absolute path, then run benchhand "
    "install again."
)
_TRUST_REASONS = {
    Harness.pi: (
        "Pi reads a project's .pi/mcp.json only after you trust the project: start Pi in it and answer the trust "
        "prompt, or run /trust, then /reload, and /mcp shows benchhand."
    ),
    Harness.codex: (
        "Codex reads a project's .codex/config.toml only when the project is trusted: answer its trust prompt, or "
        'set trust_level = "trusted" under [projects."<path>"] in ~/.codex/config.toml, then restart Codex '
        "and /mcp shows benchhand."
    ),
}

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
    project = _project_folder(arguments) if arguments.scope is Scope.project else None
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
    if project is not None and arguments.harness is not Harness.claude_desktop:
        file = _inside(file, label, project)  # Claude Desktop's file is the user's, whatever the scope
    shape = shape_of(arguments.harness)
    _refuse_jsonc(arguments.harness, file, label)
    named = project if project is not None and holds_project(project) else None
    plan = plan_install(file, label, shape.desired(program, named, arguments.serve), shape, project)
    skill = _skill_plan(arguments, places)
    agents = _agent_plans(arguments, places, plan.merge.entry)
    result = _result(arguments, label, plan.merge, skill, [] if agents is None else list(agents.plans))
    if arguments.dry_run:
        return result, ()
    publish(plan)
    registered = label if plan.data is not None else None
    warnings = () if skill is None else _after(registered, lambda: publish_skill(skill))
    if agents is not None:
        profile_warnings = publish_profiles(agents, lambda write: _after(registered, write))
        warnings = (*warnings, *profile_warnings)
    return result, warnings


def _project_folder(arguments: InstallInput) -> Path:
    """The folder a project registration is for: the absolute path ``project`` names, as given, which must be an
    existing folder, with the links followed once it has passed. It is checked as given, before any ``..`` is
    collapsed or link followed, so ``removed/../workshop`` is refused when ``removed`` isn't a folder, whatever
    ``workshop`` is. It needn't hold a ``benchhand.toml``."""
    folder = None if arguments.project is None else Path(arguments.project)
    try:
        usable = folder is not None and folder.is_absolute() and folder.is_dir()
        resolved = Path(os.path.realpath(folder)) if usable and folder is not None else None
    except (
        OSError,
        ValueError,
        RuntimeError,
    ):  # ValueError: a path that holds a NUL; RuntimeError: a link loop
        resolved = None
    if resolved is None:
        raise refusal(
            _NO_PROJECT,
            "--project",
            "A project registration needs an existing folder, and the one given doesn't exist or isn't a folder.",
            "Run benchhand install with --project DIR, naming an existing folder, or from one.",
        )
    return resolved


def _refuse_jsonc(harness: Harness, file: Path, label: str) -> None:
    """OpenCode reads ``opencode.jsonc`` as well as ``opencode.json``, and merges the two; a ``.jsonc`` file holds
    comments and trailing commas that this merge doesn't keep, and a second file beside it could take its place or be
    taken by it, so install leaves a folder that has one to hand registration."""
    if harness is Harness.opencode and file.with_suffix(".jsonc").exists():
        raise refusal(
            "harness.config_unreadable",
            label,
            f"{file.with_suffix('.jsonc').name} is beside {label}, and install doesn't merge into JSONC or choose "
            "between the two files, so nothing was written.",
            f"Add the benchhand server to {file.with_suffix('.jsonc').name} by hand, or remove it, then run "
            "benchhand install again.",
        )


def _inside(file: Path, label: str, project: Path) -> Path:
    """``file`` in its folder with the links followed, which is the path planning and publishing use, or a refusal
    when that folder leaves the project: ``plan_install`` follows a link at the folder, so a linked ``.pi``,
    ``.codex`` or ``.kiro`` would otherwise write a shared or user file of the host."""
    folder = Path(os.path.realpath(file.parent))
    if folder.is_relative_to(Path(os.path.realpath(project))):
        return folder / file.name
    raise refusal(
        _OUTSIDE,
        label,
        f"{label} lies in a folder that is a link to {folder}, outside the project, so install wrote nothing.",
        f"Replace the link {file.parent} with a folder inside the project, or register by hand, then run benchhand install again.",
    )


def _after(registered: str | None, write: Callable[[], tuple[Finding, ...] | None]) -> tuple[Finding, ...]:
    """``write``, the publication of a skill or profile once the registration is in place: its warnings. A refusal
    after the install wrote the registration file ``registered`` says so, since that file stays written."""
    try:
        return write() or ()
    except Refused as refused:
        if registered is None:
            raise
        finding = refused.finding
        message = f"{finding.message} {registered} was written already, and stays."
        raise Refused(finding.model_copy(update={"message": message})) from refused


def _skill_plan(arguments: InstallInput, places: HostPlaces) -> SkillPlan | None:
    """The bootstrap skill's plan for a host that gets one, or None for one that doesn't. Planned before anything is
    written, so a skill file that can't be used refuses the whole install."""
    if arguments.harness is not Harness.claude_code and arguments.harness not in LAYOUTS:
        return None
    file = skill_file(arguments.harness, arguments.scope, places)
    if file is None:
        raise refusal(_NO_FOLDER, "SKILL.md", _NO_FOLDER_MESSAGE, _NO_FOLDER_FIX)
    # A project install writes only in the project; a user install only in the user's skills folder.
    root = places.project_root if arguments.scope is Scope.project else None
    return plan_skill(file, file_label(file, places.home), render_skill(), root or file.parent.parent)


def _agent_plans(arguments: InstallInput, places: HostPlaces, entry: dict[str, Any]) -> ProfilePlans | None:
    """The plans of the agent profiles of a host that gets them, one for each role, or None for one that doesn't.
    Each is a file in the host's agents folder, planned with the same containment as the skill: a link at the file,
    or a folder on the way that leaves the project (or the agents folder, for ``--user``), is refused. A profile that
    differs from what an earlier install wrote is refused unless ``force`` (``harness.profiles``)."""
    if arguments.harness not in LAYOUTS:
        return None
    folder = agents_folder(arguments.harness, arguments.scope, places)
    if folder is None:
        raise refusal("harness.no_config_folder", "agents", _NO_FOLDER_MESSAGE, _NO_FOLDER_FIX)
    root = places.project_root if arguments.scope is Scope.project else None
    return plan_profiles(arguments.harness, folder, root or folder, places.home, entry, force=arguments.force)


def _registration(entry: object, shape: Shape) -> Registration | None:
    """The command and arguments of ``entry`` as the result reports them, or None when they can't be: not a text
    and a list of texts, or an empty command."""
    command = shape.command(entry) if isinstance(entry, dict) else None
    if command is None:
        return None
    try:
        return Registration(command=command[0], args=command[1])
    except ValidationError:
        return None


def _removed_cwd(merge: Merge, shape: Shape) -> str | None:
    """The value of the ``cwd`` the merge removed, when it is a text the result can hold."""
    if shape.cwd is None or shape.cwd not in merge.removed or merge.previous is None:
        return None
    value = merge.previous.get(shape.cwd)
    return value if isinstance(value, str) and 0 < len(value) <= MAX_CWD else None


def _result(
    arguments: InstallInput,
    label: str,
    merge: Merge,
    skill: SkillPlan | None,
    agents: list[SkillPlan],
) -> InstallResult:
    shape = shape_of(arguments.harness)
    registration = _registration(merge.entry, shape)
    assert registration is not None  # the merge sets a command and its arguments
    previous = _registration(merge.previous, shape) if merge.change is Change.updated else None
    removed_cwd = _removed_cwd(merge, shape)
    return InstallResult(
        harness=arguments.harness,
        config_file=label,
        change=merge.change,
        dry_run=arguments.dry_run,
        registration=registration,
        previous=previous,
        removed_keys=list(merge.removed) or None,
        removed_cwd=removed_cwd,
        skill=None if skill is None else InstalledSkill(file=skill.label, change=skill.change),
        agents=[InstalledAgent(file=agent.label, change=agent.change) for agent in agents] or None,
    )


def _next_actions(arguments: InstallInput) -> list[EnvelopeNextAction]:
    """What follows an install that can't take effect by itself: a Pi or Codex project registration is read only once
    the user trusts the project, so the result says so. ``env.doctor`` checks the registration afterwards."""
    reason = _TRUST_REASONS.get(arguments.harness)
    if reason is None or arguments.scope is not Scope.project or arguments.dry_run:
        return []
    return [EnvelopeNextAction(tool="env.doctor", arguments={}, reason=reason, needs_user=True)]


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
