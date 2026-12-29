# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The report of one build as ``report.json`` holds it (design-v8.7 §10 Reports, §14 M4.1; contract ``report/report``).

:func:`build_report` reads every part of the version's manifest and the product identity once, from the version's
source tree or from the record a build read before any part ran (:class:`ReportSource`), and takes the BOM roll-up from the build's :class:`~benchhand_core.kernel.scene.Built`, each part's revision
from the manifest, the build's matched check results (M3.2) and the solver reports it has. Every row keeps the
part's authored designation, manufacturer, mpn and supplier apart, and derives its order identity and sourcing
status by the bought-part rule (§2, C-10): a part that states unresolved sourcing, or names nothing a buyer can
order, is "not orderable", never orderable by default. Every existing part of the version is customer-furnished
equipment, placed or not.

Each load case of a made part is expected (§2 Expected set), so each one gets an entry: its solver report when one
exists, and the matched result of ``fea.strength`` and ``fea.stiffness`` on it. A case with no solver report is still
listed, and its solve reads "not assessed". Each case has its own pair on ``<PN>/<case>``, and no other subject's
result is read for it. Each matched ``joint_sweep`` result is listed as the report's sweep of its joint side, or of its
fixed joint, in the order the build matched them, which is the record's joint order; a result whose subject is no
joint of the record refuses the report. Only when the record has no joint is the result on ``project`` the placeholder
of the listed check; a fixed joint named ``project`` keeps its joint. Each matched ``mount`` result is listed as the
report's mount of its fixed joint, with its message as the report line (M4.22). The assembly's operations are the report's
steps, in sequence (:mod:`~benchhand_core.report.steps`; M4.10), each with its matched ``assembly.tool_reach`` result (M6.7b).
Each made part of the sheet process gets a sheet entry (M4.16): its matched ``sheet.*`` results, each with what a release
needs of it ("waiver required" for ``warn`` and ``unknown``, never the waiver, which only ``manifest.json`` holds
[C-53]), and from their reports the flat pattern of a ``sheet.unfold`` pass, the K with its row, convention and
source, and the bend order flatmat proposes with what its model leaves out. Any part the roll-up names without a revision, a
load-case id a part holds twice, an expected FEA pair with no matched result, a solver report of no expected case or
two of one, or any file that doesn't load, refuses the report."""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.process.fdm_schema import FdmInfillSuggestion
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.part_schema import PartFile, PartSourcingStatus, PartSupply
from benchhand_contracts.models.report.report_schema import (
    BuildReport,
    ReportAnalysisCase,
    ReportBomRow,
    ReportFieldImage,
    ReportFurnishedPart,
    ReportIdentity,
    ReportInfill,
    ReportMount,
    ReportReleaseNeed,
    ReportSheetPart,
    ReportSourcing,
    ReportSupply,
    ReportSweep,
    ReportSweepSide,
)
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_contracts.models.store.manifest_schema import PartRevision
from pydantic import ValidationError

from benchhand_core.checks.expected import PROJECT, SWEEP_SIDES, load_case_subject, made_parts
from benchhand_core.kernel.document_stage import CAD_DOCUMENT
from benchhand_core.kernel.field_image import image_role
from benchhand_core.kernel.scene import BomLine, Built
from benchhand_core.process.sheet import checks as sheet
from benchhand_core.process.sheet.plugin import CHECKS as SHEET_CHECKS
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.checks.designation import designation_problem
from benchhand_core.project.checks.loaded import RECORD_MISSING
from benchhand_core.project.identity import Identity, Known, read_identity
from benchhand_core.project.load import Loaded, load_part
from benchhand_core.project.settings import load_project_settings
from benchhand_core.record.finding import error
from benchhand_core.release.checks import PASSING, WAIVABLE
from benchhand_core.report.steps import report_steps

__all__ = ["BuildOutcome", "ReportRefusedError", "ReportSource", "build_report"]

