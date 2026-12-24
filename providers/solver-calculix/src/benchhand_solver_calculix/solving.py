# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One ``solver/solve`` run: a load case on a ``solver/mesh`` mesh, solved by ccx and read back (design-v8.7 §6
Static analysis; M3.16).

Before ccx starts, ``prepare`` reads the request's mesh and group map once each, within their bounds, and refuses
with an :class:`InputError` a mesh whose sha256 isn't ``meshSha256``, a group map that breaks ``SolverGroupMap``, is
of another mesh or names a node or element the mesh's volume lacks, a ``held`` id that isn't a held group of the map,
and a force on a group that isn't a loaded group of it, or on one group twice. It then makes the deck (``deck``).

``solve`` writes the deck as ``job.inp`` in a scratch folder under ``outDir``, which is removed after, and runs ccx
on it once through ``runs.run_tool``, single-threaded, with the scratch folder as its working folder, ``HOME`` and
``TMPDIR``, and bounded to ``SOLVE_BOUNDS``. A ccx that exits non-zero or writes an ``*ERROR`` line, or whose results
can't be read (``results``), is ``fea.solver_failed``; one past its time bound is ``fea.timeout``. Each is a
:class:`Refused`.

Then the loads are checked (design-v8.7 §6, C-05). ccx's total of the forces at a loaded group's nodes must lie
within 0.1 % of the group's force, and its total at the held nodes, the reaction, must balance the forces' sum
within 0.1 % of the sum of their magnitudes, each with ``NOISE_N`` more for the digits ccx prints. A nonzero force
that leaves every displacement or every stress at zero fails too. A solve that fails a check has the code
``fea.load_mismatch`` and neither value. One that passes has the largest displacement of any node and the largest von
Mises stress over the nodes outside the zone (``zone``). The two runs of one request give the same numbers: the deck
is the same, byte for byte, and ccx runs on one thread with its direct solver.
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
    JOB,
    Face,
    Load,
    Volume,
    boundary_faces,
    deck,
    shares,
    volume_of,
)
from benchhand_solver_calculix.inputs import InputError, read_regular
from benchhand_solver_calculix.meshing import Refused
from benchhand_solver_calculix.msh import MAX_MESH_BYTES, Msh, MshError, parse
from benchhand_solver_calculix.results import (
    MAX_RESULT_BYTES,
    ResultError,
    Vec,
    fields,
    magnitude,
    totals,
    von_mises,
)
from benchhand_solver_calculix.runs import FAILED_CODE, RunBounds, ToolRunFailed, run_tool
from benchhand_solver_calculix.zone import Zone

LOAD_MISMATCH = "fea.load_mismatch"
SOLVE_BOUNDS = RunBounds(timeout_s=1800.0, max_output_bytes=1024 * 1024)
"""What one ccx run may use: half an hour, and what it prints up to 1 MiB. The fea-beam's finest mesh, 75,000 nodes
of second-order tetrahedra, solves in under a minute on one thread."""
MAX_MAP_BYTES = 64 * 1024**2
"""The largest group map read: its node and element ids, a few for each node of a face."""
LOAD_TOLERANCE = 1e-3
"""How far a resultant or the reaction may be off: 0.1 % (design-v8.7 §6, C-05)."""
NOISE_N = 1e-6
"""What is added to each load tolerance, in N, for the seven digits ccx prints of a total near zero."""
GROUP_MAP = "SolverGroupMap"


@dataclass(frozen=True)
class Problem:
    """A request made ready to solve: its mesh, its deck, its loads and the zone round its held and loaded faces."""

    mesh: Msh
    volume: Volume
    text: str
    loads: list[Load]
    zone: Zone


def _read_mesh(request: dict[str, Any]) -> Msh:
    body = read_regular(request["mesh"], MAX_MESH_BYTES, "the mesh")
    if hashlib.sha256(body).hexdigest() != request["meshSha256"]:
        raise InputError("the mesh's sha256 is not the input's meshSha256")
    try:
        return parse(body)
    except MshError as error:
        raise InputError(f"the mesh can't be read: {error}") from None


def _read_map(request: dict[str, Any]) -> dict[str, Any]:
    body = read_regular(request["groupMap"], MAX_MAP_BYTES, "the group map")
    try:
        document = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise InputError("the group map is not JSON") from None
    received, found = contract.receive(GROUP_MAP, document)
    if found:
        raise InputError(f"the group map breaks {GROUP_MAP} at {found[0].pointer or '/'}: {found[0].message}")
    if received["meshSha256"] != request["meshSha256"]:
        raise InputError("the group map is of another mesh: its meshSha256 is not the input's")
    return received


