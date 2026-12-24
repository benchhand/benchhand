# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One ``solver/mesh`` run: a STEP to tetrahedra at a given size, with each requested feature's faces as a group
(design-v8.7 §6 Static analysis; M3.15).

gmsh runs twice, in a scratch folder under ``outDir`` that is removed after, each run through ``runs.run_tool``:

1. A surface mesh of the STEP at the requested size, which ``faces`` resolves each requested feature against: a
   feature the part's ``features.json`` lacks, or whose witnesses resolve to no surface, stops the run with
   ``fea.feature_unknown`` before the volume is meshed.
2. The volume mesh at the same size and the requested order, with one physical surface per group, its id the gmsh
   physical tag, and one physical volume of every volume, written as MSH 4.1 ASCII.

gmsh numbers the STEP's surfaces the same way in both runs, as it reads one file with the same options. Each run is
single-threaded (``-nt 1``), so two runs of one request on one gmsh give the same mesh, byte for byte, and so the same
counts, groups and quality.

A run that gmsh ends with a non-zero exit, that writes an ``Error`` line, or whose mesh holds no volume element or a
volume element of another order than the request's, is ``fea.mesh_failed``. A ``loaded`` group whose faces hold no
node of the mesh is ``fea.load_unapplied``: its force would reach nothing. Each is a :class:`Refused` with no output.

A group holds the nodes of its faces' triangles, mid-side nodes too, and the volume elements with a face on them. The
group map records the sha256 of the mesh bytes it belongs to, which are the bytes the provider returns.
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_solver_calculix.faces import Patch, Surface, resolve, surfaces
from benchhand_solver_calculix.msh import MAX_MESH_BYTES, TETRAHEDRA, TRIANGLES, Msh, MshError, parse
from benchhand_solver_calculix.runs import RunBounds, ToolRunFailed, run_tool

FEATURE_UNKNOWN = "fea.feature_unknown"
MESH_FAILED = "fea.mesh_failed"
LOAD_UNAPPLIED = "fea.load_unapplied"
MESH_BOUNDS = RunBounds(timeout_s=600.0, max_output_bytes=1024 * 1024)
"""What one gmsh run may use: ten minutes, and its warnings and errors (``-v 2``) up to 1 MiB."""
VOLUME_GROUP = 1
"""The physical tag of the volume: physical tags are numbered per dimension, so it is apart from the groups'."""
TETRAHEDRON_OF_ORDER = {1: TETRAHEDRA[0], 2: TETRAHEDRA[1]}
FACES_OF_TETRAHEDRON = ((0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3))


@dataclass(frozen=True)
class Refused:
    """A run that gives no mesh: ``code`` is its finding code and ``reason`` says why."""

    code: str
    reason: str


@dataclass(frozen=True)
class Group:
    id: int
    role: str
    feature: str
    nodes: tuple[int, ...]
    elements: tuple[int, ...]


@dataclass(frozen=True)
class Meshed:
    """A mesh, its bytes and digest, its groups and what the result says of it."""

    body: bytes
    sha256: str
    nodes: int
    elements: int
    groups: tuple[Group, ...]
    quality: dict[str, float]

    def group_map(self) -> dict[str, Any]:
        """The ``SolverGroupMap`` of the mesh."""
        return {
            "meshSha256": self.sha256,
            "groups": [
                {
                    "id": group.id,
                    "role": group.role,
                    "feature": group.feature,
                    "nodes": list(group.nodes),
                    "elements": list(group.elements),
                }
                for group in self.groups
            ],
        }


@dataclass(frozen=True)
class Gmsh:
    """How to run gmsh: its file, its environment and the check that a cancelled request raises."""

    executable: Path
    environ: Mapping[str, str]
    check: Callable[[], None]

    def run(self, arguments: list[str], cwd: Path, output: Path) -> Msh | Refused:
        """The mesh gmsh writes at ``output`` for ``arguments``, or why there is none."""
        try:
            done = run_tool(
                [
                    str(self.executable),
                    *arguments,
                    "-nt",
                    "1",
                    "-v",
                    "2",
                    "-format",
                    "msh41",
                    "-o",
                    str(output),
                ],
                cwd=cwd,
                environ=self.environ,
                bounds=MESH_BOUNDS,
                check=self.check,
            )
        except ToolRunFailed as error:
            return Refused(error.code, str(error))
        text = done.output.decode("utf-8", "replace")
        errors = [line.strip() for line in text.splitlines() if line.lstrip().startswith("Error")]
        if done.returncode != 0 or errors:
            said = errors[0] if errors else f"it exited with {done.returncode}"
            return Refused(MESH_FAILED, f"gmsh refused to mesh the STEP: {said[:500]}")
        return read_mesh(output)


def read_mesh(path: Path) -> Msh | Refused:
    try:
        with path.open("rb") as stream:
            body = stream.read(MAX_MESH_BYTES + 1)
        return parse(body)
    except OSError as error:
        return Refused(MESH_FAILED, f"gmsh wrote no mesh: {error.strerror}")
    except MshError as error:
        return Refused(MESH_FAILED, f"gmsh wrote a mesh the provider can't read: {error}")


