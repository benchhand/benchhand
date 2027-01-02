# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's static analysis: each load case of each made part it built, solved at refining mesh sizes on the
``solver-calculix`` provider and judged into ``fea.strength`` and ``fea.stiffness`` (design-v8.7 §6 Static analysis;
M3.17, bead bhn-ni4ib.18).

:func:`analyse` runs after the parts and the assembly. For each made part that built, or was reused, and has
``[[load_case]]`` tables, in part-number order, it takes the part's load cases and material from the record the
build pinned before any part ran, never from a later read of the staged source: the solve and the part's key are
made from the same inputs. Without ``e_mpa`` and ``nu`` every case is ``unknown`` with ``fea.material_missing`` and
nothing is sent. Each case is then a :class:`~benchhand_core.checks.fea.Study` over the levels of
:func:`~benchhand_core.checks.fea.level_sizes`, from the diagonal of the bounds the part's build record gives. The
case's own copies of the part's STEP and ``features.json`` are published from the bytes the build verified, in
``fea/<PN>/<case>/input/``, and every level meshes those, never a file of the kernel's folder. At each level, in its
own new folder ``fea/<PN>/<case>/<n>/``:

1. ``solver/mesh`` meshes the copy of the part's STEP with second-order tetrahedra at the level's size, each
   ``fixed`` feature a ``held`` group and each force's feature a ``loaded`` one, resolved through the copy of its
   ``features.json``;
2. the core keeps its own copy of the mesh and the group map the host verified, in ``copy/``, and ``solver/solve``
   solves the case on that copy with the material, the held groups, the forces and the case's ``exclude_mm``
   (5 mm by default).

Each output is checked against its protocol definition before it is read. A study stops when it converges or after
five levels. A hook's ``fail`` or a reply with no output stops it with the code its reason names: one of the
``fea.*`` codes of :data:`CODES`, or ``fea.solver_failed``. A provider that can't be started, or that doesn't declare
the hook, is ``fea.solver_missing``; a hook that passes its deadline is ``fea.timeout``. A solve whose loads don't
check is ``fea.load_mismatch``, and so is one whose reply isn't of the request's loads: its force checks must be the
request's forces, in order, each of the group and with the ``appliedN`` it sent. Before any of that, a solve reply
must name the identity of the request it answers (:func:`solved_sha256`), worked out here from the core's own copies
of the mesh and the group map and the material, held groups, forces and ``excludeMm`` it sent: a reply with none, or
with another, as a reply replayed from another level or another case is, is ``fea.solver_failed``. A solve that
gives a peak's clearance or bands with no stress is ``fea.solver_failed``, and so is a level whose gmsh or ccx version isn't
the first level's: the levels of one study are solved by one tool installation. A level's bands are read by the
feature of their group only when they name each of the request's groups once (:func:`_bands`); any others leave the
level with no bands, so its stress is no whole-part strength evidence. Each stop is a report of ``status: failed``,
and both checks of the case are ``unknown`` with that code and no ``measured``. A cancel between levels stops the
stage: the cases left get no result, so they read ``check.not_run``."""

from __future__ import annotations

import hashlib
import math
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.materials_schema import MaterialMechanical
from benchhand_contracts.models.project.part_schema import LoadCase, PartFile
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.models.solver.analysis_schema import AnalysisReport
from benchhand_provider import contract

from benchhand_core.checks.fea import (
    DEFAULT_EXCLUDE_MM,
    LABEL,
    MATERIAL_MISSING,
    Band,
    Level,
    Study,
    level_sizes,
    results,
    unknown_results,
)
from benchhand_core.kernel.field_image import (
    MAX_IMAGE_BYTES,
    FieldImage,
    read_png,
    says_what_was_asked,
)
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import (
    HOOK_MISSING,
    PLATFORM_UNSUPPORTED,
    PROVIDER_ENVIRONMENT_FAILED,
    PROVIDER_SPAWN_FAILED,
    PROVIDER_TIMEOUT,
    ProviderFailure,
)

__all__ = [
    "CODES",
    "FEA_OUT",
    "SOLVER",
    "Analysed",
    "FeaPart",
    "HostSolver",
    "IMAGE_FAILED",
    "JobFiles",
    "Solver",
    "analyse",
    "solved_sha256",
    "solver_key",
    "tools_changed_results",
]

SOLVER: Final = "solver-calculix"
SOLVED_HEAD: Final = b"benchhand.solver-solve/1\n"
"""The line a solve's identity starts with (``SolverSolveOutput`` ``solvedSha256``)."""
SOLVER_DISTRIBUTION: Final = "benchhand-solver-calculix"
"""The distribution the solver provider's code ships as: its runtime key covers it only with its wheel's sha256."""
CLI_RUN: Final = "cli/run"
PROBE: Final = "probe"
FEA_OUT: Final = "fea"
MESH: Final = "solver/mesh"
SOLVE: Final = "solver/solve"
RENDER: Final = "solver/render"
RESULTS_ROLE: Final = "results"
IMAGE_ROLE: Final = "image"
IMAGE_FAILED: Final = "fea.image_failed"
ORDER: Final = 2
SOLVER_MISSING: Final = "fea.solver_missing"
SOLVER_FAILED: Final = "fea.solver_failed"
LOAD_MISMATCH: Final = "fea.load_mismatch"
FEATURE_UNKNOWN: Final = "fea.feature_unknown"
MESH_FAILED: Final = "fea.mesh_failed"
LOAD_UNAPPLIED: Final = "fea.load_unapplied"
TIMEOUT: Final = "fea.timeout"
CODES: Final = frozenset(
    {FEATURE_UNKNOWN, MESH_FAILED, LOAD_UNAPPLIED, LOAD_MISMATCH, SOLVER_FAILED, SOLVER_MISSING, TIMEOUT}
)
"""The codes a hook's reason may name for a stop. Any other reason is ``fea.solver_failed``."""
_MISSING: Final = frozenset(
    {HOOK_MISSING, PROVIDER_SPAWN_FAILED, PROVIDER_ENVIRONMENT_FAILED, PLATFORM_UNSUPPORTED}
)
"""The host failures that say the solver provider can't run at all."""


