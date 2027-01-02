# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider checks of the doctor and the provider-environment step of setup (spec 009, FR-019, FR-035,
FR-036; spec 010, FR-036, FR-045), over spec 010's host inspection.

Every source here reads one ``Inspection`` (``ProviderHost.inspect``): the manifests discovery already validated
and each environment's state as the warmer holds it. None starts a provider, installs, downloads or builds, so the
manifest check validates without starting the provider (FR-019). Only the setup step builds, by running the
host's warm-up, and only after the user consented to the plan.

Each source first runs the host's input check (``ProviderHost.check_inputs``), the one a call runs before it opens
its inputs: once a settings or manifest file discovery read has changed, is gone or its path leads to another file,
the host loads the settings and runs discovery again and takes them when they validate, so the inspection shows the
change (bead bhn-krsec). A change it can't take, a file that no longer validates, a changed limit, which applies when
benchhand restarts, or a launch change held back too long, fails a check with ``infra.provider.manifest_changed`` and
its fix, the plan is refused, and a step neither
starts a warm-up nor reports one done. A file that appears where discovery found none starts no reload.

- ``provider.manifest.<name>``: ``pass`` for a valid, runnable manifest, ``warn`` for one with a warning,
  ``fail`` for one with an error finding or one a name collision refused, ``skip`` for one ``providers.select``
  leaves out. A runnable provider with ``cli`` entries whose name is a core command's (``reserved``, the CLI's
  list) gets the warning ``cli.provider_name_reserved``: the provider keeps working, but its entries aren't
  mounted and the core command keeps the name (spec 009, FR-053).
- ``provider.manifests``: the manifests and locations that have no provider name: an invalid manifest, an entry
  point or location outside its root, a selected name no provider has, and each location only a project's file
  names. The fix is the inspection's own.
- ``provider.environment.<name>``: this process's warm-up state when it has one: ``pass`` when a finished
  environment is there, ``fail`` after a failed or stopped build, ``unknown`` while a build runs. With none, the
  environment store's record, read only (``ProviderHost.recorded``, bead bhn-kv5q6): ``pass`` when the environment
  it names is built for the manifest's current inputs, as of when it was recorded; ``warn`` when it is built for
  inputs that changed since; ``fail`` when none is built, or the receipt or the folder it names is one a launch
  can't use, a missing ``bin/python`` or program included; ``unknown`` only when the store can't be read. It never
  says ``ready`` from a record: an unlocked provider may resolve a newer wheel, which only ``--warm`` asks uv about.
- :class:`ProviderEnvironmentSource` plans one automatic step for each runnable provider whose environment isn't
  there and the warm-up builds (FR-035), and runs the host's warm-up for it; ``env.setup`` plans it after its other
  sources (bhn-vlrmb).

A reason, a fact and a fix hold fixed text, finding codes and manifest names: never a host path, and never the
text a failed build or a provider gave. A manifest's location, which a settings file may give as an absolute path,
is shown as a safe label (``Places``): project-relative under the project, ``~/…`` under the home folder, else the
file's name alone (FR-065). A name collision's message is the doctor's own, from the provider's name and the kinds
of its sources, never their locations, and every message fact has each absolute path in it made safe the same way."""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Collection, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck, DoctorFact
from benchhand_contracts.models.env.setup_schema import SetupStep
from benchhand_contracts.models.provider.warm_state_schema import WarmState, WarmUpValue

from benchhand_core.env.checks import CheckSource, provider_id_segments
from benchhand_core.env.probe import Probe
from benchhand_core.env.setup import SetupContext, StepDone, StepFailed, StepOutcome
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.discovery import NAME_COLLISION, Discovery, Source, select_fix
from benchhand_core.providers.environments.builder import BUILD_TIMEOUT_SECONDS
from benchhand_core.providers.environments.record import RecordedEnvironment
from benchhand_core.providers.environments.store import environments_folder
from benchhand_core.providers.environments.warmer import WarmStart
from benchhand_core.providers.inputs import InputFile
from benchhand_core.providers.inspection import Inspection, ProviderInspection
from benchhand_core.providers.reload import change_pending, is_pending

__all__ = [
    "ENVIRONMENT_STEP_PREFIX",
    "EvidenceHost",
    "MANIFESTS_CHECK_ID",
    "NAME_RESERVED",
    "Places",
    "ProviderEvidence",
    "ProviderView",
    "WarmOf",
    "ProviderEnvironmentCheck",
    "ProviderEnvironmentSource",
    "ProviderLocationsCheck",
    "ProviderManifestCheck",
    "provider_checks",
    "provider_names",
    "superseded_checks",
    "warm_provider",
]


class ProviderView(Protocol):
    """How a source reads the providers: ``ProviderHost``, whose two methods start nothing."""

    def inspect(self) -> Inspection:
        """The providers as discovery found them and their environments' states."""
        ...

    def check_inputs(self) -> ProviderFailure | None:
        """The refusal when a settings or manifest file changed since discovery, else None."""
        ...

    def check_locks(self, names: Collection[str]) -> ProviderFailure | None:
        """The refusal of the first lock of the providers ``names`` that no longer holds the bytes its manifest's
        sha256 names, else None: the check a build makes first, which ``check_inputs`` leaves out."""
        ...

    def recorded(self, name: str) -> RecordedEnvironment:
        """What the environment store records of the runnable provider ``name``, read only
        (``ProviderHost.recorded``): how a plain doctor sees an environment another process built."""
        ...


