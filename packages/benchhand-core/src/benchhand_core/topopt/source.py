# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The design space of a topology run: a built part's STEP and features document, taken from its build, with its
load cases and material from the saved version (design-v8.7 §6 Topology optimisation, Input; C-42; M3.21, M3.22).

A run names its source by its build: the build job, the commit of the saved version it built, and the part, a
:class:`~benchhand_core.topopt.request.BuildSource`. :func:`stage_source` holds that build to the evidence
``jobs.result`` credits a build from (:mod:`~benchhand_core.kernel.build_evidence`): the job directory holds the
receipt of that job, project and commit, its checks and each output it lists. It copies the part's STEP and features
document into the run's own folder, each held to its receipt row, and reads the features document: it must be a
``store/features`` document holding the part's entry alone.

The run names its load cases by id. Each is the part's ``[[load_case]]`` of that id in the ``part.toml`` the version
commit holds in git, and no id names every case of it. The material is the part's ``material`` entry of the
``materials.toml`` the version commit holds, its ``[<id>.mechanical]`` ``e_mpa`` and ``nu``. Neither comes from the
caller, so the record's version commit, part, digests, cases and material name what was meshed, loaded and run.

A build that doesn't hold is ``build.evidence_missing``. A features document that isn't the part's, a case id the
saved part doesn't hold or holds more than once, or a part with no case, is ``topopt.source_invalid``. A part whose
material states no ``e_mpa`` and ``nu`` the density run accepts is ``topopt.material_missing``. Each stops the run
before ``solver/mesh``."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.project.part_schema import LoadCase, PartFile
from benchhand_contracts.models.provider.protocol_schema import SolverElasticMaterial
from benchhand_contracts.schema_ids import contract_id
from pydantic import ValidationError

from benchhand_core.kernel.build_evidence import BuiltPart, copy_built_part
from benchhand_core.project.load import MATERIALS, MATERIALS_FILE, PART, judge, part_file
from benchhand_core.topopt.errors import Stopped
from benchhand_core.topopt.request import BuildSource

__all__ = ["MAX_CASES", "MAX_FEATURES_BYTES", "MAX_STEP_BYTES", "StagedSource", "stage_source"]

MAX_STEP_BYTES = 256 * 1024**2
"""The most bytes of a STEP copied: ``solver-calculix``'s own cap on the STEP it meshes."""
MAX_FEATURES_BYTES = 16 * 1024**2
"""The most bytes of a features document copied: ``solver-calculix``'s own cap on the one it reads."""
MAX_CASES = 16
"""The most load cases of one run: ``SolverDensityInput``'s bound."""
_FEATURES = contract_id("store/features.schema.json")


@dataclass(frozen=True)
class StagedSource:
    """The core's copies of a built part's STEP and features document, the build they were held to, and the load
    ``cases`` and ``material`` the version commit holds for the part."""

    source: BuildSource
    built: BuiltPart
    cases: tuple[LoadCase, ...]
    material: SolverElasticMaterial


def stage_source(root: Path, source: BuildSource, folder: Path, cases: Sequence[str]) -> StagedSource:
    """The STEP and features document of ``source``, from its build below the project folder ``root``, copied into
    the new folder ``folder``, with the saved part's load cases of the ids ``cases`` (every case when it is empty)
    and its material. Raises :class:`~benchhand_core.topopt.errors.Stopped` when the build doesn't hold, the features
    document isn't the part's alone, a case isn't the saved part's or the material has no elastic data."""
    folder.mkdir()
    built = copy_built_part(
        root,
        (source.job_id, source.version_commit),
        source.part,
        folder,
        (MAX_STEP_BYTES, MAX_FEATURES_BYTES),
    )
    if isinstance(built, Finding):
        raise Stopped(built)
    _check_features(built.features.path.read_bytes(), source.part)
    part = _saved_part(built.part_file, source)
    found = _saved_cases(part, source, cases)
    return StagedSource(source, built, found, _material(part, built.materials_file, source))


