# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""bhn-8zkdj's spike: the study bracket renders through build123d 0.14 drawing_view and the Typst wheel, the same
bytes in two runs, as PDF/A-3a with PDF/UA-1 and PNG; a glyph the font lacks and a text Typst sets otherwise than
the checks assumed are both refused."""

from __future__ import annotations

import copy
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import DRAFT_DATE
from drawing_layer.findings import DrawingRefused
from drawing_layer.geometry import Point
from drawing_layer.primitives import Tag, text_at
from drawing_layer.render import _metric_findings, _paint

SPIKE = Path(__file__).resolve().parent.parent
FILES = [
    "sheet.json",
    "sheet.pdf",
    "sheet.png",
    "sheet.typ",
    "views/front.svg",
    "views/right.svg",
    "views/top.svg",
]


def _run(out: Path, cwd: Path, seed: str, tz: str) -> dict[str, str]:
    env = {**os.environ, "PYTHONPATH": str(SPIKE), "PYTHONHASHSEED": seed, "TZ": tz}
    result = subprocess.run(
        [sys.executable, "-m", "drawing_layer", str(out), "--draft-date", DRAFT_DATE],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=300,
    )
    return {path: digest for digest, path in (line.split("  ") for line in result.stdout.splitlines())}


def test_two_runs_write_the_same_bytes(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    first = _run(tmp_path / "a" / "sheet", tmp_path / "a", "0", "UTC")
    second = _run(tmp_path / "b" / "sheet", tmp_path / "b", "42", "Pacific/Auckland")
    assert list(first) == FILES
    assert first == second


def test_the_pdf_is_pdf_a_3a_and_pdf_ua_1_with_the_sheet_json_attached(tmp_path):
    out = tmp_path / "sheet"
    _run(out, tmp_path, "0", "UTC")
    pdf = (out / "sheet.pdf").read_bytes()
    assert b"<pdfaid:part>3</pdfaid:part>" in pdf
    assert b"<pdfaid:conformance>A</pdfaid:conformance>" in pdf
    assert b"<pdfuaid:part>1</pdfuaid:part>" in pdf
    assert b"(sheet.json)" in pdf
    assert b"/ModDate (D:20261216000000Z)" in pdf.replace(b"/ModDate(", b"/ModDate (")
    png = (out / "sheet.png").read_bytes()
    assert struct.unpack(">II", png[16:24]) == (2480, 1754)  # A3 at 150 ppi


def test_a_glyph_the_font_lacks_is_refused(tmp_path, draft_sheet):
    """The position symbol is drawn as vectors; as text it would be tofu, and PDF/A refuses it."""
    sheet = copy.copy(draft_sheet)
    sheet.annotations = [
        *draft_sheet.annotations,
        text_at("\u2316", 3.5, Point(40, 40), Tag("note", "notes")),
    ]
    with pytest.raises(DrawingRefused) as refused:
        _paint(sheet, tmp_path)
    assert [f.code for f in refused.value.findings] == ["typst.error"]
    assert "could not be displayed with font" in refused.value.findings[0].message


def test_a_text_typst_sets_otherwise_than_the_checks_assumed_is_refused(draft_sheet):
    texts = [p for p in draft_sheet.furniture + draft_sheet.annotations if hasattr(p, "text")]
    measured = [[len(t.text) * 0.6020507812 * t.size, t.size] for t in texts]
    assert _metric_findings(draft_sheet, measured) == []
    measured[0][0] += 0.5
    findings = _metric_findings(draft_sheet, measured)
    assert [f.code for f in findings] == ["text.metrics"]
