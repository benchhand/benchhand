# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A count of the steps of the JSON depth scan, which the middleware's argument parser and the CEL host's
manifest read share, so a test can show the scan does one step for each character it acts on and not more."""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Iterator

import benchhand_core.middleware.parse as parse_module
import pytest


@dataclasses.dataclass
class ScanSteps:
    """The steps the depth scan took: each is one character of ``"``, ``\\``, ``[``, ``]``, ``{`` or ``}``."""

    taken: int = 0


def count_scan_steps(monkeypatch: pytest.MonkeyPatch) -> ScanSteps:
    """Count the steps of every depth scan from here on. The counted pattern gives the scan the same matches."""
    counted = ScanSteps()
    significant = parse_module._SIGNIFICANT  # noqa: SLF001 - the scan's own pattern, wrapped to count its steps

    class Counting:
        @staticmethod
        def finditer(text: str) -> Iterator[re.Match[str]]:
            for match in significant.finditer(text):
                counted.taken += 1
                yield match

    monkeypatch.setattr(parse_module, "_SIGNIFICANT", Counting)
    return counted
