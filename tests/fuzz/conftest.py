# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fuzz targets of the release eval (spec 017). This conftest registers the ``ci``, ``nightly`` and ``round``
hypothesis profiles and loads the one ``HYPOTHESIS_PROFILE`` names, ``ci`` by default. Each target counts its
cells' budgets with the session's ``fuzz_budget`` (FR-028). With ``BENCHHAND_EVAL_INSTALLED=1`` the installed-build
guard clears ``PYTHONPATH`` and ``VIRTUAL_ENV`` and fails the session when a ``benchhand*`` module loads from
outside the candidate environment's ``site-packages`` (FR-002, research R3). The fields O6 drops are read once at
start-up (research R6)."""

from __future__ import annotations

import os

import pytest
from hypothesis import settings
from release_eval.budget import BudgetCounter, load_profile, register_profiles
from release_eval.guard import installed_run_failure
from release_eval.oracles import volatile_fields

register_profiles(settings)
load_profile(settings, os.environ)

VOLATILE_FIELDS = volatile_fields()


def pytest_configure(config: pytest.Config) -> None:
    failure = installed_run_failure(os.environ)
    if failure is not None:
        raise pytest.UsageError(failure)


@pytest.fixture(scope="session")
def fuzz_budget() -> BudgetCounter:
    """The budget counter of this run: one independent cell per tool, path parameter or matrix cell."""
    return BudgetCounter()


@pytest.fixture(scope="session")
def o6_volatile_fields() -> dict[str, frozenset[str]]:
    """The result locations O6 drops per tool, as JSON pointers, read once at start-up: a pointer missing from
    the published schemas fails the session (research R6)."""
    return VOLATILE_FIELDS
