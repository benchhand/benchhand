# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part sheets of a build job: the plan before dispatch, the ``draw_sheet`` request after the part's STEP, the
painter and ``drawings/<PN>.pdf`` (design-v8.7 §§2, 10 Part sheets; §14 M4.12; ADR-0029; bead bhn-hdcaj.12).

- **The plan** (:func:`plan_sheets`), before any stage is sent, from the record the build read once. Each made part
  whose ``part.toml`` has a ``[drawing]`` table is a subject of ``drawing.sheet``. The layer can't draw it when a
  size dimension of its table, a ``diameter``, ``radius``, ``width``, ``thickness``, ``length`` or
  ``plane_separation``, falls on a feature that a ``fit`` interface of the version names on this part, and that fit
  states neither a nonblank ISO 286 designation nor limits for this part's end. Nor can it when ``benchhand.toml``
  has no ``[drawing]`` defaults, which the request needs. Such a part plans no
  sheet, and its ``drawing.sheet`` is ``unknown`` with ``drawing.unsupported``, naming the fit, the dimension and the
  feature, or the missing table: a release waives it (O11). A pinned ``interfaces.toml`` that breaks its contract
  isn't an empty one: a part with a size dimension that an entry of the file names plans no sheet either, and its
  ``drawing.sheet`` is ``unknown`` with ``record.schema`` and the file's findings, since whether a fit covers its
  sizes isn't known. Every other such part plans ``drawings/<PN>.pdf``.
- **A fit that states only its clearance** (bead bhn-hdcaj.36.3, ruling D14) is sent as a note after the table's
  own, ``IF-006: 0.2 mm clearance to LMP-0003 head_clevis``, whose ``reference`` is the part's end feature, so the
  kernel paints its flag by that feature; no limit pair is drawn. One whose mating end names no part of the version,
  or whose clearance isn't a positive size, plans no sheet: ``drawing.unsupported`` names the fit and the feature, as
  it does, before the draw, when the part's verified ``features.json`` doesn't hold that feature. A kernel finding on
  that note (its feature unknown or seen by no view) names the fit too. A reply is ``kernel.reply_invalid`` unless
  its notes list paints one row at the note's number, the note itself, and its flag paints that number alone inside
  one square frame.
- **The draw** (:func:`draw_sheets`), once every stage ran: one ``kernel/inspect`` ``draw_sheet`` request per
  planned part that is built or reused, on kernel-build123d, the only provider that serves it. It names the
  part's STEP as the build published it, and a copy of its verified ``features.json`` in the request's new folder
  ``sheets/<PN>/``, with the provider's ``outDir`` ``sheets/<PN>/out``. The title block's revision is the version's
  semver, ``0.1.0``, never its tag name ``<pfx><semver>``, and its date the version commit's committer date in
  UTC, so every build of one version asks for the same sheet. A sheet is never cached: a ``[drawing]`` change
  leaves the part's key as it is (M3.9), so the part is reused and its sheet is drawn from the new table.