def _where(source: BuildSource, path: str) -> str:
    return f"{path} at the version commit {source.version_commit}"


def _saved_part(text: str, source: BuildSource) -> PartFile:
    loaded = judge(part_file(source.part), text, PART)
    if loaded.model is None:
        where = _where(source, part_file(source.part))
        raise Stopped.source_invalid(f"{where} doesn't load: {loaded.findings[0].message}")
    return loaded.model


def _saved_cases(part: PartFile, source: BuildSource, ids: Sequence[str]) -> tuple[LoadCase, ...]:
    """The part's ``[[load_case]]`` tables of ``ids``, in that order, or all of them when ``ids`` is empty. An id
    the part holds more than once names no one case (the save checks' ``part.load_case_duplicate``), so a run that
    takes it is refused, never given one of them."""
    where = _where(source, part_file(source.part))
    saved, repeated = _by_id(part.load_case or ())
    if not ids:
        if not saved:
            raise Stopped.source_invalid(f"{where} holds no [[load_case]] table, so nothing loads the part")
        ids = list(saved)
    if len(ids) > MAX_CASES:
        raise Stopped.source_invalid(f"a run takes at most {MAX_CASES} load cases, and {len(ids)} are asked")
    found: list[LoadCase] = []
    for identifier in ids:
        case = saved.get(identifier)
        if case is None:
            raise Stopped.source_invalid(
                f"the load case {identifier} isn't one of the [[load_case]] tables of {where}"
            )
        if identifier in repeated:
            raise Stopped.source_invalid(
                f"{where} holds more than one [[load_case]] table of the id {identifier}, so which one to run is "
                "unknown; give each case its own id, then save and build the part again"
            )
        found.append(case)
    return tuple(found)


def _by_id(cases: Sequence[LoadCase]) -> tuple[dict[str, LoadCase], set[str]]:
    """The first case of each id, in the order of ``cases``, and the ids ``cases`` holds more than once."""
    first: dict[str, LoadCase] = {}
    repeated: set[str] = set()
    for each in cases:
        if each.id in first:
            repeated.add(each.id)
        first.setdefault(each.id, each)
    return first, repeated


def _material(part: PartFile, text: str | None, source: BuildSource) -> SolverElasticMaterial:
    """The elastic data of the part's material in the version commit's ``materials.toml`` ``text``."""
    where = _where(source, MATERIALS_FILE)
    name = part.material
    if name is None or text is None:
        raise Stopped.material_missing(f"{source.part} names no material that {where} holds")
    loaded = judge(MATERIALS_FILE, text, MATERIALS)
    if loaded.model is None:
        raise Stopped.material_missing(f"{where} doesn't load: {loaded.findings[0].message}")
    entry = loaded.model.root.get(name)
    mechanical = None if entry is None else entry.mechanical
    if mechanical is None or mechanical.e_mpa is None or mechanical.nu is None:
        raise Stopped.material_missing(
            f"the material {name} of {source.part} states no e_mpa and nu under [{name}.mechanical] in {where}"
        )
    try:
        return SolverElasticMaterial.model_validate({"eMpa": mechanical.e_mpa, "nu": mechanical.nu})
    except ValidationError as error:
        raise Stopped.material_missing(f"the material {name} of {source.part} can't run: {error}") from None


def _check_features(data: bytes, part: str) -> None:
    try:
        document = json.loads(data)
    except (ValueError, RecursionError) as error:
        raise Stopped.source_invalid(f"the features document of {part} isn't JSON: {error}") from error
    found = violations(_FEATURES, document)
    if found:
        raise Stopped.source_invalid(
            f"the features document of {part} breaks FeaturesDocument at {found[0].pointer or '/'}: "
            f"{found[0].message}"
        )
    parts = sorted(document["parts"])
    if parts != [part]:
        raise Stopped.source_invalid(
            f"the features document of {part}'s build holds the parts {parts}, not {part} alone"
        )
