# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The digests the MCP surface served to a session whole (spec 008, FR-039, FR-049; design-v8.7 §5 Release, step 2;
O11; bead ``bhn-06otg``).

Some results bind a later write by a digest they name: ``release.prepare``'s ``view_sha256`` is the digest
``release.approve`` takes, and ``record.read``'s ``decision_sha256`` is the one ``record.approve_decision`` takes,
credited only once the decision's whole text went with it (bead bhn-dkzc5). Over the result bound such a result comes in parts, and the digest is in the first one, so
a caller could pass it on before it read the rest, or after a part that held a stand-in (``envelope.part_unshowable``)
in place of an item. ``Delivered`` keeps, for each project and session, the digests of the results the chain sent
completely and without loss: sent whole, or as a last part retrieved after every earlier one, none of them lossy. The
tool that takes the digest asks it before it writes. It notes what the server sent, not what anyone read.

``BINDING_FIELDS`` names, by tool, the payload field that holds the digest. The store of the server process owns one
``Delivered`` (``ResultStore.delivered``), and a session's digests go when the session ends. Each project and session
keeps its ``DIGESTS_MAX`` most recent, so the memory stays bounded however long a session runs.

A digest also notes when the saved result it came from records that a refit dropped findings (``mark_dropped``): the
tool that takes the digest can then tell that case from one where the ledger holds no note, which says nothing of what
was sent."""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

from benchhand_core.middleware.step import CallContext

BINDING_FIELDS: Mapping[str, str] = MappingProxyType(
    {"release.prepare": "view_sha256", "record.read": "decision_sha256"}
)
"""The payload field whose digest a later call takes, by the tool whose result names it."""

DIGESTS_MAX = 64
"""The most digests one project and session keeps; the oldest goes first."""


class Delivered:
    """The digests served whole, by project and session. Every call is safe from any thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._served: dict[tuple[Path | None, str], OrderedDict[tuple[str, str], bool]] = {}

    def mark(self, context: CallContext, tool: str, digest: str) -> None:
        """Note that the call's project and session were served ``tool``'s result naming ``digest``, whole."""
        self._note(context, tool, digest, whole=True)

    def mark_dropped(self, context: CallContext, tool: str, digest: str) -> None:
        """Note that the saved result naming ``digest`` records a refit that dropped findings, so the call's project
        and session weren't served it whole. A digest already served whole stays so."""
        self._note(context, tool, digest, whole=False)

    def _note(self, context: CallContext, tool: str, digest: str, *, whole: bool) -> None:
        with self._lock:
            served = self._served.setdefault((context.project_root, context.session_id), OrderedDict())
            served[tool, digest] = whole or served.get((tool, digest), False)
            served.move_to_end((tool, digest))
            while len(served) > DIGESTS_MAX:
                served.popitem(last=False)

    def served(self, context: CallContext, tool: str, digest: str) -> bool:
        """Whether the call's project and session were served ``tool``'s result naming ``digest``, whole."""
        with self._lock:
            return self._served.get((context.project_root, context.session_id), {}).get((tool, digest), False)

    def dropped(self, context: CallContext, tool: str, digest: str) -> bool:
        """Whether the saved result naming ``digest`` was recorded as one a refit dropped findings from, and the
        call's project and session weren't served it whole since."""
        with self._lock:
            held = self._served.get((context.project_root, context.session_id), {})
            return (tool, digest) in held and not held[tool, digest]

    def end_session(self, session_id: str) -> None:
        """Forget what the session was served, in every project."""
        with self._lock:
            for key in [key for key in self._served if key[1] == session_id]:
                del self._served[key]
