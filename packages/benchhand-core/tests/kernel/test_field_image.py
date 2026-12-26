# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the core reads of a picture's bytes (design-v8.8 §M6.8; M6.8b): the lines in its text chunk, and the roles."""

from __future__ import annotations

import struct
import zlib

import pytest
from benchhand_core.kernel.field_image import (
    caption_of,
    image_role,
    is_image_role,
    says_what_was_asked,
)

from kernel.field_image_support import SIGNATURE, _chunk, caption, field_png


def test_the_lines_of_a_picture_are_read_back_from_its_one_text_chunk() -> None:
    assert caption_of(field_png(caption(3, True))) == tuple(caption(3, True))


@pytest.mark.parametrize(
    "png",
    [
        b"not a png",
        SIGNATURE + _chunk(b"IEND", b""),
        field_png(["one", "two"]),
        field_png([*caption(1, True)[:3], "x"])[:-3],
    ],
    ids=["no-signature", "no-chunk", "two-lines", "cut-short"],
)
def test_bytes_that_are_not_a_picture_with_four_lines_say_nothing(png: bytes) -> None:
    assert caption_of(png) is None


def test_a_picture_with_two_caption_chunks_says_nothing() -> None:
    once = field_png(caption(1, True))
    text = _chunk(b"tEXt", b"benchhand-caption\0" + b'["a","b","c","d"]')
    assert caption_of(once[:-12] + text + once[-12:]) is None
    assert struct.pack(">I", zlib.crc32(b"IEND")) in once


@pytest.mark.parametrize(
    ("level", "converged", "says"),
    [(3, True, True), (2, True, False), (3, False, False)],
)
def test_a_picture_says_what_was_asked_only_for_that_level_and_convergence(
    level: int, converged: bool, says: bool
) -> None:
    assert says_what_was_asked(tuple(caption(3, True)), level, converged) is says


def test_a_picture_whose_last_line_is_not_the_label_says_other_than_was_asked() -> None:
    lines = (*caption(3, True)[:3], "whole-part strength")
    assert not says_what_was_asked(lines, 3, True)


def test_the_role_of_a_picture_is_its_path_in_the_build_tree() -> None:
    assert image_role("BEAM-0001", "tip") == "analysis/BEAM-0001/tip.png"
    assert is_image_role("analysis/BEAM-0001/tip.png")
    assert not is_image_role("print/BEAM-0001.3mf")
    assert not is_image_role("step/BEAM-0001.step")
