# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Spec 004's limits (research R21; ADR-0024): the entries it declares for spec 009's limit registry, and the fixed
values that aren't entries: the result cap (FR-055) and the job handle's wire budget (FR-058).

Each entry is a field of the `jobs` table (`JobSettings`) in `benchhand.toml`. Its default and minimum come from
the generated field in `jobs/job`, and its ceiling is derived (ADR-0024, decision 7): 16 times the default. Each
layer overrides the ones below it within that range (ADR-0026). A start's argument size is the chain's bound (spec
011 FR-069), so the service has no argument limit of its own.

`JOB_HANDLE_MAX_BYTES` is the reserved budget of one `JobHandle` of `contracts/jobs/job.tsp` in RFC 8785 JSON: the
bytes spec 011's cut reserves for it inside spec 008's result bound. The largest handle the contract's field bounds
allow fits inside it, so it is not a tunable limit and has no entry in spec 009's limit registry (ADR-0024). A
wider field bound that pushes the largest handle past it needs a smaller bound elsewhere in the contract; a larger
reserved budget is the lead's call, because spec 011's fallback budget includes it.
"""

from __future__ import annotations

from typing import Final

from benchhand_contracts.models.config.limits_schema import LimitUnit
from benchhand_contracts.models.jobs.job_schema import JobSettings

from benchhand_core.config.limits import LimitEntry

OWNER = "004"

LIMITS: tuple[LimitEntry, ...] = (
    LimitEntry("jobs.journal_retention_days", OWNER, JobSettings, LimitUnit.days),
    LimitEntry("jobs.journal_max_rows", OWNER, JobSettings, LimitUnit.entries),
    LimitEntry("jobs.max_running_jobs", OWNER, JobSettings, LimitUnit.entries),
    LimitEntry("jobs.log_max_bytes", OWNER, JobSettings, LimitUnit.bytes),
    LimitEntry("jobs.writer_wait_ms", OWNER, JobSettings, LimitUnit.milliseconds),
    LimitEntry("jobs.writer_hold_ms", OWNER, JobSettings, LimitUnit.milliseconds),
)
"""Research R21's entries that stay settings, in its order. The registry loads them; this module registers
nothing."""

DEFAULT_LOG_MAX_BYTES: Final = JobSettings().log_max_bytes
"""The most bytes of a job's log (FR-055) until a caller passes `jobs.log_max_bytes` to the service: the
contract's default, 16 MiB."""

DEFAULT_MAX_RUNNING_JOBS: Final = JobSettings().max_running_jobs
"""The most jobs one service runs at once (FR-055) until a caller passes `jobs.max_running_jobs` to the service:
the contract's default, 8."""

RESULT_MAX_BYTES: Final = 8 * 1024 * 1024
"""8 MiB, the most bytes of a job's result file (FR-055; ADR-0026, cut 8). It is a fixed cap, not a setting: the
retired key `jobs.result_max_bytes` used to set it."""

JOB_HANDLE_MAX_BYTES: Final = 11_264
"""11 KiB, spec 011's estimate. tests/test_contracts_job_handle_bounds.py builds the largest handle the contract
accepts and checks that its RFC 8785 form fits."""
