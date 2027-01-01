# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD provider's ``probe`` subcommand: ``benchhand freecad probe`` (spec 015, FR-036 to FR-038, FR-057; bead
bhn-3ed7c).

It answers with a ``FreecadProbeReport`` (``env/freecad-probe``) as the ``output`` of its ``cli/run`` result. The
facts come from two places:

- the host's selection, which it hands over in the variables ``FREECADCMD`` (the executable), ``BENCHHAND_FREECAD_PLACE``
  (the place of the lookup order that found it), ``BENCHHAND_FREECAD_STATUS`` (what the supported list holds for
  its version) and ``BENCHHAND_FREECAD_VERSION`` (the version the lookup read), so the probe reports them without a
  second lookup;
- one FreeCAD job, ``hooks/probe_job.py``, run in the provider's built environment as the document export's jobs are:
  the FreeCAD's version and Python, whether each module the export needs imports, and a document round trip.

The verdict needs every one of them (FR-037): ``supported`` and ``deprecated`` need a listed version of that status, a
job whose FreeCAD reports that same version, every module imported, a round trip that passed, and a ``freecadcmd``
that exits 0 on its own within ``EXIT_WAIT_SECONDS`` of its result. A job that reports another version ran a FreeCAD
that isn't the one the list judged, as after a reinstall or a link that now points elsewhere, so the answer is
``unknown``; so is one whose selection names no version. A FreeCAD that crashes in its teardown after writing its
result, or doesn't exit, is ``unsupported``. A module that fails to import, a round trip that
fails or a job that ends with no result is ``unsupported``. A selection that isn't ``supported`` or ``deprecated``, or
that the host didn't describe, is ``unknown`` whatever the job found, so no verdict under it passes. With no built
environment, or with no selection handed over, nothing can be probed: the answer is ``unknown`` with no report, which
is never a pass.

The coverage is the verdict's: ``pass`` for ``supported`` and ``deprecated``, ``fail`` for ``unsupported``,
``unknown`` for ``unknown``. The probe changes nothing of the project: its job writes one file in its own scratch
folder, which the runner removes (FR-038).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from benchhand_contracts.models.env.doctor_schema import DoctorFact
from benchhand_contracts.models.env.freecad_probe_schema import (
    FreecadListedStatus,
    FreecadLookupSource,
    FreecadProbeReport,
    FreecadProbeVerdict,
)
from benchhand_contracts.models.provider.protocol_schema import (
    CliRunParams,
    Coverage,
    HookParamsBase,
    HookResultBase,
    Status,
)
from benchhand_provider import Context
from benchhand_provider.probe import no_arguments

from benchhand_cad_app_freecad.hooks.probe_job import MODULES
from benchhand_cad_app_freecad.runner import FREECADCMD_VARIABLE, run_job_to_exit

JOB_HOOK = "cad-app/document-export"
"""The hook the probe's job runs for: the job checks what the document export needs, and the job contract names no
other hook a FreeCAD job can run for."""
PLACE_VARIABLE = "BENCHHAND_FREECAD_PLACE"
STATUS_VARIABLE = "BENCHHAND_FREECAD_STATUS"
VERSION_VARIABLE = "BENCHHAND_FREECAD_VERSION"
EXIT_WAIT_SECONDS = 30.0
"""How long the probe's ``freecadcmd`` has to exit on its own after it wrote its result: FreeCAD's teardown takes a
few seconds."""
PROBE_JOB = Path(__file__).resolve().parent / "hooks" / "probe_job.py"
NO_ENVIRONMENT = "no built freecad environment was handed to the provider, so no FreeCAD job can run and nothing was probed"
NO_SELECTION = (
    "the host didn't hand over the FreeCAD it selected ({missing}), so nothing can be said about it and nothing "
    "was probed"
)
LISTED = {"supported": FreecadProbeVerdict.supported, "deprecated": FreecadProbeVerdict.deprecated}
SETUP_FIX = "Run benchhand setup to download a supported FreeCAD."
HOME_FIX = "Use a FreeCAD build that carries the workbenches the document export needs."

Probe = Callable[[CliRunParams, Context], HookResultBase]


