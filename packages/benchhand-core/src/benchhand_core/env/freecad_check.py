# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The doctor's FreeCAD check: spec 28's lookup, reported (spec 009, FR-028, FR-029, FR-035; ledger 009-Q4, 009-M11).

``FreeCADCheck`` reports the FreeCAD that ``benchhand_core.freecad.lookup`` selects. It is not required, so its status
never changes the report's (FR-022). Its cases are exclusive and tried in this order:

1. The lookup raises, or the shipped supported list is refused: the service's ``unknown`` (FR-030), or the check's own
   with the list's fix.
2. No FreeCAD at any place the lookup searches, including after a declined or failed download: ``warn`` with the fix
   ``benchhand setup``, saying that drawings, assemblies and FEA stay unavailable (FR-035). Where the list offers no
   download for this machine, such as an Intel Mac, the fix is setup's manual step instead: install a supported
   FreeCAD or set ``FREECADCMD``, then run ``benchhand setup``. Distinct from the unbuilt lookup of case 1.
3. A FreeCAD whose ``--version`` read passed the probe's time limit (a fixed 5 seconds) or its output cap (64 KiB):
   ``unknown`` with the code ``doctor.freecad.probe_timeout`` or ``doctor.freecad.probe_output`` (FR-066). It is
   not the ``fail`` of a FreeCAD that printed no version, and under ``--allow-unsupported`` it sets
   ``results_unknown`` like any unlisted FreeCAD.
4. A FreeCAD that is present and refused, a ``removed`` version or an unlisted one: ``fail`` with the supported
   versions and the managed download in the fix, never ``warn``.
5. An unlisted version that ``--allow-unsupported`` selected: ``unknown``, and ``results_unknown`` true (FR-029).
6. A ``deprecated`` version: ``warn``.
7. A supported version: ``pass``.

Facts, from the check's own list: ``version``, ``location`` (a path under the home folder shown as ``~``) and
``supported``. The lookup reads one version with ``<freecad> --version`` under the doctor's probe budget (a fixed
5 seconds and 64 KiB, lowered to the limits the probe declares here); it starts no provider and uses no network. The
lookup module is imported when the check runs, because it imports ``benchhand_core.env.probe``, so importing it here
would be circular.

With a ``report``, the shipped supported list is read once, judged from those bytes, and reported to spec 011 under
the named root ``package``, so the call's provenance stamp lists it (FR-058, M2)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING

from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck, DoctorFact

from benchhand_core.freecad import findings
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.versions import FILE_NAME, FIX, VersionList, read_versions
from benchhand_core.middleware.containment import NamedRoot

from .probe import DEFAULT_PROBE_LIMITS, Probe, ProbeLimits, ProbeOutcome
from .setup import WITHOUT_FREECAD

if TYPE_CHECKING:
    from benchhand_core.freecad.lookup import LookupResult, Refused, Selected
    from benchhand_core.middleware.step import ToolReport

__all__ = ["FREECAD_PROBE", "FREECAD_VERSIONS_PATH", "NO_DOWNLOAD_FIX", "FreeCADCheck"]

FREECAD_PROBE = Probe(program="freecadcmd", args=("--version",))
"""The one local probe of the check, run by the lookup on the FreeCAD it finds: it writes nothing and uses no network."""
FREECAD_VERSIONS_PATH = f"freecad/{FILE_NAME}"
"""The supported list, relative to the ``package`` root (the ``benchhand_core`` folder)."""

type FindFreeCAD = Callable[..., LookupResult]
"""Spec 28's ``lookup``, or a test's stand-in: called as ``find(host, versions=..., allow_unsupported=...,
probe=...)``, where ``probe`` is the version read's limits."""

_SETUP_FIX = "Run benchhand setup to download a supported FreeCAD."
NO_DOWNLOAD_FIX = (
    "Install a supported FreeCAD yourself, or set FREECADCMD to one, then run benchhand setup again."
)
"""What to do where the supported list offers no download for this machine: setup's manual step says it too."""
_UNAVAILABLE = ", ".join(WITHOUT_FREECAD[:-1]) + " and " + WITHOUT_FREECAD[-1]
_LIST_REASON = "The supported FreeCAD list can't be read."
_LIMIT_FIX = "Check that freecadcmd --version ends on its own, then run benchhand doctor again."
_TIMEOUT_CODE = "doctor.freecad.probe_timeout"
_OUTPUT_CODE = "doctor.freecad.probe_output"
_LIMIT_REASONS = {
    ProbeOutcome.timeout: "FreeCAD's --version didn't end within the probe's time limit.",
    ProbeOutcome.output: "FreeCAD's --version wrote more than the probe's output cap.",
}