- **The reply.** The sheet the kernel returns must be of this part, this revision and this date, else the reply is
  ``kernel.reply_invalid``. So it is when a size dimension on a feature the request sent a fit for doesn't paint
  exactly one value, its size followed by that fit and nothing else: the class after any size, or after the
  nominal size its designation names, or the stated size and limit deviations, with "unconfirmed" when, and only
  when, their source isn't known; or when it is a sheet at all for a fit on a radius, which the kernel refuses. A
  feature with a ``size`` that no size dimension of the table gives and that a fit names gets its diameter from the
  kernel, ``<feature>_diameter``, which must paint its fit as a table dimension does (bead bhn-hdcaj.36, D2), and
  which the reply's annotation model must say measures that feature alone, as its one diameter of it, with the
  painted text (PR #1527 review r1, P0): the
  kernel adds it only on a whole bore or shaft and refuses the sheet otherwise. The plan refuses such a feature,
  ``drawing.unsupported``, when its fit states nothing for the part's side or the table takes the added id. The painter (:func:`benchhand_core.drawing.paint_sheet`) sets it as PDF/A-3a with
  PDF/UA-1 and the painted list attached as ``sheet.json``. The PDF is published at its role, create-only.
- **The result.** ``pass`` only for a sheet painted and published by this build. A refusal by the kernel or the
  painter, a call that gave no sheet, a request past its contract, or a role already taken is ``fail``, with the
  first finding's code as the reason and every finding in the report and in the build's findings, so the
  ``build-failed`` log names them. The role stays empty, so ``outputs_present`` reads ``output.missing`` and the
  build isn't attached. A kernel refusal whose every finding is ``drawing.unsupported`` is not a failure but what
  the layer can't draw yet, as the plan's own refusals are (M6.4c): the sheet is ``unknown`` with
  ``drawing.unsupported`` and the kernel's findings in its report, which a release waives (O11), and its PDF leaves
  the plan (``SheetRun.withdrawn``). A refusal with any other finding stays ``fail``. A part that didn't build, or a build cancelled first, leaves the sheet ``unknown`` with
  ``check.not_run``. At the measurement, a ``pass`` whose role no longer holds the published bytes, or whose part's
  STEP or features document isn't verified any more, becomes ``unknown`` with ``build.output_changed``
  (:func:`credited`); so does one whose evidence the recheck after ``checks.json`` finds removed or replaced
  (:func:`uncredited`).
- **Auto scale, open texture and fit text** (M4.15). Each fit interface's end on the part sends the class of its
  side or its stated limits (:mod:`benchhand_core.checks.fits`), which the kernel draws after the size. A sheet
  painted from a table whose general surface texture is ``open`` reads ``unknown`` with ``drawing.texture_open``,
  naming the record's reason, which a release waives (O11); its PDF is published as a passed sheet's is. Each stated
  limit the sheet draws gets ``drawing.limit_source`` on ``<PN>/<IF-nnn>``, from the value the checked sheet
  paints: ``pass`` with its source, ``unknown``
  with ``drawing.limit_unconfirmed`` and the reason when the source isn't known, and ``unknown`` with
  ``check.not_run`` when no sheet was painted. A sheet whose credit is withdrawn withdraws its limits' too.
  The report names the scale and whether ``auto`` chose it."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.drawing_schema import ProjectPartDrawing
from benchhand_contracts.models.project.interfaces_schema import InterfacesFile
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.provider.protocol_schema import (
    KernelDrawSheetInput,
    KernelDrawSheetOutput,
    KernelDrawSheetValues1,
    KernelName,
)
from benchhand_contracts.models.record.drawing_schema import DimensionRequest
from benchhand_contracts.models.store.features_schema import FeaturesDocument
from benchhand_contracts.schema_ids import contract_id
from benchhand_provider.sheet_text import normalised
from pydantic import ValidationError

from benchhand_core.checks import fits
from benchhand_core.checks.expected import Record, made_parts, part_of
from benchhand_core.checks.matching import CHECK_NOT_RUN
from benchhand_core.checks.outputs import Measured, PlannedOutput
from benchhand_core.drawing import SheetRefusedError, cellfit, paint_sheet
from benchhand_core.drawing.overlap import annotation_items
from benchhand_core.kernel.build_stage import REPLY_INVALID
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.replies import answer_inspect
from benchhand_core.project.job import Job, make_new_job_folder, publish_in_job
from benchhand_core.project.load import RECORD_SCHEMA, Loaded, part_file
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import HookOutcome, failed
from benchhand_core.providers.negotiation import FIT_DIAMETER, MULTI_SHEET
from benchhand_core.record.finding import error

__all__ = [
    "CHECK",
    "SHEETS_OUT",
    "SHEET_KERNEL",
    "UNSUPPORTED",
    "KernelSheet",
    "SheetKernel",
    "SheetPart",
    "SheetRun",
    "Sheets",
    "credited",
    "draw_sheets",
    "plan_sheets",
    "sheet_of",
    "sheet_role",
    "uncredited",
    "uncredited_limit",
]

CHECK = "drawing.sheet"
SHEET_KERNEL = KernelName.build123d
"""The kernel whose provider draws sheets: ``draw_sheet`` is on the build123d manifest only (M4.11)."""
SHEETS_OUT = "sheets"
"""The folder of the sheets' requests in the job directory, one new folder per part below it."""
UNSUPPORTED = "drawing.unsupported"
TEXTURE_OPEN = "drawing.texture_open"
LIMIT_UNCONFIRMED = "drawing.limit_unconfirmed"
REQUEST_INVALID = "build.request_invalid"
OUTPUT_CHANGED = "build.output_changed"
PATH_REFUSED = "build.path_refused"
_OPERATION = "draw_sheet"
_INSPECT_OUTPUT = contract_id("provider/protocol.schema.json#/$defs/KernelInspectOutput")
_MESSAGE_MAX = 4000
_FINDINGS_MAX = 100
_SCHEMA_FINDINGS_MAX = 10
_FLAG_SLACK_MM = 0.01
"""How far a flag's number may stand past its frame, and its frame's sides differ, and still be read as one flag."""
_KEEP_DESIGN = "keep the design as it is: never change a dimension, a fit or a part to fit the sheet"
_SECOND_SHEET = (
    "or put views on a second sheet: set multi_sheet = true in [drawing.sheet], or give a view sheet = 2"
)
LAYOUT_ACTION = (
    "lay the sheet out another way: list a larger size in [drawing.sheet] sizes, try another scale or "
    f'scale = "auto", or add a detail view of the crowded feature; {_SECOND_SHEET}; {_KEEP_DESIGN}'
)
"""What a sheet no listed size holds says to do (bead bhn-y9xhv): how to lay it out, never a design change."""
UNPLACED_ACTION = (
    'lay the sheet out another way: try another scale or scale = "auto", or add a detail view of the crowded '
    f"feature; {_SECOND_SHEET}; {_KEEP_DESIGN}"
)
"""What an annotation with no place at a stated scale says to do: the placer decides it on the views before any
paper is tried, so a larger sheet size doesn't give it room (review of PR #1819 r1, P2)."""
UNSEEN_ACTION = (
    "add a view that sees it: an orthographic view normal_to a face of it, or a section view through it; "
    f"{_KEEP_DESIGN}"
)
"""What a sheet says to do when no view sees a feature a note's flag or a diameter's leader stands by (bead
bhn-y9xhv): a section's kept side holds either."""
ORTHOGRAPHIC_ACTION = (
    "add an orthographic view that sees it: one normal_to a face of it, or along its axis for a round feature; a "
    f"section view doesn't hold it yet; {_KEEP_DESIGN}"
)
"""What a sheet says to do when no view sees the surface an edge note, a profile frame or a detail view stands on:
those look only at the orthographic views (review of PR #1819 r1, P2)."""
_LAYOUT_ACTIONS = {"drawing.sheet_too_small": LAYOUT_ACTION, "drawing.layout_unplaced": UNPLACED_ACTION}
_UNSEEN = re.compile(r"no view (sees|draws)")
_SECTION_SEEN = re.compile(r"so no flag can stand by it|'s own rim, so no leader can end on it")
"""The unseen refusals a section view can answer: a note's flag, and a diameter's leader on its rim."""


def sheet_role(pn: str) -> str:
    """The build-tree role of ``pn``'s sheet: ``drawings/<PN>.pdf``."""
    return f"drawings/{pn}.pdf"


@dataclass(frozen=True)
class KernelSheet:
    """What one ``draw_sheet`` request came to: the ``provider`` asked, the painted list it returned as the reply's
    JSON with its annotation model, or the ``findings`` that say why there is none. ``refused`` is True when they are
    the sheet's own."""

    provider: str
    sheet: Mapping[str, Any] | None = None
    findings: tuple[Finding, ...] = ()
    refused: bool = False
    annotations: Mapping[str, Any] | None = None
    features: frozenset[str] = frozenset()
    """The features the provider negotiated with the host, the ones its request went out under; none for a reply
    that isn't a sheet, and so no ``fit-diameter`` to credit an added diameter under."""


class SheetKernel(Protocol):
    """The way a build job reaches the ``kernel/inspect`` hook of :data:`SHEET_KERNEL`'s provider for its sheets."""

    def draw_sheet(self, out_dir: Path, request: KernelDrawSheetInput) -> KernelSheet:
        """One ``draw_sheet`` request, with ``out_dir`` as its ``outDir``."""
        ...


@dataclass(frozen=True)
class Sheets:
    """What a build draws and paints its sheets with: the ``kernel`` and the ``paint`` function, the core's painter
    unless a test gives another."""

    kernel: SheetKernel
    paint: Callable[[Mapping[str, Any]], bytes] = paint_sheet


@dataclass(frozen=True)
class SheetPart:
    """What a planned sheet's request reads of its built or reused part: the published STEP's absolute path and
    sha256, and the bytes of its verified ``features.json``, None when the build has none."""

    step: tuple[Path, str]
    features: bytes | None


@dataclass
class SheetRun:
    """The sheets of one build: each planned part's request but its files, by part number, the result of each
    subject of ``drawing.sheet``, the sha256 and size of each PDF this build published, by role, the findings of each
    refusal, and the providers that answered."""

    planned: dict[str, dict[str, Any]] = field(default_factory=dict)
    results: dict[str, CheckResult] = field(default_factory=dict)
    published: dict[str, tuple[str, int]] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    served: set[str] = field(default_factory=set)
    limits: dict[str, list[fits.SideFit]] = field(default_factory=dict)
    """The stated limits each planned sheet draws, by part number: one ``drawing.limit_source`` subject each."""
    limit_results: dict[str, CheckResult] = field(default_factory=dict)
    """The result of each ``drawing.limit_source`` subject, ``<PN>/<IF-nnn>``."""
    withdrawn: set[str] = field(default_factory=set)
    """The planned sheets the kernel can't draw, by part number (``drawing.unsupported``): their PDFs leave the plan."""
    painted: dict[str, dict[tuple[str, str], str]] = field(default_factory=dict)
    """The value each fit is painted in on a sheet whose reply was checked, by part number, fit interface and feature: what
    a ``drawing.limit_source`` result is credited from."""
    clearances: dict[str, list[tuple[int, fits.ClearanceNote]]] = field(default_factory=dict)
    """The note each clearance-only fit is drawn as, by part number, with its 1-based position in the request's
    notes, after the table's own (ruling D14)."""

    @property
    def ran(self) -> bool:
        """Whether the build gives ``drawing.sheet`` its results: it has a subject, planned or not."""
        return bool(self.planned or self.results)

    @property
    def roles(self) -> frozenset[str]:
        return frozenset(sheet_role(pn) for pn in self.planned)

    @property
    def outputs(self) -> tuple[PlannedOutput, ...]:
        """The planned sheets, one output of each part, in part-number order."""
        return tuple(PlannedOutput(sheet_role(pn), pn) for pn in sorted(self.planned))


def plan_sheets(
    record: Record,
    interfaces: Loaded[InterfacesFile],
    product: tuple[BenchhandConfig | None, Mapping[str, Any]],
    version: tuple[str, str],
) -> SheetRun:
    """The sheets the build plans before dispatch, from the ``record`` and its ``interfaces.toml`` the build read
    once, ``product``'s ``benchhand.toml`` and materials by key, and the ``version``'s semver (never its tag name, which a
    tag prefix makes too long for the title block's Rev. cell) and commit date."""
    settings, materials = product
    defaults = settings.drawing if settings is not None else None
    dumped = None if defaults is None else defaults.model_dump(mode="json", by_alias=True, exclude_none=True)
    record = replace(record, interfaces=interfaces.model.root if interfaces.model is not None else {})
    run = SheetRun()
    for pn, part in made_parts(record.parts):
        if part.drawing is None:
            continue
        why = _no_defaults(pn) if dumped is None else _unplanned(pn, part, record, interfaces)
        if why is not None or dumped is None:
            run.results[pn] = why or _no_defaults(pn)
            continue
        _plan_part(run, record, (pn, part), dumped, _title(part, materials, version))
    return run


def _plan_part(
    run: SheetRun,
    record: Record,
    subject: tuple[str, PartFile],
    defaults: dict[str, Any],
    block: dict[str, Any],
) -> None:
    """Plan the sheet of the part ``subject`` in ``run``, or record why none is drawn: a value no sheet holds
    (:func:`_unfit`)."""
    pn, part = subject
    drawing = _drawing_with_notes(run, pn, part, record)
    unfit = _unfit(pn, block, drawing, defaults)
    if unfit is not None:
        run.results[pn] = unfit
        run.clearances.pop(pn, None)
        return
    stated = _fits(pn, part, record)
    run.planned[pn] = {
        "operation": _OPERATION,
        "pn": pn,
        "drawing": drawing,
        "defaults": defaults,
        "title_block": block,
        **({"fits": [each.request() for each in stated]} if stated else {}),
    }
    run.limits[pn] = list(fits.drawn_limits(stated, fits.fitted_sizes(part, stated)))


def _drawing_with_notes(run: SheetRun, pn: str, part: PartFile, record: Record) -> dict[str, Any]:
    """The request's ``drawing``: the part's table with the note of each clearance-only fit on it after the table's own
    notes (ruling D14), whose positions ``run.clearances`` records."""
    assert part.drawing is not None  # only a part with a [drawing] table is planned
    drawing = part.drawing.model_dump(mode="json", by_alias=True, exclude_none=True)
    noted = _clearance_notes(pn, record)
    if noted:
        own = list(drawing.get("notes") or ())
        run.clearances[pn] = list(enumerate(noted, start=len(own) + 1))
        drawing["notes"] = [*own, *(each.note() for each in noted)]
    if drawing.get("notes"):
        drawing["notes"] = [_normalised_note(each) for each in drawing["notes"]]
    return drawing


def _normalised_note(note: Any) -> Any:
    """``note`` with its text in normalization form C, as a sheet paints it and the record checks measured it."""
    text = note.get("text") if isinstance(note, dict) else None
    return note | {"text": normalised(text)} if isinstance(text, str) else note


def _title(part: PartFile, materials: Mapping[str, Any], version: tuple[str, str]) -> dict[str, Any]:
    """The title block fields of the part and the version: the material by its name in ``materials.toml``, as the
    part's key when the file has none for it."""
    material = materials.get(part.material) if part.material else None
    name = getattr(material, "name", None) or part.material or ""
    revision, date = version
    block = {"title": part.title, "material": name, "revision": revision, "date": date}
    if part.finish:
        block["finish"] = part.finish
    return {key: normalised(value) for key, value in block.items()}


def _unfit(
    pn: str, block: Mapping[str, str], drawing: Mapping[str, Any], defaults: Mapping[str, Any]
) -> CheckResult | None:
    """``fail`` with the record checks' code when the sheet's request holds a value no part sheet holds
    (``benchhand_core.drawing.cellfit``): a title block value its cell can't hold even shrunk and wrapped, or past
    the wire's bound, a character the sheet's font doesn't paint, a stated scale of the sheet or a view that the sheet
    doesn't draw, or notes past the annotation model's bounds, the clearance-only fits' counted. The record checks
    refuse each where it is written or saved; this keeps a version saved before them from failing as a drawing."""
    texts = {key: value for key, value in block.items() if key in cellfit.CELLS}
    policies = defaults.get("tolerance_policies") or {}
    policy = policies.get(drawing.get("tolerance_policy") or defaults.get("general_tolerance_policy"))
    tolerance = cellfit.tolerance_text(policy) if isinstance(policy, Mapping) else None
    if tolerance is not None:
        texts["general_tolerances"] = tolerance
    for key, text in texts.items():
        found = cellfit.cell_problem(key, text)
        if found is not None:
            message = f"{pn}: the sheet isn't drawn: its {cellfit.CELLS[key].label} {found.text}"
            return _result(pn, CheckResultStatus.fail, found.code, message[:_MESSAGE_MAX], {"field": key})
    return (
        _sheet_unsupported(pn, drawing, defaults)
        or _scale_unfit(pn, drawing, defaults)
        or _notes_unfit(pn, drawing)
    )


def _sheet_key(table: object, key: str) -> object:
    """``table[key]`` when ``table`` is a table, else None."""
    return table.get(key) if isinstance(table, Mapping) else None


def _sheet_unsupported(
    pn: str, drawing: Mapping[str, Any], defaults: Mapping[str, Any]
) -> CheckResult | None:
    """``unknown`` with ``drawing.unsupported`` for a sheet orientation or size the layer doesn't draw, each key the
    part's ``[drawing.sheet]`` states, else the defaults' ``default_sheet``, as the kernel reads them: the save refuses
    such a value (bead bhn-tokcz), so only a version saved before it holds one, and its sheet isn't drawn, nothing is
    credited and a release may waive it, as when the kernel refuses it."""
    sheet = {
        key: _sheet_key(drawing.get("sheet"), key) or _sheet_key(defaults.get("default_sheet"), key)
        for key in ("orientation", "sizes")
    }
    found = next(cellfit.sheet_table_problems(sheet, ("sheet",)), None)
    if found is None:
        return None
    message = f"{pn}: the layer can't draw the sheet, so {sheet_role(pn)} isn't written: its {found.field} {found.why}"
    report = {"field": found.field}
    return _result(pn, CheckResultStatus.unknown, UNSUPPORTED, message[:_MESSAGE_MAX], report)


def _scale_unfit(pn: str, drawing: Mapping[str, Any], defaults: Mapping[str, Any]) -> CheckResult | None:
    """``drawing.over_budget`` for the first stated scale the sheet doesn't draw: the part's sheet's, else the
    defaults', then each view's (``cellfit.stated_scales``)."""
    stated = dict(cellfit.stated_scales(drawing))
    sheet_at = ("drawing", "sheet", "scale")
    if not stated.get(sheet_at):
        stated[sheet_at] = (defaults.get("default_sheet") or {}).get("scale")
    for at, scale in sorted(stated.items(), key=lambda each: each[0] != sheet_at):
        why = cellfit.scale_problem(scale) if isinstance(scale, str) else None
        if why is not None:
            where = "scale" if at == sheet_at else f"view {at[2]}'s scale"
            message = f"{pn}: the sheet isn't drawn: its {where} {why}"
            report = {"field": "scale" if at == sheet_at else f"views[{at[2]}].scale"}
            return _result(pn, CheckResultStatus.fail, cellfit.OVER_BUDGET, message[:_MESSAGE_MAX], report)
    return None


def _notes_unfit(pn: str, drawing: Mapping[str, Any]) -> CheckResult | None:
    """The first of the request's notes, the clearance-only fits' among them, that a sheet can't hold."""
    notes = drawing.get("notes") or ()
    why = cellfit.notes_count_problem(len(notes))
    if why is not None:
        message = f"{pn}: the sheet isn't drawn: its notes, the [drawing] table's and its clearance-only fits', {why}"
        return _result(
            pn, CheckResultStatus.fail, cellfit.OVER_BUDGET, message[:_MESSAGE_MAX], {"field": "notes"}
        )
    for index, note in enumerate(notes):
        text = note.get("text") if isinstance(note, Mapping) else None
        found = cellfit.note_problem(text) if isinstance(text, str) else None
        if found is not None:
            message = f"{pn}: the sheet isn't drawn: [drawing] note {index + 1} {found.text}"
            report = {"field": f"notes[{index}].text"}
            return _result(pn, CheckResultStatus.fail, found.code, message[:_MESSAGE_MAX], report)
    return None


def _no_defaults(pn: str) -> CheckResult:
    message = (
        f"{pn}: the sheet isn't drawn: benchhand.toml has no [drawing] table, whose projection, standards, sheet "
        "sizes and tolerance policies every part sheet takes"
    )
    return _result(pn, CheckResultStatus.unknown, UNSUPPORTED, message, {"field": "benchhand.toml [drawing]"})


def _unplanned(
    pn: str, part: PartFile, record: Record, interfaces: Loaded[InterfacesFile]
) -> CheckResult | None:
    """Why ``pn``'s sheet can't be planned from its version's ``interfaces``, or None when it can."""
    if interfaces.model is None:
        return _interfaces_invalid(pn, part, record, interfaces)
    return _unsupported(pn, part, record)


def _interfaces_invalid(
    pn: str, part: PartFile, record: Record, interfaces: Loaded[InterfacesFile]
) -> CheckResult | None:
    """``record.schema`` with the file's findings when the pinned ``interfaces.toml`` breaks its contract and an
    entry of it names this part, or the file can't be read for its ends, and the part's table has a size dimension:
    no fit of the file is known, so none is taken as absent. None when the file can't touch the part's sizes."""
    named = _named_parts(interfaces.document, record)
    if not _sized(part) or (named is not None and pn not in named):
        return None
    kept = interfaces.findings[:_SCHEMA_FINDINGS_MAX]
    first = kept[0].message if kept else "it breaks its contract"
    message = (
        f"{pn}: the sheet isn't drawn: {interfaces.path} breaks its contract, so whether a fit interface names a "
        f"feature this sheet sizes isn't known: {first}"
    )
    found = [{"code": each.code, "path": each.path, "message": each.message[:_MESSAGE_MAX]} for each in kept]
    report = {"file": interfaces.path, "findings": found}
    return _result(pn, CheckResultStatus.unknown, RECORD_SCHEMA, message[:_MESSAGE_MAX], report)


def _named_parts(document: Mapping[str, Any] | None, record: Record) -> set[str] | None:
    """Each part an end of the parsed ``interfaces.toml`` ``document`` names, or None when an entry or an end isn't
    a table with an ``occ``, or an ``occ`` resolves to no part, as every one does when the assembly is invalid: any
    part may be named then (PR #1406 delta review, P0)."""
    if not isinstance(document, Mapping):
        return None
    named: set[str] = set()
    for entry in document.values():
        ends = [entry.get("a"), entry.get("b")] if isinstance(entry, Mapping) else [None]
        for end in ends:
            occ = end.get("occ") if isinstance(end, Mapping) else None
            if not isinstance(occ, str):
                return None
            part = part_of(record, occ)
            if part is None:
                return None
            named.add(part)
    return named


def _sized(part: PartFile) -> bool:
    """Whether the sheet may draw a size: a size dimension of the table, or a feature with a ``size`` none gives,
    whose diameter the drawing provider may add."""
    return bool(fits.sized_features(part)) or bool(fits.unsized_features(part.drawing))


def _unsupported(pn: str, part: PartFile, record: Record) -> CheckResult | None:
    """``drawing.unsupported`` when a size dimension of the part's table falls on a feature that a ``fit`` interface
    names with nothing stated for this part's side, or on an end whose occurrence resolves to no part, or when a fit
    names a feature with a ``size`` that no size dimension gives and the sheet can't carry it on the diameter the
    drawing provider adds (``_fit_on_unsized``), else None."""
    stated, held = fits.part_fits(pn, record.interfaces or {}, lambda occ: part_of(record, occ))
    dimensions = (part.drawing.dimensions if part.drawing is not None else None) or []
    for dimension in dimensions:
        for feature in fits.sized_by(dimension):
            if feature in held:
                interface, why = held[feature]
                message = (
                    f"{pn}: the sheet isn't drawn: the size dimension {dimension.id} falls on {feature}, which the "
                    f"fit interface {interface} names, and {why}"
                )
                report = {"interface": interface, "dimension": dimension.id, "feature": feature}
                return _result(pn, CheckResultStatus.unknown, UNSUPPORTED, message, report)
    named: dict[str, str] = {}
    for each in stated:
        named.setdefault(each.feature, each.interface)
    unheld = _fit_on_unsized(
        pn, part, named, {feature: interface for feature, (interface, _) in held.items()}
    )
    return unheld or _clearance_unnoted(pn, record)


def _clearance_notes(pn: str, record: Record) -> list[fits.ClearanceNote]:
    notes, _ = fits.clearance_notes(pn, record.interfaces or {}, lambda occ: _pinned_part(record, occ))
    return notes


def _pinned_part(record: Record, occ: str) -> str | None:
    """The part of the version an interface end names, or None: an occurrence whose ``pn`` the version holds no part
    of names none. The save records such a dangling occurrence without refusing the version, and a build of some
    parts sends no assembly, so a clearance note never names it as the mate (PR #1627 review r1, P0 4)."""
    pn = part_of(record, occ)
    return pn if pn is not None and pn in record.parts else None


def _clearance_unnoted(pn: str, record: Record) -> CheckResult | None:
    """``drawing.unsupported`` for the first feature of ``pn`` that a fit stating only its clearance names and that
    can't be drawn as its note (:func:`fits.clearance_notes`), else None."""
    _, held = fits.clearance_notes(pn, record.interfaces or {}, lambda occ: _pinned_part(record, occ))
    for feature, (interface, why) in sorted(held.items(), key=lambda each: each[1][0]):
        message = f"{pn}: the sheet isn't drawn: the fit interface {interface} names {feature}, and {why}"
        report = {"interface": interface, "feature": feature}
        return _result(pn, CheckResultStatus.unknown, UNSUPPORTED, message[:_MESSAGE_MAX], report)
    return None


def _fit_on_unsized(
    pn: str, part: PartFile, stated: Mapping[str, str], held: Mapping[str, str]
) -> CheckResult | None:
    """``drawing.unsupported`` for the first feature with a ``size``, in id order, that no size dimension of the
    table gives and that a fit interface names, when the sheet can't carry that fit on the diameter the drawing
    provider adds: the fit states nothing for this part's side (``held``), or the table takes the added id
    ``<feature>_diameter`` (``stated``, each by the first interface that names it). Else the build checks the fit and
    reconciles its painted limits on the added id as on a table dimension (bead bhn-hdcaj.36, D2)."""
    taken = {
        dimension.id for dimension in (part.drawing.dimensions if part.drawing is not None else None) or ()
    }
    for feature in fits.unsized_features(part.drawing):
        if feature in held:
            interface = held[feature]
            why = f"the fit interface {interface} names it and states nothing for this part's side"
        elif feature in stated and f"{feature}_diameter" in taken:
            interface = stated[feature]
            why = (
                f"the fit interface {interface} names it, and the table's dimension {feature}_diameter takes the id "
                "of the diameter that would carry the fit"
            )
        else:
            continue
        message = f"{pn}: the sheet isn't drawn: {feature} has no diameter dimension of the table, and {why}"
        report = {"interface": interface, "feature": feature}
        return _result(pn, CheckResultStatus.unknown, UNSUPPORTED, message, report)
    return None


def _operation(dimension: Any) -> str:
    operation = dimension.operation
    return str(getattr(operation, "value", operation))


def _fits(pn: str, part: PartFile, record: Record) -> list[fits.SideFit]:
    stated, _ = fits.part_fits(pn, record.interfaces or {}, lambda occ: part_of(record, occ))
    return stated


def draw_sheets(
    sheets: Sheets, run: SheetRun, job: Job, parts: tuple[Mapping[str, SheetPart], Callable[[], bool]]
) -> None:
    """Draw, paint and publish each planned sheet whose part is in ``parts``, built or reused, in part-number order,
    each from its STEP and features; a part not there, or every part once ``cancelled``, is ``check.not_run``."""
    sources, cancelled = parts
    for pn in sorted(run.planned):
        source = sources.get(pn)
        if source is None or cancelled():
            why = (
                "the build was cancelled before it"
                if source is not None
                else f"{pn} wasn't built, so nothing"
            )
            message = f"{pn}: the sheet isn't drawn: {why} drew the sheet"
            run.results[pn] = _result(pn, CheckResultStatus.unknown, CHECK_NOT_RUN, message, {})
            continue
        _draw_one(sheets, run, job, (pn, source))
    for pn in sorted(run.planned):
        for fit in run.limits.get(pn, ()):
            run.limit_results[fits.limit_subject(pn, fit.interface)] = _limit_result(run, pn, fit)


def _limit_result(run: SheetRun, pn: str, fit: fits.SideFit) -> CheckResult:
    """``pass`` for limits with a known source that a sheet this build painted was checked to draw, as stated,
    ``unknown`` with ``drawing.limit_unconfirmed`` and the reason for one whose source isn't known, drawn as
    unconfirmed, and ``unknown`` with ``check.not_run`` when no sheet was painted and checked to draw them."""
    subject = fits.limit_subject(pn, fit.interface)
    limits = fit.limits
    assert limits is not None  # a drawn limit is a stated one
    report = {
        "interface": fit.interface,
        "feature": fit.feature,
        "size_mm": limits.size_mm,
        "lower_mm": limits.lower_mm,
        "upper_mm": limits.upper_mm,
    }
    painted = run.painted.get(pn, {}).get((fit.interface, fit.feature))
    if sheet_role(pn) not in run.published or painted is None:
        message = f"{subject}: {sheet_role(pn)} isn't painted, so its limits on {fit.feature} aren't drawn"
        return _limit(subject, CheckResultStatus.unknown, CHECK_NOT_RUN, message, report)
    report["painted"] = painted
    known, source = fit.source
    if known != (not painted.endswith(f" {fits.UNCONFIRMED}")):
        message = (
            f"{subject}: {sheet_role(pn)} paints its limits on {fit.feature} as {painted!r}, not as stated"
        )
        return _limit(subject, CheckResultStatus.unknown, CHECK_NOT_RUN, message[:_MESSAGE_MAX], report)
    if known:
        message = f"{subject}: the limits of {fit.feature} are drawn with their source: {source}"
        return _limit(
            subject, CheckResultStatus.pass_, None, message[:_MESSAGE_MAX], report | {"source": source}
        )
    message = f"{subject}: the limits of {fit.feature} are drawn as unconfirmed, as their source isn't known: {source}"
    report |= {"reason": source}
    return _limit(subject, CheckResultStatus.unknown, LIMIT_UNCONFIRMED, message[:_MESSAGE_MAX], report)


def _limit(
    subject: str, status: CheckResultStatus, code: str | None, message: str, report: Mapping[str, Any]
) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=fits.LIMIT_CHECK,
        subject=subject,
        status=status,
        reason=code,
        message=message,
        report=dict(report),
    )


