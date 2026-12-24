# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core's reader of a topology field (design-v8.7 §6 Topology optimisation; M3.21): the density and element id of
each cell of the VTU the provider writes, from a field meshio 5.3.5 wrote, and a refusal for each way the bytes aren't
that form."""

from __future__ import annotations

import base64
import struct
import zlib

import pytest
from benchhand_core.topopt import field as field_module
from benchhand_core.topopt.field import MAX_ARRAY_BYTES, Field, FieldError, read_field
from topopt_support import BLOCK_BYTES, array, vtu

MESHIO = b"""<?xml version="1.0"?>
<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian" compressor="vtkZLibDataCompressor">
<!--This file was created by meshio v5.3.5-->
<UnstructuredGrid>
<Piece NumberOfPoints="4" NumberOfCells="1">
<Points>
<DataArray type="Float64" Name="Points" NumberOfComponents="3" format="binary">
AQAAAACAAABgAAAAEgAAAA==eJxjYMAHPtjjlSZCHgB4XQOO
</DataArray>
</Points>
<CellData>
<DataArray type="Float64" Name="density" format="binary">
AQAAAACAAAAIAAAADQAAAA==eJxjYACBC/YAAecBEA==
</DataArray>
<DataArray type="Int64" Name="element" format="binary">
AQAAAACAAAAIAAAACwAAAA==eJxjZ4AAAABAAAg=
</DataArray>
</CellData>
</Piece>
</UnstructuredGrid>
</VTKFile>
"""
"""A one-cell field exactly as meshio writes it: the density is 0.25 and the cell's id 7."""


def test_a_field_meshio_wrote_reads_as_its_density_and_element_id() -> None:
    assert read_field(MESHIO) == Field([0.25], [7])


def test_the_test_encoder_writes_the_arrays_meshio_writes() -> None:
    """The encoder below is held to meshio's own bytes for the arrays above, so the cases that use it are a field's."""
    assert array(b"\x00\x00\x00\x00\x00\x00\xd0?") == "AQAAAACAAAAIAAAADQAAAA==eJxjYACBC/YAAecBEA=="
    assert read_field(vtu([0.25])) == Field([0.25], [1])


def test_a_field_cut_into_several_blocks_reads_every_value_in_order() -> None:
    values = [
        (index % 101) / 100 for index in range(9000)
    ]  # 72,000 bytes: two full blocks and a part of a third
    assert read_field(vtu(values)) == Field(values, list(range(1, 9001)))


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"not xml", "isn't XML"),
        (MESHIO.replace(b'compressor="vtkZLibDataCompressor"', b""), "little-endian zlib blocks"),
        (MESHIO.replace(b'Name="density"', b'Name="stress"'), "0 density arrays"),
        (MESHIO.replace(b'Name="element"', b'Name="cell"'), "0 element arrays"),
        (
            MESHIO.replace(
                b'format="binary">\nAQAAAACAAAAIAAAADQ', b'format="ascii">\nAQAAAACAAAAIAAAADQ', 1
            ),
            "binary Float64",
        ),
        (MESHIO.replace(b"C/YAAecBEA==", b"C/ZAAecBEA=="), "doesn't decompress"),
        (vtu([0.0, 1.5]), "from 0 to 1"),
        (vtu([0.5, float("nan")]), "from 0 to 1"),
        (vtu([-0.1]), "from 0 to 1"),
        (vtu([0.5, 0.5], ids=[3, 3]), "each listed once"),
        (vtu([0.5, 0.5], ids=[0, 1]), "each 1 or more"),
        (
            vtu([0.5, 0.5]).replace(
                array(struct.pack("<2q", 1, 2)).encode(), array(struct.pack("<q", 1)).encode()
            ),
            "2 densities and 1 element ids",
        ),
    ],
)
def test_bytes_that_are_not_a_field_of_that_form_are_refused_with_the_reason(
    data: bytes, reason: str
) -> None:
    with pytest.raises(FieldError, match=reason):
        read_field(data)


def test_a_block_that_decompresses_to_another_size_than_its_header_states_is_refused() -> None:
    raw = struct.pack("<2d", 0.5, 0.5)
    block = zlib.compress(raw)
    header = struct.pack(
        "<IIII", 1, BLOCK_BYTES, len(raw) + 8, len(block)
    )  # the last block is said to hold 24 bytes
    text = base64.b64encode(header).decode() + base64.b64encode(block).decode()
    data = vtu([0.5, 0.5]).replace(array(raw).encode(), text.encode(), 1)
    assert data != vtu([0.5, 0.5])
    with pytest.raises(FieldError, match="stated size"):
        read_field(data)


def test_a_header_that_states_more_than_an_array_of_the_cap_holds_is_refused_before_any_block_is_inflated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2 regression: 25 blocks of 32 KiB each, 800 KiB inflated, past the 781 KiB an array of 100,000 values holds,
    whose blocks are each a real zlib block of that size. The header alone refuses it, and no block is inflated."""
    count = MAX_ARRAY_BYTES // BLOCK_BYTES + 1
    block = zlib.compress(bytes(BLOCK_BYTES))
    header = struct.pack(f"<III{count}I", count, BLOCK_BYTES, 0, *([len(block)] * count))
    text = base64.b64encode(header).decode() + base64.b64encode(block * count).decode()
    data = vtu([0.5]).replace(array(struct.pack("<d", 0.5)).encode(), text.encode(), 1)
    inflated: list[int] = []
    inflate = field_module._inflate
    monkeypatch.setattr(
        field_module, "_inflate", lambda block, wanted: inflated.append(wanted) or inflate(block, wanted)
    )

    with pytest.raises(FieldError) as refused:
        read_field(data)
    assert inflated == []
    assert "header states" in str(refused.value)
