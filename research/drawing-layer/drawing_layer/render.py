# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Render the study bracket's sheet: read the record, compose, run every check, paint with the Typst wheel.

Output, all or nothing, in a folder that must not exist yet: views/<id>.svg, sheet.json (the painted list, also
attached to the PDF), sheet.typ, sheet.pdf (PDF/A-3a with PDF/UA-1, which also refuses a missing glyph) and
sheet.png. A failed check or a Typst warning leaves nothing behind.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from importlib import resources
from pathlib import Path

import typst
import yaml
from benchhand_contracts.models.record.decision_schema import GateDecision
from benchhand_contracts.models.record.drawing_schema import ProductDrawing
from benchhand_contracts.models.record.part_schema import Part
from benchhand_contracts.models.record.product_schema import Identity

from drawing_layer import bracket
from drawing_layer.checks import check_sheet
from drawing_layer.compose import Inputs, Record, compose
from drawing_layer.findings import DrawingRefused, Finding
from drawing_layer.primitives import FONT, Circle, Line, Polygon, Primitive, Rect, Text, text_size
from drawing_layer.sheet import Sheet

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "bracket"
PDF_STANDARDS = ["a-3a", "ua-1"]  # D-34
PNG_PPI = 150
METRIC_TOLERANCE_MM = 0.001


def load_record(folder: Path = FIXTURES) -> Record:
    part = Part.model_validate(yaml.safe_load((folder / "part.yaml").read_text()))
    product = yaml.safe_load((folder / "product.yaml").read_text())
    identity = Identity.model_validate(product["identity"]) if "identity" in product else None
    return Record(
        part,
        identity.legal_owner if identity else None,
        str(product["general_tolerance"]),
        ProductDrawing.model_validate(product["drawing"]),
    )


def fixture_basis(folder: Path = FIXTURES) -> str:
    """The stand-in for the sealed version's issue basis: the spike reads no sealed version, so it is the sha256 of
    the fixture part record."""
    return hashlib.sha256((folder / "part.yaml").read_bytes()).hexdigest()


def load_decisions(path: Path | None) -> list[GateDecision]:
    if path is None:
        return []
    return [GateDecision.model_validate(entry) for entry in yaml.safe_load(path.read_text()) or []]


def _n(value: float) -> float:
    return round(value, 4) + 0.0  # + 0.0 turns -0.0 into 0.0, so the bytes are stable


def _xy(p) -> list[float]:
    return [_n(p.x), _n(p.y)]


def _item(p: Primitive) -> dict:
    if isinstance(p, Line):
        return {"k": "line", "a": _xy(p.segment.a), "b": _xy(p.segment.b), "w": _n(p.width), "dash": p.dash}
    if isinstance(p, Polygon):
        return {"k": "poly", "pts": [_xy(q) for q in p.points], "fill": p.filled, "w": _n(p.width)}
    if isinstance(p, Circle):
        return {"k": "circle", "c": _xy(p.centre), "r": _n(p.radius), "w": _n(p.width)}
    if isinstance(p, Rect):
        box = p.box
        return {
            "k": "rect",
            "x": _n(box.x0),
            "y": _n(box.y0),
            "wd": _n(box.width),
            "ht": _n(box.height),
            "w": _n(p.width),
        }
    return {
        "k": "text",
        "x": _n(p.box.x0),
        "y": _n(p.box.y0),
        "size": _n(p.size),
        "text": p.text,
        "rot": p.rotated,
    }


def sheet_json(sheet: Sheet) -> dict:
    fields = {f.key: f.value for f in sheet.fields}
    year, month, day = (int(part) for part in fields["date_of_issue"].split("-"))
    return {
        "title": f"{fields['identification_number']} {fields['title']}",
        "date": [year, month, day],
        "font": FONT,
        "page": {"width": sheet.width, "height": sheet.height, "size": sheet.size},
        "fields": fields,
        "images": [
            {
                "path": path,
                "x": _n(box.x0),
                "y": _n(box.y0),
                "width": _n(box.width),
                "alt": f"{Path(path).stem} view",
            }
            for path, box in sheet.images
        ],
        "items": [_item(p) for p in sheet.furniture + sheet.annotations],
    }


def _texts(sheet: Sheet) -> list[Text]:
    return [p for p in sheet.furniture + sheet.annotations if isinstance(p, Text)]


def _metric_findings(sheet: Sheet, measured: list[list[float]]) -> list[Finding]:
    texts = _texts(sheet)
    if len(measured) != len(texts):
        return [
            Finding("text.metrics", f"Typst measured {len(measured)} texts, the sheet holds {len(texts)}")
        ]
    findings = []
    for text, (width, height) in zip(texts, measured, strict=True):
        expected = text_size(text.text, text.size)
        if abs(width - expected[0]) > METRIC_TOLERANCE_MM or abs(height - expected[1]) > METRIC_TOLERANCE_MM:
            message = f"{text.text!r}: Typst sets it {width:.3f} x {height:.3f} mm, the checks used {expected[0]:.3f} x {expected[1]:.3f}"
            findings.append(Finding("text.metrics", message))
    return findings


def _compile(source: Path, **options) -> bytes:
    """Compile, refusing on any Typst warning or error: PDF/A refuses a glyph the font lacks."""
    try:
        output, warnings = typst.compile_with_warnings(
            str(source), root=str(source.parent), ignore_system_fonts=True, **options
        )
    except typst.TypstError as error:
        raise DrawingRefused([Finding("typst.error", str(error))]) from error
    if warnings:
        raise DrawingRefused([Finding("typst.warning", str(w.message)) for w in warnings])
    assert isinstance(output, bytes)
    return output


def _paint(sheet: Sheet, folder: Path) -> None:
    (folder / "views").mkdir()
    for view_id, view in sheet.views.items():
        (folder / "views" / f"{view_id}.svg").write_text(view.svg)
    (folder / "sheet.json").write_text(
        json.dumps(sheet_json(sheet), indent=1, sort_keys=True, ensure_ascii=False) + "\n"
    )
    source = folder / "sheet.typ"
    source.write_text(resources.files("drawing_layer").joinpath("sheet.typ").read_text())
    measured = typst.query(
        str(source), "<text-sizes>", field="value", one=True, root=str(folder), ignore_system_fonts=True
    )
    findings = _metric_findings(sheet, json.loads(measured))
    if findings:
        raise DrawingRefused(findings)
    (folder / "sheet.pdf").write_bytes(_compile(source, pdf_standards=PDF_STANDARDS))
    (folder / "sheet.png").write_bytes(_compile(source, format="png", ppi=PNG_PPI))


def render(out: Path, inputs: Inputs, hints=None) -> dict[str, str]:
    """Compose, check and paint into `out`; the sha256 of every file written, by its path in `out`."""
    if out.exists():
        raise FileExistsError(f"{out} exists; render writes a new folder")
    sheet = compose(inputs, bracket.build_bracket(), hints)
    findings = check_sheet(sheet)
    if findings:
        raise DrawingRefused(findings)
    staging = Path(tempfile.mkdtemp(prefix=".drawing-", dir=out.parent))
    try:
        _paint(sheet, staging)
        os.replace(staging, out)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return digests(out)


def digests(folder: Path) -> dict[str, str]:
    return {
        path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }
