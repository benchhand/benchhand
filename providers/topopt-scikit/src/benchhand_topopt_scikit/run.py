# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The density run: SIMP compliance minimisation with scikit-topt's finite elements, filter, projection and
optimality-criteria update, under a loop of the provider's own.

scikit-topt's optimiser class writes snapshots, plots and checkpoints to a results folder, and stops on criteria
of its own, so the provider drives the library's parts directly: ``FEM_SimpLinearElasticity`` for the solve, the
compliance and the strain energy; ``dC_drho_simp`` for the sensitivity; the Gaussian density filter's matrix, built
once; the Heaviside projection; and ``bisection_with_physical_volume`` for the update. The loop writes nothing.

Iteration ``k`` evaluates the field of the current design and its compliance. The run has converged at ``k`` when
the largest change of the field from iteration ``k - 1`` is under ``DENSITY_TOLERANCE`` and the compliance changed
by under ``COMPLIANCE_TOLERANCE`` of its value. Otherwise the design is updated, until ``max_iterations``
evaluations. The returned field is the one of the last evaluation, so ``compliance[-1]`` is its compliance.

The field may keep at most ``volumeFraction`` of the design space's volume, up to ``VOLUME_TOLERANCE``. The first
design is the inverse projection of the design elements' share, so its projected field keeps exactly that share,
and each update's bisection holds the projected field's volume to it. A field over the limit is never declared
converged, and never returned: the run raises :class:`OverBudget`.

Every compliance is checked to be a finite number from a solve in equilibrium: the stiffness times the
displacement gives back the forces at the free degrees of freedom within ``EQUILIBRIUM_TOLERANCE``. A solve that
isn't is :class:`Unsolvable`, as for supports that don't stop the part moving.

The density filter's neighbour pairs are counted before its matrix is built, and more than ``MAX_FILTER_PAIRS`` is
:class:`TooLarge`: a radius that spans the mesh would otherwise take memory in the square of its elements.

The elements of the held and loaded nodes, and the kept ones, stay solid at density 1, as scikit-topt keeps the
boundary elements. The volume target holds for the whole design space: the elements left to design get the share
of the volume that the solid ones don't take.

The run is deterministic and single-threaded: the process sets the thread counts to 1 before numpy loads
(``__main__``), and nothing here is random.
"""

from __future__ import annotations

import logging
import math
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass, fields

import numpy as np
from numpy.typing import NDArray


def _drawing_refused(name: str) -> object:
    raise AttributeError(f"the density run draws nothing, so matplotlib.{name} isn't loaded")


def _without_matplotlib() -> None:
    """Stand in for ``matplotlib`` and ``matplotlib.pyplot``, unless they are loaded already.

    scikit-topt imports ``matplotlib.pyplot`` at the top of modules the run needs, but draws only in functions the
    run never calls. The real import writes a font cache to a folder outside ``outDir``, which the protocol forbids
    (section 4), and takes a second. Any use of the stand-in raises ``AttributeError``.
    """
    for name in ("matplotlib", "matplotlib.pyplot"):
        if name not in sys.modules:
            stand_in = types.ModuleType(name)
            stand_in.__getattr__ = _drawing_refused  # type: ignore[method-assign]
            sys.modules[name] = stand_in


_without_matplotlib()

from sktopt.core import derivatives, projection  # noqa: E402 - after the stand-in
from sktopt.core.optimizers.oc import bisection_with_physical_volume  # noqa: E402
from sktopt.fea import composer  # noqa: E402
from sktopt.fea.solver_elastic import FEM_SimpLinearElasticity, normalize_linear_solver_config  # noqa: E402
from sktopt.filters.spacial import build_filter_matrix, get_element_centers, make_kernel  # noqa: E402
from sktopt.mesh import FEMDomain, LinearElasticity  # noqa: E402
from sktopt.mesh.utils import fix_tetrahedron_orientation  # noqa: E402
from sktopt.skfem_loader import skfem  # noqa: E402

from .groups import Problem  # noqa: E402
from .mesh import Mesh  # noqa: E402

DENSITY_TOLERANCE = 0.01
"""The largest change of the field between two iterations that counts as converged (``SolverDensityOutput``)."""
COMPLIANCE_TOLERANCE = 0.001
"""The relative change of the compliance between two iterations that counts as converged: 0.1 %."""
PENALTY = 3.0
"""SIMP's penalisation power, constant from the first iteration."""
BETA = 1.0
"""The Heaviside projection's sharpness, constant: scikit-topt's starting value."""
THRESHOLD = 0.5
"""The Heaviside projection's threshold."""
E_MIN_COEFF = 1e-3
"""The void's stiffness as a share of the material's."""
RHO_MIN = 1e-3
MOVE_LIMIT = 0.2
"""The largest change of a design density in one update."""
DAMPING = 0.5
"""The exponent of the optimality-criteria update."""
SCALING_LIMITS = (0.7, 1.3)
"""How far one update may scale a design density, both ways (scikit-topt's defaults)."""
DOF_COMPONENTS = ("u^1", "u^2", "u^3")