class FreeCADCheck:
    """``freecad`` (not required; owner ``freecad-runtime``). ``host`` is the machine, ``Host.current()`` when None;
    ``versions`` is the shipped list unless a test gives one; ``allow_unsupported`` is the development flag of FR-029;
    ``find`` is spec 28's lookup unless a test gives a stand-in; ``report`` is the call's ``ToolReport``.
    ``results_unknown`` is true after a run that accepted an unlisted FreeCAD (the service reads it)."""

    id = "freecad"
    title = "FreeCAD"
    owner = "freecad-runtime"
    required = False
    probe: Probe = FREECAD_PROBE

    def __init__(
        self,
        host: Host | None = None,
        *,
        allow_unsupported: bool = False,
        versions: VersionList | None = None,
        find: FindFreeCAD | None = None,
        report: ToolReport | None = None,
    ) -> None:
        self._host = host
        self._allow_unsupported = allow_unsupported
        self._versions = versions
        self._find = find
        self._report = report
        self.results_unknown = False

    def run(self) -> Sequence[DoctorCheck]:
        self.results_unknown = False
        host = Host.current() if self._host is None else self._host
        listed = self._listed()
        if listed.versions is None:
            return [self._check(CheckStatus.unknown, reason=_LIST_REASON, fix=FIX)]
        find = self._find if self._find is not None else _spec28_lookup()
        result = find(
            host,
            versions=listed,
            allow_unsupported=self._allow_unsupported,
            probe=self.probe_limits(),
        )
        offered = host.platform is not None and listed.offer(host.platform) is not None
        return [self._judged(result, host, listed.supported(), offered=offered)]

    def probe_limits(self) -> ProbeLimits:
        """The limits of the version read: the doctor's fixed budget, lowered to the ones the probe declares."""
        return self.probe.limits_within(DEFAULT_PROBE_LIMITS)

    def _listed(self) -> VersionList:
        if self._versions is not None:
            return self._versions
        raw = (files("benchhand_core.freecad") / FILE_NAME).read_bytes()
        if self._report is not None:
            self._report.pre_read_input(NamedRoot.package, FREECAD_VERSIONS_PATH, data=raw)
        return read_versions(raw)

    def _judged(
        self, result: LookupResult, host: Host, supported: list[str], *, offered: bool
    ) -> DoctorCheck:
        from benchhand_core.freecad import lookup as spec28  # noqa: PLC0415 - circular at import time, see above

        named = ", ".join(supported) if supported else "none yet"
        facts = [DoctorFact(name="supported", value=named)]
        if isinstance(result, spec28.Absent):
            return self._absent(facts, offered=offered)
        if isinstance(result, spec28.Refused):
            return self._refused(result, host, facts, supported)
        if isinstance(result, spec28.Selected):
            return self._selected(result, host, facts, supported)
        return self._check(
            CheckStatus.unknown, reason="The FreeCAD lookup gave an answer this check can't read."
        )

    def _absent(self, facts: list[DoctorFact], *, offered: bool) -> DoctorCheck:
        """No FreeCAD: setup downloads one where the list offers a download for this machine, else the user
        installs one, as setup's manual step says."""
        if offered:
            reason, fix = f"No supported FreeCAD was found, so {_UNAVAILABLE} are unavailable.", _SETUP_FIX
        else:
            reason = (
                "No supported FreeCAD was found, and the supported list offers none to download for this machine, "
                f"so {_UNAVAILABLE} are unavailable."
            )
            fix = NO_DOWNLOAD_FIX
        return self._check(CheckStatus.warn, reason=reason, fix=fix, facts=facts)

    def _refused(
        self, result: Refused, host: Host, facts: list[DoctorFact], supported: list[str]
    ) -> DoctorCheck:
        found = _found_facts(result.candidate.version, result.candidate.executable, host)
        if result.candidate.limit is not None:
            return self._limited(result.candidate.limit, [*found, *facts])
        reason = (
            "The FreeCAD that was found can't be started."
            if result.status is None
            else f"FreeCAD{_named(result.candidate.version)} was found, and it isn't a supported version."
        )
        return self._check(
            CheckStatus.fail, reason=reason, fix=findings.refusal_fix(supported), facts=[*found, *facts]
        )

    def _selected(
        self, result: Selected, host: Host, facts: list[DoctorFact], supported: list[str]
    ) -> DoctorCheck:
        found = [*_found_facts(result.version, result.executable, host), *facts]
        if result.limit is not None:
            self.results_unknown = True
            return self._limited(result.limit, found)
        status = result.status.value
        if status == "supported":
            return self._check(CheckStatus.pass_, facts=found)
        if status == "deprecated":
            return self._check(
                CheckStatus.warn,
                reason=f"FreeCAD{_named(result.version)} still works but is deprecated.",
                fix=f"Run benchhand setup to download a supported FreeCAD (supported: {facts[0].value}).",
                facts=found,
            )
        if status == "unlisted":
            self.results_unknown = True
            return self._check(
                CheckStatus.unknown,
                reason=(
                    f"FreeCAD{_named(result.version)} isn't on the supported list and runs only because "
                    "--allow-unsupported was given, so results that depend on it are UNKNOWN."
                ),
                fix=findings.refusal_fix(supported),
                facts=found,
            )
        return self._check(
            CheckStatus.unknown, reason="The FreeCAD lookup gave a status this check can't read."
        )

    def _limited(self, limit: ProbeOutcome, facts: list[DoctorFact]) -> DoctorCheck:
        """FR-066: a version read past its time limit or output cap is ``unknown`` with the limit's code."""
        code = _TIMEOUT_CODE if limit is ProbeOutcome.timeout else _OUTPUT_CODE
        return self._check(
            CheckStatus.unknown,
            reason=_LIMIT_REASONS[limit],
            fix=_LIMIT_FIX,
            facts=[*facts, DoctorFact(name="code", value=code)],
        )

    def _check(
        self,
        status: CheckStatus,
        *,
        reason: str | None = None,
        fix: str | None = None,
        facts: list[DoctorFact] | None = None,
    ) -> DoctorCheck:
        return DoctorCheck(
            id=self.id,
            title=self.title,
            owner=self.owner,
            required=self.required,
            status=status,
            reason=reason,
            fix=fix,
            facts=facts,
        )


def _spec28_lookup() -> FindFreeCAD:
    from benchhand_core.freecad.lookup import lookup  # noqa: PLC0415 - circular at import time, see above

    return lookup


def _named(version: str | None) -> str:
    return f" {version}" if version else ""


def _found_facts(version: str | None, executable: Path, host: Host) -> list[DoctorFact]:
    facts = [] if version is None else [DoctorFact(name="version", value=version)]
    return [*facts, DoctorFact(name="location", value=host.shown(executable))]
