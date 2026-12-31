# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The core checks a build judges from evidence it already holds: ``readback``, ``mass_target`` and
``features_present`` (design-v8.7 §2 Expected set, §9 Binding; §14 M3.2, M3.6).

- ``readback`` of a made part is judged from the part's build record (:func:`~benchhand_core.checks.readback.readback_result`);
- ``mass_target`` from the same record's measured volume, the part's density and the flow's
  ``[args.mass_target] tolerance_pct`` (:func:`~benchhand_core.checks.mass.mass_target`);
- ``features_present`` from each part's ``features.json`` as the build verified it
  (:func:`~benchhand_core.checks.features.features_result`).

A record counts only as this build's own: its bytes parse under ``record/part-build``, name the part, and list the
one STEP the build verified for it, by sha256, so a record of another build's STEP is no evidence here. Its GLB
agreement credits ``readback`` only while it lists the one GLB the build verified (:func:`glb_unbound`). A part reused
from the part cache is judged from its entry's record, which the build bound the same way. Each result is kept with
the parts it was judged from, so the build can withdraw it when one of them isn't the verified one at the final
measurement (:class:`Judged`). Nothing here reads a file or asks a provider."""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import Final

from benchhand_contracts import Finding
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.interfaces_schema import ProjectInterface
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord
from benchhand_contracts.models.store.features_schema import FeaturesDocument, PartFeatures
from pydantic import ValidationError

from benchhand_core.checks import features, mass, readback
from benchhand_core.checks.expected import ExpectedSet, made_parts
from benchhand_core.kernel.keys import primary_glb_path, primary_step_path
from benchhand_core.kernel.staging import KernelStagingError, parsed_part_record
from benchhand_core.providers.artifacts import VerifiedArtifact

__all__ = [
    "Evidence",
    "Judged",
    "bound_record",
    "feature_documents",
    "glb_unbound",
    "judge_features",
    "judge_parts",
    "mass_tolerance",
]

_MM3_PER_CM3: Final = 1000
"""A volume in mm³ times a density in g/cm³ is a mass in g once divided by 1,000 (1 cm³ is 1,000 mm³)."""


@dataclass(frozen=True)
class Judged:
    """A result and the parts it was judged from: the build credits it only while each of them is still the verified
    part at the final measurement."""

    result: CheckResult
    parts: frozenset[str]


@dataclass(frozen=True)
class Evidence:
    """What the checks are judged from: the record's ``parts``, ``assembly``, ``interfaces`` and ``flow``, the part
    numbers whose rows ``done`` built or reused, each part's verified build ``records`` and the sha256 of its
    verified ``steps`` and ``glbs``, each part's ``densities`` in g/cm³ and its ``features`` document. ``interfaces`` is None when
    the record's interfaces file is refused, with the refusal's ``refused`` findings."""

    parts: Mapping[str, PartFile]
    assembly: AssemblyFile | None
    interfaces: Mapping[str, ProjectInterface] | None
    flow: FlowFile | None
    done: Collection[str]
    records: Mapping[str, bytes]
    steps: Mapping[str, str]
    glbs: Mapping[str, str]
    densities: Mapping[str, float]
    features: Mapping[str, VerifiedArtifact | None]
    refused: Sequence[Finding] = ()


def bound_record(pn: str, raw: bytes | None, step_sha256: str | None) -> PartBuildRecord | str:
    """The build record of ``pn`` from its verified bytes ``raw`` when it is this build's own: the record of the part
    that lists exactly one STEP, with the sha256 of the STEP the build verified. Else why it isn't."""
    if raw is None:
        return "the build holds no record of it"
    try:
        record = parsed_part_record(pn, raw)
    except KernelStagingError as refused:
        return refused.message
    if record.pn != pn:
        return f"it names the part {record.pn}"
    path = primary_step_path(pn)
    listed = [each for each in record.outputs if each.path == path]
    if len(listed) != 1 or step_sha256 is None or listed[0].sha256 != step_sha256:
        return f"it doesn't list the one STEP this build verified at {path}"
    return record


