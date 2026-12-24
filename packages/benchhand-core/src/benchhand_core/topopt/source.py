# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The design space of a topology run: a built part's STEP and features document, taken from its build (design-v8.7
§6 Topology optimisation, Input; C-42; M3.21).

A run names its source by its build: the build job, the commit of the saved version it built, and the part, a
:class:`~benchhand_core.topopt.request.BuildSource`. :func:`stage_source` holds that build to the evidence
``jobs.result`` credits a build from (:mod:`~benchhand_core.kernel.build_evidence`): the job directory holds the
receipt of that job, project and commit, its checks and each output it lists. It copies the part's STEP and features
document into the run's own folder, each held to its receipt row, and reads the features document: it must be a
``store/features`` document holding the part's entry alone. ``solver/mesh`` is sent those copies, so the record's
version commit, part and digests name the bytes that were meshed. A build that doesn't hold is
``build.evidence_missing``, and a features document that isn't the part's is ``topopt.source_invalid``: both stop
the run before ``solver/mesh``."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding, violations

from benchhand_core.kernel.build_evidence import BuiltPart, copy_built_part
from benchhand_core.topopt.errors import Stopped
from benchhand_core.topopt.request import BuildSource

__all__ = ["MAX_FEATURES_BYTES", "MAX_STEP_BYTES", "StagedSource", "stage_source"]

MAX_STEP_BYTES = 256 * 1024**2
"""The most bytes of a STEP copied: ``solver-calculix``'s own cap on the STEP it meshes."""
MAX_FEATURES_BYTES = 16 * 1024**2
"""The most bytes of a features document copied: ``solver-calculix``'s own cap on the one it reads."""
_FEATURES = "https://benchhand.dev/contracts/store/features.schema.json"


@dataclass(frozen=True)
class StagedSource:
    """The core's copies of a built part's STEP and features document, and the build they were held to."""

    source: BuildSource
    built: BuiltPart


def stage_source(root: Path, source: BuildSource, folder: Path) -> StagedSource:
    """The STEP and features document of ``source``, from its build below the project folder ``root``, copied into
    the new folder ``folder``. Raises :class:`~benchhand_core.topopt.errors.Stopped` when the build doesn't hold or
    the features document isn't the part's alone."""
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
    return StagedSource(source, built)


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
