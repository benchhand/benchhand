# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The characters a part sheet paints (``benchhand_provider.sheet_glyphs``) are the table the installed Typst wheel's
DejaVu Sans Mono gives (``tools/gen/sheet_glyphs.py``), and Typst sets every one of them one cell wide, so the
measure the record checks and the drawing provider share (``benchhand_provider.sheet_text``) is Typst's own (review
of PR #1797 r1, P1 2)."""

from __future__ import annotations

import json

import sheet_glyphs
import typst
from benchhand_provider import sheet_text
from benchhand_provider.sheet_glyphs import RANGES

SIZE_MM = 10.0
CHUNK = 64
TOLERANCE_MM = 1e-3
# The painter's text settings (benchhand_core/drawing/sheet.typ), each text measured alone.
TEMPLATE = b"""
#set text(font: "DejaVu Sans Mono", fallback: false, lang: "en", top-edge: "ascender", bottom-edge: "descender")
#context [#metadata(json(bytes(sys.inputs.texts)).map(t => measure(text(size: 10mm, t)).width.mm())) <widths>]
"""


def test_the_table_is_the_one_the_installed_typst_wheel_gives() -> None:
    assert sheet_glyphs.OUTPUT.read_text(encoding="utf-8") == sheet_glyphs.render()


def test_typst_sets_every_listed_character_one_cell_wide() -> None:
    codes = [code for first, last in RANGES for code in range(first, last + 1)]
    texts = ["".join(chr(code) for code in codes[at : at + CHUNK]) for at in range(0, len(codes), CHUNK)]
    compiler = typst.Compiler(
        input=TEMPLATE, ignore_system_fonts=True, sys_inputs={"texts": json.dumps(texts)}
    )
    widths = json.loads(typst.Compiler.query(compiler, "<widths>", field="value", one=True))
    wrong = [
        (text[:8], width)
        for text, width in zip(texts, widths, strict=True)
        if abs(width - sheet_text.text_width(text, SIZE_MM)) > TOLERANCE_MM
    ]
    assert len(widths) == len(texts) > 40
    assert wrong == []


def test_a_decomposed_accent_is_one_painted_character_after_normalization() -> None:
    """``e`` and U+0301 compose to U+00E9, which the table lists; a mark with no composition stays and is named."""
    assert sheet_text.normalised("e\u0301") == "\u00e9"
    assert sheet_text.unpainted("\u00e9" * 45) is None
    assert sheet_text.unpainted(sheet_text.normalised("x\u0301")) == "U+0301 COMBINING ACUTE ACCENT"
    assert sheet_text.unpainted("a\u200bb") == "U+200B ZERO WIDTH SPACE"
    assert sheet_text.unpainted("tab\there") == "U+0009 unnamed"
