# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The solver-calculix provider: static analysis with gmsh and CalculiX, run as separate processes (design-v8.7 §6
Static analysis; M3.14).

What this provider does so far:

- It finds gmsh and ccx, in the pinned FreeCAD install that ``benchhand setup`` manages or on ``PATH``, and accepts only the
  versions of ``catalogue`` (``locate``). It keys its environment over both binaries' bytes and versions (``key``).
- Its ``probe`` entry answers with a ``ProviderProbeReport`` (``provider/probe``): a need for each tool, with the
  version it printed about itself and where it is, the environment key and the GPL notice. It is ``ready`` with both
  tools found and running in a version this provider accepts, which is what the lookup shows and all the probe
  starts: a version is what a program prints about itself, so the report says each ran, and a solve is the hook's
  work. A tool with no usable candidate is ``missing`` with ``fea.solver_missing``, and one whose version read
  passed its bound is ``unverified`` with ``fea.timeout``, so the verdict is ``unknown``.
- Its ``solver/solve`` hook solves one load case on a mesh that ``solver/mesh`` wrote, at one size, with ccx
  (``solving``): one linear static step, the held groups fixed, each force a uniform traction over its group's faces,
  the triangles of the mesh's physical surface of its id (``deck``), and the displacements, the von Mises stresses,
  the reaction and each force's resultant read back from results tied to the deck (``results``), the stress outside
  the zone round the held and loaded faces (``zone``). Its coverage is always ``unknown``: one solve at one size
  judges nothing, and the convergence and the checks that read it are the core's (M3.17). A solve whose loads don't
  check is ``fea.load_mismatch`` with neither value. Before ccx starts it refuses with ``invalid-params`` a mesh or
  group map it can't read within its bound, a mesh whose digest isn't the input's, a group map of another mesh, with
  a key or a group twice, or that disagrees with the mesh's faces, and a held or loaded group the map doesn't give
  that role. ccx that fails, or whose results aren't the deck's, is ``fea.solver_failed``, and with ccx missing the
  reason is ``fea.solver_missing``. It needs ccx alone.
- Its ``solver/mesh`` hook meshes a STEP with gmsh at the requested size and order and marks each requested
  feature's faces, resolved through the part's ``features.json``, as a group (``meshing``, ``faces``). It returns
  the mesh and its group map as artifacts, and its counts and quality as ``SolverMeshOutput``. It is never ``pass``:
  a mesh judges nothing. A feature it can't resolve, a mesh gmsh refuses and a loaded group that no volume element
  has a face on are ``fail`` with no output (``fea.feature_unknown``, ``fea.mesh_failed``, ``fea.load_unapplied``).
  Before gmsh starts it refuses with ``invalid-params`` a STEP or ``features.json`` it can't read within its bound
  (``inputs``), and a ``mesh`` or ``groupMap`` that names, by what it is on disk and not by its spelling, the STEP,
  the features file or the other output (``destinations``), so a request never writes over its input or over the
  mesh it describes. It needs gmsh alone.

  The hook's ``fail`` is the request's, one layer below a check: it says that this mesh can't be made, and never that
  a part fails a requirement. The core's analysis (M3.17, ``benchhand_core.kernel.fea_stage``) maps it, as design-v8.7
  §6 Static analysis says, to an ``unknown`` ``fea.strength`` and ``fea.stiffness`` with the same code and no
  ``measured``, and to an analysis report with ``status: failed``; never to a failed check.