FORMAT = "benchhand.report/1"
SAFETY = "safety not assessed"
STRENGTH = "fea.strength"
STIFFNESS = "fea.stiffness"
JOINT_SWEEP = "joint_sweep"
MOUNT = "mount"
TOOL_REACH = "assembly.tool_reach"
SHEET = "sheet"
_ORDER = ("order", "steps", "unchecked", "nodes", "leaves_out")


class ReportRefusedError(ValueError):
    """The report can't be built: ``findings`` say which file didn't load, or ``message`` what the inputs lack."""

    def __init__(self, message: str, findings: Sequence[Finding] = ()) -> None:
        super().__init__(message)
        self.findings = tuple(findings)


@dataclass(frozen=True)
class BuildOutcome:
    """What one build gave its report: the scene ``built``, M3.2's matched ``checks``, one result per expected pair,
    and the solver reports, ``analyses``, that exist, and the ``infill`` suggestion of each FDM part that has one, by
    part number. A suggestion is listed as it is and never read as a check result."""

    built: Built
    checks: Sequence[CheckResult]
    analyses: Sequence[AnalysisReport] = ()
    infill: Mapping[str, FdmInfillSuggestion] = field(default_factory=dict)
    images: Mapping[str, tuple[bytes, Sequence[str]]] = field(default_factory=dict)
    """The von Mises picture of each load case the build drew, by its role ``analysis/<PN>/<case>.png``: its bytes and
    the lines it says. The report lists each one and says nothing of it to a check, which never reads it."""


@dataclass(frozen=True)
class ReportSource:
    """The files a report reads, each loaded once: ``benchhand.toml``, each part's record by its part number, and
    the assembly. A build passes the record it read before any part ran, so its report describes those very files
    whatever happens to the staged source after."""

    settings: Loaded[BenchhandConfig]
    parts: Mapping[str, Loaded[PartFile]]
    assembly: Loaded[AssemblyFile]


@dataclass(frozen=True)
class _Order:
    identity: str | None
    sourcing: ReportSourcing


def build_report(
    source: Path | ReportSource, outcome: BuildOutcome, revisions: Mapping[str, PartRevision], version: str
) -> BuildReport:
    """The report of ``outcome``, a build of ``version`` whose source tree is ``source``, or whose files ``source``
    holds as they were read once. ``revisions`` is the manifest's parts, every part of the version.
    ``ReportRefusedError`` when a part or ``benchhand.toml`` doesn't load, a part of the roll-up has no revision, a
    part repeats a load-case id, an expected FEA pair has no result, or a solver report names no expected case or
    repeats one."""
    built = outcome.built
    pns = sorted(set(revisions) | {each.pn for each in built.instances} | {line.pn for line in built.bom})
    pinned = source if isinstance(source, ReportSource) else _read_source(source, pns)
    parts = _parts(pinned, pns)
    document = _document(outcome.checks)
    return BuildReport.model_validate(
        {
            "format": FORMAT,
            "version": version,
            "identity": _identity(pinned.settings),
            "safety": SAFETY,
            "bom": [_row(line, parts[line.pn], revisions) for line in built.bom],
            "furnished": [
                _furnished(pn, part) for pn, part in parts.items() if part.supply is PartSupply.existing
            ],
            "analyses": _analyses(parts, outcome.checks, (outcome.analyses, outcome.images)),
            "sweeps": _sweeps(pinned.assembly, outcome.checks),
            "mounts": _mounts(pinned.assembly, outcome.checks),
            "infill": _infill(outcome.infill, parts),
            "steps": report_steps(_operated(pinned.assembly), _reaches(outcome.checks)),
            "sheet": _sheets(parts, outcome.checks),
            **({} if document is None else {"document": document}),
        }
    )


def _sheets(parts: Mapping[str, PartFile], checks: Iterable[CheckResult]) -> list[ReportSheetPart]:
    """The sheet section: each made part of the sheet process, by part number, with its matched sheet results."""
    results = {(each.check, each.subject): each for each in checks if each.check in SHEET_CHECKS}
    return [
        _sheet(pn, [results[(check, pn)] for check in SHEET_CHECKS if (check, pn) in results])
        for pn, part in made_parts(parts)
        if part.process == SHEET
    ]