class _Requests(Protocol):
    def request(
        self, name: str, out_dir: Path, stage: Mapping[str, Any], hook: str = ...
    ) -> HookOutcome | ProviderFailure: ...


class Solver(Protocol):
    """The solver provider as the build calls it: one ``method`` request with ``input``, writing below
    ``out_dir``, which ends in the hook's outcome or the failure that kept it from being sent, and the environment
    key of its tools, which its ``probe`` gives, or None when it gives none."""

    def call(self, method: str, out_dir: Path, input: Mapping[str, Any]) -> HookOutcome | ProviderFailure: ...

    def environment_key(self, out_dir: Path) -> str | None: ...


class HostSolver:
    """:class:`Solver` over spec 010's provider host, through the build's kernel port, which leases the provider
    ``solver-calculix`` for each request and waits for its reply, cancelling it with the build."""

    def __init__(self, host: _Requests) -> None:
        self._host = host

    def call(self, method: str, out_dir: Path, input: Mapping[str, Any]) -> HookOutcome | ProviderFailure:
        return self._host.request(SOLVER, out_dir, input, method)

    def environment_key(self, out_dir: Path) -> str | None:
        """The ``environmentKey`` of the provider's ``probe``, over both tools' versions and bytes, or None when
        the probe fails or finds a tool missing."""
        outcome = self.call(CLI_RUN, out_dir, {"command": PROBE, "args": []})
        if isinstance(outcome, ProviderFailure) or outcome.failure is not None:
            return None
        found = ((outcome.result or {}).get("output") or {}).get("environmentKey")
        return found if isinstance(found, str) and found else None