Every run of a tool goes through ``runs.run_tool``: bounded in time and output, single-threaded, its process group
ended. A run past its time bound is ``fea.timeout``.
"""

from __future__ import annotations

import hashlib
import io
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.probe_schema import ProbeFinding, ProbeNeed
from benchhand_provider import (
    CliRunParams,
    Context,
    Coverage,
    HookParamsBase,
    HookResultBase,
    Needs,
    ProtocolError,
    Provider,
    ProviderOptions,
    contract,
)
from benchhand_provider import probe as reporting

from benchhand_solver_calculix import __version__
from benchhand_solver_calculix.catalogue import CCX, GMSH, TOOLS, Tool
from benchhand_solver_calculix.deck import DeckError
from benchhand_solver_calculix.destinations import Folders, Place, entry, place
from benchhand_solver_calculix.faces import read_features
from benchhand_solver_calculix.inputs import InputError, read_regular, read_step
from benchhand_solver_calculix.key import environment_key
from benchhand_solver_calculix.locate import MISSING_CODE, Found, Located, locate
from benchhand_solver_calculix.meshing import Gmsh, Meshed, Refused, as_json, mesh
from benchhand_solver_calculix.notice import PROBE_NOTICE
from benchhand_solver_calculix.render import RenderError, Says, render_captioned
from benchhand_solver_calculix.results import ResultError, fields
from benchhand_solver_calculix.solving import Ccx, Solved, prepare
from benchhand_solver_calculix.solving import solve as solve_problem

NAME = "solver-calculix"
PROBE = "probe"
FIX = "Run benchhand setup to install FreeCAD, which carries gmsh and ccx, or put both on PATH."
SOLVE_INPUT = "SolverSolveInput"
SOLVE_OUTPUT = "SolverSolveOutput"
SOLVED = (
    "solver/solve read back one linear static solve at one mesh size; one solve judges nothing until a "
    "convergence over refining meshes reads it"
)
RENDER_INPUT = "SolverRenderInput"
RENDER_OUTPUT = "SolverRenderOutput"
RESULTS_ROLE = "results"
IMAGE_ROLE = "image"
RENDERED = "solver/render draws a solve's von Mises stress for a person; a picture judges nothing"
RENDER_FAILED = "fea.render_failed"
MESH_INPUT = "SolverMeshInput"
MESH_OUTPUT = "SolverMeshOutput"
MSH_MEDIA_TYPE = "text/x-gmsh-msh"
MESHED = "solver/mesh writes a mesh and its group map, which a solve reads; a mesh judges nothing"
FAILED = frozenset({"fea.feature_unknown", "fea.mesh_failed", "fea.load_unapplied"})
"""The refusals that are the request's, a ``fail``. A tool that can't be run or passes its bounds is ``unknown``."""

provider = Provider(
    NAME,
    __version__,
    ProviderOptions(
        needs=Needs(freecad=False, chromium=False, network=False),
        optional_features=("progress", "artifacts", "cancel", "project-root"),
        max_in_flight=1,
    ),
)


def _unknown(reason: str, output: dict[str, Any] | None = None) -> HookResultBase:
    coverage = Coverage.model_validate({"status": "unknown", "reason": reason})
    return HookResultBase(coverage=coverage, artifacts=[], output=output)


def _located(environ: Mapping[str, str], out_dir: str, ctx: Context) -> Located:
    """The tools, looked up with the request's ``outDir`` as the working folder of each version read."""
    return locate(environ, Path(out_dir), check=ctx.raise_if_cancelled)


def report(located: Located) -> HookResultBase:
    """What ``probe`` answers: a ``ProviderProbeReport`` with a need for each tool. A tool the lookup found is
    ``found`` with the version it printed about itself and where it is; one with no usable candidate is ``missing``,
    and one whose version read ran past its bound is ``unverified``, each with the finding the lookup names. The
    verdict is ``ready`` with both tools found, so it says that each ran and reported a version this provider
    accepts; a ``solve`` is the hook's work, and the probe starts none. The environment key is there whenever both
    tools are, and the notice always."""
    needs: list[ProbeNeed] = [
        reporting.found(each.tool.name, version=each.version, location=reporting.shown(each.executable))
        for each in located.found
    ]
    findings: list[ProbeFinding] = []
    for each in located.missing:
        missing = each.code == MISSING_CODE
        needs.append(reporting.missing(each.tool.name) if missing else reporting.unverified(each.tool.name))
        findings.append(reporting.named(each.code, each.reason + located.skip_note(), FIX))
    needs.sort(key=lambda need: [tool.name for tool in TOOLS].index(need.name))
    return reporting.probe_result(
        NAME,
        needs,
        findings,
        environment_key=environment_key(located) if located.ready else None,
        notice=PROBE_NOTICE,
    )


