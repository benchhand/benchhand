# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of jobs: the job service.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "jobs.journal_busy": "the job journal is busy, and the call can be made again",
    "jobs.journal_reset": "the jobs in a reset state database were lost to the job journal, or couldn't be checked",
    "jobs.unknown_job": "no job of that id is known",
}