def glb_unbound(pn: str, record: PartBuildRecord, glb_sha256: str | None) -> str | None:
    """Why the GLB ``record`` lists isn't the one the build verified for ``pn``, by sha256, else None: its read-back
    agreement is of that GLB, so it credits only the verified one."""
    path = primary_glb_path(pn)
    listed = [each for each in record.outputs if each.path == path]
    if len(listed) != 1 or glb_sha256 is None or listed[0].sha256 != glb_sha256:
        return f"it doesn't list the one GLB this build verified at {path}"
    return None


def mass_tolerance(flow: FlowFile | None) -> float | int | None:
    """The flow's ``[args.mass_target] tolerance_pct`` as it gives it, an integer kept whole so the exact comparison
    sees its very value, None when it gives no number (a bool isn't one)."""
    table = (flow.args or {}).get("mass_target") if flow is not None else None
    value = table.get("tolerance_pct") if table is not None else None
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def _mass_g(record: PartBuildRecord | str, density: float | None) -> Fraction | None:
    """The nominal solid mass in g, exactly: the record's volume times the part's density, None when either is missing
    or isn't a finite number."""
    if isinstance(record, str) or density is None:
        return None
    volume = record.metrics.volume_mm3
    if not (math.isfinite(volume) and math.isfinite(density)):
        return None
    return Fraction(volume) * Fraction(density) / _MM3_PER_CM3


def judge_parts(evidence: Evidence, expected: ExpectedSet) -> list[Judged]:
    """The ``readback`` and ``mass_target`` results of each made part whose row is built or reused, for each pair the
    build dispatches. A part that didn't build has no result, so its pair reads ``check.not_run``."""
    dispatched = {pair.key for pair in expected.to_dispatch}
    tolerance = mass_tolerance(evidence.flow)
    found: list[Judged] = []
    for pn, part in made_parts(evidence.parts):
        if pn not in evidence.done:
            continue
        record = bound_record(pn, evidence.records.get(pn), evidence.steps.get(pn))
        if (readback.CHECK, pn) in dispatched:
            glb = None if isinstance(record, str) else glb_unbound(pn, record, evidence.glbs.get(pn))
            found.append(Judged(readback.readback_result(pn, record, glb), frozenset({pn})))
        if (mass.MASS_TARGET, pn) in dispatched:
            measured = _mass_g(record, evidence.densities.get(pn))
            found.append(Judged(mass.mass_target(pn, part, measured, tolerance), frozenset({pn})))
    return found


def feature_documents(
    pns: Collection[str], artifacts: Mapping[str, VerifiedArtifact | None]
) -> dict[str, PartFeatures | str]:
    """The features of each of ``pns`` from the document the build verified for it, or why it has none that can be
    read: no document, one the contract refuses, or one with no entry for the part."""
    found: dict[str, PartFeatures | str] = {}
    for pn in pns:
        artifact = artifacts.get(pn)
        if artifact is None:
            found[pn] = "the build holds no features.json of it"
            continue
        try:
            document = FeaturesDocument.model_validate_json(artifact.data, strict=True)
        except ValidationError:
            found[pn] = "its features.json breaks its contract"
            continue
        found[pn] = document.parts.get(pn) or "its features.json has no entry for it"
    return found


STEP_PART = "it is a STEP part, and only a model's drawing_features emits features"
"""Why a part with no ``model`` has no features to look up: its document is empty because nothing can emit one, not
because the part lacks the feature (design-v8.7 §2 Features)."""


def judge_features(evidence: Evidence, expected: ExpectedSet) -> list[Judged]:
    """The one ``features_present`` result, when the build dispatches the pair: each feature an interface end names,
    looked up in the document of the part its end resolves to. A STEP part's features can't be looked up
    (``STEP_PART``), so a feature it is named for is unread, never missing. A refused interfaces file gives
    ``unknown`` with its findings."""
    if (features.CHECK, "project") not in {pair.key for pair in expected.to_dispatch}:
        return []
    if evidence.interfaces is None:
        return [Judged(features.interfaces_refused(evidence.refused), frozenset())]
    named = features.named_features(evidence.interfaces, evidence.assembly, evidence.parts)
    pns = {each.pn for each in named if each.pn is not None}
    documents = feature_documents(pns, evidence.features)
    documents |= {pn: STEP_PART for pn in pns if pn in evidence.parts and evidence.parts[pn].model is None}
    return [Judged(features.features_result(named, documents), frozenset(pns))]
