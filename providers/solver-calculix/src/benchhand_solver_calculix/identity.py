# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The identity of a solve: what ``SolverSolveOutput`` ``solvedSha256`` names (design-v8.7 §6 Static analysis;
M3.17, bead bhn-ni4ib.18).

It is the sha256 of these bytes, in order: the ASCII line ``benchhand.solver-solve/1`` and a newline, the 32 bytes of
the sha256 of the mesh's bytes as the provider read them, the 32 bytes of the sha256 of the group map's bytes as it
read them, ``eMpa`` and ``nu``, the count of ``held`` and each held id, the count of ``forces`` and each force's
group and its three components, then ``excludeMm``. A count or an id is a 4-byte big-endian unsigned integer, and a
number an 8-byte big-endian IEEE 754 double, with -0 as 0. The core works it out from its own request and credits a
reply only when the two agree, so a reply can't stand for another mesh, group map, material, load or zone than the
one it was sent with."""

from __future__ import annotations

import hashlib
import struct
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

HEAD = b"benchhand.solver-solve/1\n"


def _count(value: int) -> bytes:
    return struct.pack(">I", value)


def _numbers(values: Iterable[float]) -> bytes:
    return b"".join(struct.pack(">d", float(value) + 0.0) for value in values)


def solved_sha256(  # noqa: PLR0913 - the six inputs a solve is made of, each named as the protocol names it
    mesh_sha256: str,
    group_map_sha256: str,
    material: Mapping[str, Any],
    held: Sequence[int],
    forces: Sequence[Mapping[str, Any]],
    exclude_mm: float,
) -> str:
    """The ``solvedSha256`` of a solve of ``forces`` on the groups ``held`` of the mesh and the group map with
    these digests, with ``material`` and ``exclude_mm``."""
    parts = [HEAD, bytes.fromhex(mesh_sha256), bytes.fromhex(group_map_sha256)]
    parts.append(_numbers((material["eMpa"], material["nu"])))
    parts.append(_count(len(held)) + b"".join(_count(group) for group in held))
    parts.append(_count(len(forces)))
    parts.extend(_count(force["group"]) + _numbers(force["forceN"]) for force in forces)
    parts.append(_numbers((exclude_mm,)))
    return hashlib.sha256(b"".join(parts)).hexdigest()
