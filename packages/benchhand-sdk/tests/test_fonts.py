# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The pinned font (spec 016, FR-027; analyze, security review S6): ``font_path`` refuses a missing path and a font
file the kernel can't load, each with a message that names the path, and never falls back to a system font.

The kernel loads the font, so they run in a kernel environment: ``task kernel-test -- cadquery|build123d
packages/benchhand-sdk/tests/test_fonts.py``. The workspace environment, which holds no kernel, skips this module.
The font under test is a one-glyph TrueType file that the test writes with fontTools, which both environments hold.
"""

# OCP, CadQuery and build123d come from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in ("cadquery", "build123d"):
    pytest.skip("needs a kernel: run it with task kernel-test -- cadquery|build123d", allow_module_level=True)

from benchhand_sdk import FontError, font_path  # noqa: E402
from benchhand_sdk.fonts import FONT_UNUSABLE  # noqa: E402
from fontTools.fontBuilder import FontBuilder  # noqa: E402
from fontTools.pens.ttGlyphPen import TTGlyphPen  # noqa: E402


def write_font(path: Path) -> Path:
    """A TrueType font of one square glyph, ``A``."""
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder([".notdef", "A"])
    builder.setupCharacterMap({65: "A"})
    pen = TTGlyphPen(None)
    pen.moveTo((0, 0))
    pen.lineTo((0, 700))
    pen.lineTo((500, 700))
    pen.lineTo((500, 0))
    pen.closePath()
    glyph = pen.glyph()
    builder.setupGlyf({".notdef": glyph, "A": glyph})
    builder.setupHorizontalMetrics({".notdef": (600, 0), "A": (600, 0)})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Tiny", "styleName": "Regular"})
    builder.setupOS2()
    builder.setupPost()
    builder.save(path)
    return path


def test_a_loadable_font_gives_its_absolute_path(tmp_path: Path) -> None:
    font = write_font(tmp_path / "tiny.ttf")
    assert font_path(font) == str(font.resolve())
    assert font_path(str(font)) == str(font.resolve())


def test_the_pinned_sha256_is_checked(tmp_path: Path) -> None:
    font = write_font(tmp_path / "tiny.ttf")
    digest = hashlib.sha256(font.read_bytes()).hexdigest()
    assert font_path(font, sha256=digest.upper()) == str(font.resolve())
    with pytest.raises(FontError) as caught:
        font_path(font, sha256="0" * 64)
    assert str(caught.value) == f"font file {font} has sha256 {digest}, but {'0' * 64} is pinned"


def test_a_missing_font_is_refused_with_a_message_that_names_the_path(tmp_path: Path) -> None:
    missing = tmp_path / "gone" / "osifont.ttf"
    with pytest.raises(FontError) as caught:
        font_path(missing)
    assert (
        str(caught.value)
        == f"font file {missing} is missing or is not a regular file; no system font is used"
    )
    assert caught.value.code == FONT_UNUSABLE == "kernel.font_unusable"


def test_a_folder_is_not_a_font_file(tmp_path: Path) -> None:
    with pytest.raises(FontError, match="is missing or is not a regular file") as caught:
        font_path(tmp_path)
    assert str(tmp_path) in str(caught.value)


@pytest.mark.parametrize("content", [b"not a font at all" * 10, b""])
def test_a_file_that_is_not_a_font_is_refused_with_a_message_that_names_the_path(
    tmp_path: Path, content: bytes
) -> None:
    broken = tmp_path / "broken.ttf"
    broken.write_bytes(content)
    with pytest.raises(FontError) as caught:
        font_path(broken)
    assert (
        str(caught.value)
        == f"font file {broken} doesn't load as a font in the kernel; no system font is used"
    )


def test_a_truncated_font_is_refused(tmp_path: Path) -> None:
    font = write_font(tmp_path / "tiny.ttf")
    cut = tmp_path / "cut.ttf"
    cut.write_bytes(font.read_bytes()[:200])
    with pytest.raises(FontError, match="doesn't load as a font in the kernel") as caught:
        font_path(cut)
    assert str(cut) in str(caught.value)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_an_unreadable_font_is_refused_with_a_message_that_names_the_path(tmp_path: Path) -> None:
    font = write_font(tmp_path / "tiny.ttf")
    font.chmod(0)
    try:
        with pytest.raises(FontError) as caught:
            font_path(font)
    finally:
        font.chmod(0o600)
    assert str(caught.value) == f"font file {font} can't be read: Permission denied"


@pytest.mark.parametrize("given", [None, ""])
def test_no_font_path_is_refused_and_no_system_font_is_used(given: str | None) -> None:
    with pytest.raises(FontError) as caught:
        font_path(given)
    assert str(caught.value) == "text needs a font file, but no font path was given; no system font is used"


def test_a_font_name_is_not_a_path_and_gets_no_system_font() -> None:
    with pytest.raises(FontError, match="font file Arial is missing or is not a regular file"):
        font_path("Arial")


def test_the_path_it_gives_sets_one_square_glyph_in_the_kernels_text_call(tmp_path: Path) -> None:
    font = font_path(write_font(tmp_path / "tiny.ttf"))
    if SUITE == "build123d":
        import build123d

        area = build123d.Text("A", font_size=10, font_path=font).area
    else:
        import cadquery

        area = cadquery.Workplane().text("A", 10, 1, fontPath=font).val().Faces()[-1].Area()
    assert area == pytest.approx(
        35.0
    )  # the glyph is 500 x 700 units of a 1000-unit em, set at 10 mm: 5 x 7 mm