def _groups(group_map: dict[str, Any], volume: Volume) -> dict[int, dict[str, Any]]:
    """The map's groups by id, each naming only nodes and elements of the mesh's volume."""
    nodes = set(volume.nodes)
    groups = {group["id"]: group for group in group_map["groups"]}
    for group in groups.values():
        if not set(group["nodes"]) <= nodes or not set(group["elements"]) <= volume.elements.keys():
            raise InputError(f"the group map's group {group['id']} names a node or element the mesh lacks")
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
    return [groups[group] for group in ids]


def _faces(volume: Volume, group: dict[str, Any]) -> list[Face]:
    return boundary_faces(volume, group["elements"], frozenset(group["nodes"]))


def prepare(request: dict[str, Any]) -> Problem:
    """The request's mesh, group map and deck. Raises :class:`InputError` or :class:`DeckError`."""
    mesh = _read_mesh(request)
    volume = volume_of(mesh)
    groups = _groups(_read_map(request), volume)
    held = _of_role(groups, request["held"], "held", "held")
    forces = request["forces"]
    loaded = _of_role(groups, [force["group"] for force in forces], "loaded", "forces")
    loads = [
        Load(
            group=group["id"],
            force=(force["forceN"][0], force["forceN"][1], force["forceN"][2]),
            nodes=tuple(sorted(group["nodes"])),
            shares=shares(_faces(volume, group), mesh.nodes),
        )
        for group, force in zip(loaded, forces, strict=True)
    ]
    triangles = [
        (mesh.nodes[face.corners[0]], mesh.nodes[face.corners[1]], mesh.nodes[face.corners[2]])
        for group in (*held, *loaded)
        for face in _faces(volume, group)
    ]
    held_nodes = {node for group in held for node in group["nodes"]}
    text = deck(mesh, volume, request["material"], held_nodes, loads)
    return Problem(mesh, volume, text, loads, Zone(triangles, float(request["excludeMm"])))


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
    sets = ["HELD", *(load.set_name for load in problem.loads)]
    try:
        frd = read_regular(str(scratch / f"{JOB}.frd"), MAX_RESULT_BYTES, "ccx's .frd file")
        dat = read_regular(str(scratch / f"{JOB}.dat"), MAX_RESULT_BYTES, "ccx's .dat file")
        solved, printed = fields(frd, nodes), totals(dat, sets)
    except (InputError, ResultError) as error:
        return Refused(FAILED_CODE, f"ccx wrote no results the provider can read: {error}")
    outside = [node for node in nodes if not problem.zone.holds(problem.mesh.nodes[node])]
    stress = {node: von_mises(solved.stress[node]) for node in nodes}
    output: dict[str, Any] = {
        "nodes": len(nodes),
        "forces": [
            {"group": load.group, "appliedN": list(load.force), "resultantN": list(printed[load.set_name])}
            for load in problem.loads
        ],
        "reactionN": list(printed["HELD"]),
        "nodesOutsideZone": len(outside),
    }
    largest = max(magnitude(solved.displacement[node]) for node in nodes)
    mismatch = load_mismatch(problem.loads, printed, largest, max(stress.values()))
    if mismatch is not None:
        return Solved({**output, "code": LOAD_MISMATCH}, mismatch)
    output["maxDisplacementMm"] = largest
    if outside:
        output["maxVonMisesMpa"] = max(stress[node] for node in outside)
    return Solved(output, None)


def _off(value: Vec, wanted: Vec) -> float:
    return magnitude(value[i] - wanted[i] for i in range(3))


def load_mismatch(
    loads: list[Load], printed: dict[str, Vec], displacement: float, stress: float
) -> str | None:
    """Why the loads don't check, or None when each resultant and the reaction do and a nonzero force moved the
    part."""
    for load in loads:
        resultant = printed[load.set_name]
        if _off(resultant, load.force) > LOAD_TOLERANCE * magnitude(load.force) + NOISE_N:
            return (
                f"ccx's resultant at group {load.group}'s nodes, {_shown(resultant)} N, is not its force "
                f"{_shown(load.force)} N within {LOAD_TOLERANCE:.1%}"
            )
    applied: Vec = (
        math.fsum(load.force[0] for load in loads),
        math.fsum(load.force[1] for load in loads),
        math.fsum(load.force[2] for load in loads),
    )
    scale = math.fsum(magnitude(load.force) for load in loads)
    balance = (-applied[0], -applied[1], -applied[2])
    if _off(printed["HELD"], balance) > LOAD_TOLERANCE * scale + NOISE_N:
        return (
            f"ccx's reaction at the held nodes, {_shown(printed['HELD'])} N, doesn't balance the forces' sum "
            f"{_shown(applied)} N within {LOAD_TOLERANCE:.1%}"
        )
    if scale > 0 and (displacement == 0 or stress == 0):
        return f"the forces, {scale:g} N in all, left every displacement or every stress at zero"
    return None


def _shown(vector: Vec) -> list[float]:
    return [float(f"{value:.6g}") + 0.0 for value in vector]