@dataclass(frozen=True)
class FeaPart:
    """A made part the build has the outputs of: its pinned record, the bytes of its STEP and its
    ``features.json`` as the build verified them, the features None when its kernel wrote none, and the diagonal of
    its bounds in mm, or None when its build record gives none."""

    pn: str
    part: PartFile
    step: bytes | None
    features: bytes | None
    diagonal_mm: float | None


@dataclass
class Analysed:
    """What the stage gave: each case's check results, by part number, each report, by (part number, case id),
    whether a cancel stopped it, and the pictures asked for, which no check reads."""

    results: dict[str, list[CheckResult]] = field(default_factory=dict)
    reports: dict[tuple[str, str], AnalysisReport] = field(default_factory=dict)
    cancelled: bool = False
    images: dict[tuple[str, str], FieldImage] = field(default_factory=dict)
    """The picture of each case solved here whose provider drew one (:func:`_draw`), by part number and case id."""
    image_errors: dict[tuple[str, str], str] = field(default_factory=dict)
    """Why a case solved here that was asked for a picture has none, by part number and case id."""
    requirements: RequirementsFile | None = None
    """The record's requirements, whose displacement limits judge ``fea.stiffness``."""

    def add(self, pn: str, found: Sequence[CheckResult]) -> None:
        self.results.setdefault(pn, []).extend(found)


class _Stop(Exception):
    """A study stopped with ``code``, saying ``why``."""

    def __init__(self, code: str, why: str) -> None:
        super().__init__(why)
        self.code = code


class _Cancelled(Exception):
    """The build was cancelled between two levels."""


@dataclass(frozen=True)
class JobFiles:
    """The job directory as the stage writes it: ``make`` a new folder by its ``/``-separated path, and
    ``publish`` a new file, each giving its path or the refusal."""

    make: Callable[[str], Path | Finding]
    publish: Callable[[str, bytes], Path | Finding]


def solver_key(runtime_key: str | None, tools_key: str | None) -> str | None:
    """The key a part with load cases holds for its solves: the digest of the solver provider's runtime key, which
    covers its code, and its tools' key, which covers both binaries' versions and bytes. None without either, and
    then the part has no key and nothing stands in for its solves."""
    if runtime_key is None or tools_key is None:
        return None
    return hashlib.sha256(canonical_json({"provider": runtime_key, "tools": tools_key})).hexdigest()


def _count(value: int) -> bytes:
    return struct.pack(">I", value)


def _numbers(values: Sequence[float]) -> bytes:
    return b"".join(struct.pack(">d", float(value) + 0.0) for value in values)


def solved_sha256(solve_input: Mapping[str, Any], group_map_sha256: str) -> str:
    """The identity a ``solver/solve`` reply to ``solve_input`` must name (``SolverSolveOutput`` ``solvedSha256``):
    the sha256 of the protocol's bytes of its mesh's digest, the digest ``group_map_sha256`` of its group map, its
    material, its held groups, its forces and its ``excludeMm``, with each count and id a 4-byte big-endian unsigned
    integer and each number an 8-byte big-endian IEEE 754 double, -0 as 0."""
    material, held, forces = solve_input["material"], solve_input["held"], solve_input["forces"]
    parts = [SOLVED_HEAD, bytes.fromhex(solve_input["meshSha256"]), bytes.fromhex(group_map_sha256)]
    parts.append(_numbers((material["eMpa"], material["nu"])))
    parts.append(_count(len(held)) + b"".join(_count(group) for group in held))
    parts.append(_count(len(forces)))
    parts.extend(_count(force["group"]) + _numbers(force["forceN"]) for force in forces)
    parts.append(_numbers((solve_input["excludeMm"],)))
    return hashlib.sha256(b"".join(parts)).hexdigest()


def tools_changed_results(pn: str, part: PartFile) -> list[CheckResult]:
    """Both checks of each case of ``pn`` unknown with ``fea.solver_failed``, for a build whose probe after the
    solves found other tools than the one before them: no level of it may be credited."""
    why = (
        "the FEA solver was updated while the build ran, so its mesh levels may come from two versions. Build "
        "again"
    )
    return [
        each for case in part.load_case or [] for each in unknown_results(pn, case.id, SOLVER_FAILED, why)
    ]