def _need(result: CheckResult) -> ReportReleaseNeed:
    """What a release needs of ``result``'s pair: the release gate's own rule (O11). The report names no waiver, which
    only the release's ``manifest.json`` holds [C-53]."""
    if result.status in PASSING:
        return ReportReleaseNeed.no_waiver_needed
    if result.status in WAIVABLE:
        return ReportReleaseNeed.waiver_required
    return ReportReleaseNeed.no_waiver_clears_it


def _sheet(pn: str, results: Sequence[CheckResult]) -> ReportSheetPart:
    """One sheet part's entry, from its results' reports: the flat pattern of a ``sheet.unfold`` pass, the K that
    ``sheet.k_factor`` judged, and the order ``sheet.bend_sequence`` holds when flatmat proposed one. A report that
    doesn't fit the contract refuses the report."""
    by = {each.check: each for each in results}
    fields: dict[str, object] = {
        "part": pn,
        "checks": [{"result": each, "release": _need(each)} for each in results],
    }
    unfold, k, order = by.get(sheet.UNFOLD), by.get(sheet.K_FACTOR), by.get(sheet.BEND_SEQUENCE)
    if unfold is not None and unfold.status is CheckResultStatus.pass_ and unfold.report:
        fields["flat"] = unfold.report
    if k is not None and k.report and "row" in k.report:
        fields["k"] = k.report
    proposed = _proposed(order)
    if proposed is not None:
        fields["order"] = proposed
    try:
        return ReportSheetPart.model_validate(fields)
    except ValidationError as refused:
        why = refused.errors()[0]["msg"]
        raise ReportRefusedError(f"the sheet results of {pn} don't fit the report: {why}") from None


def _proposed(result: CheckResult | None) -> dict[str, object] | None:
    """The bend order of a ``sheet.bend_sequence`` result that holds one flatmat proposed, else None: an order cut
    short or blocked by a collision is no proposal."""
    if result is None or result.reason != sheet.SEQUENCE_UNPROVEN or not result.report:
        return None
    if "order" not in result.report:
        return None
    return {name: result.report.get(name) for name in _ORDER}


def _document(checks: Iterable[CheckResult]) -> CheckResult | None:
    """The matched ``cad.document`` result of the project (M4.21), or None when the build asked nothing of a
    document: the report says, from its message, what the readback does and doesn't cover."""
    return next((each for each in checks if each.check == CAD_DOCUMENT and each.subject == PROJECT), None)


def _reaches(checks: Iterable[CheckResult]) -> dict[str, CheckResult]:
    """The matched ``assembly.tool_reach`` result of each step, by its id."""
    return {each.subject: each for each in checks if each.check == TOOL_REACH}


def _image(pn: str, case: str, images: Mapping[str, tuple[bytes, Sequence[str]]]) -> ReportFieldImage | None:
    """The listing of the picture of the case, or None when the build drew none."""
    role = image_role(pn, case)
    found = images.get(role)
    if found is None:
        return None
    data, caption = found
    return ReportFieldImage(path=role, sha256=hashlib.sha256(data).hexdigest(), caption=list(caption))


def _operated(loaded: Loaded[AssemblyFile]) -> AssemblyFile | None:
    """The assembly whose steps the report lists: none when the project has no assembly file. One that doesn't load
    refuses the report, since its steps can't be read."""
    if loaded.model is not None:
        return loaded.model
    if [finding.code for finding in loaded.findings] == [RECORD_MISSING]:
        return None
    raise ReportRefusedError("the assembly doesn't load, so no report is built", loaded.findings)