def _draw_one(sheets: Sheets, run: SheetRun, job: Job, part: tuple[str, SheetPart]) -> None:
    pn, source = part
    unfound = _clearance_unfound(pn, run.clearances.get(pn, ()), source.features)
    if unfound is not None:
        run.results[pn] = unfound
        run.withdrawn.add(pn)
        return
    request = _request(run, job, pn, source)
    if isinstance(request, Finding):
        _refused(run, pn, (request,))
        return
    out_dir, asked = request
    reply = sheets.kernel.draw_sheet(out_dir, asked)
    run.served.add(reply.provider)
    reply = replace(reply, findings=_named(run.clearances.get(pn, ()), reply.findings))
    sheet = reply.sheet
    if sheet is None and _unsupported_only(reply):
        _unsupported_by_kernel(run, pn, reply.findings)
        return
    if sheet is None:
        _refused(run, pn, reply.findings or (_invalid(reply.provider, pn, "no sheet"),))
        return
    axes = fits.axis_features(source.features or b"", pn)
    mismatch = _mismatch(sheet, asked, reply.annotations, reply.features, axes=axes) or _clearance_unpainted(
        sheet, run.clearances.get(pn, ())
    )
    if mismatch is not None:
        _refused(run, pn, (_invalid(reply.provider, pn, mismatch),))
        return
    run.painted[pn] = _painted_fits(sheet, asked, reply.annotations, axes)[1]
    try:
        pdf = sheets.paint(sheet)
    except SheetRefusedError as refusal:
        found = tuple(error(each.code, sheet_role(pn), each.message, subject=pn) for each in refusal.findings)
        _refused(run, pn, found)
        return
    _publish(run, job, (pn, sheet), pdf)