def diagonal_of(bounds: Mapping[str, Sequence[float]] | None) -> float | None:
    """The diagonal of the axis-aligned ``bounds`` in mm, or None when they aren't three finite pairs with some
    extent."""
    if bounds is None:
        return None
    low, high = bounds.get("min"), bounds.get("max")
    if low is None or high is None or len(low) != 3 or len(high) != 3:
        return None
    found = math.dist(low, high)
    return found if math.isfinite(found) and found > 0 else None


def analyse(  # noqa: PLR0913 - the stage's own inputs, each keyword-only
    solver: Solver,
    parts: Sequence[FeaPart],
    mechanical: Callable[[PartFile], MaterialMechanical | None],
    *,
    files: JobFiles,
    cancelled: Callable[[], bool],
    cached: Mapping[str, Sequence[AnalysisReport]] | None = None,
    images: bool = False,
    requirements: RequirementsFile | None = None,
) -> Analysed:
    """Solve and judge every load case of ``parts``. ``mechanical`` gives a part's material data; ``cached`` the
    reports a reused part's cache entry holds, by part number, which are judged with no solve. With ``images``, each
    case solved here that reached a report is also drawn at its finest level (:func:`_draw`). ``requirements`` give
    the displacement limits ``fea.stiffness`` is judged by."""
    done = Analysed(requirements=requirements)
    for each in parts:
        material = mechanical(each.part)
        reused = (cached or {}).get(each.pn)
        for case in each.part.load_case or []:
            if reused is not None:
                _judge(done, _cached(reused, case), material)
                continue
            try:
                report, drawn = _case(solver, each, case, material, (files, cancelled), images)
            except _Cancelled:
                done.cancelled = True
                return done
            _record(done, (each.pn, case.id), (report, drawn), material)
    return done


def _record(
    done: Analysed,
    key: tuple[str, str],
    found: tuple[AnalysisReport | list[CheckResult], FieldImage | str | None],
    material: MaterialMechanical | None,
) -> None:
    """Keep what one case solved here gave: its report judged, or its results, and its picture or why it has none."""
    report, drawn = found
    if isinstance(report, AnalysisReport):
        _judge(done, report, material)
    else:
        done.add(key[0], report)
    if isinstance(drawn, FieldImage):
        done.images[key] = drawn
    elif drawn is not None:
        done.image_errors[key] = drawn


def _cached(reports: Sequence[AnalysisReport], case: LoadCase) -> AnalysisReport:
    return next(each for each in reports if each.load_case == case.id)


def _judge(done: Analysed, report: AnalysisReport, material: MaterialMechanical | None) -> None:
    done.reports[(report.part, report.load_case)] = report
    strength = None if material is None else material.strength_mpa
    done.add(report.part, results(report, strength, done.requirements))


def _features(case: LoadCase) -> list[str]:
    """The held and loaded features the zone surrounds, each once, in the case's order."""
    names = [*case.fixed, *(force.feature for force in case.forces)]
    return list(dict.fromkeys(names))


