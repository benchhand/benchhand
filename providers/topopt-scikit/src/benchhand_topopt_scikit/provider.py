# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The topopt-scikit provider: ``solver/density`` with scikit-topt 0.3.15 (design-v8.7 §6 Topology optimisation).

One request optimises one design space for one or more load cases and returns a density field, a suggestion that
is never a solid, a check result or a pass. The input is ``SolverDensityInput``: the core's own copy of a mesh and
its group map, the material, the cases, the keep set and the targets. The result's ``output`` is
``SolverDensityOutput``. The field is a VTU artifact with role ``density-field``, one value from 0 to 1 per volume
element, in the mesh's element order, with the element ids beside it.

- A converged run, or one that reached ``maxIterations`` (``topopt.not_converged``), returns its field. Its
  coverage is ``unknown``, since a field judges nothing: FEA judges the part modelled from it.
- A case that holds no node gives ``topopt.no_support``. Cases that don't hold the same groups give
  ``topopt.cases_unsupported``: scikit-topt optimises several cases over one set of supports. Both are ``fail``,
  with no run figures and no field.

The request is refused with ``invalid-params``, before any run, when its input breaks ``SolverDensityInput`` (read
as a receiver reads it), its ``field`` isn't a plain path beneath ``outDir``, the mesh or group map can't be read or
doesn't match (``mesh.py``, ``groups.py``), or the solid elements leave nothing to design.

The provider requires the ``artifacts`` feature and takes one request at a time: each run is a single-threaded
direct solve per iteration, bounded by ``maxIterations`` (at most 200) and the mesh caps of ``mesh.py``.
"""

from __future__ import annotations

import importlib.metadata
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from benchhand_provider import (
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
from numpy.typing import NDArray

from .groups import GroupError, held_nodes, holds_still, problem_of, read_group_map
from .mesh import Mesh, MeshError, read_mesh

NAME = "topopt-scikit"
VERSION = "1.0.0"
INPUT_DEFINITION = "SolverDensityInput"
OUTPUT_DEFINITION = "SolverDensityOutput"
VTU_MEDIA_TYPE = "application/vnd.kitware.vtu+xml"
FIELD_ROLE = "density-field"
LIBRARY_VERSION = importlib.metadata.version("scikit-topt")
SUGGESTION = "a density field is a suggestion, never a check: model a part from it and build it, so FEA judges that part"

provider = Provider(
    NAME,
    VERSION,
    ProviderOptions(
        needs=Needs(freecad=False, chromium=False, network=False),
        required_features=("artifacts",),
        optional_features=("progress", "cancel", "project-root"),
        max_in_flight=1,
    ),
)


def _invalid(message: str) -> ProtocolError:
    return ProtocolError("invalid-params", message)


def checked_input(params: HookParamsBase) -> dict[str, Any]:
    """The request's ``input`` as a receiver reads it (protocol section 9), or ``invalid-params`` with the
    violation's schema path in ``data.detail.schemaPath``."""
    received, found = contract.receive(INPUT_DEFINITION, params.input)
    if found:
        first = found[0]
        raise ProtocolError(
            "invalid-params",
            f"the input breaks {INPUT_DEFINITION} at {first.pointer or '/'}: {first.message}",
            detail={"pointer": f"/input{first.pointer}", "schemaPath": first.schema_path},
        )
    return received


def destination(out_dir: str, path: str) -> str:
    """The name of ``path`` beneath ``out_dir``: a plain path with no empty, ``.`` or ``..`` part, as the host holds
    an artifact to. Refused with ``invalid-params`` otherwise."""
    prefix = out_dir.rstrip("/") + "/"
    name = path[len(prefix) :] if path.startswith(prefix) else ""
    if not name or "\0" in name or any(part in {"", ".", ".."} for part in name.split("/")):
        raise _invalid("the input's field is not a plain path beneath the request's outDir")
    return name


def refuse_links(out_dir: str, name: str) -> None:
    """Refuse with ``invalid-params`` when a part of ``name`` beneath ``out_dir`` that exists is a symbolic link,
    wherever it points: the host opens an artifact one part at a time without following a link (protocol section
    6). Checked before the run, so a refused field costs no iterations."""
    path = Path(out_dir)
    for part in name.split("/"):
        path = path / part
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            return
        if stat.S_ISLNK(mode):
            raise _invalid("the input's field passes through a symbolic link beneath the request's outDir")


