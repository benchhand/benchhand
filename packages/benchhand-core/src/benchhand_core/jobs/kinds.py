# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job kinds jobs.start runs: host code registers each one, and no tool call can (spec 004 FR-048, FR-054;
research R12, R13, R18).

A registration names the kind's arguments model, a generated contract model, whether a re-run of the kind is safe,
and a factory from the validated arguments to what the job runs. A kind whose re-run isn't safe names its recovery
action, the originating tool's call, which each row of the kind records (FR-032). A factory that returns a `JobSpec`
command names the executables the kind may run; one that returns a `WorkSpec` names the provider ids its work may
send requests to. Which providers the host may start at all is spec 010's rule, and the job service never starts one.
The declared `WorkSpec.provider_id` is what the check approves, so work a factory builds for another provider than it
declares is a host bug this check doesn't catch (accepted gap).

`JobKinds.start_of` makes the checks of a jobs.start call before anything is journaled or spawned, and returns the
`JobStart` the service runs. A kind of `OwnToolJobKind` is refused, and so is an unregistered kind, arguments the
model refuses, and a factory result outside its registration. A kind's command runs as an argument vector without a
shell, in a working folder inside the project root, with the variables of the service's environment and then of the
factory's `env` that `INHERITED_ENVIRONMENT` or the registration's `env_names` lists, then BENCHHAND_JOB_ID and
BENCHHAND_JOB_RESULT.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.jobs.job_schema import ReRunCall
from pydantic import JsonValue

from benchhand_core.jobs.errors import (
    ExecutableNotApproved,
    KindRequiresOwnTool,
    ProviderNotApproved,
    UnknownKind,
)
from benchhand_core.jobs.finalise import ResultFinaliser
from benchhand_core.jobs.keys import IDEMPOTENCY_KEY_FIELD
from benchhand_core.jobs.process import CommandLauncher
from benchhand_core.jobs.service import OWN_TOOL_KINDS, JobSpec, JobStart, WorkSpec

JOBS_START_TOOL = "jobs.start"
# The variables of the service's environment that a kind's command gets (FR-054, security review S4).
INHERITED_ENVIRONMENT = frozenset(
    {"HOME", "LANG", "LC_ALL", "LC_CTYPE", "LOGNAME", "PATH", "TMPDIR", "TZ", "USER"}
)


@dataclass(frozen=True)
class JobKind[ArgumentsT: ContractModel]:
    """One registered kind. `arguments` validates the call's arguments before `factory` sees them. `repeatable`
    says whether a re-run of the kind is safe; a kind that isn't names `recovery_action`, the call to name when its
    kept result is gone, and a repeatable one names none. `executables` lists the programs a `JobSpec` of the
    factory may name as its first argument; `providers` lists the provider ids a `WorkSpec` of the factory may send
    requests to. `env_names` adds variable names to `INHERITED_ENVIRONMENT` for this kind's command."""

    name: str
    arguments: type[ArgumentsT]
    repeatable: bool
    factory: Callable[[ArgumentsT], JobSpec | WorkSpec]
    executables: frozenset[str] = frozenset()
    providers: frozenset[str] = frozenset()
    env_names: frozenset[str] = frozenset()
    recovery_action: ReRunCall | None = None


class JobKinds:
    """The kinds jobs.start runs. Phase 2 registers none."""

    def __init__(self) -> None:
        self._kinds: dict[str, JobKind[Any]] = {}

    def register(self, kind: JobKind[Any]) -> None:
        """Add `kind`. Raises ValueError for a kind of `OwnToolJobKind`, which only its own tool starts, for a name
        already registered, for a kind that isn't repeatable without a recovery action, and for a repeatable one
        with one."""
        if kind.name in OWN_TOOL_KINDS:
            raise ValueError(f"{kind.name} starts only through its own tool, so it can't be registered")
        if kind.name in self._kinds:
            raise ValueError(f"the job kind {kind.name} is already registered")
        if kind.repeatable == (kind.recovery_action is not None):
            raise ValueError(f"the {kind.name} kind needs a recovery action exactly when it isn't repeatable")
        self._kinds[kind.name] = kind

    def get(self, name: str) -> JobKind[Any] | None:
        return self._kinds.get(name)

    def start_of(
        self,
        name: str,
        arguments: Mapping[str, JsonValue],
        *,
        project_root: Path,
        finaliser: ResultFinaliser,
        idempotency_key: str | None = None,
    ) -> JobStart:
        """The `JobStart` of a jobs.start call of kind `name` with the kind's `arguments`, checked before anything
        is journaled or spawned. Its arguments are the call's: the kind, the kind's arguments and the key. Its
        recovery action is the registration's, and its `finaliser` is the one the starting call passes.

        Raises KindRequiresOwnTool for a kind of `OwnToolJobKind` and UnknownKind for an unregistered one. Arguments
        the kind's model refuses raise pydantic's ValidationError (a ValueError). A factory's command whose
        executable the registration doesn't list raises ExecutableNotApproved, and its work whose provider id the
        registration doesn't list raises ProviderNotApproved. A factory result of another kind, an empty command,
        or a working folder outside `project_root` raises ValueError."""
        if name in OWN_TOOL_KINDS:
            raise KindRequiresOwnTool(name, arguments)
        kind = self._kinds.get(name)
        if kind is None:
            raise UnknownKind(name)
        spec = kind.factory(kind.arguments.model_validate(arguments))
        if spec.kind != name:
            raise ValueError(f"the {name} kind's factory returned a {spec.kind} job")
        call: dict[str, JsonValue] = {"kind": name, "arguments": copy.deepcopy(dict(arguments))}
        if idempotency_key is not None:
            call[IDEMPOTENCY_KEY_FIELD] = idempotency_key
        return JobStart(
            tool=JOBS_START_TOOL,
            arguments=call,
            spec=_approved(kind, spec, project_root),
            recovery_action=kind.recovery_action,
            finaliser=finaliser,
        )


def _approved(kind: JobKind[Any], spec: JobSpec | WorkSpec, project_root: Path) -> WorkSpec:
    """`spec` as the service runs it once its registration approves it: in its working folder, resolved, and a
    command with the kind's environment."""
    root = project_root.resolve()
    cwd = (root / spec.cwd).resolve() if spec.cwd is not None else root
    if not cwd.is_relative_to(root):
        raise ValueError(f"a {kind.name} job's working folder must be inside the project root")
    if isinstance(spec, WorkSpec):
        if spec.provider_id not in kind.providers:
            raise ProviderNotApproved(kind.name, spec.provider_id)
        return replace(spec, cwd=cwd)
    if not spec.argv:
        raise ValueError(f"the {kind.name} kind's factory returned no command")
    if spec.argv[0] not in kind.executables:
        raise ExecutableNotApproved(kind.name, spec.argv[0])
    allowlist = INHERITED_ENVIRONMENT | kind.env_names
    launcher = CommandLauncher(tuple(spec.argv), dict(spec.env), env_allowlist=allowlist)
    return WorkSpec(kind=spec.kind, launcher=launcher, cwd=cwd, result_path=spec.result_path)