def _clearance_unfound(
    pn: str, clearances: Sequence[tuple[int, fits.ClearanceNote]], document: bytes | None
) -> CheckResult | None:
    """``drawing.unsupported`` for the first clearance note whose feature ``pn``'s verified features ``document``
    doesn't hold, else None. The drawing provider reads a note's ``reference`` as a datum label first, so an end that
    names the feature ``A`` would be flagged by datum A's feature (PR #1627 review r1, P0 3): the literal feature is
    looked up before the note is sent. A document the contract refuses, or with no entry for ``pn``, holds none."""
    if not clearances:
        return None
    held = _feature_ids(pn, document)
    for _, note in clearances:
        if note.feature in held:
            continue
        message = (
            f"{pn}: the sheet isn't drawn: the fit interface {note.interface} names {note.feature}, which {pn}'s "
            "verified features.json doesn't hold, so no clearance note can be flagged by it"
        )
        report = {"interface": note.interface, "feature": note.feature}
        return _result(pn, CheckResultStatus.unknown, UNSUPPORTED, message[:_MESSAGE_MAX], report)
    return None


def _feature_ids(pn: str, document: bytes | None) -> frozenset[str]:
    """The feature ids ``pn``'s entry of the features ``document`` holds, none when it can't be read."""
    if document is None:
        return frozenset()
    try:
        parsed = FeaturesDocument.model_validate_json(document, strict=True)
    except ValidationError:
        return frozenset()
    entry = parsed.parts.get(pn)
    return frozenset(entry.features) if entry is not None else frozenset()


