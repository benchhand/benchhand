# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The setup step source of the managed FreeCAD download (spec 009, FR-033 to FR-035, FR-068; ledger 009-M11; spec
015's download step, ``benchhand_core.freecad.install``).

:class:`FreecadDownloadSource` plans the one ``freecad.download`` step when no supported FreeCAD is there, and runs
it through spec 015's ``install_offered``. That step owns the download and its rules (FR-068): the SHA-256 from the
shipped list is checked before anything is unpacked, extraction stays inside a private staging folder under the
fixed caps, a transfer ends at the fixed deadline and byte cap, the result is published with one atomic rename, and
a failed or interrupted run removes its staging and leaves a working install as it was. This module adds none of
that. It plans, asks the step for the one offer of the shipped list for this machine (FR-034), and tells the planner
how the step ended, so a failed or refused download skips only the steps that need FreeCAD (FR-035).

A FreeCAD that is there and supported plans nothing. One that is deprecated, unlisted or can't be started plans the
download, since doctor names ``benchhand setup`` for it. Where nothing can be downloaded, because the list offers no
version for this machine or ``FREECADCMD`` names a FreeCAD that isn't supported, the step is manual: it says what to
do, as doctor's FreeCAD check does, and what needs FreeCAD stays unavailable.

The step is credited only for a FreeCAD that starts. Spec 015's step runs the recorded ``freecadcmd`` once with
``--version`` under the doctor's probe budget, by the lookup's own version read, and requires the offered version:
on a fresh install before it is published, so a tree that can't start is never published, and on an install already
there, so a broken one is reported failed, as ``freecad.install_conflict``, and never replaced.

A run that was killed after its rename, before it removed its staging folder, leaves the downloaded archive there.
Where a supported FreeCAD is there and such a folder is left, which no installer holds, the plan has a
``freecad.staging`` step that removes it once the user agrees; a run of the download removes them itself.

:func:`shipped_versions` reads the shipped list once per plan, as bytes, reports them to the call's stamp under the
``package`` root, and keeps the parsed list on the plan's context, so every source of the plan judges the same bytes
the stamp names (FR-058): this source and spec 28's solver source, whose bundle pin is in it. The list holds each
download's URL and SHA-256, so it is the download manifest too. The same parsed list is the one the run installs from.

The planner calls ``run`` only on an apply that the user consented to, with the FreeCAD download agreed, and
never fetches a byte before. A step's finding keeps spec 015's code and fix, never its message, which names a host
path (``env/setup``)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from importlib.resources import files

from benchhand_contracts.models.env.setup_schema import SetupStep

from benchhand_core.env.freecad_check import FREECAD_PROBE, NO_DOWNLOAD_FIX
from benchhand_core.env.probe import DEFAULT_PROBE_LIMITS
from benchhand_core.env.setup import (
    FREECAD_DOWNLOAD_STEP,
    FREECAD_MANUAL_STEP,
    SetupContext,
    StepDone,
    StepFailed,
    StepOutcome,
    StepSkipped,
)
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.install import (
    DOWNLOAD_DIGEST_MISMATCH,
    STAGING_LEFT,
    AlreadyInstalled,
    Failed,
    Installed,
    Transport,
    Unconfirmed,
    abandoned_staging,
    install_offered,
    remove_abandoned_staging,
)
from benchhand_core.freecad.lookup import FREECADCMD_VARIABLE, Absent, Selected, lookup
from benchhand_core.freecad.versions import FILE_NAME, VersionList, read_versions

__all__ = ["FREECAD_STAGING_STEP", "FREECAD_VERSIONS_PATH", "FreecadDownloadSource", "shipped_versions"]

FREECAD_VERSIONS_PATH = f"freecad/{FILE_NAME}"
"""The shipped list, relative to the ``package`` root (the ``benchhand_core`` folder)."""
FREECAD_STAGING_STEP = "freecad.staging"
"""The step that removes the staging folders a killed download left beside a working FreeCAD."""

_KEY = "freecad.download.planned"
_LIST_KEY = "freecad.versions.read"
_STAGING_KEY = "freecad.staging.planned"
_STAGING_FIX = "Remove the staging folder yourself; no install depends on it."
_FIX = "Check the network and the managed FreeCAD folder, then run benchhand setup again."
_ABSENT = "No supported FreeCAD was found, and drawings, assemblies and FEA need one."
_UNSUPPORTED = (
    "The FreeCAD that was found isn't a supported version, and drawings, assemblies and FEA need one."
)
_NOT_OFFERED = (
    "No supported FreeCAD was found, and the supported list offers none to download for this machine. "
    + NO_DOWNLOAD_FIX
)
_OVERRIDDEN = (
    "FREECADCMD names a FreeCAD that isn't a supported version, and setup never replaces it. Point FREECADCMD at a "
    "supported FreeCAD, or unset it so that setup can download one, then run benchhand setup again."
)


@dataclass(frozen=True)
class _Planned:
    """What one plan of this source was made from, kept on its context for the run: the host and the list."""

    host: Host
    listed: VersionList