@provider.cli(PROBE)
def probe(params: CliRunParams, ctx: Context) -> HookResultBase:
    reporting.no_arguments(params)
    return report(_located(os.environ, params.out_dir, ctx))


def _invalid(message: str) -> ProtocolError:
    return ProtocolError("invalid-params", message)


def _received(definition: str, params: HookParamsBase) -> dict[str, Any]:
    """The request's ``input`` as a receiver reads it (protocol section 9), or ``invalid-params``."""
    received, found = contract.receive(definition, params.input)
    if found:
        first = found[0]
        raise _invalid(f"the input breaks {definition} at {first.pointer or '/'}: {first.message}")
    return received


def _checked_output(definition: str, output: dict[str, Any]) -> dict[str, Any]:
    """``output``, or ``internal-error`` when it breaks the contract."""
    found = contract.check(definition, output)
    if found:
        raise ProtocolError(
            "internal-error", f"the run gave an output that breaks {definition}: {found[0].message}"
        )
    return output


def _found(located: Located, tool: Tool) -> Found | HookResultBase:
    """What the lookup found of ``tool``, or the ``unknown`` result of a lookup that found none."""
    found = next((item for item in located.found if item.tool is tool), None)
    if not isinstance(found, Found):
        missing = next(item for item in located.missing if item.tool is tool)
        return _unknown(f"{missing.code}: {missing.reason}{located.skip_note()}")
    return found


def _solved(solved: Solved, version: str, results: tuple[Context, str | None]) -> HookResultBase:
    output = _checked_output(SOLVE_OUTPUT, {"ccxVersion": version, **solved.output})
    reason = SOLVED if solved.mismatch is None else f"{output['code']}: {solved.mismatch}"
    coverage = Coverage.model_validate({"status": "unknown", "reason": reason})
    ctx, name = results
    artifacts = []
    if name is not None and solved.frd is not None:
        artifacts.append(ctx.write_artifact(name, solved.frd, "application/octet-stream", RESULTS_ROLE))
    return HookResultBase(coverage=coverage, artifacts=artifacts, output=output)


def _own_name(request: dict[str, Any], out_dir: str, field: str, others: tuple[str, ...]) -> str | None:
    """The plain name beneath ``out_dir`` the request's ``field`` names, one with no folder that exists no more than
    an input does and isn't one of the request's ``others``, or None when it names none; ``invalid-params``
    otherwise."""
    if request.get(field) is None:
        return None
    name = _destination(out_dir, request[field], field)
    target = os.path.realpath(os.path.join(out_dir, name))
    taken = {os.path.realpath(request[other]) for other in others if isinstance(request.get(other), str)}
    if "/" in name or target in taken or os.path.lexists(os.path.join(out_dir, name)):
        raise _invalid(f"the input's {field} isn't a new plain name beneath the request's outDir")
    return name


@provider.hook("solver", "solve")
def solve(params: HookParamsBase, ctx: Context) -> HookResultBase:
    """Solve the request's load case on its mesh with ccx and read the result back. Its coverage is always
    ``unknown``: with the values when the loads check, with ``fea.load_mismatch`` and neither value when they don't,
    and with ``fea.solver_failed``, ``fea.timeout`` or ``fea.solver_missing`` and no output when ccx gave nothing."""
    request = _received(SOLVE_INPUT, params)
    results = _own_name(request, params.out_dir, "results", ("mesh", "groupMap"))
    try:
        problem = prepare(request)
    except (InputError, DeckError) as error:
        raise _invalid(str(error)) from None
    located = _located(os.environ, params.out_dir, ctx)
    found = _found(located, CCX)
    if isinstance(found, HookResultBase):
        return found
    ccx = Ccx(found.executable, found.environment(os.environ), ctx.raise_if_cancelled)
    solved = solve_problem(problem, ccx, Path(params.out_dir), keep=results is not None)
    if isinstance(solved, Refused):
        return _unknown(f"{solved.code}: {solved.reason}")
    return _solved(solved, found.version, (ctx, results))