def _request(
    run: SheetRun, job: Job, pn: str, source: SheetPart
) -> tuple[Path, KernelDrawSheetInput] | Finding:
    """The request of ``pn``'s sheet, with its features copied into the new folder ``sheets/<PN>/`` and the
    provider's new ``outDir`` below it, or the finding that says why there is none."""
    if source.features is None:
        message = f"{pn} has a [drawing] table, and its build gave no features.json for the sheet to resolve it from"
        return error(REQUEST_INVALID, part_file(pn), message, subject=pn)
    base = f"{SHEETS_OUT}/{pn}"
    folder = make_new_job_folder(job, base)
    if isinstance(folder, Finding):
        return folder
    features = publish_in_job(job, f"{base}/features.json", source.features)
    if isinstance(features, Finding):
        return features
    out_dir = make_new_job_folder(job, f"{base}/out")
    if isinstance(out_dir, Finding):
        return out_dir
    step, step_sha256 = source.step
    value = {
        **run.planned[pn],
        "step": {"path": str(step), "sha256": step_sha256},
        "features": {"path": str(features), "sha256": hashlib.sha256(source.features).hexdigest()},
    }
    try:
        return out_dir, KernelDrawSheetInput.model_validate(value)
    except ValidationError as failure:
        message = f"{pn}'s sheet can't be sent to its kernel: {failure.errors()[0]['msg']}"
        return error(REQUEST_INVALID, part_file(pn), message[:_MESSAGE_MAX], subject=pn)