def probe(environment: Path | None, environ: Mapping[str, str] | None = None) -> Probe:
    """The subcommand's body, whose job runs in the selected ``freecad`` environment ``environment`` (None without
    one). ``environ`` is where the host's selection is read, the process's own by default."""

    def run(params: CliRunParams, ctx: Context) -> HookResultBase:
        no_arguments(params)
        held = os.environ if environ is None else environ
        selection = selection_of(held)
        if isinstance(selection, str):
            return unknown(NO_SELECTION.format(missing=selection))
        if environment is None:
            return unknown(NO_ENVIRONMENT)
        job_params = HookParamsBase.model_validate(
            {"projectRoot": params.project_root, "outDir": params.out_dir, "input": {}}
        )
        ended = run_job_to_exit(JOB_HOOK, PROBE_JOB, job_params, ctx, environment, EXIT_WAIT_SECONDS)
        done = ended.result
        facts = None if done.result is None else done.result.root.output
        failure = None if done.finding is None else f"{done.finding.code}: {done.finding.message}"
        return result_of(report_of(selection, facts, failure, exit_code=ended.exit_code))

    return run


class Selection:
    """What the host handed over about the FreeCAD it selected."""

    def __init__(
        self, executable: str, place: FreecadLookupSource, status: str | None, version: str | None = None
    ) -> None:
        self.executable = executable
        self.place = place
        self.version = version or None
        listed = status if status in LISTED else "unlisted"
        self.status = FreecadListedStatus(listed)


def selection_of(environ: Mapping[str, str]) -> Selection | str:
    """The host's selection from ``environ``, or the names of the variables it lacks or holds wrongly. A status that
    is missing or isn't one the list knows counts as ``unlisted``, which fails closed."""
    executable = environ.get(FREECADCMD_VARIABLE, "")
    place = environ.get(PLACE_VARIABLE, "")
    missing = [name for name, value in ((FREECADCMD_VARIABLE, executable),) if not value]
    try:
        found_via = FreecadLookupSource(place)
    except ValueError:
        missing.append(PLACE_VARIABLE)
        found_via = None
    if missing or found_via is None:
        return ", ".join(missing)
    return Selection(executable, found_via, environ.get(STATUS_VARIABLE), environ.get(VERSION_VARIABLE))


def report_of(
    selection: Selection, output: Any, failure: str | None, *, exit_code: int | None
) -> FreecadProbeReport:
    """The report for ``selection`` and what the job gave: its ``output`` (a dict) or the ``failure`` that ended it,
    and ``exit_code``, the status of a ``freecadcmd`` that exited on its own after its result (None when it didn't)."""
    job = output if isinstance(output, dict) else None
    clean = exit_code == 0
    modules = _modules(job)
    round_trip = _round_trip(job)
    facts = [DoctorFact(name="location", value=_shown(selection.executable))]
    if job is None:
        facts.append(DoctorFact(name="job", value=failure or "the job gave no result"))
    else:
        facts += _job_facts(job, modules, round_trip)
        facts += _binding_facts(selection, job, exit_code)
    version = job.get("version") if job else None
    verdict = _verdict(selection, job, modules, round_trip, clean=clean)
    fix = _fix(verdict, selection, job, clean=clean)
    return FreecadProbeReport(
        verdict=verdict,
        executable=selection.executable,
        found_via=selection.place,
        version=version if isinstance(version, str) else None,
        version_status=selection.status,
        python=job.get("python") if job and isinstance(job.get("python"), str) else None,
        modules=modules,
        round_trip=round_trip,
        facts=facts,
        fix=fix,
    )


def _modules(job: dict[str, Any] | None) -> dict[str, bool] | None:
    """Each module of the probe by name, ``False`` for one the job didn't report; None when there is no job result."""
    if job is None:
        return None
    reported = job.get("modules")
    held = reported if isinstance(reported, dict) else {}
    return {name: held.get(name) is True for name in MODULES}


def _round_trip(job: dict[str, Any] | None) -> bool | None:
    if job is None:
        return None
    held = job.get("roundTrip")
    return isinstance(held, dict) and held.get("ok") is True


def _job_facts(
    job: dict[str, Any], modules: dict[str, bool] | None, round_trip: bool | None
) -> list[DoctorFact]:
    facts = [DoctorFact(name="version", value=str(job.get("version", "unknown")))]
    facts.append(DoctorFact(name="python", value=str(job.get("python", "unknown"))))
    absent = [name for name, imported in (modules or {}).items() if not imported]
    if absent:
        facts.append(DoctorFact(name="missing_modules", value=", ".join(absent)))
    if round_trip is not True:
        held = job.get("roundTrip")
        detail = held.get("detail") if isinstance(held, dict) else None
        facts.append(
            DoctorFact(name="round_trip", value=str(detail or "the job reported no round trip")[:500])
        )
    return facts