def refusal(code: str, reason: str) -> HookResultBase:
    """A run refused before any iteration: ``fail``, no figures and no field."""
    output = {"converged": False, "code": code, "libraryVersion": LIBRARY_VERSION}
    return HookResultBase(
        coverage=Coverage.model_validate({"status": "fail", "reason": f"{code}: {reason}"}),
        artifacts=[],
        output=_checked_output(output),
    )


def support_refusal(request: dict[str, Any]) -> HookResultBase | None:
    """``topopt.cases_unsupported`` for cases that don't share their held groups, ``topopt.no_support`` for a case
    that holds none, else ``None``."""
    held = [frozenset(case["held"]) for case in request["cases"]]
    if len(set(held)) > 1:
        return refusal(
            "topopt.cases_unsupported",
            "scikit-topt optimises several load cases over one set of supports, and these cases hold different groups",
        )
    if not held[0]:
        return refusal("topopt.no_support", f"load case {request['cases'][0]['id']} holds no group")
    return None


def _checked_output(output: dict[str, Any]) -> dict[str, Any]:
    """``output``, or ``internal-error`` when it breaks ``SolverDensityOutput``: never a result the host refuses."""
    found = contract.check(OUTPUT_DEFINITION, output)
    if found:
        first = found[0]
        raise ProtocolError(
            "internal-error",
            f"the run gave an output that breaks {OUTPUT_DEFINITION} at {first.pointer or '/'}: {first.message}",
        )
    return output


def field_vtu(mesh: Mesh, field: NDArray[np.float64], out_dir: str) -> bytes:
    """The field as VTU bytes, written by meshio. meshio writes only to a path, so it writes to a fresh name under
    ``out_dir``, made with ``O_EXCL``, which is read back and removed."""
    import meshio

    data = {"density": [field], "element": [mesh.element_ids]}
    handle, scratch = tempfile.mkstemp(prefix=".topopt-scikit-", suffix=".vtu", dir=out_dir)
    try:
        os.close(handle)
        meshio.Mesh(mesh.points, [("tetra", mesh.elements)], cell_data=data).write(scratch, file_format="vtu")
        return Path(scratch).read_bytes()
    finally:
        Path(scratch).unlink(missing_ok=True)


def _iteration_reporter(ctx: Context, limit: int) -> Any:
    def report(iteration: int) -> None:
        ctx.raise_if_cancelled()
        ctx.progress(fraction=(iteration - 1) / limit, stage="optimise")

    return report


@provider.hook("solver", "density")
def density(params: HookParamsBase, ctx: Context) -> HookResultBase:
    request = checked_input(params)
    name = destination(params.out_dir, request["field"])
    refuse_links(params.out_dir, name)
    refused = support_refusal(request)
    if refused is not None:
        return refused
    try:
        mesh, digest = read_mesh(request["mesh"])
        if digest != request["meshSha256"]:
            raise GroupError("the mesh's digest isn't the input's meshSha256")
        groups = read_group_map(request["groupMap"], mesh, digest)
        held = held_nodes(request, groups)
        problem = problem_of(request, mesh, groups, held)
    except (MeshError, GroupError) as error:
        raise _invalid(str(error)) from None
    if not holds_still(mesh, held):
        return refusal(
            "topopt.no_support", "the held nodes lie on one line, so they don't stop the part turning"
        )
    from . import run  # scikit-topt loads numba and scipy: only for a request that runs

    try:
        result = run.optimise(problem, _iteration_reporter(ctx, problem.max_iterations))
    except (run.InfeasibleTarget, run.Unsolvable) as error:
        raise _invalid(str(error)) from None
    output = _checked_output(
        {
            "converged": result.converged,
            **({} if result.converged else {"code": "topopt.not_converged"}),
            "iterations": len(result.compliance),
            "compliance": result.compliance,
            "achievedVolumeFraction": result.achieved_volume_fraction,
            "elements": len(mesh.element_ids),
            "libraryVersion": LIBRARY_VERSION,
        }
    )
    artifact = ctx.write_artifact(
        name, field_vtu(mesh, result.field, params.out_dir), VTU_MEDIA_TYPE, FIELD_ROLE
    )
    reason = SUGGESTION if result.converged else f"topopt.not_converged: {SUGGESTION}"
    return HookResultBase(
        coverage=Coverage.model_validate({"status": "unknown", "reason": reason}),
        artifacts=[artifact],
        output=output,
    )
