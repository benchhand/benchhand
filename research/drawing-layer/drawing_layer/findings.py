# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A finding of the sheet checks: a stable code and a message that names the annotation."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Finding:
    code: str
    message: str


class DrawingRefused(Exception):
    """The sheet failed a fatal check; nothing is written."""

    def __init__(self, findings: list[Finding]) -> None:
        self.findings = findings
        super().__init__("; ".join(f"{f.code}: {f.message}" for f in findings))