def _binding_facts(selection: Selection, job: dict[str, Any], exit_code: int | None) -> list[DoctorFact]:
    """The facts that tie the job to the selection: a version other than the selected one, and an exit that wasn't
    clean."""
    facts: list[DoctorFact] = []
    if selection.version is None:
        facts.append(DoctorFact(name="selected_version", value="the host named no version for its selection"))
    elif job.get("version") != selection.version:
        facts.append(DoctorFact(name="selected_version", value=selection.version))
    if exit_code is None:
        facts.append(
            DoctorFact(name="exit", value=f"freecadcmd didn't exit on its own within {EXIT_WAIT_SECONDS:g} s")
        )
    elif exit_code != 0:
        facts.append(DoctorFact(name="exit", value=f"freecadcmd exited with {exit_code} after its result"))
    return facts


def _unbound(selection: Selection, job: dict[str, Any] | None) -> bool:
    """Whether the job can't be tied to the selection: the host named no version, or the job's FreeCAD reported
    another one."""
    return selection.version is None or (job is not None and job.get("version") != selection.version)


def _verdict(
    selection: Selection,
    job: dict[str, Any] | None,
    modules: dict[str, bool] | None,
    round_trip: bool | None,
    *,
    clean: bool,
) -> FreecadProbeVerdict:
    if selection.status.value not in LISTED or _unbound(selection, job):
        return FreecadProbeVerdict.unknown
    if job is None or not all((modules or {}).values()) or round_trip is not True or not clean:
        return FreecadProbeVerdict.unsupported
    if not isinstance(job.get("version"), str) or not isinstance(job.get("python"), str):
        return FreecadProbeVerdict.unsupported
    return LISTED[selection.status.value]


def _fix(
    verdict: FreecadProbeVerdict,
    selection: Selection,
    job: dict[str, Any] | None,
    *,
    clean: bool,
) -> str | None:
    modules, round_trip = _modules(job), _round_trip(job)
    if verdict is FreecadProbeVerdict.supported:
        return None
    if verdict is FreecadProbeVerdict.deprecated:
        return f"This FreeCAD still works but is deprecated. {SETUP_FIX}"
    if (
        verdict is FreecadProbeVerdict.unknown
        and selection.status.value in LISTED
        and _unbound(selection, job)
    ):
        return (
            "The FreeCAD the job ran isn't the version the host selected, or the host named none, so nothing here "
            "judges it. Run the probe again; if it repeats, set FREECADCMD to one FreeCAD or run benchhand setup."
        )
    if verdict is FreecadProbeVerdict.unknown:
        return (
            "This FreeCAD isn't a supported version, so results under it are UNKNOWN. "
            "Use a supported FreeCAD: run benchhand setup, or set FREECADCMD to one."
        )
    if job is None:
        return "FreeCAD's job ended with no result. Check that the FreeCAD starts headless, then run the probe again."
    absent = [name for name, imported in (modules or {}).items() if not imported]
    if absent:
        return f"This FreeCAD can't import {', '.join(absent)}. {HOME_FIX}"
    if round_trip is not True:
        return "This FreeCAD can't save a document and read it back. Reinstall it, or run benchhand setup."
    if not clean:
        return "This FreeCAD didn't exit cleanly after its job. Reinstall it, or run benchhand setup."
    return "This FreeCAD reported no version or Python. Reinstall it, or run benchhand setup."


def result_of(report: FreecadProbeReport) -> HookResultBase:
    """The ``cli/run`` result of ``report``: its verdict's coverage, and the report as ``output``."""
    verdict = report.verdict
    if verdict in {FreecadProbeVerdict.supported, FreecadProbeVerdict.deprecated}:
        coverage = Coverage(status=Status.pass_)
    elif verdict is FreecadProbeVerdict.unsupported:
        coverage = Coverage(status=Status.fail, reason=report.fix)
    else:
        coverage = Coverage(status=Status.unknown, reason=report.fix)
    return HookResultBase(
        coverage=coverage,
        artifacts=[],
        output=report.model_dump(mode="json", by_alias=True, exclude_none=True),
    )


def unknown(reason: str) -> HookResultBase:
    """A probe that could not run: ``unknown`` with ``reason``, no report."""
    return HookResultBase(coverage=Coverage(status=Status.unknown, reason=reason), artifacts=[])


def _shown(executable: str) -> str:
    home = str(Path.home())
    return "~" + executable[len(home) :] if executable.startswith(home + "/") else executable