def _analyses(
    parts: Mapping[str, PartFile],
    checks: Iterable[CheckResult],
    given: tuple[Iterable[AnalysisReport], Mapping[str, tuple[bytes, Sequence[str]]]],
) -> list[ReportAnalysisCase]:
    analyses, images = given
    cases = _cases(parts)
    solves: dict[tuple[str, str], AnalysisReport] = {}
    for each in analyses:
        key = (each.part, each.load_case)
        if key not in cases:
            raise ReportRefusedError(
                f"a solver report names {load_case_subject(*key)}, which no made part's load case is"
            )
        if key in solves:
            raise ReportRefusedError(f"two solver reports name {load_case_subject(*key)}")
        solves[key] = each
    results = {(each.check, each.subject): each for each in checks}
    return [
        ReportAnalysisCase(
            part=pn,
            load_case=case,
            solve=solves.get((pn, case)),
            image=_image(pn, case, images),
            strength=_matched(results, STRENGTH, load_case_subject(pn, case)),
            stiffness=_matched(results, STIFFNESS, load_case_subject(pn, case)),
        )
        for pn, case in sorted(cases)
    ]


def _infill(found: Mapping[str, FdmInfillSuggestion], parts: Mapping[str, PartFile]) -> list[ReportInfill]:
    """The infill suggestion of each part, by part number. One for a part the record doesn't hold refuses the
    report: it names nothing to print."""
    for pn in found:
        if pn not in parts:
            raise ReportRefusedError(f"an infill suggestion names {pn}, which is no part of the version")
    return [ReportInfill(part=pn, suggestion=found[pn]) for pn in sorted(found)]


def _cases(parts: Mapping[str, PartFile]) -> list[tuple[str, str]]:
    """Each load case of each made part as (part number, id). A part that holds an id twice refuses the report: the
    one solve and the one pair of ``<PN>/<id>`` can't be told to be of either case, so neither row may carry them."""
    cases: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for pn, part in made_parts(parts):
        for case in part.load_case or []:
            if (pn, case.id) in seen:
                raise ReportRefusedError(
                    f"{load_case_subject(pn, case.id)} is ambiguous: {pn} holds more than one load case {case.id}"
                )
            seen.add((pn, case.id))
            cases.append((pn, case.id))
    return cases


def _read_source(root: Path, pns: Iterable[str]) -> ReportSource:
    """The report's files in the source tree ``root``, each read once by its loader."""
    return ReportSource(
        load_project_settings(root), {pn: load_part(root, pn) for pn in pns}, load_assembly(root)
    )


def _sweeps(assembly: Loaded[AssemblyFile], checks: Iterable[CheckResult]) -> list[ReportSweep]:
    swept = [each for each in checks if each.check == JOINT_SWEEP]
    if not swept:
        return []
    joints = _joint_ids(assembly)
    return [_sweep(each, joints) for each in swept]


def _mounts(assembly: Loaded[AssemblyFile], checks: Iterable[CheckResult]) -> list[ReportMount]:
    """The matched ``mount`` results, each of a joint of the record; the project's one pair stands for a listed check
    of a record that declares no mount."""
    mounted = [each for each in checks if each.check == MOUNT]
    if not mounted:
        return []
    joints = _joint_ids(assembly)
    found = []
    for result in mounted:
        if result.subject in joints:
            found.append(ReportMount(joint=result.subject, result=result))
        elif result.subject == PROJECT:
            found.append(ReportMount(result=result))
        else:
            raise ReportRefusedError(f"{result.subject} is no joint, so its mount can't be reported")
    return found


def _joint_ids(loaded: Loaded[AssemblyFile]) -> set[str]:
    """The ids of the record's joints, read from its assembly. A project with no assembly file has none."""
    if loaded.model is not None:
        return set(loaded.model.joint or {})
    if [finding.code for finding in loaded.findings] == [RECORD_MISSING]:
        return set()
    raise ReportRefusedError("the assembly doesn't load, so no report is built", loaded.findings)


