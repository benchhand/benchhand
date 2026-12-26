# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the core reads of a picture's bytes (design-v8.8 §M6.8; M6.8b): the lines in its text chunk, and the roles."""

from __future__ import annotations

import struct
import zlib

import pytest
from benchhand_core.kernel.field_image import (
    MAX_IMAGE_BYTES,
    caption_of,
    image_role,
    is_image_role,
    read_png,
    says_what_was_asked,
)

from kernel.field_image_support import SIGNATURE, _chunk, caption, caption_chunk, caption_only_png, field_png


def test_the_lines_of_a_picture_are_read_back_from_its_one_text_chunk() -> None:
    assert caption_of(field_png(caption(3, True))) == tuple(caption(3, True))


@pytest.mark.parametrize(
    "png",
    [
        b"not a png",
        SIGNATURE + _chunk(b"IEND", b""),
        field_png(["one", "two"]),
        field_png([*caption(1, True)[:3], "x"])[:-3],
        field_png([*caption(1, True)[:3], "x" * 201]),
    ],
    ids=["no-signature", "no-chunk", "two-lines", "cut-short", "a-line-over-200-characters"],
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
    assert says_what_was_asked(tuple(caption(3, True)), level, converged, 5.04) is says


def test_a_picture_whose_last_line_is_not_the_label_says_other_than_was_asked() -> None:
    lines = (*caption(3, True)[:3], "whole-part strength")
    assert not says_what_was_asked(lines, 3, True, 5.04)


@pytest.mark.parametrize("third", ["displacement scale x5.05", "the whole part is strong enough", ""])
def test_a_picture_whose_third_line_is_not_the_scale_the_reply_gave_says_other_than_was_asked(
    third: str,
) -> None:
    lines = (*caption(3, True)[:2], third, caption(3, True)[3])
    assert not says_what_was_asked(lines, 3, True, 5.04)


def test_a_valid_png_reads_back_its_size_and_its_lines() -> None:
    found = read_png(field_png(caption(3, True), size=(7, 5)))

    assert found is not None
    assert (found.width, found.height, found.caption) == (7, 5, tuple(caption(3, True)))


def test_a_file_of_a_signature_a_caption_and_an_end_is_no_png_and_says_nothing() -> None:
    lines = caption(3, True)

    assert read_png(caption_only_png(lines)) is None
    assert caption_of(caption_only_png(lines)) is None


def _parts(png: bytes) -> list[bytes]:
    """The chunks of ``png`` after its signature, each whole."""
    chunks, at = [], len(SIGNATURE)
    while at < len(png):
        (size,) = struct.unpack(">I", png[at : at + 4])
        chunks.append(png[at : at + size + 12])
        at += size + 12
    return chunks


def _with(png: bytes, *, drop: int | None = None, put: tuple[int, bytes] | None = None) -> bytes:
    parts = _parts(png)
    if drop is not None:
        del parts[drop]
    if put is not None:
        parts.insert(*put)
    return SIGNATURE + b"".join(parts)


@pytest.mark.parametrize(
    "png",
    [
        _with(field_png(caption(3, True)), drop=0),
        _with(field_png(caption(3, True)), drop=2),
        _with(field_png(caption(3, True)), drop=3),
        _with(field_png(caption(3, True)), put=(1, _parts(field_png(caption(3, True)))[0])),
        _with(field_png(caption(3, True)), put=(2, _chunk(b"IDAT", b"not a deflate stream"))),
        field_png(caption(3, True)) + b"trailing",
        field_png(caption(3, True))[:-1] + b"\x00",
        field_png(caption(3, True), size=(0, 1)),
        field_png(caption(3, True), size=(4097, 1)),
        SIGNATURE
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 0, 0, 0, 0))
        + caption_chunk(caption(3, True))
        + _chunk(b"IDAT", zlib.compress(b"\x00\x00"))
        + _chunk(b"IEND", b""),
    ],
    ids=[
        "no-IHDR",
        "no-IDAT",
        "no-IEND",
        "second-IHDR",
        "IDAT-that-isnt-a-deflate-stream",
        "bytes-after-IEND",
        "bad-CRC",
        "zero-width",
        "over-wide",
        "IDAT-shorter-than-the-rows-of-its-header",
    ],
)
def test_bytes_that_are_not_one_whole_bounded_png_are_none(png: bytes) -> None:
    assert read_png(png) is None


def test_a_png_over_the_cap_is_none() -> None:
    assert read_png(field_png(caption(3, True)) + bytes(MAX_IMAGE_BYTES)) is None


def test_the_role_of_a_picture_is_its_path_in_the_build_tree() -> None:
    assert image_role("BEAM-0001", "tip") == "analysis/BEAM-0001/tip.png"
    assert is_image_role("analysis/BEAM-0001/tip.png")
    assert not is_image_role("print/BEAM-0001.3mf")
    assert not is_image_role("step/BEAM-0001.step")