def _case(  # noqa: PLR0913 - one case of one part, with the stage's ports
    solver: Solver,
    part: FeaPart,
    case: LoadCase,
    material: MaterialMechanical | None,
    ports: tuple[JobFiles, Callable[[], bool]],
    images: bool,
) -> tuple[AnalysisReport | list[CheckResult], FieldImage | str | None]:
    """The report of one case, or both checks' results when it can't reach a solve, and, when ``images`` asks for
    one and the case reached a report, its picture or why it has none."""
    files, cancelled = ports
    pn = part.pn
    if material is None or material.e_mpa is None or material.nu is None:
        why = "its material states no e_mpa and nu in its [mechanical] table in materials.toml, which the analysis needs"
        return unknown_results(pn, case.id, MATERIAL_MISSING, why), None
    if part.step is None or part.features is None or part.diagonal_mm is None:
        why = (
            "the build gave no verified STEP model, features.json or size for the part, so the load case's faces "
            "can't be found. Fix the part's build first"
        )
        return unknown_results(pn, case.id, FEATURE_UNKNOWN, why), None
    exclude = case.exclude_mm if case.exclude_mm is not None else DEFAULT_EXCLUDE_MM
    study = Study(pn, case.id, exclude, _features(case), material.strength_mpa, [])
    try:
        inputs = _inputs(part, f"{FEA_OUT}/{pn}/{case.id}/input", files, images)
        solved, kept = _levels(solver, study, (inputs, case, material, part.diagonal_mm), files, cancelled)
    except _Stop as stop:
        if stop.code == SOLVER_MISSING:  # no solve ran, so there is no report (``solver/analysis``)
            why = (
                f"the FEA solver (gmsh and CalculiX) isn't available: {stop}. Run `benchhand doctor` to see what is "
                "missing, then `benchhand setup` to install it"
            )
            return unknown_results(pn, case.id, SOLVER_MISSING, why), None
        return study.failed(stop.code), None
    report = study.report(_loads(case, solved), solved["reactionN"])
    if not images:
        return report, None
    return report, _draw(solver, kept, (len(study.levels), report.status.value == "converged"), files)


def _levels(
    solver: Solver,
    study: Study,
    of: tuple[_Inputs, LoadCase, MaterialMechanical, float],
    files: JobFiles,
    cancelled: Callable[[], bool],
) -> tuple[Mapping[str, Any], _Kept | None]:
    """Solve ``study``'s levels, each appended, until it is done: the last solve's output and what its picture is
    drawn from, or ``_Stop``, also when a level's gmsh or ccx isn't the first level's."""
    inputs, case, material, diagonal = of
    solved: Mapping[str, Any] = {}
    kept: _Kept | None = None
    tools: tuple[str, str] | None = None
    for number, size in enumerate(level_sizes(diagonal), 1):
        if cancelled():
            raise _Cancelled
        level, solved, used, kept = _level(
            solver, (inputs, case, material), (number, size, study.exclude_mm), files
        )
        if tools is not None and used != tools:
            why = f"level {number} was solved by gmsh {used[0]} and ccx {used[1]}, not by level 1's tools"
            raise _Stop(SOLVER_FAILED, f"the solver's tools changed between levels: {why}")
        tools = used
        study.levels.append(level)
        if study.done():
            break
    return solved, kept


@dataclass(frozen=True)
class _Kept:
    """What a level's picture is drawn from: the solve's request as it was sent, less its ``results``, the core's
    copy of ccx's results file it kept, with that copy's sha256, and the sha256 of the group map the solve read."""

    request: Mapping[str, Any]
    results: Path
    results_sha256: str
    group_map_sha256: str
    folder: str
    """The new folder below the job directory the level's picture is drawn in, ``fea/<PN>/<case>/<n>/image``."""


def _groups(case: LoadCase) -> tuple[list[dict[str, Any]], list[int], list[dict[str, Any]]]:
    """The mesh's groups, the held ids and the forces: each fixed feature a held group, then each force's feature
    a loaded one, numbered from 1."""
    groups: list[dict[str, Any]] = []
    held: list[int] = []
    forces: list[dict[str, Any]] = []
    for feature in case.fixed:
        groups.append({"id": len(groups) + 1, "role": "held", "feature": feature})
        held.append(len(groups))
    for force in case.forces:
        groups.append({"id": len(groups) + 1, "role": "loaded", "feature": force.feature})
        forces.append({"group": len(groups), "forceN": list(force.n)})
    return groups, held, forces


@dataclass(frozen=True)
class _Inputs:
    """The part a case meshes: its part number and the case's own copies of its verified STEP and features."""

    pn: str
    step: Path
    features: Path
    images: bool = False
    """Whether each level asks the solver to keep ccx's results file, which a picture is drawn from."""


