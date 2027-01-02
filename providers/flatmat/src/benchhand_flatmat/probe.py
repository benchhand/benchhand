# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``probe`` subcommand of sheet-flatmat: ``benchhand sheet-flatmat probe`` (bead bhn-sdf1k).

The answer is a ``ProviderProbeReport`` (``provider/probe``). The provider needs flatmat, and the libraries its DXF
and flat-pattern geometry use, ``ezdxf`` and ``shapely``. Beside importing each, the probe runs flatmat's export: it
builds a 40 mm by 20 mm rectangle as a ``FlatPattern``, writes it as a DXF in a scratch folder of its own, and reads the
DXF back with ezdxf, which must hold exactly the rectangle's four edges: four ``LINE`` entities whose endpoints are
the rectangle's corners, each edge once, in any order and either direction. A flatmat that imports and can't write that DXF is
``missing`` its ``flatmat:dxf-export``. The probe unfolds no STEP, because it holds none: the STEP reader is flatmat's
own and is exercised by the hook's tests. Nothing it writes outlives it."""

from __future__ import annotations

import os
import tempfile

from benchhand_contracts.models.provider.probe_schema import ProbeFinding, ProbeNeed
from benchhand_contracts.models.provider.protocol_schema import CliRunParams
from benchhand_provider import Context, HookResultBase
from benchhand_provider import probe as reporting

EXPORT_NEED = "flatmat:dxf-export"
FIX = "Rebuild the provider's environment: run benchhand doctor --warm."
WIDTH, HEIGHT = 40.0, 20.0
LIBRARIES = (("flatmat", "flatmat"), ("ezdxf", "ezdxf"), ("shapely", "shapely"))
CORNERS = ((0.0, 0.0), (WIDTH, 0.0), (WIDTH, HEIGHT), (0.0, HEIGHT))
DIGITS = 6
"""The endpoints are compared rounded to a micrometre, as the DXF writes them."""

Edge = frozenset[tuple[float, float]]


def edge(start: tuple[float, float], end: tuple[float, float]) -> Edge:
    """An edge by its two endpoints, whatever its direction."""
    return frozenset((round(x, DIGITS), round(y, DIGITS)) for x, y in (start, end))


EDGES = [edge(CORNERS[each], CORNERS[(each + 1) % 4]) for each in range(4)]


def read_back(entities: object) -> list[Edge] | None:
    """The edges of the DXF's modelspace ``entities``, or None when one of them isn't a ``LINE``."""
    edges: list[Edge] = []
    for each in entities:  # type: ignore[attr-defined]  # an ezdxf modelspace
        if each.dxftype() != "LINE":
            return None
        edges.append(edge(tuple(each.dxf.start)[:2], tuple(each.dxf.end)[:2]))
    return edges


def same_edges(found: list[Edge] | None) -> bool:
    """Whether ``found`` holds each of the rectangle's edges exactly once, and nothing else."""
    return found is not None and sorted(found, key=sorted) == sorted(EDGES, key=sorted)


def exported() -> ProbeNeed:
    """``flatmat:dxf-export``: found when the rectangle's DXF reads back as its four lines."""
    try:
        import flatmat  # noqa: PLC0415 - this provider's libraries
        from ezdxf.filemanagement import readfile  # noqa: PLC0415

        outer = flatmat.Loop2D(
            tuple(flatmat.Line(CORNERS[each], CORNERS[(each + 1) % 4]) for each in range(4))
        )
        pattern = flatmat.FlatPattern(
            outer=outer,
            holes=(),
            bend_lines=(),
            bends=(),
            thickness=1.0,
            k_model="din6935",
            area=WIDTH * HEIGHT,
        )
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "probe.dxf")
            flatmat.write_dxf(pattern, path, deterministic=True)
            found = read_back(readfile(path).modelspace())
    except Exception:  # noqa: BLE001 - whatever flatmat or ezdxf raises, the provider can't write a flat pattern
        return reporting.missing(EXPORT_NEED)
    return reporting.found(EXPORT_NEED) if same_edges(found) else reporting.missing(EXPORT_NEED)


def checked() -> tuple[list[ProbeNeed], list[ProbeFinding]]:
    """The needs of this provider, each with what the probe found, and the findings of those it didn't."""
    needs = [reporting.python_module(name, distribution) for name, distribution in LIBRARIES]
    findings = [
        reporting.module_finding("flatmat", need, FIX) for need in needs if need.state.value != "found"
    ]
    if findings:
        return [*needs, reporting.missing(EXPORT_NEED)], findings
    export = exported()
    if export.state.value != "found":
        findings.append(
            reporting.named(
                "flatmat.dxf_export_failed",
                "flatmat imports, and it couldn't write a flat pattern as a DXF that reads back.",
                FIX,
            )
        )
    return [*needs, export], findings


def probe(params: CliRunParams, _ctx: Context) -> HookResultBase:
    """The subcommand's body."""
    reporting.no_arguments(params)
    needs, findings = checked()
    return reporting.probe_result("sheet-flatmat", needs, findings)
