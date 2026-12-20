# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one exit code of an envelope (spec 009, FR-005, FR-006, FR-045; research R4).

A command derives its exit code from the envelope it prints, so the status, the verdict and the code can't
disagree. The envelope has no exit-code field: the status and the verdict carry the code through this table.

| Envelope                                                  | Exit |
| --------------------------------------------------------- | ---- |
| ``ok`` without a verdict, or with verdict ``pass``        | 0    |
| ``pending``                                               | 0    |
| ``ok`` with verdict ``fail``, ``unknown`` or ``not_assessed`` | 1 |
| ``refused``                                               | 1    |
| ``error``                                                 | 1    |
| ``error`` whose first finding's code is under ``infra.``  | 2    |

``not_assessed`` on an ``ok`` envelope exits 1: nothing was checked, so it never passes (lead ruling, bhn-je3).

A provider's subcommand (``benchhand <provider> <command>``, spec 010, FR-054) prints its envelope through the same
printer and exits by this table: a start failure, a timeout and a protocol error are ``error`` envelopes with an
``infra.`` finding first, exit 2; a failing result, and an UNKNOWN one that is no infrastructure failure, exit 1. It
has no list of codes of its own.

Two exits are not envelopes: a usage error exits 2 before any call (Click), and an edge failure outside the
chain, such as an unreadable ``registry.json``, exits 2 in ``main()``. The CLI keeps no list of finding codes:
the producer of an infrastructure failure puts an ``infra.`` finding first (FR-006).

``record migrate`` and ``require_project`` print plain text, not an envelope, and exit 1 on a refusal (the
feature is off, or the folder is not a project) or a failed migration; ``require_project`` under ``--json`` prints
the one ``refused`` envelope, whose exit is the table's 1. That 1 is the table's 1: a refusal or a
failure, never a pass, never a usage error or an infrastructure failure. They need no row of their own."""

from __future__ import annotations

from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict

INFRA_PREFIX = "infra."
"""The code class of an infrastructure failure; the finding contract's code pattern allows it."""

_PASSING = frozenset({None, Verdict.pass_})


def exit_code(envelope: Envelope) -> int:
    """The exit code of ``envelope``: 0, 1 or 2, as the table in this module's docstring gives."""
    if envelope.status is EnvelopeStatus.error:
        first = envelope.findings[0] if envelope.findings else None
        return 2 if first is not None and first.code.startswith(INFRA_PREFIX) else 1
    if envelope.status is EnvelopeStatus.refused:
        return 1
    if envelope.status is EnvelopeStatus.ok and envelope.verdict not in _PASSING:
        return 1
    return 0