def mesh(
    request: dict[str, Any], features: dict[str, tuple[Patch, ...]], gmsh: Gmsh, out_dir: Path
) -> Meshed | Refused:
    """Mesh the request's STEP and mark its groups, in a scratch folder under ``out_dir`` that is removed after."""
    unknown = [group["feature"] for group in request["groups"] if group["feature"] not in features]
    if unknown:
        return Refused(FEATURE_UNKNOWN, f"the part's features.json has no feature {unknown[0]}")
    scratch = Path(tempfile.mkdtemp(prefix=".solver-mesh-", dir=out_dir))
    try:
        return _mesh(request, features, gmsh, scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _sizes(size_mm: float) -> list[str]:
    return ["-clmin", repr(size_mm), "-clmax", repr(size_mm)]


def _mesh(
    request: dict[str, Any], features: dict[str, tuple[Patch, ...]], gmsh: Gmsh, scratch: Path
) -> Meshed | Refused:
    step, size = request["step"], float(request["sizeMm"])
    surface = gmsh.run([step, "-2", *_sizes(size), "-save_all"], scratch, scratch / "surface.msh")
    if isinstance(surface, Refused):
        return surface
    tags = _resolved(request["groups"], features, surfaces(surface), size)
    if isinstance(tags, Refused):
        return tags
    script = scratch / "groups.geo"
    script.write_text(_physical_groups(request["groups"], tags), encoding="ascii")
    order = int(request["order"])
    output = scratch / "volume.msh"
    volume = gmsh.run([step, str(script), "-3", "-order", str(order), *_sizes(size)], scratch, output)
    if isinstance(volume, Refused):
        return volume
    return _meshed(output.read_bytes(), volume, request["groups"], tags, order)


def _resolved(
    groups: list[dict[str, Any]],
    features: dict[str, tuple[Patch, ...]],
    faces: dict[int, Surface],
    size: float,
) -> dict[str, frozenset[int]] | Refused:
    """The surface tags of each feature the groups name, or ``fea.feature_unknown`` for the first that resolves to
    none."""
    tags: dict[str, frozenset[int]] = {}
    for name in dict.fromkeys(group["feature"] for group in groups):
        found = resolve(features[name], faces, size)
        if found is None:
            return Refused(
                FEATURE_UNKNOWN,
                f"feature {name} of the part's features.json resolves to no face of the STEP: a witness point of it "
                "lies on no surface gmsh meshed, or on two",
            )
        tags[name] = found
    return tags


def _physical_groups(groups: list[dict[str, Any]], tags: dict[str, frozenset[int]]) -> str:
    lines = [
        f"Physical Surface({group['id']}) = {{{', '.join(str(tag) for tag in sorted(tags[group['feature']]))}}};"
        for group in groups
    ]
    return "\n".join([*lines, f"Physical Volume({VOLUME_GROUP}) = Volume{{:}};", ""])


def _meshed(
    body: bytes, volume: Msh, groups: list[dict[str, Any]], tags: dict[str, frozenset[int]], order: int
) -> Meshed | Refused:
    tetrahedra = [row for block in volume.of_dim(3) for row in block.rows]
    kinds = {block.kind for block in volume.of_dim(3)}
    if not tetrahedra or kinds != {TETRAHEDRON_OF_ORDER[order]}:
        return Refused(
            MESH_FAILED,
            f"gmsh wrote no volume of tetrahedra of order {order}: the STEP may hold no closed solid",
        )
    marked = tuple(_group(group, volume, tags[group["feature"]], tetrahedra) for group in groups)
    unloaded = next((group for group in marked if group.role == "loaded" and not group.nodes), None)
    if unloaded is not None:
        return Refused(
            LOAD_UNAPPLIED,
            f"the faces of feature {unloaded.feature}, which group {unloaded.id} loads, hold no node of the mesh",
        )
    nodes = {node for row in tetrahedra for node in row[1:]}
    return Meshed(
        body=body,
        sha256=hashlib.sha256(body).hexdigest(),
        nodes=len(nodes),
        elements=len(tetrahedra),
        groups=marked,
        quality=quality(volume, tetrahedra),
    )


def _group(
    group: dict[str, Any], volume: Msh, surface_tags: frozenset[int], tetrahedra: list[tuple[int, ...]]
) -> Group:
    triangles = [
        row
        for block in volume.of_dim(2)
        if block.entity in surface_tags and block.kind in TRIANGLES
        for row in block.rows
    ]
    faces = {frozenset(row[1:4]) for row in triangles}
    owners = {
        row[0]
        for row in tetrahedra
        if any(frozenset((row[1 + a], row[1 + b], row[1 + c])) in faces for a, b, c in FACES_OF_TETRAHEDRON)
    }
    return Group(
        id=group["id"],
        role=group["role"],
        feature=group["feature"],
        nodes=tuple(sorted({node for row in triangles for node in row[1:]})),
        elements=tuple(sorted(owners)),
    )


def mean_ratio(corners: tuple[tuple[float, float, float], ...]) -> float:
    """12 (3 V)^(2/3) over the sum of the squared edges of a tetrahedron: 1 when regular, 0 when flat."""
    a, b, c, d = corners
    u, v, w = (tuple(p[i] - a[i] for i in range(3)) for p in (b, c, d))
    volume = (
        abs(
            u[0] * (v[1] * w[2] - v[2] * w[1])
            - u[1] * (v[0] * w[2] - v[2] * w[0])
            + u[2] * (v[0] * w[1] - v[1] * w[0])
        )
        / 6
    )
    edges = sum(math.dist(p, q) ** 2 for i, p in enumerate(corners) for q in corners[i + 1 :])
    return 0.0 if edges == 0 else min(1.0, 12 * (3 * volume) ** (2 / 3) / edges)


def quality(volume: Msh, tetrahedra: list[tuple[int, ...]]) -> dict[str, float]:
    """The worst and the mean of the volume elements' mean ratios."""
    ratios = [mean_ratio(tuple(volume.nodes[node] for node in row[1:5])) for row in tetrahedra]
    return {"worst": min(ratios), "mean": math.fsum(ratios) / len(ratios)}


def as_json(value: dict[str, Any]) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode("utf-8")