VOLUME_TOLERANCE = 1e-3
"""How far the field's share of the design space's volume may pass ``volumeFraction``. The bisection holds the
design elements' share to ``BISECTION_VOLUME_TOLERANCE``, which is tighter."""
BISECTION_VOLUME_TOLERANCE = 1e-4
EQUILIBRIUM_TOLERANCE = 1e-6
"""The largest residual of a solve, as a share of its forces' norm, at the free degrees of freedom."""
MAX_FILTER_PAIRS = 10_000_000
"""The most neighbour pairs the density filter may hold, 100 per element at the element cap: about 0.8 GB while its
matrix is built."""

logging.getLogger("sktopt").setLevel(logging.WARNING)  # one INFO line per solve otherwise


class InfeasibleTarget(ValueError):
    """The solid elements alone take more of the volume than the target allows, or the target leaves them all."""


class Unsolvable(ValueError):
    """The solve gave a compliance that isn't a finite number, or displacements that aren't in equilibrium with the
    forces, as for supports that don't stop the part moving."""


class TooLarge(ValueError):
    """The run would take more than the provider's limits: the message says which and why."""


class OverBudget(RuntimeError):
    """The run's field keeps more of the volume than ``volumeFraction`` allows: it is never published."""


@dataclass(frozen=True)
class Run:
    converged: bool
    compliance: list[float]
    field: NDArray[np.float64]
    achieved_volume_fraction: float


class Filter:
    """scikit-topt's Gaussian density filter over the design elements, its matrix built once.

    The library's ``SpacialFilter`` rebuilds its matrix on every ``forward`` call, and the volume bisection calls it
    once per step, so a run with it is about a hundred times slower. The matrix and the two products are the same.
    """

    def __init__(self, mesh: object, radius: float, design_mask: NDArray[np.bool_]) -> None:
        kernel, support = make_kernel("gaussian", r_min=radius)
        self.mask = design_mask
        centers = get_element_centers(mesh)
        pairs = neighbour_pairs(centers[:, design_mask].T, support)
        if pairs > MAX_FILTER_PAIRS:
            raise TooLarge(
                f"a filterRadiusMm of {radius:g} gives the density filter {pairs} neighbour pairs, over the limit of "
                f"{MAX_FILTER_PAIRS}: use a smaller radius or a coarser mesh"
            )
        self.matrix = build_filter_matrix(
            centers, kernel, support, volume_correction=False, design_mask=design_mask
        )

    def forward(self, rho: NDArray[np.float64]) -> NDArray[np.float64]:
        filtered = rho.copy()
        filtered[self.mask] = self.matrix @ rho[self.mask]
        return filtered

    def gradient(self, value: NDArray[np.float64]) -> NDArray[np.float64]:
        gradient = np.zeros_like(value)
        gradient[self.mask] = self.matrix.T @ value[self.mask]
        return gradient


def neighbour_pairs(centers: NDArray[np.float64], radius: float) -> int:
    """The ordered pairs of ``centers`` within ``radius`` of each other, each point with itself among them: the
    entries of the filter's matrix. A dual-tree count, so it takes no memory per pair."""
    from scipy.spatial import cKDTree  # noqa: PLC0415 - scipy loads with scikit-topt

    tree = cKDTree(centers)
    return int(tree.count_neighbors(tree, radius))


def unprojected(share: float) -> float:
    """The design density whose Heaviside projection is ``share``: the inverse of ``heaviside_projection``."""
    tanh_eta = math.tanh(BETA * THRESHOLD)
    denominator = tanh_eta + math.tanh(BETA * (1.0 - THRESHOLD)) + 1e-12
    inner = min(max(share * denominator - tanh_eta, -1.0 + 1e-15), 1.0 - 1e-15)
    return min(max(THRESHOLD + math.atanh(inner) / BETA, RHO_MIN), 1.0)


def skfem_mesh(mesh: Mesh) -> object:
    points = mesh.points.T.copy()
    return skfem.MeshTet(points, fix_tetrahedron_orientation(mesh.elements.T.copy(), points))


