# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One ``solver/solve`` run: a load case on a ``solver/mesh`` mesh, solved by ccx and read back (design-v8.7 §6
Static analysis; M3.16).

Before ccx starts, ``prepare`` reads the request's mesh and group map once each, within their bounds, and refuses
with an :class:`InputError` or a :class:`DeckError`:

- a mesh whose sha256 isn't ``meshSha256``, and a group map that isn't JSON, names one key twice in an object, breaks
  ``SolverGroupMap``, is of another mesh, holds one group id twice, or names a node or element the mesh's volume
  lacks;
- a ``held`` id that isn't a held group of the map, a force on a group that isn't a loaded group of it, either one
  named twice, and a held or loaded group that holds no node;
- a held or loaded group whose faces, the triangles of the mesh's physical surface of its id (``deck``), aren't
  each one volume element's face, or whose nodes and elements in the map aren't those of its faces;
- a loaded group whose every node is held, so its force goes straight into the support.

It then makes the deck. A group's faces carry its loads and make its part of the zone (``zone``), which is never
larger than the true one: a curved face's flat triangles are taken in by how far they may lie from it.

``solve`` writes the deck as ``job.inp`` in a scratch folder under ``outDir``, which is removed after, and runs ccx
on it once through ``runs.run_tool``, single-threaded, with the scratch folder as its working folder, ``HOME`` and
``TMPDIR``, and bounded to ``SOLVE_BOUNDS``. A ccx that exits non-zero or writes an ``*ERROR`` line, or whose results
can't be read or aren't this deck's (``results``), is ``fea.solver_failed``; one past its time bound is
``fea.timeout``. Each is a :class:`Refused`.

Then the loads are checked (design-v8.7 §6, C-05) against the deck, whose loads at a node are the sum of every
force's share there, since two loaded groups may share the nodes of an edge. Each force is checked on its own:

- ccx's total at each loaded group's nodes that aren't held, less the deck's loads of the other forces there, is
  what it took of that group's own force. It must lie within 0.1 % of the force's own loads at those nodes, of the
  sum of their magnitudes, so a large force on a shared edge can't widen a small force's tolerance, and a nonzero
  force's total may never be zero;
- the reaction, ccx's total at the held nodes, must balance the deck's loads at the nodes that aren't held within
  0.1 % of the sum of the forces' magnitudes. A load at a held node goes straight into the support, and ccx leaves it
  out of its total there;
- each tolerance also allows for the seven digits ccx prints of a total, and for ``NOISE_SHARE`` of the sum of the
  forces' magnitudes, what a direct solve leaves at a node no force loads. A nonzero force whose 0.1 % doesn't
  exceed that, as when a far larger force shares its nodes and fills the printed digits of their total, or whose own
  loads there sum to no more than its tolerance, can't be told apart from no force at all, and is a mismatch;
- a nonzero force that leaves every displacement or every stress at zero fails too.

A solve that fails a check has the code ``fea.load_mismatch`` and neither value. One that passes has the largest
displacement of any node and the largest von Mises stress over the nodes outside the zone. Beside that stress it
gives the band of each held and loaded group, in the request's order: the nodes outside the zone within twice
``excludeMm`` of the group's faces, a band never smaller than the true one (``zone``), with the largest stress among
them. The core reads the bands to tell whether a stress rises into a zone, which then may govern (design-v8.7 §6,
C-06). Either way the output
names the solve's identity, ``solvedSha256`` (``identity``), over the bytes of the mesh and the group map ``prepare``
read and the material, held groups, forces and zone's distance the deck and the zone are made of, so the core can
tell a reply to its own request from one to another. The two runs of one request give the same numbers: the deck is
the same, byte for byte, and ccx runs on one thread with its direct solver.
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

from benchhand_provider import contract

from benchhand_solver_calculix.deck import (
    FRD_ELEMENT,
    JOB,
    Deck,
    Face,
    Load,
    Volume,
    ccx_nodes,
    deck,
    face_index,
    face_triangles,
    group_faces,
    nodal_loads,
    shares,
    volume_of,
)
from benchhand_solver_calculix.identity import solved_sha256
from benchhand_solver_calculix.inputs import InputError, open_regular, read_regular
from benchhand_solver_calculix.meshing import Refused
from benchhand_solver_calculix.msh import MAX_MESH_BYTES, Msh, MshError, parse
from benchhand_solver_calculix.results import (
    Expected,
    ResultError,
    Vec,
    dat_cap,
    fields,
    magnitude,
    totals,
    von_mises,
)
from benchhand_solver_calculix.runs import FAILED_CODE, RunBounds, ToolRunFailed, run_tool
from benchhand_solver_calculix.sections import Sections
from benchhand_solver_calculix.zone import Zone

