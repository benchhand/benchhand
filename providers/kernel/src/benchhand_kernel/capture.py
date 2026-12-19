# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's output in the build job's log (spec 016, FR-013, FR-066; bead bhn-i7m).

A worker drains what a part model prints, on descriptors 1 and 2, into a pipe of its own, so none of it reaches the
protocol stream, and it keeps at most 64 KiB of it per part with each line cut at 4 KiB
(``benchhand_kernel.worker``). This module is the provider's half: it sends each kept line as one ``$/log`` line
under the part's number, and each OCCT message that ``benchhand_kernel.quiet`` collected during the part as one
``$/log`` line at its own level (FR-012).

The same bounds hold for what is sent, counted in the UTF-8 of each message as it goes out, ``[PN] `` included:
a message is cut on a character boundary at 4 KiB and at 4,000 characters, and a part's printed lines stop at
64 KiB of messages in all; the lines past that are dropped. OCCT messages are bounded by
``benchhand_kernel.quiet`` and don't count against a part's 64 KiB.

``Forwarder.outcome`` takes the lock for the whole of a part, so two parts that finish together never interleave
their lines: each part's lines are one run, headed by the part number in ``[PN] ...`` and carried in ``data.pn``.
``data.source`` says where a line came from: ``model`` for what the model printed, ``occt`` for an OCCT message."""

from __future__ import annotations

import threading
from typing import Any

from benchhand_kernel.pool import PartOutcome
from benchhand_kernel.worker import KEEP_BYTES, LINE_BYTES, fit

MAX_LOG_CHARS = 4000
"""A ``$/log`` message holds at most 4,000 characters."""


class Forwarder:
    """Sends parts' output and OCCT messages to ``ctx.log``. ``ctx`` is the request's context."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx
        self._lock = threading.Lock()

    def _send(self, level: str, pn: str, message: str, source: str) -> None:
        self._ctx.log(level, message, {"pn": pn, "source": source})

    def outcome(self, outcome: PartOutcome) -> None:
        """Forward one finished part's OCCT messages and then its printed lines, in one run."""
        value = outcome.value if isinstance(outcome.value, dict) else {}
        pn = outcome.pn
        with self._lock:
            for row in value.get("logs", []):
                self._send(row["level"], pn, message(pn, row["message"])[0], "occt")
            budget = KEEP_BYTES
            for line in outcome.output.splitlines():
                if not line.strip():
                    continue
                text, size = message(pn, line)
                if size > budget:
                    break
                budget -= size
                self._send("info", pn, text, "model")


def message(pn: str, text: str) -> tuple[str, int]:
    """The ``$/log`` message of ``text`` under ``pn``, ``[PN] text``, cut to ``MAX_LOG_CHARS`` characters and
    ``LINE_BYTES`` bytes of UTF-8 on a character boundary, and its size in those bytes."""
    return fit(f"[{pn}] {text}"[:MAX_LOG_CHARS], LINE_BYTES)