def _inputs(part: FeaPart, base: str, files: JobFiles, images: bool = False) -> _Inputs:
    """The case's own copies of the part's STEP and ``features.json``, published below ``base`` from the bytes the
    build verified, so no level meshes a file another writer replaced since."""
    assert part.step is not None and part.features is not None  # the caller refuses a part without them
    _folder(files, base)
    paths = []
    for name, data in (("part.step", part.step), ("features.json", part.features)):
        published = files.publish(f"{base}/{name}", data)
        if isinstance(published, Finding):
            raise _Stop(SOLVER_FAILED, published.message)
        paths.append(published)
    return _Inputs(part.pn, paths[0], paths[1], images)


def _level(
    solver: Solver,
    of: tuple[_Inputs, LoadCase, MaterialMechanical],
    at: tuple[int, float, float],
    folders: JobFiles,
) -> tuple[Level, Mapping[str, Any], tuple[str, str], _Kept | None]:
    """Mesh and solve one level; the level's values, the solve's output, the gmsh and ccx versions that gave them
    and, when the case is drawn, what its picture is drawn from, or ``_Stop``."""
    part, case, material = of
    number, size, exclude = at
    base = f"{FEA_OUT}/{part.pn}/{case.id}/{number}"
    out_dir = _folder(folders, base)
    groups, held, forces = _groups(case)
    mesh_input = {
        "step": str(part.step),
        "features": str(part.features),
        "sizeMm": size,
        "order": ORDER,
        "groups": groups,
        "mesh": str(out_dir / "mesh.msh"),
        "groupMap": str(out_dir / "groups.json"),
    }
    meshed = _output(solver.call(MESH, out_dir, mesh_input), MESH, "SolverMeshOutput")
    if [each["id"] for each in meshed[0]["groups"]] != [each["id"] for each in groups]:
        raise _Stop(
            SOLVER_FAILED, f"{MESH} at level {number} gave counts for other groups than it was asked for"
        )
    mesh, group_map = _copies(meshed[1], folders, f"{base}/copy")
    solve_dir = _folder(folders, f"{base}/solve")
    solve_input = {
        "mesh": str(mesh[0]),
        "meshSha256": mesh[1],
        "groupMap": str(group_map[0]),
        "material": {"eMpa": material.e_mpa, "nu": material.nu},
        "held": held,
        "forces": forces,
        "excludeMm": exclude,
    }
    asked = {**solve_input, "results": str(solve_dir / "results.frd")} if part.images else solve_input
    output, artifacts = _output(solver.call(SOLVE, solve_dir, asked), SOLVE, "SolverSolveOutput")
    if output.get("solvedSha256") != solved_sha256(solve_input, group_map[1]):
        why = (
            "its solvedSha256 isn't the identity of the mesh, group map, material, loads and zone it was sent"
        )
        raise _Stop(SOLVER_FAILED, f"the solve at level {number} answered another request: {why}")
    if output.get("code") is not None:
        raise _Stop(LOAD_MISMATCH, f"the solve at level {number} didn't keep its loads")
    if ("peakClearanceMm" in output or "bands" in output) and "maxVonMisesMpa" not in output:
        raise _Stop(
            SOLVER_FAILED, f"the solve at level {number} gave a peak's clearance or bands with no stress"
        )
    if _checked_loads(output["forces"]) != _checked_loads(forces, "forceN"):
        raise _Stop(LOAD_MISMATCH, f"the solve at level {number} checked other loads than it was sent")
    level = Level(
        size,
        output["nodes"],
        output["maxDisplacementMm"],
        output.get("maxVonMisesMpa"),
        output["nodesOutsideZone"],
        output.get("peakClearanceMm"),
        mesh[1],
        _bands(output.get("bands"), groups),
    )
    kept = _kept_results(artifacts, solve_input, group_map[1], (folders, base)) if part.images else None
    return level, output, (str(meshed[0]["gmshVersion"]), str(output["ccxVersion"])), kept