class FreecadDownloadSource:
    """The ``freecad.download`` step. ``host`` is the machine, ``Host.current()`` when None; ``versions`` is the
    shipped list unless a test gives one; ``transport`` opens the download, spec 010's bounded HTTPS stream unless a
    test gives a local one."""

    name = FREECAD_DOWNLOAD_STEP

    def __init__(
        self,
        host: Host | None = None,
        *,
        versions: VersionList | None = None,
        transport: Transport | None = None,
    ) -> None:
        self._host = host
        self._versions = versions
        self._transport = transport

    def plan(self, context: SetupContext) -> Sequence[SetupStep]:
        host = Host.current() if self._host is None else self._host
        listed = self._versions if self._versions is not None else shipped_versions(context)
        if listed.versions is None:
            raise ValueError(
                listed.findings[0].code
            )  # A broken list can't tell what is missing: fail closed.
        context.state[_KEY] = _Planned(host, listed)
        why = _why_missing(host, listed)
        if why is None:
            return _staging(host, context)
        if host.environ.get(FREECADCMD_VARIABLE):
            return [_manual(_OVERRIDDEN)]
        found = host.platform and listed.offer(host.platform)
        if not found:
            return [_manual(_NOT_OFFERED)]
        entry, download = found
        return [
            SetupStep.model_validate(
                {
                    "id": FREECAD_DOWNLOAD_STEP,
                    "title": f"Download FreeCAD {entry.version}",
                    "reason": why,
                    "downloads": [
                        {"name": f"FreeCAD {entry.version}", "url": download.url, "sha256": download.sha256}
                    ],
                    "destination": context.display(host.managed_root / entry.version),
                    "kind": "automatic",
                    "needs_freecad": False,
                    "state": "planned",
                }
            )
        ]

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        planned = context.state.get(_KEY)
        if not isinstance(planned, _Planned) or step.id not in (FREECAD_DOWNLOAD_STEP, FREECAD_STAGING_STEP):
            raise ValueError(step.id)
        if step.id == FREECAD_STAGING_STEP:
            return _clear_staging(planned, context)
        result = install_offered(
            planned.host,
            consent=True,
            versions=planned.listed,
            transport=self._transport,
            probe=FREECAD_PROBE.limits_within(DEFAULT_PROBE_LIMITS),
        )
        match result:
            case Installed(folder=folder) | AlreadyInstalled(folder=folder):
                return StepDone((context.display(folder),))
            case Unconfirmed(finding=finding) | Failed(finding=finding):
                return StepFailed(
                    finding.code,
                    finding.action or _FIX,
                    refused_sha256=finding.code == DOWNLOAD_DIGEST_MISMATCH,
                )
        raise TypeError(type(result).__name__)


def _clear_staging(planned: _Planned, context: SetupContext) -> StepOutcome:
    """Remove the staging folders the plan named. One that another installer has locked since stays, so the step is
    skipped naming it and the lock, never done; the next setup plans it again. Done is only when every one is gone."""
    targets = context.state.get(_STAGING_KEY)
    removal = remove_abandoned_staging(planned.host, targets if isinstance(targets, tuple) else ())
    if removal.notes:
        return StepFailed(STAGING_LEFT, _STAGING_FIX)
    if removal.busy:
        named = ", ".join(
            f"{context.display(folder)} (version lock .{folder.name.split('-')[1]}.lock)"
            for folder in removal.busy
        )
        return StepSkipped(
            f"Another FreeCAD install holds the version lock, so the staging folder was left: {named}. "
            "Run benchhand setup again when it has finished."
        )
    return StepDone()


def shipped_versions(context: SetupContext) -> VersionList:
    """The shipped supported list of the plan on ``context``: the file read once, as bytes, reported to the call's
    stamp under the ``package`` root, parsed, and kept on the context, so each source of the plan judges the bytes
    the stamp names, even when the file changes while the plan is made (FR-058)."""
    kept = context.state.get(_LIST_KEY)
    if isinstance(kept, VersionList):
        return kept
    raw = (files("benchhand_core.freecad") / FILE_NAME).read_bytes()
    if context.package_read is not None:
        context.package_read(FREECAD_VERSIONS_PATH, raw)
    listed = read_versions(raw)
    context.state[_LIST_KEY] = listed
    return listed


def _staging(host: Host, context: SetupContext) -> list[SetupStep]:
    """The ``freecad.staging`` step when a killed download left staging folders that no installer holds."""
    left = abandoned_staging(host)
    if not left:
        return []
    context.state[_STAGING_KEY] = tuple(left)
    named = ", ".join(context.display(folder) for folder in left)
    return [
        SetupStep.model_validate(
            {
                "id": FREECAD_STAGING_STEP,
                "title": "Remove what an interrupted FreeCAD download left",
                "reason": f"A FreeCAD download that was stopped left its staging folder, with the archive: {named}.",
                "destination": context.display(host.managed_root),
                "kind": "automatic",
                "needs_freecad": False,
                "state": "planned",
            }
        )
    ]


def _why_missing(host: Host, listed: VersionList) -> str | None:
    """Why the machine needs a download, or None when a supported FreeCAD is there."""
    found = lookup(host, versions=listed, probe=FREECAD_PROBE.limits_within(DEFAULT_PROBE_LIMITS))
    if isinstance(found, Selected) and found.status.value == "supported":
        return None
    return _ABSENT if isinstance(found, Absent) else _UNSUPPORTED


def _manual(reason: str) -> SetupStep:
    return SetupStep.model_validate(
        {
            "id": FREECAD_MANUAL_STEP,
            "title": "Install a supported FreeCAD yourself",
            "reason": reason,
            "kind": "manual",
            "needs_freecad": False,
            "state": "planned",
        }
    )
