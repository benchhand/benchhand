# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``jobs.*`` tools' body factories, over the run's job service (design-v8.7 §14 M3.7; bead bhn-ni4ib.8)."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from benchhand_core.jobs import JobKinds
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.tools.jobs_tools import (
    jobs_cancel_body,
    jobs_result_body,
    jobs_start_body,
    jobs_status_body,
)
from benchhand_core.tools.wiring.shared import built_factory

JOB_KINDS: Final = JobKinds()
"""The kinds ``jobs.start`` runs: none in this release (spec 004 FR-048). A test reads it to learn which kinds the
shipped server starts; ``jobs.start`` is off by default, and with its flag on it refuses every kind with
``jobs.unknown_kind``."""


def _jobs_status(inputs: RunInputs) -> ToolBody:
    return built_factory(lambda: jobs_status_body(jobs=inputs.jobs))(inputs)


def _jobs_result(inputs: RunInputs) -> ToolBody:
    return built_factory(lambda: jobs_result_body(jobs=inputs.jobs))(inputs)


def _jobs_cancel(inputs: RunInputs) -> ToolBody:
    return built_factory(lambda: jobs_cancel_body(jobs=inputs.jobs))(inputs)


def _jobs_start(inputs: RunInputs) -> ToolBody:
    """``jobs.start`` over the kinds the host registers, :data:`JOB_KINDS`: none in this release."""
    return built_factory(lambda: jobs_start_body(jobs=inputs.jobs, kinds=JOB_KINDS))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "jobs.cancel": _jobs_cancel,
        "jobs.result": _jobs_result,
        "jobs.start": _jobs_start,
        "jobs.status": _jobs_status,
    }
)