def task_of(problem: Problem) -> LinearElasticity:
    """scikit-topt's elasticity task: the held nodes fixed in every direction, one force vector per case."""
    basis = skfem.Basis(skfem_mesh(problem.mesh), skfem.ElementVector(skfem.ElementTetP1()), intorder=2)
    everything = np.arange(len(problem.mesh.element_ids))
    base = FEMDomain.from_nodes(
        basis, problem.held, "all", None, problem.loaded, None, None, None, None, None, None, None, everything
    )
    dofs = basis.get_dofs(nodes=np.arange(len(problem.mesh.node_ids))).nodal
    vectors = []
    for case in problem.cases:
        vector = np.zeros(basis.N)
        for axis, component in enumerate(DOF_COMPONENTS):
            vector[dofs[component]] = case.forces[:, axis]
        vectors.append(vector)
    task = LinearElasticity(
        **{field.name: getattr(base, field.name) for field in fields(FEMDomain)},
        E=problem.e_mpa,
        nu=problem.nu,
        neumann_linear=vectors,
    )
    task.exlude_dirichlet_from_design()
    task.design_elements = np.setdiff1d(task.design_elements, problem.kept)
    return task


class Model:
    """The finite-element model of one problem: its task, solver, filter and design elements."""

    def __init__(self, problem: Problem) -> None:
        self.task = task_of(problem)
        self.design = self.task.design_elements
        if len(self.design) == 0:
            raise InfeasibleTarget("every element of the mesh stays solid, so nothing is left to design")
        self.solid = np.setdiff1d(np.arange(len(problem.mesh.element_ids)), self.design)
        self.volumes = self.task.elements_volume
        self.fem = FEM_SimpLinearElasticity(
            self.task, E_MIN_COEFF, composer.simp_interpolation, normalize_linear_solver_config("spsolve")
        )
        self.filter = Filter(self.task.mesh, problem.filter_radius_mm, self.task.design_mask)
        self.displacements = np.zeros((self.task.basis.N, len(problem.cases)))

    def field(self, rho: NDArray[np.float64]) -> NDArray[np.float64]:
        """The physical density of a design: filtered, projected, solid elements at exactly 1, within [0, 1]."""
        field = projection.heaviside_projection(self.filter.forward(rho), BETA, THRESHOLD)
        field[self.solid] = 1.0
        return np.clip(field, 0.0, 1.0)

    def compliance(self, field: NDArray[np.float64]) -> float:
        """The compliance of ``field`` in N·mm, averaged over the cases. Raises :class:`Unsolvable` for one that
        isn't a finite number, or whose displacements aren't in equilibrium: a run never reports it, nor compares
        it."""
        compliance = float(self.fem.objectives_multi_load(field, PENALTY, self.displacements).mean())
        if not math.isfinite(compliance):
            raise Unsolvable(
                "the solve gave a compliance that isn't a finite number, so the held groups don't stop the part moving"
            )
        residual = self.equilibrium_error(field)
        if not residual <= EQUILIBRIUM_TOLERANCE:
            raise Unsolvable(
                f"the solve's displacements leave a residual of {residual:.3g} of the forces, so they aren't in "
                "equilibrium and the held groups don't stop the part moving"
            )
        return compliance

    def equilibrium_error(self, field: NDArray[np.float64]) -> float:
        """The largest residual of the last solve over the cases, ``|K u - f|`` at the free degrees of freedom as
        a share of ``|f|`` there, with ``K`` assembled afresh for ``field``."""
        stiffness = composer.assemble_stiffness_matrix(
            self.task.basis,
            field,
            self.fem.E_max,
            self.fem.E_min,
            PENALTY,
            self.task.nu,
            self.fem.density_interpolation,
        ).tocsr()[self.task.free_dofs]
        worst = 0.0
        for case, force in enumerate(self.task.neumann_linear):
            residual = float(
                np.linalg.norm(stiffness @ self.displacements[:, case] - force[self.task.free_dofs])
            )
            scale = float(np.linalg.norm(force[self.task.free_dofs]))
            worst = max(worst, residual / scale if scale > 0 else (0.0 if residual == 0 else math.inf))
        return worst

    def sensitivity(self, rho: NDArray[np.float64], field: NDArray[np.float64]) -> NDArray[np.float64]:
        """The compliance's gradient with respect to the design, after ``compliance(field)`` solved the cases."""
        energy = self.fem.energy_multi_load(field, PENALTY, self.displacements)
        chain = projection.heaviside_projection_derivative(self.filter.forward(rho), BETA, THRESHOLD)
        stiffness = self.task.material_coef
        total = np.zeros_like(rho)
        for case in range(energy.shape[1]):
            local = derivatives.dC_drho_simp(
                field, energy[:, case], stiffness, stiffness * E_MIN_COEFF, PENALTY
            )
            total += self.filter.gradient(local * chain)
        return total / energy.shape[1]

    def design_fraction(self, volume_fraction: float) -> float:
        """The share of the design elements' volume that leaves the whole mesh at ``volume_fraction``."""
        solid = float(self.volumes[self.solid].sum())
        design = float(self.volumes[self.design].sum())
        share = (volume_fraction * (solid + design) - solid) / design
        if share <= RHO_MIN:
            raise InfeasibleTarget(
                f"the elements that stay solid take {solid / (solid + design):.4f} of the design space's volume, "
                f"which leaves nothing to design at a volumeFraction of {volume_fraction}"
            )
        return min(share, 1.0)

    def updated(
        self, rho: NDArray[np.float64], gradient: NDArray[np.float64], share: float
    ) -> NDArray[np.float64]:
        """The design after one optimality-criteria update at the volume ``share`` of the design elements."""
        design = self.design
        scale = max(float(np.max(np.abs(gradient[design]))), 1e-12)
        current = rho[design].copy()
        new, scratch = np.empty_like(current), [np.empty_like(current) for _ in range(3)]
        candidates = [np.empty_like(rho) for _ in range(3)]
        bisection_with_physical_volume(
            gradient[design] / scale, current, rho, design, self.filter, RHO_MIN, 1.0, MOVE_LIMIT, DAMPING,
            1e-12, share, BETA, THRESHOLD, scratch[0], new, scratch[1], scratch[2], self.volumes[design],
            float(self.volumes[design].sum()), *SCALING_LIMITS, *candidates, max_iter=1000, tolerance=1e-5,
            vol_tol=BISECTION_VOLUME_TOLERANCE,
        )  # fmt: skip
        result = rho.copy()
        result[design] = new
        return result

    def achieved(self, field: NDArray[np.float64]) -> float:
        return float((field * self.volumes).sum() / self.volumes.sum())