def _kept_results(
    artifacts: Sequence[Any], request: Mapping[str, Any], group_map_sha256: str, into: tuple[JobFiles, str]
) -> _Kept | None:
    """The core's own copy of ccx's results file the solve listed, once, or None when it listed none or the copy
    can't be published: a level with no results file has no picture, which is no stop of the study."""
    found = [each for each in artifacts if each.role == RESULTS_ROLE]
    if len(found) != 1:
        return None
    folders, base = into
    published = folders.publish(f"{base}/copy/results.frd", found[0].data)
    if isinstance(published, Finding):
        return None
    digest = hashlib.sha256(found[0].data).hexdigest()
    return _Kept(request, published, digest, group_map_sha256, f"{base}/image")


def _draw(solver: Solver, kept: _Kept | None, of: tuple[int, bool], folders: JobFiles) -> FieldImage | str:
    """The picture of the finest level ``of[0]`` of a study that did or didn't converge, ``of[1]``, drawn from the
    results file ``kept`` by ``solver/render``, or why there is none. It is a picture for a person: nothing it says
    is read by a check. A reply that isn't a PNG that says what was asked, of the solve it was asked of, is none."""
    if kept is None:
        return "the solve kept no results file to draw"
    level, converged = of
    try:
        out_dir = _folder(folders, kept.folder)
        asked = {
            "solve": dict(kept.request),
            "results": str(kept.results),
            "resultsSha256": kept.results_sha256,
            "image": str(out_dir / "image.png"),
            "level": level,
            "converged": converged,
            "label": LABEL,
        }
        raw, artifacts = _output(solver.call(RENDER, out_dir, asked), RENDER, "SolverRenderOutput")
    except _Stop as stop:
        return f"{IMAGE_FAILED}: {stop}"
    found = [each for each in artifacts if each.role == IMAGE_ROLE]
    if raw["solvedSha256"] != solved_sha256(kept.request, kept.group_map_sha256):
        return f"{IMAGE_FAILED}: the picture is of another solve than the one it was asked of"
    if len(found) != 1 or not 0 < len(found[0].data) <= MAX_IMAGE_BYTES:
        return f"{IMAGE_FAILED}: the reply lists no one picture within its bound"
    png = read_png(found[0].data)
    if png is None:
        return f"{IMAGE_FAILED}: the reply's file isn't a whole PNG: it lacks its header, its image data or its end"
    if (png.width, png.height) != (raw["width"], raw["height"]):
        return f"{IMAGE_FAILED}: the picture's size isn't the one the reply says"
    said = png.caption
    if said != tuple(raw["caption"]) or not says_what_was_asked(said, level, converged, raw["scaleFactor"]):
        return f"{IMAGE_FAILED}: the picture doesn't say the level, the convergence and the label it was asked to"
    return FieldImage(found[0].data, said)


def _bands(
    found: Sequence[Mapping[str, Any]] | None, groups: Sequence[Mapping[str, Any]]
) -> tuple[Band, ...] | None:
    """A solve's bands by the feature of each one's group, in the request's order of the groups, or None when they
    don't name each requested group once: bands of other groups show nothing of this case's zones."""
    if found is None or sorted(each["group"] for each in found) != [each["id"] for each in groups]:
        return None
    feature = {each["id"]: each["feature"] for each in groups}
    by_group = {each["group"]: each for each in found}
    return tuple(
        Band(
            feature[group],
            by_group[group]["nodes"],
            by_group[group].get("maxVonMisesMpa") if by_group[group]["nodes"] else None,
        )
        for group in feature
    )


def _checked_loads(
    forces: Sequence[Mapping[str, Any]], applied: str = "appliedN"
) -> list[tuple[int, list[float]]]:
    """Each force as its group and the force on it, in order: a reply's checks by their ``appliedN``, a request's
    forces by their ``forceN``."""
    return [(each["group"], [float(value) for value in each[applied]]) for each in forces]


