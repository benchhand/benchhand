# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bytes of a topology field as the provider's writer, meshio 5.3.5, writes them: an XML VTU whose arrays are
base64 of a header and of zlib blocks. ``vtu`` builds one for the given densities, so a test can make a field with a
chosen density, in as many blocks as it needs. ``tests/topopt/test_field.py`` holds it to a field meshio wrote."""

from __future__ import annotations

import base64
import struct
import zlib
from collections.abc import Sequence

BLOCK_BYTES = 0x8000
"""The size of an uncompressed block, as VTK's and meshio's zlib writer cut an array."""


def array(raw: bytes, block_bytes: int = BLOCK_BYTES) -> str:
    """``raw`` as the text of a binary, compressed ``DataArray``: the header, then the blocks, each base64."""
    blocks = [zlib.compress(raw[at : at + block_bytes]) for at in range(0, len(raw), block_bytes)]
    header = struct.pack(
        f"<III{len(blocks)}I", len(blocks), block_bytes, len(raw) % block_bytes, *map(len, blocks)
    )
    return base64.b64encode(header).decode() + base64.b64encode(b"".join(blocks)).decode()


def vtu(density: Sequence[float], block_bytes: int = BLOCK_BYTES, ids: Sequence[int] | None = None) -> bytes:
    """A VTU holding ``density``, one value per cell, as ``Float64``, with the cells' ids beside it as ``Int64``:
    ``ids``, or 1 to the count of cells."""
    elements = range(1, len(density) + 1) if ids is None else ids
    cells = struct.pack(f"<{len(elements)}q", *elements)
    values = struct.pack(f"<{len(density)}d", *density)
    return (
        '<?xml version="1.0"?>\n'
        '<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian" compressor="vtkZLibDataCompressor">\n'
        f'<UnstructuredGrid>\n<Piece NumberOfPoints="0" NumberOfCells="{len(density)}">\n<CellData>\n'
        f'<DataArray type="Float64" Name="density" format="binary">\n{array(values, block_bytes)}\n</DataArray>\n'
        f'<DataArray type="Int64" Name="element" format="binary">\n{array(cells, block_bytes)}\n</DataArray>\n'
        "</CellData>\n</Piece>\n</UnstructuredGrid>\n</VTKFile>\n"
    ).encode()