class ProviderEvidence(ProviderView, Protocol):
    """One snapshot of the host a doctor or setup run judges (``ProviderHost.evidence``, ``HostEvidence``): its
    ``check_inputs`` also refuses once a change was taken or queued since, with ``reload.change_pending``."""

    def input_files(self) -> tuple[InputFile, ...]:
        """Each settings and manifest file of the snapshot, with its root, path and the digest it validated."""
        ...

    def launch(self, name: str) -> str | None:
        """The launch digest of the runnable provider ``name`` in the snapshot, or None when it isn't runnable."""
        ...


class EvidenceHost(Protocol):
    """What a doctor or setup run reads the providers through: one admission with its snapshot at a time."""

    def evidence(self) -> AbstractContextManager[ProviderEvidence]:
        """One admission of the host and the snapshot it holds then (``ProviderHost.evidence``)."""
        ...


WarmOf = Callable[[str, float], bool]
"""The warm-up of one provider (``warm_provider``): True once a warm-up that covers it has ended within the seconds
given, False when none did."""

MANIFESTS_CHECK_ID = "provider.manifests"
"""The check of what has no provider name to key it by."""
ENVIRONMENT_STEP_PREFIX = "provider.environment."
"""The id of an environment step is this and the provider's check id segment."""
OWNER = "provider-runtime"
WAIT_SECONDS = 2 * BUILD_TIMEOUT_SECONDS
"""How long a step waits for the warm-up: a build ends within its own limit, and two limits cover a pool that
builds the providers in turns."""

NAME_RESERVED = "cli.provider_name_reserved"
"""The finding of a provider named like a core command, whose ``cli`` entries therefore aren't mounted."""

_ENVIRONMENT_FAILED = "infra.provider.environment_failed"
_AGAIN_FIX = "Run benchhand doctor again; if the check stays unknown, report its id."
_MANIFEST_FIX = "Correct the provider's manifest, then run benchhand doctor again."
_LOCATION_FIX = "Correct the location in providers.manifests of the user's benchhand.toml."
_LOCATION_CODES = {
    "infra.provider.manifest_invalid",
    "infra.provider.outside_root",
    "settings.provider_not_selectable",
}
_CHANGED_REASON = (
    "A settings or manifest file changed and the host couldn't take it: it no longer validates, or a provider "
    "start it changes waits for the running build to end, so this session refuses the providers' calls."
)
_CHANGED_FIX = (
    "Fix the file the finding names, let the running calls end, or restart"
    " benchhand for a changed limit, then run benchhand doctor again."
)
_PENDING_REASON = (
    "A change to the providers' settings or manifests was taken or queued while the doctor ran, so this check "
    "judged the launch the change replaces."
)
_PENDING_FIX = "Run benchhand doctor again once the running calls end: the change applies then."
_PENDING_SETUP_FIX = "Run benchhand setup again once the running calls end: the change applies then."
_RESTART_FIX = (
    "Fix the file the finding names, let the running calls end, or restart"
    " benchhand for a changed limit, then run benchhand setup again."
)
_REPLAN_FIX = "The providers changed since the plan was made: run benchhand setup again for a new plan."
_GAP_FIX = (
    "The environment of {name} is built when the provider starts, under the FreeCAD found then, so "
    "benchhand doctor --warm builds nothing for it: use {name} in a call, then run benchhand doctor again."
)
_GAP_REASON = (
    "The environment of this provider is built when it starts, under the FreeCAD found then, and the warm-up builds "
    "nothing for it, so the host can't tell whether it is built yet."
)
_LOCK_REASON = (
    "The lock of the provider's environment is gone or changed since the host resolved its environment key, so a "
    "build of the environment is refused."
)
_LOCK_FIX = (
    "Restore the original lock the provider's manifest names. If the change is intended, update the lock's sha256 "
    "in the provider's manifest to the new lock's digest, then run benchhand doctor again: it loads the changed "
    "manifest."
)
_LOCK_SETUP_FIX = (
    "Restore the lock the provider's manifest names, or update the lock's sha256 in the manifest to the new lock's "
    "digest, then run benchhand setup again."
)
_RANK = {Severity.error: 0, Severity.warning: 1, Severity.info: 2}
_FINISHED = ("ready", "prebuilt")
_WARM_FIX = "Run benchhand doctor --warm, which builds or checks the environment of {name}."
_NOT_BUILT_REASON = "The environment store holds no finished environment of the provider."
_BROKEN_REASON = "The environment store holds no environment of the provider that a launch can use: {why}."
_UNREADABLE_REASON = (
    "The environment store can't be read ({why}), so whether the environment is built is unknown."
)
_CHANGED_INPUTS_REASON = (
    "The environment was built as of {at} for manifest inputs that have changed since, so it may not be the one a "
    "build resolves now."
)
_BUILT_REASON = "Built as of {at}."
_BUILT_UNLOCKED_REASON = (
    "Built as of {at}. The provider has no lock, so benchhand doctor --warm checks for a newer wheel."
)
_SETTINGS_LABEL = "providers.manifests "
"""How discovery labels a manifest a settings file lists: this, then the location as the file gives it."""
_ABSOLUTE = re.compile(r"(?<![\w.~/])/[^\s,;:'\"`()\[\]{}<>]+")
"""An absolute path in a message: a ``/`` that starts no relative path or ``~/…``, up to a space or punctuation."""
_SOURCE_KINDS = {
    Source.BUILTIN: "built-in",
    Source.SETTINGS: "user-listed",
    Source.ENTRY_POINT: "entry point",
}
"""How a name collision's message names each kind of source, in the order of precedence."""