@provider.hook("solver", "render")
def render_hook(params: HookParamsBase, ctx: Context) -> HookResultBase:
    """Draw the von Mises stress of a solve on its deformed mesh, from the results file the solve kept, as a PNG that
    says its mesh level, whether the study converged, the displacement's scale factor and the model's label. Its
    coverage is always ``unknown``: a picture judges nothing. A host that can't draw gives ``fea.render_failed`` and no
    output."""
    request = _received(RENDER_INPUT, params)
    name = _own_name(request, params.out_dir, "image", ("results",)) or ""  # the contract requires it
    problem, solved = _solve_of(request)
    says = Says(request["level"], request["converged"], request["label"])
    try:
        drawn = render_captioned(problem.mesh, solved, Path(params.out_dir) / name, says)
    except (RenderError, ImportError, OSError) as error:
        return _unknown(f"{RENDER_FAILED}: the picture can't be drawn: {str(error)[:300]}")
    output = {
        "solvedSha256": problem.solved_sha256,
        "scaleFactor": drawn.scale_factor,
        "caption": list(drawn.lines),
        "width": drawn.size[0],
        "height": drawn.size[1],
    }
    artifact = ctx.artifact(Path(params.out_dir) / name, "image/png", IMAGE_ROLE)
    return HookResultBase(
        coverage=Coverage.model_validate({"status": "unknown", "reason": RENDERED}),
        artifacts=[artifact],
        output=_checked_output(RENDER_OUTPUT, output),
    )


def _solve_of(request: dict[str, Any]) -> tuple[Any, Any]:
    """The request's solve made ready, and the fields of the results file read against its deck, or
    ``invalid-params``: a file whose sha256 isn't ``resultsSha256`` or that isn't this deck's draws nothing."""
    try:
        problem = prepare(request["solve"])
        body = read_regular(request["results"], problem.expected.cap, "the results file")
        if hashlib.sha256(body).hexdigest() != request["resultsSha256"]:
            raise InputError("the results file's sha256 is not the input's resultsSha256")
        return problem, fields(io.BytesIO(body), problem.expected)
    except (InputError, DeckError, ResultError) as error:
        raise _invalid(str(error)) from None


def _checked_input(params: HookParamsBase) -> dict[str, Any]:
    """The request's ``SolverMeshInput``, with no group id twice, or ``invalid-params``."""
    received = _received(MESH_INPUT, params)
    ids = [group["id"] for group in received["groups"]]
    if len(set(ids)) != len(ids):
        raise _invalid("the input names one group id twice")
    return received


def _destination(out_dir: str, path: str, field: str) -> str:
    """The name of ``path`` beneath ``out_dir``: a plain path with no empty, ``.`` or ``..`` part, or
    ``invalid-params``."""
    prefix = out_dir.rstrip("/") + "/"
    name = path[len(prefix) :] if path.startswith(prefix) else ""
    if not name or "\0" in name or any(part in {"", ".", ".."} for part in name.split("/")):
        raise _invalid(f"the input's {field} is not a plain path beneath the request's outDir")
    return name


OUTPUTS = ("mesh", "groupMap")


def _outputs(out_dir: str, names: tuple[str, str]) -> dict[str, Place]:
    """What the ``mesh`` and ``groupMap`` name, each refused with ``invalid-params`` when it resolves outside
    ``outDir``, names a folder, or lies under a file. Outside ``outDir`` is refused first, so a probe of how a folder
    compares names is only ever made in a folder of ``outDir``."""
    inside = Path(os.path.realpath(out_dir))
    for field, name in zip(OUTPUTS, names, strict=True):
        if not Path(os.path.realpath(os.path.join(out_dir, name))).is_relative_to(inside):
            raise _invalid(f"the input's {field} resolves outside the request's outDir")
    folders = Folders()
    try:
        places = {field: place(out_dir, name, folders) for field, name in zip(OUTPUTS, names, strict=True)}
    except OSError as error:
        raise _invalid(f"the request's outDir can't be looked up: {error.strerror}") from None
    for field, name in zip(OUTPUTS, names, strict=True):
        if os.path.isdir(os.path.join(out_dir, name)):
            raise _invalid(f"the input's {field} names a folder")
        if places[field].under_file:
            raise _invalid(f"the input's {field} names a path inside a file")
    return places