LOAD_MISMATCH = "fea.load_mismatch"
SOLVE_BOUNDS = RunBounds(timeout_s=1800.0, max_output_bytes=1024 * 1024)
"""What one ccx run may use: half an hour, and what it prints up to 1 MiB. The fea-beam's finest mesh, 75,000 nodes
of second-order tetrahedra, solves in under a minute on one thread."""
MAX_MAP_BYTES = 64 * 1024**2
"""The largest group map read: its node and element ids, a few for each node of a face."""
LOAD_TOLERANCE = 1e-3
"""How far a resultant or the reaction may be off: 0.1 % (design-v8.7 §6, C-05)."""
PRINTED = 5e-7
"""How far a total ccx prints may be off its value: half a unit in the seventh significant digit."""
NOISE_SHARE = 1e-9
"""What a direct solve may leave at a node no force loads, as a share of the sum of the forces' magnitudes: ccx 2.23
left 2e-11 of the 10 N at the fea-beam's 75,000 nodes."""
GROUP_MAP = "SolverGroupMap"
BAND_SPAN = 2.0
"""How far a group's band reaches from its faces, in ``excludeMm``: the band is the nodes outside the zone within
twice its distance, a band as wide as the zone just outside it."""


@dataclass(frozen=True)
class Target:
    """What ccx's total at one loaded group's nodes that aren't held must be: ``expected``, the deck's loads there
    from every force, of which ``others`` are the other forces' and ``own`` the group's own force's, and ``scale``,
    the sum of the magnitudes of its own loads there, which scales its tolerance."""

    group: int
    force: Vec
    set_name: str
    expected: Vec
    own: Vec
    others: Vec
    scale: float


@dataclass(frozen=True)
class Balance:
    """What ccx's totals must give: each loaded group's target, and the reaction at the set ``held``, which balances
    the deck's loads at the nodes that aren't held, within a tolerance of ``scale``, the forces' magnitudes summed."""

    targets: list[Target]
    held: str
    reaction: Vec
    scale: float


@dataclass(frozen=True)
class Problem:
    """A request made ready to solve: its mesh, its deck, what ccx must give back for it, and the zone round its held
    and loaded faces."""

    mesh: Msh
    volume: Volume
    deck: Deck
    loads: list[Load]
    balance: Balance
    expected: Expected
    zone: Zone
    bands: tuple[tuple[int, Zone], ...]
    """Each held and loaded group's id, in the request's order, with the zone of twice ``excludeMm`` round its faces,
    made ``outer`` so that it holds every node within that distance of them."""
    zones: tuple[tuple[int, Zone], ...]
    """Each held and loaded group's id, in the request's order, with the zone of ``excludeMm`` round its faces alone,
    whose sections ``sections`` judges."""
    loaded_nodes: frozenset[int]
    """The nodes of the held and loaded groups' faces, where ccx gives the reactions and the loads."""
    exclude_mm: float
    solved_sha256: str
    """The solve's identity (:func:`~benchhand_solver_calculix.identity.solved_sha256`), over the bytes of the mesh
    and the group map this request read and the material, the held groups, the forces and the zone's distance its
    deck and zone are made of."""

    @property
    def text(self) -> str:
        return self.deck.text


def _read_mesh(request: dict[str, Any]) -> tuple[Msh, str]:
    """The mesh, read once, and the sha256 of the bytes it was read from."""
    body = read_regular(request["mesh"], MAX_MESH_BYTES, "the mesh")
    digest = hashlib.sha256(body).hexdigest()
    if digest != request["meshSha256"]:
        raise InputError("the mesh's sha256 is not the input's meshSha256")
    try:
        return parse(body), digest
    except MshError as error:
        raise InputError(f"the mesh can't be read: {error}") from None


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """A JSON object, refused when it names a key twice: the later value would silently replace the earlier."""
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise InputError(f"the group map names the key {key[:40]!r} twice in one object")
        value[key] = item
    return value