def _mismatch(
    sheet: Mapping[str, Any],
    asked: KernelDrawSheetInput,
    annotations: Mapping[str, Any] | None,
    features: Collection[str],
    *,
    axes: Collection[str] = (),
) -> str | None:
    """Why the returned ``sheet`` isn't the one asked for: another part, revision or date in its title block, or a
    diameter added for a fit that the provider sent without negotiating ``fit-diameter`` (``features``), or further
    sheets without ``multi-sheet``, or views other than the table's (:func:`_views_misplaced`); each sheet's title
    block is held to the part, revision and date. ``axes``
    are the part's bore and shaft features (``fits.axis_features``)."""
    wanted = {
        "identification_number": asked.pn,
        "revision": asked.title_block.revision,
        "date_of_issue": asked.title_block.date,
    }
    if sheet.get("pn") != asked.pn:
        return f"a sheet of {sheet.get('pn')!r}, not of {asked.pn}"
    if sheet.get("sheets") and MULTI_SHEET not in features:
        return f"a drawing of several sheets from a provider that didn't negotiate {MULTI_SHEET}"
    for each in _sheets(sheet):
        fields = {
            field.get("key"): field.get("value")
            for field in each.get("fields") or []
            if isinstance(field, Mapping)
        }
        for key, value in wanted.items():
            if fields.get(key) != value:
                return f"a sheet whose {key} reads {fields.get(key)!r}, not {value!r}"
    return (
        _views_misplaced(sheet, asked)
        or _added_unnegotiated(asked, features, axes)
        or _fit_unpainted(sheet, asked, annotations, axes)
    )


def _drawn_views(sheet: Mapping[str, Any]) -> dict[str, list[int]]:
    """The number of each sheet that draws each view, by the view's id, sheet 1 first."""
    drawn: dict[str, list[int]] = {}
    for number, each in enumerate(_sheets(sheet), start=1):
        for view in each.get("views") or []:
            if isinstance(view, Mapping):
                drawn.setdefault(str(view.get("id")), []).append(number)
    return drawn


def _views_misplaced(sheet: Mapping[str, Any], asked: KernelDrawSheetInput) -> str | None:
    """Why the drawing's views aren't the request's, or None: each view the table names drawn once, on any of its
    sheets, and none it doesn't name, and each view whose record names a ``sheet`` on that sheet (bead bhn-ap1t7, PR
    #1780 review r1). So a reply that leaves a view out, draws it twice or moves a pinned view is never painted."""
    drawn = _drawn_views(sheet)
    requested = {view.id: view.sheet for view in asked.drawing.views or ()}
    unnamed = [view_id for view_id in drawn if view_id not in requested]
    if unnamed:
        return f"a drawing of the view {unnamed[0]!r}, which the table doesn't name"
    for view_id, number in requested.items():
        numbers = drawn.get(view_id, [])
        if len(numbers) != 1:
            return f"a drawing of the view {view_id!r} {len(numbers)} times, not once"
        if number is not None and numbers != [number]:
            return f"a drawing of the view {view_id!r} on sheet {numbers[0]}, not on sheet {number}"
    return None


def _added_unnegotiated(
    asked: KernelDrawSheetInput, features: Collection[str], axes: Collection[str]
) -> str | None:
    """Why the reply can't be credited with the diameters the request's fits make the kernel add, or None: the
    provider didn't negotiate ``fit-diameter``, so the host doesn't read a diameter it adds as the host's own
    protocol says (a binding the reply gets right isn't enough; PR #1527 delta review, P2)."""
    added = [each.id for each in _added_requests(asked.drawing, _requested_fits(asked), axes)]
    if not added or FIT_DIAMETER in features:
        return None
    return (
        f"a sheet that adds the diameter {', '.join(sorted(added))} for a fit, from a provider that "
        f"didn't negotiate {FIT_DIAMETER}"
    )


def _fit_unpainted(
    sheet: Mapping[str, Any],
    asked: KernelDrawSheetInput,
    annotations: Mapping[str, Any] | None,
    axes: Collection[str] = (),
) -> str | None:
    """Why the sheet doesn't paint each fit the request sent exactly after each size dimension on its feature, or
    None when it does: each such size paints one value, its size followed by the fit and nothing else, and a fit on
    a size no sheet draws a fit after, such as a radius, is a refusal, never a sheet. So a provider that drew no fit,
    another class or other limits is never credited with the request's. A diameter the kernel adds to carry a fit is
    credited only on the feature the reply's ``annotations`` model says it measures (:func:`_added_unbound`)."""
    return _painted_fits(sheet, asked, annotations, axes)[0]


def _painted_fits(
    sheet: Mapping[str, Any],
    asked: KernelDrawSheetInput,
    annotations: Mapping[str, Any] | None,
    axes: Collection[str] = (),
) -> tuple[str | None, dict[tuple[str, str], str]]:
    """Why the sheet doesn't paint the request's fits (:func:`_fit_unpainted`), or None, with the value each fit
    is painted in, by its interface and feature (one interface's two ends are two fits), once checked."""
    named = _requested_fits(asked)
    values = _painted_values(sheet)
    painted: dict[tuple[str, str], str] = {}
    extra = _added_requests(asked.drawing, named, axes)
    added = {each.id for each in extra}
    dimensions = [*(asked.drawing.dimensions or ()), *extra]
    ids = Counter(each.id for each in dimensions)
    for dimension in dimensions:
        found = [fit for feature in fits.sized_by(dimension, axes) for fit in named.get(feature, ())]
        if not found:
            continue
        if ids[dimension.id] > 1:
            # Painted values are found by owner id, so two dimensions of one id would share one callout.
            return (
                f"a request of {ids[dimension.id]} dimensions with the id {dimension.id}, which carries a fit",
                {},
            )
        why = _dimension_unpainted(dimension, found, values.get(dimension.id, []))
        if why is None and dimension.id in added:
            why = _added_unbound(dimension, values[dimension.id][0], annotations)
        if why is not None:
            return why, {}
        painted |= {(fit.interface, fit.feature): values[dimension.id][0] for fit in found}
    carried = {feature for dimension in dimensions for feature in fits.sized_by(dimension, axes)}
    why = _fit_uncarried(asked.drawing, named, carried)
    return (why, {}) if why is not None else (None, painted)


def _fit_uncarried(
    drawing: ProjectPartDrawing, named: Mapping[str, Any], carried: Collection[str]
) -> str | None:
    """Why a fit the request sends on a feature its table names only by a size that carries no fit is painted
    nowhere, or None: a ``length`` of the feature between its ends, or a ``thickness`` from its floor, whose fit
    follows the feature's diameter, and no dimension of the request or diameter the kernel adds sizes it
    (``carried``). A provider that paints the length or the thickness bare is never credited with the fit (PR #1537
    delta review, P0)."""
    for dimension in drawing.dimensions or ():
        for feature in dimension.features:
            if (
                feature in named
                and feature not in carried
                and _operation(dimension) in ("length", "thickness")
            ):
                interfaces = ", ".join(sorted({fit.interface for fit in named[feature]}))
                return (
                    f"a sheet for the fit {interfaces} on {feature}, which the request names only by its "
                    f"{_operation(dimension)} {dimension.id}, and no diameter carries the fit"
                )
    return None


def _added_unbound(
    dimension: DimensionRequest, text: str, annotations: Mapping[str, Any] | None
) -> str | None:
    """Why the reply's annotation model doesn't bind the added diameter ``dimension``, painted as ``text``, to its
    feature, or None. The painted list finds a value by its owner id only, so a provider could paint the requested
    fit under ``<feature>_diameter`` on another bore (PR #1527 review r1, P0). So exactly one ``diameter`` of the
    model measures that feature alone, exactly one entry takes the added id, they are the same entry, and its text is
    the painted value."""
    (feature,) = dimension.features
    entries = [each for each in (annotations or {}).get("dimensions") or () if isinstance(each, Mapping)]
    measuring = [
        each for each in entries if each.get("operation") == "diameter" and each.get("features") == [feature]
    ]
    owned = [each for each in entries if each.get("id") == dimension.id]
    if len(measuring) != 1 or len(owned) != 1 or measuring[0] is not owned[0]:
        return (
            f"a sheet whose annotation model has {len(measuring)} diameters of {feature} and {len(owned)} "
            f"dimensions {dimension.id}, so the fit on the diameter it adds isn't bound to {feature}"
        )
    if owned[0].get("text") != text:
        return f"a sheet whose annotation model reads {dimension.id} as {owned[0].get('text')!r}, not the painted {text!r}"
    return None


