# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The decision digests a server's ``record.read`` has returned (bead bhn-dkzc5).

``record.approve_decision`` records the user's approval of the decision whose digest it names, and its contract says
that digest is the one ``record.read`` returned, after the user read the decision. A write's own reply carries the
same digest, so an agent could write a decision and approve it in one script, with no read and no user in between,
as the owner's rc.11 walkthrough saw. A server keeps the digests its ``record.read`` returned, and the approval of
any other digest is refused (``decision.unread``) with a next action that reads the decision. Nothing is stored: a
restarted server asks again. The approval still records the user's attestation and isn't a security control
(ADR-0026, decision 1); this catches the step an agent left out."""

from __future__ import annotations

from collections import OrderedDict

__all__ = ["ServedDigests"]

_KEEP = 256
"""The digests kept; the oldest go first, so the memory of a long session is bounded."""


class ServedDigests:
    """The newest ``_KEEP`` decision digests ``record.read`` returned in this run."""

    def __init__(self) -> None:
        self._digests: OrderedDict[str, None] = OrderedDict()

    def serve(self, digest: str) -> None:
        """Remember that ``record.read`` returned ``digest``."""
        self._digests[digest] = None
        self._digests.move_to_end(digest)
        while len(self._digests) > _KEEP:
            self._digests.popitem(last=False)

    def served(self, digest: str) -> bool:
        """Whether ``record.read`` returned ``digest`` in this run."""
        return digest in self._digests
