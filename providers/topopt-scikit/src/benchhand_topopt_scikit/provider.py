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
- Cases that don't hold the same groups give ``topopt.cases_unsupported``: scikit-topt optimises several cases
  over one set of supports. A case that holds no group gives ``topopt.no_support``, and so do held groups that
  leave a part of the mesh free to move or turn (``groups.support_problem``), or a solve that isn't in equilibrium
  (``run.Unsolvable``). Each is ``fail``, with no run figures and no field. They are decided only once the mesh,
  the group map and every group the request names have been checked.

The request is refused with ``invalid-params``, before any run, when its input breaks ``SolverDensityInput`` (read
as a receiver reads it), its ``field`` isn't a plain path beneath ``outDir``, the mesh or group map can't be read or
doesn't match (``mesh.py``, ``groups.py``), the solid elements leave nothing to design, or the density filter
would hold more neighbour pairs than ``run.MAX_FILTER_PAIRS``. A run that runs out of the process's memory limit
(``memory.py``) is ``invalid-params`` too, and writes no field.

The provider requires the ``artifacts`` feature and takes one request at a time: each run is a single-threaded
direct solve per iteration, bounded by ``maxIterations`` (at most 200), the mesh caps of ``mesh.py``, the filter's
pair limit and the memory limit.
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

from .groups import Case, GroupError, cases_of, kept_elements, problem_of, read_group_map, support_problem
from .memory import MEMORY_LIMIT_BYTES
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


def support_refusal(cases: tuple[Case, ...], mesh: Mesh) -> HookResultBase | None:
    """``topopt.cases_unsupported`` for cases that don't share their held groups, ``topopt.no_support`` for a case
    that holds none or held groups that leave a part of the mesh free, else ``None``. The cases' groups were
    checked against the map already."""
    if len({case.held_groups for case in cases}) > 1:
        return refusal(
            "topopt.cases_unsupported",
            "scikit-topt optimises several load cases over one set of supports, and these cases hold different groups",
        )
    if not cases[0].held_groups:
        return refusal("topopt.no_support", f"load case {cases[0].id} holds no group")
    problem = support_problem(mesh, cases[0].held)
    return None if problem is None else refusal("topopt.no_support", problem)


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


def _resolved(request: dict[str, Any]) -> tuple[Mesh, tuple[Case, ...], NDArray[np.int64]]:
    """The mesh, the cases and the kept elements of ``request``, each group it names checked against the map, or
    ``invalid-params``."""
    try:
        mesh, digest = read_mesh(request["mesh"])
        if digest != request["meshSha256"]:
            raise GroupError("the mesh's digest isn't the input's meshSha256")
        groups = read_group_map(request["groupMap"], mesh, digest)
        return mesh, cases_of(request, groups, mesh), kept_elements(request, groups)
    except (MeshError, GroupError) as error:
        raise _invalid(str(error)) from None


OUT_OF_MEMORY = (
    f"the run needs more than the provider's memory limit of {MEMORY_LIMIT_BYTES // 1024**3} GiB: use a coarser mesh "
    "or a smaller filterRadiusMm"
)


def _optimised(problem: Any, ctx: Context) -> Any:
    """The run of ``problem``, or the refusal or error of one that can't run (``run.py``)."""
    from . import run  # scikit-topt loads numba and scipy: only for a request that runs

    try:
        return run.optimise(problem, _iteration_reporter(ctx, problem.max_iterations))
    except run.Unsolvable as error:
        return refusal("topopt.no_support", str(error))
    except (run.InfeasibleTarget, run.TooLarge) as error:
        raise _invalid(str(error)) from None
    except MemoryError:
        raise _invalid(OUT_OF_MEMORY) from None
    except run.OverBudget as error:
        raise ProtocolError("internal-error", str(error)) from None


@provider.hook("solver", "density")
def density(params: HookParamsBase, ctx: Context) -> HookResultBase:
    request = checked_input(params)
    name = destination(params.out_dir, request["field"])
    refuse_links(params.out_dir, name)
    mesh, cases, kept = _resolved(request)
    refused = support_refusal(cases, mesh)
    if refused is not None:
        return refused
    problem = problem_of(request, mesh, cases, kept)
    result = _optimised(problem, ctx)
    if isinstance(result, HookResultBase):
        return result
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