def _folder(folders: JobFiles, relative: str) -> Path:
    made = folders.make(relative)
    if isinstance(made, Finding):
        raise _Stop(SOLVER_FAILED, made.message)
    return made


def _stop_of(reason: str | None, why: str) -> _Stop:  # noqa: PLR0911 - one literal code per branch, as registered
    """The stop a hook's ``reason`` names by its leading code, one of :data:`CODES`; ``fea.solver_failed`` for any
    other."""
    head = (reason or "").split(":", 1)[0].strip()
    if head == FEATURE_UNKNOWN:
        return _Stop(FEATURE_UNKNOWN, why)
    if head == MESH_FAILED:
        return _Stop(MESH_FAILED, why)
    if head == LOAD_UNAPPLIED:
        return _Stop(LOAD_UNAPPLIED, why)
    if head == LOAD_MISMATCH:
        return _Stop(LOAD_MISMATCH, why)
    if head == TIMEOUT:
        return _Stop(TIMEOUT, why)
    if head == SOLVER_MISSING:
        return _Stop(SOLVER_MISSING, why)
    return _Stop(SOLVER_FAILED, why)


def _output(
    outcome: HookOutcome | ProviderFailure, method: str, definition: str
) -> tuple[dict[str, Any], Sequence[Any]]:
    """The checked output of a hook and its verified artifacts, or ``_Stop`` with the code that says why not."""
    failure = outcome if isinstance(outcome, ProviderFailure) else outcome.failure
    if failure is not None:
        why = f"{method} on {SOLVER}: {failure.message}"
        if failure.diagnostic in _MISSING:
            raise _Stop(SOLVER_MISSING, why)
        raise _Stop(TIMEOUT, why) if failure.diagnostic == PROVIDER_TIMEOUT else _Stop(SOLVER_FAILED, why)
    assert isinstance(outcome, HookOutcome)
    raw = (outcome.result or {}).get("output")
    if outcome.coverage == "fail" or raw is None:
        raise _stop_of(outcome.reason, f"{method}: {outcome.reason}")
    if contract.check(definition, raw):
        raise _Stop(SOLVER_FAILED, f"{method} gave an output that breaks {definition}")
    return raw, outcome.artifacts


def _copies(
    artifacts: Sequence[Any], folders: JobFiles, base: str
) -> tuple[tuple[Path, str], tuple[Path, str]]:
    """The core's own copies of the verified mesh and group map, published below ``base``: each one's path with
    the sha256 of the bytes published there. A reply without both, each once, is ``fea.solver_failed``."""
    by_role: dict[str, Any] = {}
    for artifact in artifacts:
        if artifact.role in by_role:
            raise _Stop(SOLVER_FAILED, f"{MESH} gave two {artifact.role} artifacts")
        by_role[artifact.role] = artifact
    mesh, group_map = by_role.get("mesh"), by_role.get("group-map")
    if mesh is None or group_map is None:
        raise _Stop(SOLVER_FAILED, f"{MESH} gave no mesh and group map")
    paths = []
    for name, artifact in (("mesh.msh", mesh), ("groups.json", group_map)):
        published = folders.publish(f"{base}/{name}", artifact.data)
        if isinstance(published, Finding):
            raise _Stop(SOLVER_FAILED, published.message)
        paths.append(published)
    return (paths[0], hashlib.sha256(mesh.data).hexdigest()), (
        paths[1],
        hashlib.sha256(group_map.data).hexdigest(),
    )


def _loads(case: LoadCase, solved: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Each force against its resultant over the nodes of its feature's faces, from the finest solve, whose checks
    :func:`_level` matched to the case's forces one by one."""
    checks = solved["forces"]
    found = []
    for force, check in zip(case.forces, checks, strict=True):
        found.append(
            {"feature": force.feature, "applied_n": list(force.n), "resultant_n": check["resultantN"]}
        )
    return found
