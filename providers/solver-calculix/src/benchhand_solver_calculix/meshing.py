# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One ``solver/mesh`` run: a STEP to tetrahedra at a given size, with each requested feature's faces as a group
(design-v8.7 §6 Static analysis; M3.15).

The provider reads the request's STEP once, within its bound (``inputs``), and stages those bytes as ``part.step``
in a scratch folder under ``outDir`` that is removed after. gmsh then runs twice on that copy, never on the caller's
file, each run through ``runs.run_tool`` with the scratch folder as its working folder, its ``HOME`` and its
``TMPDIR``:

1. The face query (``faces``): gmsh reads the copy into OpenCASCADE and, for each witness point of each requested
   feature, ranks the STEP's trimmed faces by their distance from it, and gives the outward normal at the witness of
   the nearest. A feature the part's ``features.json`` lacks, a witness on no face or on more than one, and a witness
   on one face whose normal there isn't the patch's, stop the run with ``fea.feature_unknown`` before anything is
   meshed.
2. The volume mesh of the same copy, read the same way, at the requested size and order, with one physical surface
   per group, its id the gmsh physical tag, holding the faces the query found, and one physical volume of every
   volume, written as MSH 4.1 ASCII.

gmsh gives a STEP's faces the same tags each time it reads the same bytes in the same way, so the faces of the
query are those of the mesh. A STEP saved again while the request runs changes neither run, since both read the
copy. Each run is single-threaded (``-nt 1``), so two runs of one request on one gmsh give the same mesh, byte for
byte, and so the same counts, groups and quality.

A run that gmsh ends with a non-zero exit, that writes an ``Error`` line, or whose mesh holds no volume element or a
volume element of another order than the request's, is ``fea.mesh_failed``. A group is taken from the volume
elements, the ones a solve uses: it holds the elements that have a face on one of its faces' triangles, and the
nodes of those element faces, mid-side nodes too. A ``loaded`` group that holds no element is ``fea.load_unapplied``:
no node of the volume carries its force. Each is a :class:`Refused` with no output.

The mesh is read once, within ``MAX_MESH_BYTES``, and the bytes parsed are the bytes returned: the group map records
their sha256.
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

from benchhand_solver_calculix.faces import (
    ANSWER_FILE,
    MAX_ANSWER_BYTES,
    NORMAL_COSINE,
    WITNESS_TOLERANCE_MM,
    AnswerError,
    Found,
    Patch,
    Vec,
    cosine,
    faces_of,
    query_script,
)
from benchhand_solver_calculix.inputs import InputError, read_regular
from benchhand_solver_calculix.msh import MAX_MESH_BYTES, TETRAHEDRA, TRIANGLES, Msh, MshError, parse
from benchhand_solver_calculix.runs import RunBounds, ToolRunFailed, run_tool

FEATURE_UNKNOWN = "fea.feature_unknown"
MESH_FAILED = "fea.mesh_failed"
LOAD_UNAPPLIED = "fea.load_unapplied"
MESH_BOUNDS = RunBounds(timeout_s=600.0, max_output_bytes=1024 * 1024)
"""What one gmsh run may use: ten minutes, and its warnings and errors (``-v 2``) up to 1 MiB."""
STRAIGHT_MID_SIDE_NODES = ["-setnumber", "Mesh.SecondOrderLinear", "1"]
"""gmsh's option that puts each mid-side node of a second-order element at the midpoint of its edge, so every element
is straight-sided. By default gmsh puts the nodes of a boundary element on the curved surface, and once the size passes
the radius of a bore or a fillet the element turns inside out: ccx refuses its deck with ``nonpositive jacobian`` (M3.18:
the lamp's base plate, at every one of its coarse levels). ``-optimize_ho`` repairs such elements, but its result differs
from run to run, which breaks the same-request, same-bytes rule below. A straight-sided element is valid wherever its
four corners are, and a planar part's mid-side nodes lie there already, so it changes nothing for the fea-beam. On a
curved face it moves the nodes the face's load is spread over and that the zone's clearance is measured from; the
fea-kirsch plate's hole still converges to its analytic peak (M3.18)."""

