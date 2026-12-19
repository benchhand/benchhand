# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The SDK's warnings, carried into a part's result (spec 016, FR-046, FR-047).

An edit that goes on after a problem, such as a cosmetic fillet the kernel refused, logs a warning on a logger under
``benchhand_sdk``. :func:`carry_warnings` runs a part's build and adds every such warning, in order, to the result's
``warnings`` list, for diagnosis only: a warning never decides whether the part is accepted.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

__all__ = ["carry_warnings", "collect_warnings"]

LOGGER = "benchhand_sdk"
"""The logger whose records are collected: the SDK's own, which every SDK module's logger is under."""


class _Collector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


@contextmanager
def collect_warnings() -> Iterator[list[str]]:
    """The messages of every warning the SDK logs inside the block, in order. The list fills as they are logged."""
    collector = _Collector()
    logger = logging.getLogger(LOGGER)
    logger.addHandler(collector)
    try:
        yield collector.messages
    finally:
        logger.removeHandler(collector)


def carry_warnings(build: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """``build()``'s result, with a ``warnings`` list of the SDK's warnings logged while it ran. A result with none
    has no ``warnings`` key."""
    with collect_warnings() as messages:
        result = build()
    if messages:
        result = {**result, "warnings": [*result.get("warnings", []), *messages]}
    return result