def _read_map(request: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The group map, read once, and the sha256 of the bytes it was read from."""
    body = read_regular(request["groupMap"], MAX_MAP_BYTES, "the group map")
    try:
        document = json.loads(body, object_pairs_hook=_object)
    except InputError:
        raise
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise InputError("the group map is not JSON") from None
    received, found = contract.receive(GROUP_MAP, document)
    if found:
        raise InputError(f"the group map breaks {GROUP_MAP} at {found[0].pointer or '/'}: {found[0].message}")
    if received["meshSha256"] != request["meshSha256"]:
        raise InputError("the group map is of another mesh: its meshSha256 is not the input's")
    return received, hashlib.sha256(body).hexdigest()


def _groups(group_map: dict[str, Any], volume: Volume) -> dict[int, dict[str, Any]]:
    """The map's groups by id, each id once, each naming only nodes and elements of the mesh's volume."""
    nodes = set(volume.nodes)
    groups: dict[int, dict[str, Any]] = {}
    for group in group_map["groups"]:
        if group["id"] in groups:
            raise InputError(f"the group map holds group {group['id']} twice")
        if not set(group["nodes"]) <= nodes or not set(group["elements"]) <= volume.elements.keys():
            raise InputError(f"the group map's group {group['id']} names a node or element the mesh lacks")
        groups[group["id"]] = group
    return groups


def _of_role(
    groups: dict[int, dict[str, Any]], ids: list[int], role: str, field: str
) -> list[dict[str, Any]]:
    if len(set(ids)) != len(ids):
        raise InputError(f"the input's {field} names one group twice")
    wrong = next((group for group in ids if groups.get(group, {}).get("role") != role), None)
    if wrong is not None:
        raise InputError(
            f"the input's {field} names group {wrong}, which is not a {role} group of the group map"
        )
    empty = next((group for group in ids if not groups[group]["nodes"]), None)
    if empty is not None:
        raise InputError(f"the group map's {role} group {empty} holds no node")
    return [groups[group] for group in ids]


def _faces(mesh: Msh, volume: Volume, chosen: list[dict[str, Any]]) -> dict[int, list[Face]]:
    """The faces of each chosen group, from the mesh's physical surfaces, which the map must agree with."""
    index = face_index(volume)
    found: dict[int, list[Face]] = {}
    for group in chosen:
        faces = group_faces(mesh, index, group["id"])
        nodes = {node for face in faces for node in face.nodes}
        elements = {face.element for face in faces}
        if nodes != set(group["nodes"]) or elements != set(group["elements"]):
            raise InputError(
                f"the group map's group {group['id']} doesn't hold the nodes and elements of the mesh's faces of "
                "that group"
            )
        found[group["id"]] = faces
    return found


def _sub(a: Vec, b: Vec) -> Vec:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _sum(vectors: list[Vec]) -> Vec:
    return (
        math.fsum(v[0] for v in vectors),
        math.fsum(v[1] for v in vectors),
        math.fsum(v[2] for v in vectors),
    )


def _own(load: Load) -> dict[int, Vec]:
    """The deck's loads of ``load``'s force alone at its group's nodes that aren't held."""
    x, y, z = load.force
    return {
        node: (x * load.shares[node], y * load.shares[node], z * load.shares[node])
        for node in load.free
        if node in load.shares
    }


def _target(made: Deck, load: Load, nodal: Mapping[int, Vec]) -> Target:
    own = _own(load)
    total = [nodal[node] for node in load.free if node in nodal]
    others = [_sub(nodal[node], own.get(node, (0.0, 0.0, 0.0))) for node in load.free if node in nodal]
    return Target(
        group=load.group,
        force=load.force,
        set_name=made.names.load(load.group),
        expected=_sum(total),
        own=_sum(list(own.values())),
        others=_sum(others),
        scale=math.fsum(magnitude(value) for value in own.values()),
    )


def _balance(made: Deck, loads: list[Load], held: frozenset[int]) -> Balance:
    nodal = nodal_loads(loads)
    free = _sum([value for node, value in nodal.items() if node not in held])
    return Balance(
        targets=[_target(made, load, nodal) for load in loads],
        held=made.names.held,
        reaction=(-free[0], -free[1], -free[2]),
        scale=math.fsum(magnitude(load.force) for load in loads),
    )


def _loads(
    mesh: Msh, faces: Mapping[int, list[Face]], forces: list[dict[str, Any]], held: frozenset[int]
) -> list[Load]:
    loads: list[Load] = []
    for force in forces:
        group = force["group"]
        free = sorted({node for face in faces[group] for node in face.nodes} - held)
        if not free:
            raise InputError(
                f"every node of loaded group {group} is held, so its force never reaches the part"
            )
        x, y, z = force["forceN"]
        loads.append(Load(group, (x, y, z), shares(faces[group], mesh.nodes), tuple(free)))
    return loads


def prepare(request: dict[str, Any]) -> Problem:
    """The request's mesh, group map and deck. Raises :class:`InputError` or :class:`DeckError`."""
    mesh, mesh_sha256 = _read_mesh(request)
    volume = volume_of(mesh)
    group_map, map_sha256 = _read_map(request)
    groups = _groups(group_map, volume)
    held_groups = _of_role(groups, request["held"], "held", "held")
    forces = request["forces"]
    loaded = _of_role(groups, [force["group"] for force in forces], "loaded", "forces")
    faces = _faces(mesh, volume, [*held_groups, *loaded])
    held = frozenset(node for group in held_groups for face in faces[group["id"]] for node in face.nodes)
    loads = _loads(mesh, faces, forces, held)
    made = deck(mesh, volume, request["material"], held, loads)
    exclude = float(request["excludeMm"])
    by_group = {
        group["id"]: [
            (chord.corners, chord.bound)
            for face in faces[group["id"]]
            for chord in face_triangles(face, mesh.nodes)
        ]
        for group in (*held_groups, *loaded)
    }
    expected = Expected(
        nodes={node: mesh.nodes[node] for node in volume.nodes},
        elements={element: ccx_nodes(volume, element) for element in volume.elements},
        kind=FRD_ELEMENT[volume.kind],
        material=made.names.material,
    )
    return Problem(
        mesh=mesh,
        volume=volume,
        deck=made,
        loads=loads,
        balance=_balance(made, loads, held),
        expected=expected,
        zone=Zone([each for found in by_group.values() for each in found], exclude),
        bands=tuple(
            (group, Zone(found, BAND_SPAN * exclude, outer=True)) for group, found in by_group.items()
        ),
        zones=tuple((group, Zone(found, exclude)) for group, found in by_group.items()),
        loaded_nodes=frozenset(node for found in faces.values() for face in found for node in face.nodes),
        exclude_mm=exclude,
        solved_sha256=solved_sha256(
            mesh_sha256, map_sha256, request["material"], request["held"], forces, request["excludeMm"]
        ),
    )


@dataclass(frozen=True)
class Solved:
    """What a ``SolverSolveOutput`` holds but the ccx version, and why its loads don't check when they don't."""

    output: dict[str, Any]
    mismatch: str | None


@dataclass(frozen=True)
class Ccx:
    """How to run ccx: its file, its environment and the check that a cancelled request raises."""

    executable: Path
    environ: Mapping[str, str]
    check: Callable[[], None]

    def run(self, scratch: Path) -> Refused | None:
        """Run ccx on the deck in ``scratch``. None when it ran clean, or why it didn't."""
        environ = {**self.environ, "HOME": str(scratch), "TMPDIR": str(scratch)}
        try:
            done = run_tool(
                [str(self.executable), "-i", JOB],
                cwd=scratch,
                environ=environ,
                bounds=SOLVE_BOUNDS,
                check=self.check,
            )
        except ToolRunFailed as error:
            return Refused(error.code, str(error))
        text = done.output.decode("utf-8", "replace")
        errors = [line.strip() for line in text.splitlines() if line.lstrip().startswith("*ERROR")]
        if done.returncode != 0 or errors:
            said = errors[0] if errors else f"it exited with {done.returncode}"
            return Refused(FAILED_CODE, f"ccx refused to solve the deck: {said[:500]}")
        return None


def solve(problem: Problem, ccx: Ccx, out_dir: Path) -> Solved | Refused:
    """Solve ``problem`` with ``ccx`` in a scratch folder under ``out_dir`` that is removed after."""
    scratch = Path(tempfile.mkdtemp(prefix=".solver-solve-", dir=out_dir))
    try:
        (scratch / f"{JOB}.inp").write_text(problem.text, encoding="ascii")
        refused = ccx.run(scratch)
        if refused is not None:
            return refused
        return _read_back(problem, scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _read_back(problem: Problem, scratch: Path) -> Solved | Refused:
    nodes = problem.volume.nodes
    balance = problem.balance
    sets = [balance.held, *(target.set_name for target in balance.targets)]
    try:
        with open_regular(str(scratch / f"{JOB}.frd"), problem.expected.cap, "ccx's .frd file") as stream:
            solved = fields(stream, problem.expected)
        with open_regular(str(scratch / f"{JOB}.dat"), dat_cap(len(sets)), "ccx's .dat file") as stream:
            printed = totals(stream, sets, solved.at)
    except (InputError, ResultError) as error:
        return Refused(FAILED_CODE, f"ccx wrote no results the provider can read: {error}")
    outside = [node for node in nodes if not problem.zone.holds(problem.mesh.nodes[node])]
    stress = {node: von_mises(solved.stress[node]) for node in nodes}
    output: dict[str, Any] = {
        "solvedSha256": problem.solved_sha256,
        "nodes": len(nodes),
        "forces": [
            {
                "group": target.group,
                "appliedN": list(target.force),
                "expectedN": list(target.expected),
                "resultantN": list(printed[target.set_name]),
            }
            for target in balance.targets
        ],
        "reactionN": list(printed[balance.held]),
        "nodesOutsideZone": len(outside),
    }
    largest = max(magnitude(solved.displacement[node]) for node in nodes)
    mismatch = load_mismatch(balance, printed, largest, max(stress.values()))
    if mismatch is not None:
        return Solved({**output, "code": LOAD_MISMATCH}, mismatch)
    output["maxDisplacementMm"] = largest
    if outside:
        peak = max(stress[node] for node in outside)
        output["maxVonMisesMpa"] = peak
        output["peakClearanceMm"] = min(
            problem.zone.clearance(problem.mesh.nodes[node]) for node in outside if stress[node] == peak
        )
        output["bands"] = [_band(group, band, outside, problem.mesh, stress) for group, band in problem.bands]
        output["sections"] = _sections(problem, solved.force)
    return Solved(output, None)


def _sections(problem: Problem, force: Mapping[int, tuple[float, ...]]) -> list[dict[str, Any]]:
    """The nominal stress of the sections through each group's zone (``sections``), from ccx's forces at the held
    and loaded groups' nodes."""
    coordinates = problem.mesh.nodes
    forces = {node: (force[node][0], force[node][1], force[node][2]) for node in problem.loaded_nodes}
    cut = Sections(coordinates, list(problem.volume.elements.values()), forces)
    return [
        cut.assess(group, frozenset(n for n in cut.corners if zone.holds(coordinates[n])), problem.exclude_mm)
        for group, zone in problem.zones
    ]


def _band(
    group: int, band: Zone, outside: list[int], mesh: Msh, stress: Mapping[int, float]
) -> dict[str, Any]:
    """The nodes outside the zone that lie in ``group``'s band, and the largest stress among them when any do."""
    near = [node for node in outside if band.holds(mesh.nodes[node])]
    found: dict[str, Any] = {"group": group, "nodes": len(near)}
    if near:
        found["maxVonMisesMpa"] = max(stress[node] for node in near)
    return found


def _off(value: Vec, wanted: Vec) -> float:
    return magnitude(value[i] - wanted[i] for i in range(3))


def _resolution(printed: Vec, noise: float) -> float:
    """How far a total ccx printed may be off what it took: its seven printed digits and a direct solve's noise."""
    return PRINTED * math.fsum(abs(value) for value in printed) + noise


def _target_mismatch(target: Target, printed: Vec, noise: float) -> str | None:
    loaded = magnitude(target.force) > 0
    resolution = _resolution(printed, noise)
    tolerance = LOAD_TOLERANCE * target.scale + resolution
    if loaded and (LOAD_TOLERANCE * target.scale <= resolution or magnitude(target.own) <= tolerance):
        return (
            f"group {target.group}'s force, {_shown(target.force)} N, is too small beside the loads its nodes share "
            "for ccx's total to check it"
        )
    if loaded and printed == (0.0, 0.0, 0.0):
        return f"ccx's resultant at group {target.group}'s nodes is zero, under its force {_shown(target.force)} N"
    taken = _sub(printed, target.others)
    if _off(taken, target.own) > tolerance:
        return (
            f"ccx's resultant at group {target.group}'s nodes, {_shown(printed)} N, less the other forces' loads "
            f"there, {_shown(target.others)} N, is not its own force's load there, {_shown(target.own)} N, within "
            f"{LOAD_TOLERANCE:.1%}"
        )
    return None


def load_mismatch(
    balance: Balance, printed: Mapping[str, Vec], displacement: float, stress: float
) -> str | None:
    """Why the loads don't check, or None when what ccx took of each force at its group's nodes, and the reaction,
    do and a nonzero force moved the part."""
    noise = NOISE_SHARE * balance.scale
    for target in balance.targets:
        found = _target_mismatch(target, printed[target.set_name], noise)
        if found is not None:
            return found
    reaction = printed[balance.held]
    if _off(reaction, balance.reaction) > LOAD_TOLERANCE * balance.scale + _resolution(reaction, noise):
        applied = (-balance.reaction[0], -balance.reaction[1], -balance.reaction[2])
        return (
            f"ccx's reaction at the held nodes, {_shown(reaction)} N, doesn't balance the deck's loads off them, "
            f"{_shown(applied)} N, within {LOAD_TOLERANCE:.1%}"
        )
    if balance.scale > 0 and (displacement == 0 or stress == 0):
        return f"the forces, {balance.scale:g} N in all, left every displacement or every stress at zero"
    return None


def _shown(vector: Vec) -> list[float]:
    return [float(f"{value:.6g}") + 0.0 for value in vector]