STAGED_STEP = "part.step"
"""The name of the staged copy of the request's STEP in the scratch folder."""
VOLUME_GROUP = 1
"""The physical tag of the volume: physical tags are numbered per dimension, so it is apart from the groups'."""
TETRAHEDRON_OF_ORDER = {1: TETRAHEDRA[0], 2: TETRAHEDRA[1]}
FACES_OF_TETRAHEDRON = ((0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3))
"""The corners of each face of a tetrahedron, by their place among its first four nodes."""
EDGES_OF_TETRAHEDRON = ((0, 1), (1, 2), (2, 0), (3, 0), (3, 2), (3, 1))
"""gmsh's order of a tetrahedron's edges: the mid-side node of edge ``i`` of a second-order one is its node 4 + i."""
MIDS_OF_FACE = {
    face: tuple(4 + i for i, (a, b) in enumerate(EDGES_OF_TETRAHEDRON) if a in face and b in face)
    for face in FACES_OF_TETRAHEDRON
}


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

    def run(self, arguments: list[str], scratch: Path) -> Refused | None:
        """Run gmsh on ``arguments`` in ``scratch``, which is its ``HOME`` and ``TMPDIR`` too, so the files it keeps
        of its own stay there. None when it ran clean, or why it didn't."""
        environ = {**self.environ, "HOME": str(scratch), "TMPDIR": str(scratch)}
        try:
            done = run_tool(
                [str(self.executable), *arguments, "-nt", "1", "-v", "2"],
                cwd=scratch,
                environ=environ,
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
        return None


def read_mesh(path: Path) -> tuple[bytes, Msh] | Refused:
    """The bytes of the mesh at ``path``, read once within ``MAX_MESH_BYTES``, and what they hold."""
    try:
        body = read_regular(str(path), MAX_MESH_BYTES, "gmsh's mesh")
        return body, parse(body)
    except InputError as error:
        return Refused(MESH_FAILED, f"gmsh wrote no mesh the provider can read: {error}")
    except MshError as error:
        return Refused(MESH_FAILED, f"gmsh wrote a mesh the provider can't read: {error}")


def mesh(
    request: dict[str, Any], features: dict[str, tuple[Patch, ...]], step: bytes, gmsh: Gmsh, out_dir: Path
) -> Meshed | Refused:
    """Mesh ``step``, the bytes of the request's STEP, and mark its groups, in a scratch folder under ``out_dir``
    that is removed after."""
    unknown = [group["feature"] for group in request["groups"] if group["feature"] not in features]
    if unknown:
        return Refused(FEATURE_UNKNOWN, f"the part's features.json has no feature {unknown[0]}")
    scratch = Path(tempfile.mkdtemp(prefix=".solver-mesh-", dir=out_dir))
    try:
        (scratch / STAGED_STEP).write_bytes(step)
        return _mesh(request, features, gmsh, scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _sizes(size_mm: float) -> list[str]:
    return ["-clmin", repr(size_mm), "-clmax", repr(size_mm)]


def _mesh(
    request: dict[str, Any], features: dict[str, tuple[Patch, ...]], gmsh: Gmsh, scratch: Path
) -> Meshed | Refused:
    tags = _resolved(request["groups"], features, gmsh, scratch)
    if isinstance(tags, Refused):
        return tags
    script = scratch / "volume.geo"
    script.write_text(_volume_script(request["groups"], tags), encoding="utf-8")
    order = int(request["order"])
    output = scratch / "volume.msh"
    arguments = [str(script), "-3", "-order", str(order), *_sizes(float(request["sizeMm"]))]
    if order == 2:
        arguments.extend(STRAIGHT_MID_SIDE_NODES)
    refused = gmsh.run([*arguments, "-format", "msh41", "-o", str(output)], scratch)
    if refused is not None:
        return refused
    read = read_mesh(output)
    if isinstance(read, Refused):
        return read
    return _meshed(*read, request["groups"], tags, order)


def _answer(points: list[Vec], gmsh: Gmsh, scratch: Path) -> list[Found] | Refused:
    """The faces of the staged STEP within the tolerance of each of ``points``, and the normal of the nearest, by
    gmsh's face query."""
    script = scratch / "faces.geo"
    script.write_text(query_script(STAGED_STEP, points), encoding="utf-8")
    refused = gmsh.run([str(script), "-parse_and_exit"], scratch)
    if refused is not None:
        return refused
    try:
        text = read_regular(str(scratch / ANSWER_FILE), MAX_ANSWER_BYTES, "gmsh's face query answer")
        return faces_of(text.decode("ascii"), len(points))
    except (InputError, AnswerError, UnicodeDecodeError) as error:
        return Refused(
            MESH_FAILED, f"gmsh's face query of the STEP gave no answer the provider can read: {error}"
        )


def _plain(vector: Vec) -> list[float]:
    """``vector`` to nine places, with no negative zero, as a message gives it."""
    return [round(value, 9) + 0.0 for value in vector]


def _off(name: str, patch: Patch, found: Found) -> Refused | None:
    """``fea.feature_unknown`` when the witness of ``patch`` is on no face, on more than one, or on one whose outward
    normal there isn't the patch's; None when it is on one face with that normal."""
    if len(found.faces) != 1 or found.normal is None:
        where = "no face" if not found.faces else f"{len(found.faces)} faces, an edge or a corner they share,"
        return Refused(
            FEATURE_UNKNOWN,
            f"feature {name} of the part's features.json resolves to no face of the STEP: its witness point "
            f"{list(patch.point)} lies on {where} within {WITNESS_TOLERANCE_MM:g} mm",
        )
    if cosine(found.normal, patch.normal) >= NORMAL_COSINE:
        return None
    angle = math.degrees(math.acos(max(-1.0, min(1.0, cosine(found.normal, patch.normal)))))
    allowed = math.degrees(math.acos(NORMAL_COSINE))
    return Refused(
        FEATURE_UNKNOWN,
        f"feature {name} of the part's features.json resolves to no face of the STEP: its witness point "
        f"{list(patch.point)} lies on one face, whose outward normal there, {_plain(found.normal)}, is {angle:.3g} "
        f"degrees from the feature's normal {list(patch.normal)}, more than the {allowed:.2g} degrees allowed",
    )


def _resolved(
    groups: list[dict[str, Any]], features: dict[str, tuple[Patch, ...]], gmsh: Gmsh, scratch: Path
) -> dict[str, frozenset[int]] | Refused:
    """The surface tags of each feature the groups name, or ``fea.feature_unknown`` for the first with a witness on
    no face, on more than one, or on one whose normal isn't the witness's."""
    names = list(dict.fromkeys(group["feature"] for group in groups))
    patches = [patch for name in names for patch in features[name]]
    answer = _answer([patch.point for patch in patches], gmsh, scratch)
    if isinstance(answer, Refused):
        return answer
    tags: dict[str, frozenset[int]] = {}
    found = iter(zip(patches, answer, strict=True))
    for name in names:
        faces: set[int] = set()
        for patch, on in (next(found) for _ in features[name]):
            refused = _off(name, patch, on)
            if refused is not None:
                return refused
            faces |= on.faces
        tags[name] = frozenset(faces)
    return tags


def _volume_script(groups: list[dict[str, Any]], tags: dict[str, frozenset[int]]) -> str:
    lines = [
        f"Physical Surface({group['id']}) = {{{', '.join(str(tag) for tag in sorted(tags[group['feature']]))}}};"
        for group in groups
    ]
    head = ['SetFactory("OpenCASCADE");', f'Merge "{STAGED_STEP}";']
    return "\n".join([*head, *lines, f"Physical Volume({VOLUME_GROUP}) = Volume{{:}};", ""])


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
    triangles = {group["id"]: _triangles(volume, tags[group["feature"]]) for group in groups}
    owners = _owners(tetrahedra, frozenset().union(*triangles.values()))
    marked = tuple(_group(group, triangles[group["id"]], owners) for group in groups)
    unloaded = next((group for group in marked if group.role == "loaded" and not group.elements), None)
    if unloaded is not None:
        return Refused(
            LOAD_UNAPPLIED,
            f"the faces of feature {unloaded.feature}, which group {unloaded.id} loads, hold no node of a volume "
            "element of the mesh",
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


def _triangles(volume: Msh, surface_tags: frozenset[int]) -> frozenset[frozenset[int]]:
    """The corners of each triangle on the surfaces ``surface_tags``."""
    return frozenset(
        frozenset(row[1:4])
        for block in volume.of_dim(2)
        if block.entity in surface_tags and block.kind in TRIANGLES
        for row in block.rows
    )


def _owners(
    tetrahedra: list[tuple[int, ...]], wanted: frozenset[frozenset[int]]
) -> dict[frozenset[int], list[tuple[int, tuple[int, ...]]]]:
    """For each of the ``wanted`` triangles that is a face of a volume element, each such element's tag and the nodes
    of that face of it, its corners and, for a second-order element, its mid-side nodes."""
    owners: dict[frozenset[int], list[tuple[int, tuple[int, ...]]]] = {}
    for row in tetrahedra:
        nodes = row[1:]
        for face in FACES_OF_TETRAHEDRON:
            corners = frozenset(nodes[i] for i in face)
            if corners in wanted:
                mids = tuple(nodes[i] for i in MIDS_OF_FACE[face]) if len(nodes) > 4 else ()
                owners.setdefault(corners, []).append((row[0], (*corners, *mids)))
    return owners


def _group(
    group: dict[str, Any],
    triangles: frozenset[frozenset[int]],
    owners: dict[frozenset[int], list[tuple[int, tuple[int, ...]]]],
) -> Group:
    held = [owner for corners in triangles for owner in owners.get(corners, ())]
    return Group(
        id=group["id"],
        role=group["role"],
        feature=group["feature"],
        nodes=tuple(sorted({node for _, nodes in held for node in nodes})),
        elements=tuple(sorted({element for element, _ in held})),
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
