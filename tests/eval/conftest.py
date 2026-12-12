# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The simple cases and journeys of the release eval (spec 017). With ``BENCHHAND_EVAL_INSTALLED=1`` the
installed-build guard clears ``PYTHONPATH`` and ``VIRTUAL_ENV`` and fails the session when a ``benchhand*`` module
loads from outside the candidate environment's ``site-packages`` (FR-002, research R3). Unset, the guard is off,
for the PR shards that test the checkout. The fields O6 drops are read once at start-up (research R6)."""

from __future__ import annotations

import os

import pytest
from release_eval.guard import installed_run_failure
from release_eval.oracles import volatile_fields

VOLATILE_FIELDS = volatile_fields()


def pytest_configure(config: pytest.Config) -> None:
    failure = installed_run_failure(os.environ)
    if failure is not None:
        raise pytest.UsageError(failure)


@pytest.fixture(scope="session")
def o6_volatile_fields() -> dict[str, frozenset[str]]:
    """The result locations O6 drops per tool, as JSON pointers, read once at start-up: a pointer missing from
    the published schemas fails the session (research R6)."""
    return VOLATILE_FIELDS
