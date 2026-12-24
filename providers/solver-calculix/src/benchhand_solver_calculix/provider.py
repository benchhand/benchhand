# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The solver-calculix provider: static analysis with gmsh and CalculiX, run as separate processes (design-v8.7 §6
Static analysis; M3.14).

What this provider does so far:

- It finds gmsh and ccx, in the pinned FreeCAD install that ``benchhand setup`` manages or on ``PATH``, and accepts only the
  versions of ``catalogue`` (``locate``). It keys its environment over both binaries' bytes and versions (``key``).
- Its ``probe`` entry reports both versions, the environment key and the GPL notice. It is never ``pass`` yet: a
  version is what a program prints about itself, and nothing has asked either tool to mesh or solve. With both tools
  there in an accepted version it is ``unknown`` with ``fea.solver_unverified``, and it says each version is
  self-reported. With a tool missing or refused it is ``unknown`` with ``fea.solver_missing`` or, for a version read
  that passed its bound, ``fea.timeout``.
- Its ``solver/solve`` hook is ``unknown`` and never a number. With a tool missing the reason is
  ``fea.solver_missing``. With both there, the deck and the results aren't built yet.
- Its ``solver/mesh`` hook meshes a STEP with gmsh at the requested size and order and marks each requested
  feature's faces, resolved through the part's ``features.json``, as a group (``meshing``, ``faces``). It returns
  the mesh and its group map as artifacts, and its counts and quality as ``SolverMeshOutput``. It is never ``pass``:
  a mesh judges nothing. A feature it can't resolve, a mesh gmsh refuses and a loaded group that no volume element
  has a face on are ``fail`` with no output (``fea.feature_unknown``, ``fea.mesh_failed``, ``fea.load_unapplied``).
  Before gmsh starts it refuses with ``invalid-params`` a STEP or ``features.json`` it can't read within its bound
  (``inputs``), and a ``mesh`` or ``groupMap`` that resolves, through any link of its folders, to the STEP, to the
  features file or to the other output, so a request never writes over its input or over the mesh it describes. It
  needs gmsh alone.

Every run of a tool goes through ``runs.run_tool``: bounded in time and output, single-threaded, its process group
ended. A run past its time bound is ``fea.timeout``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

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

from benchhand_solver_calculix import __version__
from benchhand_solver_calculix.catalogue import GMSH
from benchhand_solver_calculix.faces import read_features
from benchhand_solver_calculix.inputs import InputError, read_step
from benchhand_solver_calculix.key import environment_key
from benchhand_solver_calculix.locate import Found, Located, locate
from benchhand_solver_calculix.meshing import Gmsh, Meshed, Refused, as_json, mesh
from benchhand_solver_calculix.notice import NOTICE

NAME = "solver-calculix"
PROBE = "probe"
NOT_BUILT = (
    "the static solve isn't built in this provider yet: it has no deck or results, so no value is given"
)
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


def report(located: Located) -> dict[str, Any]:
    """What ``probe`` says: each tool found with its version, the sha256 of its bytes and where it came from, each
    one missing with why, each FreeCAD install folder skipped with why, the environment key when both are there,
    and the notice."""
    tools = {
        found.tool.name: {
            "reportedVersion": found.version,
            "versionSource": "self-reported",
            "sha256": found.sha256,
            "place": found.place.value,
            "path": str(found.executable),
        }
        for found in located.found
    }
    body: dict[str, Any] = {
        "tools": tools,
        "missing": {item.tool.name: {"code": item.code, "reason": item.reason} for item in located.missing},
        "skippedInstalls": [{"folder": str(item.folder), "reason": item.reason} for item in located.skipped],
        "verified": False,
        "notice": NOTICE,
    }
    if located.ready:
        body["environmentKey"] = environment_key(located)
    return body


@provider.cli(PROBE)
def probe(params: CliRunParams, ctx: Context) -> HookResultBase:
    located = _located(os.environ, params.out_dir, ctx)
    output = report(located)
    return _unknown(located.reason() if not located.ready else located.unverified(), output)


@provider.hook("solver", "solve")
def solve(params: HookParamsBase, ctx: Context) -> HookResultBase:
    located = _located(os.environ, params.out_dir, ctx)
    # STUB(bhn-ni4ib.17): the deck writer and the result parser are M3.16; meshing (M3.15) is `solver/mesh`. Until
    # they are built the hook gives no value, and so no credit.
    return _unknown(NOT_BUILT if located.ready else located.reason())


def _invalid(message: str) -> ProtocolError:
    return ProtocolError("invalid-params", message)


def _checked_input(params: HookParamsBase) -> dict[str, Any]:
    """The request's ``input`` as a receiver reads it (protocol section 9), or ``invalid-params``."""
    received, found = contract.receive(MESH_INPUT, params.input)
    if found:
        first = found[0]
        raise _invalid(f"the input breaks {MESH_INPUT} at {first.pointer or '/'}: {first.message}")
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


def _entry(path: Path) -> Path:
    """The directory entry a write to ``path`` replaces: its folder resolved through every link, and its name."""
    return Path(os.path.realpath(path.parent)) / path.name


def _check_outputs(request: dict[str, Any], out_dir: str, names: tuple[str, str]) -> None:
    """Refuse, with ``invalid-params``, a ``mesh`` and ``groupMap`` that resolve to one file or one inside the other,
    either of them that is a folder, and either that resolves to the request's STEP or features file, by that file's
    own name or the file a link of that name points at, or to a path inside it: the provider would write over an
    input, or over the mesh it had just described, or fail after the first write."""
    mesh, group_map = (_entry(Path(out_dir, name)) for name in names)
    if mesh == group_map or mesh in group_map.parents or group_map in mesh.parents:
        raise _invalid("the input's mesh and groupMap name one file, or one inside the other")
    outputs = {"mesh": mesh, "groupMap": group_map}
    if folder := next((name for name, output in outputs.items() if output.is_dir()), None):
        raise _invalid(f"the input's {folder} names a folder")
    for field in ("step", "features"):
        given = Path(request[field])
        inputs = (_entry(given), Path(os.path.realpath(given)))
        for name, output in outputs.items():
            if any(output == found or found in output.parents for found in inputs):
                raise _invalid(f"the input's {name} names its {field} file, which the provider reads")


def _gmsh(located: Located, ctx: Context) -> Gmsh | HookResultBase:
    """How to run the gmsh the lookup found, or the ``unknown`` result of a lookup that found none."""
    found = next((item for item in located.found if item.tool is GMSH), None)
    if not isinstance(found, Found):
        missing = next(item for item in located.missing if item.tool is GMSH)
        return _unknown(f"{missing.code}: {missing.reason}{located.skip_note()}")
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
    found = contract.check(MESH_OUTPUT, output)
    if found:
        raise ProtocolError(
            "internal-error", f"the run gave an output that breaks {MESH_OUTPUT}: {found[0].message}"
        )
    return output


@provider.hook("solver", "mesh")
def mesh_hook(params: HookParamsBase, ctx: Context) -> HookResultBase:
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