@dataclass(frozen=True)
class Places:
    """The folders a manifest's location is shown under (FR-065): the project and the home folder, both resolved,
    or None when the run has none."""

    project: Path | None = None
    home: Path | None = None

    def label(self, value: str) -> str:
        """``value``, a discovery label or a location as a settings file gives it, with an absolute location made
        safe: project-relative under the project, ``~/…`` under the home folder, else the file's name alone. A
        relative location, and a label of another source, is kept as it is."""
        prefix = _SETTINGS_LABEL if value.startswith(_SETTINGS_LABEL) else ""
        return prefix + self._path(value[len(prefix) :])

    def text(self, message: str) -> str:
        """``message`` with each absolute path in it made safe as ``label`` makes a location: the last line of
        defence for a path a finding's message quotes."""
        return _ABSOLUTE.sub(lambda match: self._path(match.group()), message)

    def _path(self, location: str) -> str:
        if not os.path.isabs(location):
            return location
        path = Path(os.path.normpath(location))
        if self.project is not None and path.is_relative_to(self.project):
            return path.relative_to(self.project).as_posix()
        if self.home is not None and path.is_relative_to(self.home):
            return "~/" + path.relative_to(self.home).as_posix()
        return path.name


def provider_names(inspection: Inspection) -> tuple[str, ...]:
    """The distinct provider names of ``inspection``, in its order: runnable, unselected, then refused."""
    return tuple(dict.fromkeys(each.name for each in inspection.providers))


def provider_checks(
    host: ProviderView, reserved: Collection[str], places: Places | None = None
) -> tuple[CheckSource, ...]:
    """The provider sources for the providers ``host`` reports now: the locations check, then each name's
    manifest check, then each name's environment check. ``reserved`` are the names of the CLI's core commands, which
    no provider is mounted under (FR-053), and ``places`` the folders a location is shown under (FR-065). Names that
    break the check id rule give none: the doctor service reports them on its own (``provider.names``)."""
    places = places or Places()
    names = provider_names(host.inspect())
    try:
        segments = provider_id_segments(names)
    except ValueError:
        return ()
    return (
        ProviderLocationsCheck(host, places),
        *(ProviderManifestCheck(name, segments[name], host, reserved, places) for name in names),
        *(ProviderEnvironmentCheck(name, segments[name], host, places) for name in names),
    )


def _changed_fields(failure: ProviderFailure, places: Places) -> tuple[CheckStatus, dict[str, object]]:
    """The status and fields of a check the input check refused: ``unknown`` with fixed text for a change that
    superseded what the check judged (``reload.is_pending``), else ``fail`` with fixed text; both with the refusal's
    code and its message, which names the file and the error the fix points at, with each absolute path in it made
    safe (FR-065)."""
    pending = is_pending(failure)
    return CheckStatus.unknown if pending else CheckStatus.fail, {
        "reason": _PENDING_REASON if pending else _CHANGED_REASON,
        "fix": _PENDING_FIX if pending else _CHANGED_FIX,
        "facts": [
            DoctorFact(name="code", value=failure.code),
            DoctorFact(name="message", value=places.text(failure.message)),
        ],
    }


def superseded_checks(
    checks: Sequence[DoctorCheck],
    ids: Collection[str],
    failure: ProviderFailure,
    places: Places | None = None,
) -> list[DoctorCheck]:
    """``checks`` with each check of ``ids``, the provider checks, that didn't fail or read unknown given the
    fields of ``failure``, the refusal the doctor's last input check gave once its checks ran: a change taken or
    queued after a check judged the snapshot leaves that check no pass (``_changed_fields``)."""
    status, fields = _changed_fields(failure, places or Places())
    return [
        DoctorCheck.model_validate(
            {"id": each.id, "title": each.title, "owner": each.owner, "required": each.required}
            | {"status": status, **fields}
        )
        if each.id in ids and each.status not in (CheckStatus.fail, CheckStatus.unknown)
        else each
        for each in checks
    ]