def _added_requests(
    drawing: ProjectPartDrawing, named: Collection[str], axes: Collection[str]
) -> list[DimensionRequest]:
    """The diameters the drawing provider adds that carry a fit of ``named``, as the dimensions it adds them as."""
    return [
        DimensionRequest.model_validate({"id": added, "operation": "diameter", "features": [feature]})
        for feature, added in fits.added_diameters(drawing, named, axes).items()
    ]


def _requested_fits(asked: KernelDrawSheetInput) -> dict[str, list[Any]]:
    """The request's fits, by the feature each names."""
    named: dict[str, list[Any]] = {}
    for each in asked.fits or ():
        fit = getattr(each, "root", each)
        named.setdefault(fit.feature, []).append(fit)
    return named


def _dimension_unpainted(dimension: Any, named: Sequence[Any], painted: Sequence[str]) -> str | None:
    """Why the size ``dimension``'s ``painted`` values aren't one value carrying every fit ``named`` on its
    features exactly, or None."""
    operation = _operation(dimension)
    interfaces = ", ".join(sorted({fit.interface for fit in named}))
    if operation not in fits.CHECKED_OPERATIONS:
        return f"a sheet for the fit {interfaces} on its {operation} {dimension.id}, which no sheet draws a fit after"
    if len(painted) != 1:
        return f"a sheet that paints no fit {interfaces} after its size {dimension.id}: {len(painted)} values"
    for fit in named:
        if not fits.paints(fit, operation, painted[0]):
            return f"a sheet that paints no fit {fit.interface} after its size {dimension.id}: {painted[0]!r}"
    return None


def _clearance_unpainted(
    sheet: Mapping[str, Any], clearances: Sequence[tuple[int, fits.ClearanceNote]]
) -> str | None:
    """Why the sheet doesn't paint each clearance-only fit's note as the request sent it, or None (ruling D14): the
    notes list paints one row at its number, the request's position plus one, as "Dimensions in mm." is note 1, and
    that row is its text; and its flag, ``note_flag_<position>``, paints that number alone inside one square frame
    (:func:`_flag_unframed`). So a sheet that drops the note or its flag, names another clearance or mate, or paints a
    second, contradicting row at its number (PR #1627 review r1, P0 1), is never credited with the fit. Where the flag
    stands is the drawing provider's own check: the painted list holds no geometry of the feature."""
    items = _annotated(sheet)
    for position, note in clearances:
        number = str(position + 1)
        listed = [
            each.get("text")
            for each in items
            if (each.get("kind"), each.get("role"), each.get("owner")) == ("text", "note", "notes")
            and str(each.get("text")).startswith(f"{number}. ")
        ]
        if listed != [f"{number}. {note.text}"]:
            return (
                f"a sheet whose notes list paints {listed} at {number}, not one note {number}. {note.text!r}"
            )
        flag = f"note_flag_{position}"
        why = _flag_unframed(items, flag, number)
        if why is not None:
            return f"a sheet whose flag {flag} of the {note.interface} clearance note {why}"
    return None


def _flag_unframed(items: Sequence[Mapping[str, Any]], flag: str, number: str) -> str | None:
    """Why the ``flag`` items don't paint ``number`` alone inside one square frame (ISO 7083), or None. The host
    painter places the two independently, so a loose number by an empty frame is never read as a flag (PR #1627
    review r1, P0 2)."""
    numbers = [
        each
        for each in items
        if each.get("owner") == flag and (each.get("kind"), each.get("role")) == ("text", "note")
    ]
    frames = [
        each
        for each in items
        if each.get("owner") == flag and (each.get("kind"), each.get("role")) == ("rect", "frame")
    ]
    painted = [each.get("text") for each in numbers]
    if painted != [number] or len(frames) != 1:
        return f"paints {painted} in {len(frames)} frames, not {number} in one"
    frame, text = _box(frames[0]), _box(numbers[0])
    if frame is None or text is None:
        return "paints its number or its frame with no box"
    if abs((frame[2] - frame[0]) - (frame[3] - frame[1])) > _FLAG_SLACK_MM:
        return "paints a frame that isn't square"
    held = (
        text[0] >= frame[0] - _FLAG_SLACK_MM
        and text[1] >= frame[1] - _FLAG_SLACK_MM
        and text[2] <= frame[2] + _FLAG_SLACK_MM
        and text[3] <= frame[3] + _FLAG_SLACK_MM
    )
    return None if held else f"paints its number {number} outside its frame"


def _box(item: Mapping[str, Any]) -> tuple[float, float, float, float] | None:
    """The item's box as (x0, y0, x1, y1), or None when it has none of finite numbers."""
    box = item.get("box")
    if not isinstance(box, Mapping):
        return None
    sides = [box.get(key) for key in ("x0", "y0", "x1", "y1")]
    numbers = [float(each) for each in sides if isinstance(each, int | float) and not isinstance(each, bool)]
    if len(numbers) != 4 or not all(map(math.isfinite, numbers)):
        return None
    x0, y0, x1, y1 = numbers
    return (x0, y0, x1, y1) if x0 <= x1 and y0 <= y1 else None


_NOTE_FINDING = re.compile(r"note (\d+)\b")


def _named(
    clearances: Sequence[tuple[int, fits.ClearanceNote]], findings: Sequence[Finding]
) -> tuple[Finding, ...]:
    """``findings``, each that names the note a clearance-only fit is drawn as, ``note <position>``, named by its
    interface and feature instead, so the refusal names the fit, not a note the table doesn't hold."""
    by_position = {position: note for position, note in clearances}
    named: list[Finding] = []
    for each in findings:
        found = _NOTE_FINDING.match(each.message)
        note = by_position.get(int(found.group(1))) if found is not None else None
        if found is None or note is None:
            named.append(each)
            continue
        message = f"interface {note.interface} {note.feature}: its clearance {each.message}"
        named.append(each.model_copy(update={"message": message[:_MESSAGE_MAX]}))
    return tuple(named)


