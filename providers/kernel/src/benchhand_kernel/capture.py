# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's output in the build job's log (spec 016, FR-013, FR-066; bead bhn-i7m).

A worker drains what a part model prints, on descriptors 1 and 2, into a pipe of its own, so none of it reaches the
protocol stream, and it keeps at most 64 KiB of it per part with each line cut at 4 KiB
(``benchhand_kernel.worker``). This module is the provider's half: it sends each kept line as one ``$/log`` line
under the part's number, and each OCCT message that ``benchhand_kernel.quiet`` collected during the part as one
``$/log`` line at its own level (FR-012).

``Forwarder.outcome`` takes the lock for the whole of a part, so two parts that finish together never interleave
their lines: each part's lines are one run, headed by the part number in ``[PN] ...`` and carried in ``data.pn``.
``data.source`` says where a line came from: ``model`` for what the model printed, ``occt`` for an OCCT message."""

from __future__ import annotations

import threading
from typing import Any

from benchhand_kernel.pool import PartOutcome

MAX_LOG_CHARS = 4000
"""A ``$/log`` message holds at most 4,000 characters."""


class Forwarder:
    """Sends parts' output and OCCT messages to ``ctx.log``. ``ctx`` is the request's context."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx
        self._lock = threading.Lock()

    def _send(self, level: str, pn: str, text: str, source: str) -> None:
        self._ctx.log(level, f"[{pn}] {text}"[:MAX_LOG_CHARS], {"pn": pn, "source": source})

    def outcome(self, outcome: PartOutcome) -> None:
        """Forward one finished part's OCCT messages and then its printed lines, in one run."""
        value = outcome.value if isinstance(outcome.value, dict) else {}
        with self._lock:
            for row in value.get("logs", []):
                self._send(row["level"], outcome.pn, row["message"], "occt")
            for line in outcome.output.splitlines():
                if line.strip():
                    self._send("info", outcome.pn, line, "model")