def within_budget(achieved: float, volume_fraction: float) -> bool:
    """Whether a field that keeps ``achieved`` of the volume keeps no more than ``volume_fraction`` allows."""
    return achieved <= volume_fraction + VOLUME_TOLERANCE


def converged(
    fields_: tuple[NDArray[np.float64], NDArray[np.float64]], compliance: list[float], feasible: bool
) -> bool:
    """Whether the run stops at the last of ``fields_``: its field keeps to the volume, it changed by under
    ``DENSITY_TOLERANCE`` from the one before and its compliance by under ``COMPLIANCE_TOLERANCE``."""
    if len(compliance) < 2 or not feasible:
        return False
    change = float(np.max(np.abs(fields_[1] - fields_[0])))
    return (
        change < DENSITY_TOLERANCE
        and abs(compliance[-1] - compliance[-2]) < COMPLIANCE_TOLERANCE * compliance[-1]
    )


def _published(
    converged_: bool, compliance: list[float], field: NDArray[np.float64], model: Model, target: float
) -> Run:
    achieved = model.achieved(field)
    if not within_budget(achieved, target):
        raise OverBudget(
            f"the run's field keeps {achieved:.6f} of the design space's volume, over the volumeFraction of "
            f"{target} by more than {VOLUME_TOLERANCE}"
        )
    return Run(converged_, compliance, field, achieved)


def optimise(problem: Problem, on_iteration: Callable[[int], None]) -> Run:
    """The run of ``problem``. ``on_iteration(k)`` is called before iteration ``k``, to report or cancel."""
    model = Model(problem)
    share = model.design_fraction(problem.volume_fraction)
    rho = np.ones(len(problem.mesh.element_ids))
    rho[model.design] = unprojected(share)
    compliance: list[float] = []
    previous = field = model.field(rho)
    for iteration in range(1, problem.max_iterations + 1):
        on_iteration(iteration)
        previous, field = field, model.field(rho)
        compliance.append(model.compliance(field))
        feasible = within_budget(model.achieved(field), problem.volume_fraction)
        if converged((previous, field), compliance, feasible):
            return _published(True, compliance, field, model, problem.volume_fraction)
        if iteration < problem.max_iterations:
            rho = model.updated(rho, model.sensitivity(rho, field), share)
    return _published(False, compliance, field, model, problem.volume_fraction)
