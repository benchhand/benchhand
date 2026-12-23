# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The conformance cases. Each starts fresh provider processes and fails on the first breach.

The cases live in four groups, which this module joins in the order they run: ``cases_examples``,
``cases_framing``, ``cases_startup`` and ``cases_calls``. ``kit`` holds the :class:`Kit` every case gets.

Every session ends gracefully (``Session.finish``): shutdown, exit, every frame judged up to the end of
output, and the provider's writes checked against the requests it answered.
"""

from __future__ import annotations

from . import cases_calls, cases_examples, cases_framing, cases_startup
from .cases_examples import HOST_SENT, expect_refusal, hook_definitions, live, refusals, schema_fragment
from .kit import (
    ALL_FEATURES,
    DEFAULT_MIN_VERSION,
    PROPOSED_LIMIT,
    REFUSALS,
    SMALLEST_LIMIT,
    UNTESTABLE_INPUT,
    Case,
    Kit,
)

CASES: list[Case] = [
    *cases_examples.CASES,
    *cases_framing.CASES,
    *cases_startup.CASES,
    *cases_calls.CASES,
]

__all__ = [
    "ALL_FEATURES",
    "CASES",
    "DEFAULT_MIN_VERSION",
    "HOST_SENT",
    "PROPOSED_LIMIT",
    "REFUSALS",
    "SMALLEST_LIMIT",
    "UNTESTABLE_INPUT",
    "Case",
    "Kit",
    "expect_refusal",
    "hook_definitions",
    "live",
    "refusals",
    "schema_fragment",
]