def _sheets(sheet: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Sheet 1, the list itself, then each further sheet of a drawing of several (drawing/sheet 0.5.0)."""
    further = sheet.get("sheets") or []
    return [sheet, *(each for each in further if isinstance(each, Mapping))]


def _annotated(sheet: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Every item sheet 1 paints, then each further sheet's annotations, its border and title block left out: an
    annotation may stand on any sheet, and a further sheet's title block repeats sheet 1's values (bead bhn-ap1t7)."""
    items = [each for each in sheet.get("items") or [] if isinstance(each, Mapping)]
    for further in _sheets(sheet)[1:]:
        own = [each for each in further.get("items") or [] if isinstance(each, Mapping)]
        items += annotation_items(own)
    return items


def _painted_values(sheet: Mapping[str, Any]) -> dict[str, list[str]]:
    """Each painted value text of the drawing, on any of its sheets, by its owner."""
    values: dict[str, list[str]] = {}
    for item in _annotated(sheet):
        if item.get("kind") == "text" and item.get("role") == "value":
            values.setdefault(str(item.get("owner")), []).append(str(item.get("text")))
    return values


def _publish(run: SheetRun, job: Job, drawn: tuple[str, Mapping[str, Any]], pdf: bytes) -> None:
    pn, sheet = drawn
    role = sheet_role(pn)
    try:
        published = publish_in_job(job, role, pdf)
    except FileExistsError:
        message = f"{role} already holds an entry before the build published it, so nothing is written there"
        published = error(PATH_REFUSED, role, message, subject=pn)
    if isinstance(published, Finding):
        _refused(run, pn, (published,))
        return
    sha256 = hashlib.sha256(pdf).hexdigest()
    run.published[role] = (sha256, len(pdf))
    page = sheet.get("page") or {}
    count = 1 + len(sheet.get("sheets") or [])
    sheets = f" on {count} sheets" if count > 1 else ""
    message = f"{pn}: {role} is painted{sheets} on {page.get('size')} at {sheet.get('scale')}, with sheet.json attached"
    report = {"role": role, "sha256": sha256, "size": page.get("size"), "scale": sheet.get("scale")}
    scale = (run.planned[pn]["drawing"].get("sheet") or {}).get("scale") or run.planned[pn]["defaults"].get(
        "default_sheet", {}
    ).get("scale", "auto")
    report["scale_chosen_by"] = "auto" if scale == "auto" else "table"
    texture = run.planned[pn]["drawing"].get("surface_texture") or {}
    if "open" in texture:
        message = f'{message}; its surface texture is open, drawn as "Surface texture: not specified": {texture["open"]}'
        report["texture_open"] = texture["open"]
        run.results[pn] = _result(pn, CheckResultStatus.unknown, TEXTURE_OPEN, message[:_MESSAGE_MAX], report)
        return
    run.results[pn] = _result(pn, CheckResultStatus.pass_, None, message, report)


def layout_action(finding: Finding) -> Finding:
    """``finding`` with the action that says how to lay the sheet out when it is one of layout or of a feature no
    view sees, unless it names one of its own: never one that changes the design (bead bhn-y9xhv)."""
    if finding.action is not None:
        return finding
    if _UNSEEN.search(finding.message):
        seen = UNSEEN_ACTION if _SECTION_SEEN.search(finding.message) else ORTHOGRAPHIC_ACTION
        return finding.model_copy(update={"action": seen})
    action = _LAYOUT_ACTIONS.get(finding.code)
    return finding if action is None else finding.model_copy(update={"action": action})


def _reported(findings: Sequence[Finding]) -> list[dict[str, str]]:
    return [
        {"code": each.code, "message": each.message} | ({"action": each.action} if each.action else {})
        for each in findings
    ]


def _with_action(message: str, findings: Sequence[Finding]) -> str:
    action = next((each.action for each in findings if each.action), None)
    return f"{message}; to fix it: {action}" if action else message


def _unsupported_only(reply: KernelSheet) -> bool:
    """Whether the kernel refused the sheet only because it can't draw what the table asks for: every finding of its
    own refusal is ``drawing.unsupported``."""
    return reply.refused and bool(reply.findings) and all(each.code == UNSUPPORTED for each in reply.findings)


def _unsupported_by_kernel(run: SheetRun, pn: str, findings: Sequence[Finding]) -> None:
    """``pn``'s sheet ``unknown`` with ``drawing.unsupported`` and the kernel's findings, and its PDF withdrawn from
    the plan, as a sheet the plan holds back is: the layer can't draw what the table asks for, which a release
    waives (O11). Nothing is credited, and the build's findings don't carry them, so the build isn't failed."""
    kept = [layout_action(each.model_copy(update={"subject": pn})) for each in findings[:_FINDINGS_MAX]]
    message = f"{pn}: the layer can't draw the sheet, so {sheet_role(pn)} isn't written: {kept[0].message}"
    message = _with_action(message, kept)
    report = {"findings": _reported(kept)}
    run.results[pn] = _result(pn, CheckResultStatus.unknown, UNSUPPORTED, message[:_MESSAGE_MAX], report)
    run.withdrawn.add(pn)


def _refused(run: SheetRun, pn: str, findings: Sequence[Finding]) -> None:
    """Fail ``pn``'s sheet with ``findings``, which the build's findings carry too."""
    kept = [layout_action(each.model_copy(update={"subject": pn})) for each in findings[:_FINDINGS_MAX]]
    codes = ", ".join(dict.fromkeys(each.code for each in kept))
    message = f"{pn}: the sheet is refused, so {sheet_role(pn)} isn't written: {codes}: {kept[0].message}"
    message = _with_action(message, kept)
    report = {"findings": _reported(kept)}
    run.results[pn] = _result(pn, CheckResultStatus.fail, kept[0].code, message[:_MESSAGE_MAX], report)
    run.findings.extend(kept)


def _invalid(provider: str, subject: str, why: str) -> Finding:
    message = f"the kernel/inspect draw_sheet reply of {provider} has {why}"
    return error(REPLY_INVALID, provider, message[:_MESSAGE_MAX], subject=subject)


def _result(
    pn: str, status: CheckResultStatus, code: str | None, message: str, report: Mapping[str, Any]
) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check=CHECK,
        subject=pn,
        status=status,
        reason=code,
        message=message,
        report=dict(report) or None,
    )


def credited(run: SheetRun, measured: Sequence[Measured], kept: Collection[str]) -> list[CheckResult]:
    """Each sheet's result, with a ``pass`` whose role the measurement doesn't find holding the bytes this build
    published there, or whose part isn't among those ``kept`` built or reused, as one whose STEP or features
    document isn't the verified file any more, ``unknown`` with ``build.output_changed``: no sheet is credited that
    the build doesn't hold, or that was drawn from evidence it doesn't hold."""
    found = {each.output.role: each.found for each in measured}
    results: list[CheckResult] = []
    lost: dict[str, str] = {}
    for pn, result in sorted(run.results.items()):
        role = sheet_role(pn)
        row = found.get(role)
        held = row is not None and (row.get("sha256"), row.get("size")) == run.published.get(role)
        if role in run.published and not held:
            lost[pn] = f"{pn}: {role} isn't the file the build painted any more"
        elif role in run.published and pn not in kept:
            lost[pn] = (
                f"{pn}: its STEP or features document isn't the verified file the sheet was drawn from any more"
            )
        results.append(uncredited(pn, f"{lost[pn]}, so its sheet isn't credited") if pn in lost else result)
    for subject, result in sorted(run.limit_results.items()):
        pn = subject.partition("/")[0]
        results.append(uncredited_limit(subject, lost[pn]) if pn in lost else result)
    return results


def uncredited(pn: str, why: str) -> CheckResult:
    """``pn``'s sheet ``unknown`` with ``build.output_changed`` and ``why``: its pass is withdrawn."""
    return _result(
        pn, CheckResultStatus.unknown, OUTPUT_CHANGED, why[:_MESSAGE_MAX], {"role": sheet_role(pn)}
    )


def uncredited_limit(subject: str, why: str) -> CheckResult:
    """The ``drawing.limit_source`` result on ``subject`` ``unknown`` with ``build.output_changed``: the sheet that
    draws its limits isn't credited, for ``why``."""
    message = f"{why}, so the limits it draws aren't credited"
    return _limit(subject, CheckResultStatus.unknown, OUTPUT_CHANGED, message[:_MESSAGE_MAX], {})


def sheet_of(name: str, outcome: HookOutcome | ProviderFailure, features: frozenset[str]) -> KernelSheet:
    """The sheet of the hook's ``outcome`` on the provider ``name``, which negotiated ``features``: the painted
    list of a reply whose coverage is ``pass``, as its JSON, with those features; the findings of a sheet the kernel refused; or the finding of a failed call, a refusal of
    the request, or a reply that answers another operation or breaks its contract."""
    hooked = failed(outcome) if isinstance(outcome, ProviderFailure) else outcome
    raw: Any = (hooked.result or {}).get("output") if hooked.failure is None else None
    if raw is not None and violations(_INSPECT_OUTPUT, raw):
        return KernelSheet(name, findings=(_invalid(name, _OPERATION, "an output its contract refuses"),))
    answer = answer_inspect(KernelReply(hooked, name), _OPERATION, _OPERATION)
    if answer.refused:
        return KernelSheet(name, findings=answer.findings, refused=True)
    output = answer.output
    if (
        raw is not None
        and isinstance(output, KernelDrawSheetOutput)
        and isinstance(output.values, KernelDrawSheetValues1)
        and hooked.coverage == "pass"
    ):
        return KernelSheet(
            name,
            sheet=raw["values"]["sheet"],
            annotations=raw["values"]["annotations"],
            features=features,
        )
    return KernelSheet(name, findings=answer.findings or (_invalid(name, _OPERATION, "no sheet"),))