def _check_outputs(request: dict[str, Any], out_dir: str, names: tuple[str, str]) -> None:
    """Refuse, with ``invalid-params``, a ``mesh`` and ``groupMap`` that name one file or one inside the other, either
    of them that resolves outside ``outDir``, names a folder or lies under a file, and either that names the request's
    STEP or features file, the entry or the file a link of that name points at, or a path inside it: the provider
    would write over an input, or over the mesh it had just described, or fail after the first write. Paths are
    compared by what they name on disk, not by their spelling (``destinations``), so a link of a folder, a hard link
    and a name in other capitals on a volume that ignores case are each caught."""
    places = _outputs(out_dir, names)
    mesh, group_map = places["mesh"], places["groupMap"]
    if mesh.entry & (group_map.entry | group_map.within) or group_map.entry & mesh.within:
        raise _invalid("the input's mesh and groupMap name one file, or one inside the other")
    for field in ("step", "features"):
        read = entry(request[field])
        for name, output in places.items():
            if read & (output.entry | output.within):
                raise _invalid(f"the input's {name} names its {field} file, which the provider reads")


def _gmsh(located: Located, ctx: Context) -> Gmsh | HookResultBase:
    """How to run the gmsh the lookup found, or the ``unknown`` result of a lookup that found none."""
    found = _found(located, GMSH)
    if isinstance(found, HookResultBase):
        return found
    return Gmsh(found.executable, found.environment(os.environ), ctx.raise_if_cancelled)


def _refused(refused: Refused) -> HookResultBase:
    status = "fail" if refused.code in FAILED else "unknown"
    coverage = Coverage.model_validate({"status": status, "reason": f"{refused.code}: {refused.reason}"})
    return HookResultBase(coverage=coverage, artifacts=[], output=None)


def _output(meshed: Meshed, request: dict[str, Any], version: str) -> dict[str, Any]:
    """The run's ``SolverMeshOutput``, or ``internal-error`` when it breaks the contract."""
    output = {
        "gmshVersion": version,
        "order": request["order"],
        "nodes": meshed.nodes,
        "elements": meshed.elements,
        "groups": [
            {"id": group.id, "nodes": len(group.nodes), "elements": len(group.elements)}
            for group in meshed.groups
        ],
        "quality": meshed.quality,
    }
    return _checked_output(MESH_OUTPUT, output)


@provider.hook("solver", "mesh")
def mesh_hook(params: HookParamsBase, ctx: Context) -> HookResultBase:
    """Mesh the request's STEP and mark its groups. Its coverage is ``unknown`` with a mesh, and ``fail`` with no
    output for ``fea.feature_unknown``, ``fea.mesh_failed`` or ``fea.load_unapplied``.

    That ``fail`` is the hook's, not a check's: a caller maps it to ``unknown`` ``fea.strength`` and ``fea.stiffness``
    results with the same code and no ``measured`` (design-v8.7 §6 Static analysis), never to a failed check."""
    request = _checked_input(params)
    mesh_name = _destination(params.out_dir, request["mesh"], "mesh")
    map_name = _destination(params.out_dir, request["groupMap"], "groupMap")
    _check_outputs(request, params.out_dir, (mesh_name, map_name))
    try:
        features = read_features(request["features"])
        step = read_step(request["step"])
    except InputError as error:
        raise _invalid(str(error)) from None
    located = _located(os.environ, params.out_dir, ctx)
    gmsh = _gmsh(located, ctx)
    if isinstance(gmsh, HookResultBase):
        return gmsh
    meshed = mesh(request, features, step, gmsh, Path(params.out_dir))
    if isinstance(meshed, Refused):
        return _refused(meshed)
    version = next(item.version for item in located.found if item.tool is GMSH)
    output = _output(meshed, request, version)
    artifacts = [
        ctx.write_artifact(mesh_name, meshed.body, MSH_MEDIA_TYPE, "mesh"),
        ctx.write_artifact(map_name, as_json(meshed.group_map()), "application/json", "group-map"),
    ]
    coverage = Coverage.model_validate({"status": "unknown", "reason": MESHED})
    return HookResultBase(coverage=coverage, artifacts=artifacts, output=output)
