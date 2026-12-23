# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The painter's stages: validate the list, cross-check Typst's own measure of every text and image against the
list's boxes, then compile the PDF (see ``benchhand_core.drawing``)."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from importlib.resources import files
from pathlib import Path
from typing import Any

import typst
from benchhand_contracts.models.drawing.sheet_schema import SheetFinding
from benchhand_contracts.validation import ContractViolation, validate

SHEET_SCHEMA_ID = "https://benchhand.dev/contracts/drawing/sheet.schema.json"
PDF_STANDARDS: list[typst.PDFStandard] = ["a-3a", "ua-1"]
METRIC_TOLERANCE_MM = 0.001
"""How far Typst's measure of a text or an image may differ from the list's box, in mm, on each side."""
_TEMPLATE = "sheet.typ"
_GLYPH_REFUSAL = "could not be displayed"
"""What Typst 0.15's PDF/A export says of a text that its font can't display."""

INVALID = "sheet.invalid"
TEXT_METRICS = "sheet.text_metrics"
IMAGE_METRICS = "sheet.image_metrics"
GLYPH_MISSING = "sheet.glyph_missing"
TYPST_WARNING = "sheet.typst_warning"
TYPST_ERROR = "sheet.typst_error"


class SheetRefusedError(Exception):
    """A stage refused the sheet, so no PDF exists. ``findings`` name each cause by its code."""

    def __init__(self, findings: Sequence[SheetFinding]) -> None:
        super().__init__("; ".join(f"{f.code}: {f.message}" for f in findings))
        self.findings = tuple(findings)


def _refused(code: str, message: str) -> SheetRefusedError:
    return SheetRefusedError([SheetFinding(code=code, message=message[:4000])])


def sheet_text(document: Mapping[str, Any]) -> str:
    """The text of ``sheet.json`` that the PDF attaches: the list with sorted keys, one space of indent and a final
    newline, so one list is one text."""
    return json.dumps(document, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def sheet_compiler(document: Mapping[str, Any]) -> typst.Compiler:
    """The Typst compiler of a sheet's PDF: the template, with ``sheet_text(document)`` as its one input and Typst's
    embedded fonts only."""
    template = files(__name__).joinpath(_TEMPLATE)
    return typst.Compiler(
        input=template.read_bytes(),
        root=Path(str(template)).parent,
        ignore_system_fonts=True,
        sys_inputs={"sheet": sheet_text(document)},
    )


def _validated(document: Mapping[str, Any]) -> None:
    try:
        validate(SHEET_SCHEMA_ID, document)
    except ContractViolation as violation:
        raise _refused(INVALID, f"the painted list isn't a DrawingSheet: {violation}") from violation


def _reason(error: RuntimeError) -> str:
    """TypstError is a RuntimeError with a message; a query reports a failed compile as a bare RuntimeError."""
    return error.message if isinstance(error, typst.TypstError) else str(error)


def _measured(document: Mapping[str, Any], label: str) -> list[list[float]]:
    """Typst's measure of what ``label`` marks. Each query takes its own compiler: one compiler reads its in-memory
    template once."""
    try:
        compiler = sheet_compiler(document)
        measured: list[list[float]] = json.loads(
            typst.Compiler.query(compiler, label, field="value", one=True)
        )
        return measured
    except RuntimeError as error:
        raise _refused(TYPST_ERROR, f"Typst refused the sheet: {_reason(error)}") from error


def _size(box: Mapping[str, float], rotated: bool = False) -> tuple[float, float]:
    width, height = box["x1"] - box["x0"], box["y1"] - box["y0"]
    return (height, width) if rotated else (width, height)


def _differs(measured: Sequence[float], expected: tuple[float, float]) -> bool:
    """True unless both sides are within the tolerance; a NaN never is."""
    return not all(abs(m - e) <= METRIC_TOLERANCE_MM for m, e in zip(measured, expected, strict=True))


def _compare(
    code: str,
    what: str,
    labels: Sequence[str],
    expected: Sequence[tuple[float, float]],
    measured: list[list[float]],
) -> list[SheetFinding]:
    if len(measured) != len(expected):
        return [
            SheetFinding(
                code=code, message=f"Typst measured {len(measured)} {what}s, the sheet holds {len(expected)}"
            )
        ]
    return [
        SheetFinding(
            code=code,
            message=(
                f"{label}: Typst sets it {m[0]:.3f} x {m[1]:.3f} mm, the sheet's box is {e[0]:.3f} x {e[1]:.3f}"
            ),
        )
        for label, e, m in zip(labels, expected, measured, strict=True)
        if _differs(m, e)
    ]


def _text_findings(document: Mapping[str, Any], measured: list[list[float]]) -> list[SheetFinding]:
    texts = [item for item in document["items"] if item["kind"] == "text"]
    labels = [repr(t["text"]) for t in texts]
    expected = [_size(t["box"], t["rotated"]) for t in texts]
    return _compare(TEXT_METRICS, "text", labels, expected, measured)


def _image_findings(document: Mapping[str, Any], measured: list[list[float]]) -> list[SheetFinding]:
    views = document["views"]
    return _compare(
        IMAGE_METRICS,
        "image",
        [f"view {v['id']!r}" for v in views],
        [_size(v["box"]) for v in views],
        measured,
    )


def _cross_check(document: Mapping[str, Any]) -> None:
    """Refuse a sheet whose texts or images Typst measures otherwise than the boxes the checks used."""
    findings = _text_findings(document, _measured(document, "<text-sizes>")) + _image_findings(
        document, _measured(document, "<image-sizes>")
    )
    if findings:
        raise SheetRefusedError(findings)


def _pdf(document: Mapping[str, Any]) -> bytes:
    """Compile with the PDF/A and PDF/UA profiles, which make Typst refuse a glyph the font lacks, and refuse any
    warning."""
    try:
        output, warnings = sheet_compiler(document).compile_with_warnings(
            format="pdf", pdf_standards=PDF_STANDARDS
        )
    except RuntimeError as error:
        reason = _reason(error)
        raise _refused(
            GLYPH_MISSING if _GLYPH_REFUSAL in reason else TYPST_ERROR, f"Typst refused the sheet: {reason}"
        ) from error
    if warnings:
        raise SheetRefusedError(
            [SheetFinding(code=TYPST_WARNING, message=str(w.message)[:4000]) for w in warnings]
        )
    if not isinstance(output, bytes):
        raise _refused(TYPST_ERROR, "Typst gave no single PDF for the sheet")
    return output


def paint_sheet(document: Mapping[str, Any]) -> bytes:
    """The bytes of the sheet's PDF. ``SheetRefusedError`` when the list isn't a ``DrawingSheet``, when Typst's measure
    of a text or an image isn't the list's box, when a text holds a glyph the font lacks, or when Typst warns or
    refuses."""
    _validated(document)
    _cross_check(document)
    return _pdf(document)