def _sweep(result: CheckResult, joints: Collection[str]) -> ReportSweep:
    """The sweep entry of a matched ``joint_sweep`` result: its subject is ``<joint>/<side>`` or a fixed joint's id.
    ``project`` is the placeholder of the listed check only while the record has no joint: a joint of that id is a
    joint like any other."""
    joint, _, side = result.subject.partition("/")
    if not joints and result.subject == PROJECT:
        return ReportSweep(result=result)
    if joint not in joints or (side and side not in SWEEP_SIDES):
        raise ReportRefusedError(
            f"{result.subject} is no joint or side of one, so the sweep can't be reported"
        )
    return ReportSweep(joint=joint, side=ReportSweepSide(side) if side else None, result=result)


def _matched(results: Mapping[tuple[str, str], CheckResult], check: str, subject: str) -> CheckResult:
    """The matched result of ``check`` on the case ``subject``: each case has its own pair, so another subject's
    result is never read for it."""
    found = results.get((check, subject))
    if found is None:
        raise ReportRefusedError(f"{check} on {subject} is expected and has no matched result")
    return found


def _parts(source: ReportSource, pns: Iterable[str]) -> dict[str, PartFile]:
    parts: dict[str, PartFile] = {}
    findings: list[Finding] = []
    for pn in pns:
        loaded = source.parts.get(pn)
        if loaded is None:
            path = f"parts/{pn}/part.toml"
            findings.append(
                error(RECORD_MISSING, path, f"{path} isn't in the record the report reads", subject=pn)
            )
        elif loaded.model is None:
            findings.extend(loaded.findings)
        else:
            parts[pn] = loaded.model
    if findings:
        raise ReportRefusedError(f"{len(findings)} findings in the parts, so no report is built", findings)
    return parts


def _identity(loaded: Loaded[BenchhandConfig]) -> ReportIdentity:
    if loaded.model is None:
        raise ReportRefusedError("benchhand.toml doesn't load, so no report is built", loaded.findings)
    identity: Identity = read_identity(loaded.model.project)
    known = {name: field.value for name, field in vars(identity).items() if isinstance(field, Known)}
    return ReportIdentity.model_validate(known)


def _row(line: BomLine, part: PartFile, revisions: Mapping[str, PartRevision]) -> ReportBomRow:
    revision = revisions.get(line.pn)
    if revision is None:
        raise ReportRefusedError(f"{line.pn} is in the BOM and has no revision in the version's manifest")
    order = _order(part)
    return ReportBomRow(
        pn=line.pn,
        revision=revision.rev,
        title=line.title,
        quantity=line.qty,
        supply=ReportSupply(line.supply),
        designation=part.designation,
        manufacturer=part.manufacturer,
        mpn=part.mpn,
        supplier=part.supplier,
        order_identity=order.identity,
        sourcing=order.sourcing,
    )


def _order(part: PartFile) -> _Order:
    """How a buyer gets ``part``. A part that states its sourcing is ordered to its drawing, which it must have, or
    isn't orderable, and its designation is then a description, kept in its own field but no order identity
    (design-v8.7 §2, C-10)."""
    if part.supply is not PartSupply.buy:
        return _Order(None, ReportSourcing.made)
    if part.sourcing is not None:
        if part.sourcing.status is PartSourcingStatus.to_drawing and part.drawing is not None:
            return _Order(None, ReportSourcing.to_drawing)
        return _Order(None, ReportSourcing.not_orderable)
    if part.manufacturer and part.mpn:
        return _Order(f"{part.manufacturer} {part.mpn}", ReportSourcing.orderable)
    if part.designation and designation_problem(part.designation) is None:
        return _Order(part.designation, ReportSourcing.orderable)
    return _Order(None, ReportSourcing.not_orderable)


def _furnished(pn: str, part: PartFile) -> ReportFurnishedPart:
    furnished = part.furnished
    return ReportFurnishedPart(
        pn=pn,
        title=part.title,
        description=None if furnished is None else furnished.description,
        ranges=[] if furnished is None or furnished.ranges is None else list(furnished.ranges),
    )
