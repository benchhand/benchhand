# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``evidence.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.config import in_force
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.middleware.step import CallState, Envelope
from benchhand_core.tools.evidence_job import JobThresholds
from benchhand_core.tools.evidence_tools import evidence_assess_body, evidence_digest_body
from benchhand_core.tools.wiring.shared import built_factory


def _evidence_assess(inputs: RunInputs) -> ToolBody:
    """Spec 007's ``evidence.assess`` body, over the latest sealed version or the one the call names. A version over
    the job thresholds the run resolved runs as a job of the run's job service."""

    def body(call: CallState) -> Envelope:
        thresholds = JobThresholds.of(in_force.resolved(inputs.limits))  # the project's, as bound
        return evidence_assess_body(jobs=inputs.jobs, thresholds=thresholds)(call)

    return built_factory(lambda: body)(inputs)


_evidence_digest = built_factory(evidence_digest_body)
"""Spec 007's ``evidence.digest`` body, over the same version choice."""

BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "evidence.assess": _evidence_assess,
        "evidence.digest": _evidence_digest,
    }
)