def _by_severity(findings: Sequence[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda finding: _RANK[finding.severity])


def _code_facts(findings: Sequence[Finding]) -> list[DoctorFact]:
    return [DoctorFact(name="code", value=finding.code) for finding in findings]


def _collision_message(name: str, used: Source, sources: Sequence[Source]) -> str:
    """The doctor's message of a name collision that ``used`` won: the provider's name and the kinds of its sources,
    never their locations (FR-065)."""
    kinds = ", ".join(_SOURCE_KINDS[each] for each in sorted(sources, key=list(Source).index))
    return (
        f"the provider name {name} is used by more than one source ({kinds}): "
        f"the {_SOURCE_KINDS[used]} one is used and the others are refused"
    )


def _manifest_facts(
    findings: Sequence[Finding], label: str, places: Places, collision: str | None = None
) -> list[DoctorFact]:
    """The facts of each finding of a manifest, in the findings' order: its ``code``, its ``message`` (the
    explanation), the manifest's safe ``location`` (its label made safe by ``places``, never a host path, FR-065)
    and its ``action``. A message that quotes the label quotes the safe one; a name collision's is ``collision``,
    the doctor's own; and any absolute path left in a message is made safe too. The check's one ``fix`` is the most
    severe finding's action, so a less severe finding's action stays here."""
    safe = places.label(label)
    facts: list[DoctorFact] = []
    for finding in findings:
        message = finding.message.replace(label, safe)
        if finding.code == NAME_COLLISION and collision is not None:
            message = collision
        facts += [
            DoctorFact(name="code", value=finding.code),
            DoctorFact(name="message", value=places.text(message)),
            DoctorFact(name="location", value=safe),
        ]
        if finding.action:
            facts.append(DoctorFact(name="action", value=finding.action))
    return facts


class _Provider:
    """What every check of one provider shares: its name, its id segment and the inspection to read."""

    id: str
    title: str
    owner = OWNER
    required = True
    probe: Probe | None = None

    def __init__(self, name: str, segment: str, host: ProviderView, places: Places | None = None) -> None:
        self._name = name
        self._host = host
        self._segment = segment
        self._places = places or Places()

    def _entries(self) -> list[ProviderInspection]:
        return [each for each in self._host.inspect().providers if each.name == self._name]

    def _changed(self) -> DoctorCheck | None:
        """The failed check when the host's input check refuses the session's discovery, else None."""
        failure = self._host.check_inputs()
        if failure is None:
            return None
        status, fields = _changed_fields(failure, self._places)
        return self._check(status, **fields)

    def _check(self, status: CheckStatus, **fields: object) -> DoctorCheck:
        identity = {"id": self.id, "title": self.title, "owner": self.owner, "required": self.required}
        return DoctorCheck.model_validate({**identity, "status": status, **fields})

    def _unlisted(self) -> DoctorCheck:
        return self._check(
            CheckStatus.unknown,
            reason="The provider isn't among the manifests the host discovered.",
            fix=_AGAIN_FIX,
        )


class ProviderManifestCheck(_Provider):
    """``provider.manifest.<name>``: the manifest of one provider, validated by discovery, never started."""

    def __init__(  # noqa: PLR0913 - the provider, its host, and what its facts are judged and shown by
        self,
        name: str,
        segment: str,
        host: ProviderView,
        reserved: Collection[str],
        places: Places | None = None,
    ) -> None:
        super().__init__(name, segment, host, places)
        self._reserved = frozenset(reserved)
        self.id = f"provider.manifest.{segment}"
        self.title = f"{name} manifest"

    def run(self) -> Sequence[DoctorCheck]:
        if (changed := self._changed()) is not None:
            return [changed]
        entries = self._entries()
        if not entries:
            return [self._unlisted()]
        runnable = next((each for each in entries if each.authorization == "runnable"), None)
        if runnable is not None:
            return [self._runnable(runnable, [each.source for each in entries])]
        unselected = next((each for each in entries if each.authorization == "unselected"), None)
        if unselected is not None:
            return [self._unselected(unselected)]
        return [self._refused(entries)]

    def _runnable(self, entry: ProviderInspection, sources: Sequence[Source]) -> DoctorCheck:
        findings = [each for each in entry.findings if each.severity is not Severity.info]
        if entry.cli and self._name in self._reserved:
            findings.append(_reserved_finding(self._name))
        findings = _by_severity(findings)
        collision = _collision_message(self._name, entry.source, sources)
        facts = [
            DoctorFact(name="version", value=entry.version),
            DoctorFact(name="source", value=entry.source.value),
            *_declared_facts(entry),
            *_manifest_facts(findings, entry.label, self._places, collision),
        ]
        if not findings:
            return self._check(CheckStatus.pass_, facts=facts)
        status = CheckStatus.fail if findings[0].severity is Severity.error else CheckStatus.warn
        return self._check(status, fix=findings[0].action or _MANIFEST_FIX, facts=facts)

    def _unselected(self, entry: ProviderInspection) -> DoctorCheck:
        return self._check(
            CheckStatus.skip,
            reason="providers.select doesn't name the provider, so it stays inert.",
            fix=select_fix(self._name),
            facts=_declared_facts(entry),
        )

    def _refused(self, entries: list[ProviderInspection]) -> DoctorCheck:
        findings = _by_severity([each for each in entries[0].findings if each.code == NAME_COLLISION])
        fix = findings[0].action if findings and findings[0].action else _MANIFEST_FIX
        return self._check(
            CheckStatus.fail,
            reason="A name collision refused the manifest, so the provider isn't used.",
            fix=fix,
            facts=_code_facts(findings) or None,
        )


class ProviderLocationsCheck:
    """``provider.manifests``: what the per-name checks can't show, because it has no provider name: an invalid
    manifest, an entry point or location outside its root, a selected name that no provider has, and each manifest
    location the loader didn't authorize. An invalid manifest or one outside its root fails; the others warn."""

    id = MANIFESTS_CHECK_ID
    title = "Provider manifests"
    owner = OWNER
    required = True
    probe: Probe | None = None

    def __init__(self, host: ProviderView, places: Places | None = None) -> None:
        self._host = host
        self._places = places or Places()

    def run(self) -> Sequence[DoctorCheck]:
        identity = {"id": self.id, "title": self.title, "owner": self.owner, "required": self.required}
        if (failure := self._host.check_inputs()) is not None:
            status, fields = _changed_fields(failure, self._places)
            return [DoctorCheck.model_validate({**identity, "status": status, **fields})]
        inspection = self._host.inspect()
        findings = _by_severity([each for each in inspection.findings if each.code in _LOCATION_CODES])
        facts = [fact for finding in findings for fact in _finding_facts(finding, self._places)]
        facts += [
            DoctorFact(name=name, value=value)
            for item in inspection.unauthorized
            for name, value in (
                ("location", self._places.label(item.location.location)),
                ("reason", item.location.reason.value),
            )
        ]
        if not findings and not inspection.unauthorized:
            return [DoctorCheck(**identity, status=CheckStatus.pass_)]
        failed = any(each.severity is Severity.error for each in findings)
        fix = findings[0].action if findings and findings[0].action else None
        if fix is None and inspection.unauthorized:
            fix = inspection.unauthorized[0].fix
        return [
            DoctorCheck(
                **identity,
                status=CheckStatus.fail if failed else CheckStatus.warn,
                fix=fix or _LOCATION_FIX,
                facts=facts,
            )
        ]


def _reserved_finding(name: str) -> Finding:
    return Finding.model_validate(
        {
            "code": NAME_RESERVED,
            "severity": "warning",
            "message": f"the provider name {name} is a core command of benchhand, so its cli entries aren't mounted",
            "subject": name,
            "action": f"rename the provider {name} in its manifest; `benchhand {name}` stays the core command",
        }
    )


def _finding_facts(finding: Finding, places: Places) -> list[DoctorFact]:
    facts = [DoctorFact(name="code", value=finding.code)]
    if finding.subject:
        facts.append(DoctorFact(name="subject", value=places.label(finding.subject)))
    return facts


class ProviderEnvironmentCheck(_Provider):
    """``provider.environment.<name>``: one provider's environment state, read and never changed. A failure here
    names the provider's environment, the fix benchhand gave its build's failure, and ``benchhand doctor --warm``,
    which rebuilds it, a different action from uv's (FR-036)."""

    def __init__(self, name: str, segment: str, host: ProviderView, places: Places | None = None) -> None:
        super().__init__(name, segment, host, places)
        self.id = f"provider.environment.{segment}"
        self.title = f"{name} environment"

    def run(self) -> Sequence[DoctorCheck]:
        if (changed := self._changed()) is not None:
            return [changed]
        entries = self._entries()
        entry = next((each for each in entries if each.authorization == "runnable"), None)
        if entry is None:
            return [self._inert(entries)]
        if not entry.builds_environment:
            reason = f"A {entry.environment_kind} provider has no environment to build."
            return [self._check(CheckStatus.skip, reason=reason)]
        return [self._state(entry)]

    def _inert(self, entries: list[ProviderInspection]) -> DoctorCheck:
        if not entries:
            return self._unlisted()
        why = (
            "providers.select doesn't name it"
            if entries[0].authorization == "unselected"
            else "a name collision refused it"
        )
        return self._check(
            CheckStatus.skip, reason=f"The provider isn't used ({why}), so nothing builds its environment."
        )

    def _finished(self, facts: list[DoctorFact], warm: WarmState, reason: str | None = None) -> DoctorCheck:
        """A built environment passes only while its lock still holds the bytes its key came from: the cached state
        stays ``ready`` after the lock is removed or edited, though a build of it is refused."""
        failure = self._host.check_locks((self._name,))
        if failure is None:
            return self._check(CheckStatus.pass_, reason=reason, facts=facts, warm=warm)
        return self._check(
            CheckStatus.fail,
            reason=_LOCK_REASON,
            fix=_LOCK_FIX,
            facts=[*facts, DoctorFact(name="code", value=failure.code)],
            warm=warm,
        )

    def _state(self, entry: ProviderInspection) -> DoctorCheck:
        state = entry.environment
        facts = [
            DoctorFact(name="warm_up", value=state.warm_up),
            DoctorFact(name="availability", value=state.availability),
        ]
        warm = WarmState(state=WarmUpValue(state.warm_up), progress=state.progress or None)
        if state.availability in _FINISHED:
            return self._finished(facts, warm)
        if state.warm_up == "running":
            return self._check(
                CheckStatus.unknown,
                reason="The environment is being built.",
                fix="Run benchhand doctor again once the build has ended.",
                facts=facts,
                warm=warm,
            )
        if state.failure is not None:
            facts.append(DoctorFact(name="code", value=state.failure.code))
            return self._check(
                CheckStatus.fail,
                reason="The last build of the environment failed.",
                fix=_failed_doctor_fix(self._name, state.failure, gap=entry.warm_gap is not None),
                facts=facts,
                warm=warm,
            )
        if state.warm_up == "missing":
            if entry.warm_gap is None:
                return self._recorded(facts, warm)
            return self._check(
                CheckStatus.unknown,
                reason=_GAP_REASON,
                fix=_build_fix(self._name, gap=True),
                facts=facts,
                warm=warm,
            )
        return self._check(
            CheckStatus.fail,
            reason=_GAP_REASON
            if entry.warm_gap is not None
            else "The warm-up ended and left no finished environment.",
            fix=_build_fix(self._name, gap=entry.warm_gap is not None),
            facts=facts,
            warm=warm,
        )

    @property
    def _warm_fix(self) -> str:
        return _WARM_FIX.format(name=self._name)

    def _recorded(self, facts: list[DoctorFact], warm: WarmState) -> DoctorCheck:
        """The check of an environment no warm-up of this process has looked at: what the environment store records
        of it, read only (``ProviderHost.recorded``). A record never reads ``ready``: it says when the environment
        was built, and a locked provider's record still passes only while its lock holds its bytes."""
        found = self._host.recorded(self._name)
        facts = [*facts, DoctorFact(name="recorded", value=found.state)]
        if found.state == "unreadable":
            why = found.reason or "unknown reason"
            reason = _UNREADABLE_REASON.format(why=why)
            return self._check(CheckStatus.unknown, reason=reason, fix=self._warm_fix, facts=facts, warm=warm)
        if found.state == "broken":
            reason = _BROKEN_REASON.format(why=found.reason or "unknown reason")
            return self._check(CheckStatus.fail, reason=reason, fix=self._warm_fix, facts=facts, warm=warm)
        if found.state == "absent" or found.at is None:
            return self._check(
                CheckStatus.fail, reason=_NOT_BUILT_REASON, fix=self._warm_fix, facts=facts, warm=warm
            )
        facts.append(DoctorFact(name="built_at", value=found.at))
        if found.state == "changed":
            reason = _CHANGED_INPUTS_REASON.format(at=found.at)
            return self._check(CheckStatus.warn, reason=reason, fix=self._warm_fix, facts=facts, warm=warm)
        template = _BUILT_REASON if found.locked else _BUILT_UNLOCKED_REASON
        return self._finished(facts, warm, template.format(at=found.at))


def _declared_facts(entry: ProviderInspection) -> list[DoctorFact]:
    """What the manifest declares, shown whether or not the provider is selected (FR-045)."""
    return [
        DoctorFact(name="kinds", value=", ".join(entry.kinds)),
        DoctorFact(name="hooks", value=", ".join(entry.hooks) or "none"),
        DoctorFact(name="needs", value=_needs_of(entry)),
    ]


def _needs_of(entry: ProviderInspection) -> str:
    """The external needs the manifest declares, by name, or ``none``."""
    needs = [name for name in ("freecad", "chromium", "network") if getattr(entry.needs, name)]
    return ", ".join(needs) or "none"


def _build_fix(name: str, *, gap: bool = False) -> str:
    """The doctor's fix of an environment that isn't built: ``benchhand doctor --warm``, which resolves its key,
    reuses a finished environment of that key and builds one when none matches. A ``gap`` provider, a FreeCAD one
    the warm-up builds nothing for, is built when it starts, so the fix is a call that starts it."""
    if gap:
        return _GAP_FIX.format(name=name)
    return _WARM_FIX.format(name=name)


def _failed_doctor_fix(name: str, failure: ProviderFailure, *, gap: bool = False) -> str:
    """The doctor's fix of a failed build: the fix benchhand gave the failure when it has one, such as the missing
    wheelhouse of a release's kernel lock (bhn-ph5oq, F3), then the doctor's warm-up, or for a ``gap`` provider, a
    call that starts it. The failure's message isn't shown: a check's reason holds fixed text, never a host path or
    a build tool's output."""
    rebuild = (
        f"then use {name} in a call, which builds its environment as it starts, and run benchhand doctor again."
        if gap
        else f"then run benchhand doctor --warm to build the environment of {name} again."
    )
    own = failure.fix
    if own:
        return f"{own.rstrip('.')}, {rebuild}"
    return f"Read the finding of the failed build of {name}, correct what it names, {rebuild}"


def _failed_fix(name: str, failure: ProviderFailure | None = None) -> str:
    """The setup step's fix of a failed build: the fix benchhand gave the failure when it has one, as the doctor's
    fix gives it (``_failed_doctor_fix``), else the finding to read."""
    if failure is not None and (own := failure.fix):
        return f"{own.rstrip('.')}, then run benchhand setup again."
    return f"Read the finding of the failed build of {name}, correct what it names, then run benchhand setup again."


# --- setup ---------------------------------------------------------------------------------------------------


def _setup_fix(failure: ProviderFailure) -> str:
    """The fix of a setup step the input check refused: run setup again once a pending change applies, else fix the
    file the finding names."""
    return _PENDING_SETUP_FIX if is_pending(failure) else _RESTART_FIX


def warm_provider(
    discover: Callable[[], Discovery],
    start: Callable[[Discovery], WarmStart],
    check: Callable[[], ProviderFailure | None],
) -> WarmOf:
    """The warm-up of the one runnable provider ``name``, through ``start`` (``ProviderHost.warm`` over the inputs
    the call opened, or a warmer's own ``start``): a discovery narrowed to it, so no
    other provider's environment is built. A warm-up that already runs is reused, as the warmer says; once it has
    ended without covering ``name``, the provider's own warm-up starts, all within the seconds given, and only if
    ``check``, the host's input check, still passes: an edit made while the other warm-up ran starts no build. True
    once a warm-up that covers ``name`` has ended in time, False when none did or the check refused the retry."""

    def warm(name: str, wait_s: float) -> bool:
        due = time.monotonic() + wait_s
        while True:
            discovery = discover()
            only = tuple(each for each in discovery.providers if each.name == name)
            started = start(replace(discovery, providers=only))
            if not started.ended.wait(max(0.0, due - time.monotonic())):
                return False
            if not started.reused or name in started.providers:
                return True
            if time.monotonic() >= due or check() is not None:
                return False

    return warm


class ProviderEnvironmentSource:
    """The provider-environment setup step (FR-035; spec 010, FR-036): one automatic step for each runnable
    provider whose environment the warm-up builds and has none finished. A provider with a ``warm_gap``, a
    ``freecad`` one whose environment is built when it starts, plans none: a warm-up can't build it, so its step could
    only fail.
    ``warm`` runs the host's warm-up for the one provider the step is for (``warm_provider``), which builds its
    environment within the build's own limits, and waits for its end; the step then reads the provider's state and
    reports it: done, or failed with a fix that names the provider. A step that is skipped never starts a warm-up,
    so a declined FreeCAD builds nothing of a ``freecad`` provider's. ``cache`` is the environment cache root,
    which the plan names as the step's destination. A provider whose warm-up already runs plans no step.

    The plan raises, and a step fails without starting a warm-up, when the host's input check refuses the session's
    discovery; a step that ran fails the same way when the check refuses it after the wait for the warm-up, whether
    the warm-up ended or not, rather than report an environment the settings no longer name or a generic build
    failure. The plan and each step read one snapshot, taken inside one admission of the host
    (``ProviderHost.evidence``); a step's warm-up is nested in it, so the host adopts no launch change until the step
    has reported. A change taken or queued meanwhile refuses the plan, and fails the step, as a pending change
    (``reload.change_pending``), so a step is never reported done, or left out of the plan, for the launch the change
    replaces (bead bhn-6esof). A finished environment counts, in the plan and after a step's warm-up, only while
    the provider's lock still holds the bytes its manifest's sha256 names (``check_locks``), which the build and any cached marker's key
    came from: a lock edited or removed meanwhile fails the step with the lock's finding and plans the build again
    (PR #1572 review, ADR-0026)."""

    name = "provider.environments"

    def __init__(
        self,
        host: EvidenceHost,
        warm: WarmOf,
        cache: Path,
        *,
        wait_s: float = WAIT_SECONDS,
    ) -> None:
        self._host = host
        self._warm = warm
        self._cache = cache
        self._wait_s = wait_s

    def plan(self, context: SetupContext) -> Sequence[SetupStep]:
        return [step for step, _launch in self.plan_bound(context)]

    def plan_bound(self, context: SetupContext) -> Sequence[tuple[SetupStep, str | None]]:
        """The plan, each step bound to the launch digest of its provider in the snapshot it was planned on, which
        the plan digest binds, so consent covers that launch and no other (``setup.BoundSource``)."""
        with self._host.evidence() as view:
            if (failure := view.check_inputs()) is not None:
                raise failure
            steps = self._planned(view, context)
            if (failure := view.check_inputs()) is not None:  # a change taken or queued as the plan was made
                raise failure
        return steps

    def _planned(self, view: ProviderEvidence, context: SetupContext) -> list[tuple[SetupStep, str | None]]:
        inspection = view.inspect()
        segments = provider_id_segments(provider_names(inspection))
        steps = []
        for entry in inspection.providers:
            state = entry.environment
            if (
                entry.authorization != "runnable"
                or not entry.builds_environment
                or entry.warm_gap is not None
            ):
                continue
            if state.warm_up == "running":
                continue
            if state.availability in _FINISHED and view.check_locks((entry.name,)) is None:
                continue  # a finished environment counts only while its lock holds the bytes it was built from
            steps.append((self._step(entry, segments[entry.name], context), view.launch(entry.name)))
        return steps

    def _step(self, entry: ProviderInspection, segment: str, context: SetupContext) -> SetupStep:
        return SetupStep.model_validate(
            {
                "id": f"{ENVIRONMENT_STEP_PREFIX}{segment}",
                "title": f"Build the environment of {entry.name}",
                "reason": f"The {entry.name} provider has no finished environment.",
                "destination": context.display(environments_folder(self._cache)),
                "kind": "automatic",
                "needs_freecad": entry.environment_kind == "freecad",
                "state": "planned",
            }
        )

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        """A step run with no plan's binding: refused, as no launch was consented to (``run_bound``)."""
        return self.run_bound(step, context, None)

    def run_bound(self, step: SetupStep, context: SetupContext, bound: str | None) -> StepOutcome:
        """Run ``step``, planned for the provider launch ``bound``: refused with ``reload.change_pending``, warming
        nothing, when the step's provider starts from another launch in the snapshot the step is admitted with, as a
        valid change adopted since the plan replaced the launch the user consented to (PR #1804 review r1)."""
        # the step's warm-up is nested in the admission, so no launch change lands until the step has reported
        with self._host.evidence() as view:
            return self._ran(step, context, (view, bound))

    def _ran(
        self, step: SetupStep, context: SetupContext, admitted: tuple[ProviderEvidence, str | None]
    ) -> StepOutcome:
        view, bound = admitted
        if (failure := view.check_inputs()) is not None:
            return StepFailed(failure.code, _setup_fix(failure))
        name = self._runnable(step, view)
        if name is None:
            return StepFailed(_ENVIRONMENT_FAILED, _REPLAN_FIX)
        if bound is None or view.launch(name) != bound:  # the launch the plan was consented to was replaced
            return StepFailed(change_pending((name,)).code, _REPLAN_FIX)
        if (failure := view.check_locks((name,))) is not None:
            return StepFailed(failure.code, _LOCK_SETUP_FIX)
        warmed = self._warm(name, self._wait_s)
        if (failure := view.check_inputs()) is not None:
            return StepFailed(failure.code, _setup_fix(failure))
        if (failure := view.check_locks((name,))) is not None:
            return StepFailed(failure.code, _LOCK_SETUP_FIX)  # the build's bytes are no longer the lock's
        if not warmed:
            return StepFailed(_ENVIRONMENT_FAILED, _failed_fix(name))
        return self._outcome(name, context, view)

    def _runnable(self, step: SetupStep, view: ProviderView) -> str | None:
        """The runnable provider of ``view`` that builds an environment whose step ``step`` is, or None."""
        inspection = view.inspect()
        segments = provider_id_segments(provider_names(inspection))
        return next(
            (
                each.name
                for each in inspection.providers
                if each.authorization == "runnable"
                and each.builds_environment
                and f"{ENVIRONMENT_STEP_PREFIX}{segments[each.name]}" == step.id
            ),
            None,
        )

    def _outcome(self, name: str, context: SetupContext, view: ProviderView) -> StepOutcome:
        entry = next(
            (
                each
                for each in view.inspect().providers
                if each.name == name and each.authorization == "runnable"
            ),
            None,
        )
        if entry is None:
            return StepFailed(_ENVIRONMENT_FAILED, _REPLAN_FIX)
        state = entry.environment
        if state.availability in _FINISHED:
            built = () if state.key is None else (environments_folder(self._cache) / state.key.digest,)
            return StepDone(tuple(context.display(path) for path in built))
        code = state.failure.code if state.failure is not None else _ENVIRONMENT_FAILED
        return StepFailed(code, _failed_fix(name, state.failure))
