# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's OCCT messages in the build job's log (spec 016, FR-012; bead bhn-bjed).

``benchhand_kernel.quiet`` collects each OCCT message a part's worker sees, and ``benchhand_kernel.part`` returns
them with the part's result. ``Forwarder.outcome`` sends each as one ``$/log`` line at its own level, as the part
finishes, headed by the part number in ``[PN] ...`` and carried in ``data.pn``; ``data.source`` says it came from
OCCT. It takes a lock for the whole of a part, so two parts that finish together never interleave their lines."""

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
        """Forward one finished part's OCCT messages, in one run."""
        value = outcome.value if isinstance(outcome.value, dict) else {}
        with self._lock:
            for row in value.get("logs", []):
                self._send(row["level"], outcome.pn, row["message"], "occt")
