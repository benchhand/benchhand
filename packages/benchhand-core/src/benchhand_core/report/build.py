# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The report of one build as ``report.json`` holds it (design-v8.7 §10 Reports, §14 M4.1; contract ``report/report``).

:func:`build_report` reads the version's source tree once more for the parts and the product identity, and takes the
BOM roll-up from the build's :class:`~benchhand_core.kernel.scene.Built`, each part's revision from the version's
manifest and the static analyses the build ran. Every row's sourcing status follows the bought-part rule (§2, C-10):
a part that states unresolved sourcing, or names nothing a buyer can order, is "not orderable", never orderable by
default. Any part the roll-up names without a revision, or any file that doesn't load, refuses the report."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.project.part_schema import PartFile, PartSourcingStatus, PartSupply
from benchhand_contracts.models.report.report_schema import (
    BuildReport,
    ReportBomRow,
    ReportFurnishedPart,
    ReportIdentity,
    ReportSourcing,
    ReportSupply,
)
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_contracts.models.store.manifest_schema import PartRevision

from benchhand_core.kernel.scene import BomLine, Built
from benchhand_core.project.checks.designation import designation_problem
from benchhand_core.project.identity import Identity, Known, read_identity
from benchhand_core.project.load import load_part
from benchhand_core.project.settings import load_project_settings

__all__ = ["ReportRefusedError", "build_report"]

FORMAT = "benchhand.report/1"
SAFETY = "safety not assessed"


class ReportRefusedError(ValueError):
    """The report can't be built: ``findings`` say which file didn't load, or ``message`` what the inputs lack."""

    def __init__(self, message: str, findings: Sequence[Finding] = ()) -> None:
        super().__init__(message)
        self.findings = tuple(findings)


@dataclass(frozen=True)
class _Order:
    identity: str | None
    sourcing: ReportSourcing


def build_report(
    root: Path,
    built: Built,
    revisions: Mapping[str, PartRevision],
    analyses: Iterable[AnalysisReport],
    version: str,
) -> BuildReport:
    """The report of ``built``, a build of ``version`` whose source tree is ``root``: the BOM roll-up with each
    row's revision from ``revisions``, every existing part the assembly places as customer-furnished equipment, and
    ``analyses`` by part and load case. ``ReportRefusedError`` when a part or ``benchhand.toml`` doesn't load, or a
    part of the roll-up has no revision."""
    pns = sorted({each.pn for each in built.instances} | {line.pn for line in built.bom})
    parts = _parts(root, pns)
    return BuildReport.model_validate(
        {
            "format": FORMAT,
            "version": version,
            "identity": _identity(root),
            "safety": SAFETY,
            "bom": [_row(line, parts[line.pn], revisions) for line in built.bom],
            "furnished": [
                _furnished(pn, part) for pn, part in parts.items() if part.supply is PartSupply.existing
            ],
            "analyses": sorted(analyses, key=lambda each: (each.part, each.load_case)),
        }
    )


def _parts(root: Path, pns: Iterable[str]) -> dict[str, PartFile]:
    parts: dict[str, PartFile] = {}
    findings: list[Finding] = []
    for pn in pns:
        loaded = load_part(root, pn)
        if loaded.model is None:
            findings.extend(loaded.findings)
        else:
            parts[pn] = loaded.model
    if findings:
        raise ReportRefusedError(f"{len(findings)} findings in the parts, so no report is built", findings)
    return parts


def _identity(root: Path) -> ReportIdentity:
    loaded = load_project_settings(root)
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
        order_identity=order.identity,
        sourcing=order.sourcing,
    )


def _order(part: PartFile) -> _Order:
    """How a buyer gets ``part``. A part that states its sourcing is ordered to its drawing, which it must have, or
    isn't orderable, and its designation is then only a description (design-v8.7 §2, C-10)."""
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
