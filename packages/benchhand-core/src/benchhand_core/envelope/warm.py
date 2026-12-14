# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The warm report of a result (spec 008, FR-002, FR-003; research R7).

A result whose work ran in no provider is warm, with the reason "no provider ran". A result is cold when any
provider it used started cold, and its reason names the first cold provider and counts the others, so the reason
has a fixed maximum (analyze check C1). Until the fast edit loop (bead ``bhn-6t0``) says what warm means for a
resident kernel, a provider that spec 010's host started for the call counts as cold (mismatch M10)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from benchhand_contracts.models.envelope.envelope_schema import Envelope

if TYPE_CHECKING:  # not at run time: the providers package reaches the middleware, which imports this module
    from benchhand_core.providers.residency import ProviderUse


NO_PROVIDER_RAN = "no provider ran"
"""The ``warm_reason`` of a result whose work ran in no provider, which carries ``warm`` true (FR-003)."""


def _max_length(field: str) -> int:
    """The ``maxLength`` the envelope contract sets on ``field``, read from the generated model."""
    metadata = Envelope.model_fields[field].metadata
    return next(item.max_length for item in metadata if getattr(item, "max_length", None) is not None)


WARM_REASON_MAX_CHARS = _max_length("warm_reason")
"""The most characters of a ``warm_reason``: the envelope contract's bound, 200 (FR-003)."""

_ONE_COLD = "the {name} provider started cold"
_SEVERAL_COLD = "the {name} provider and {others} other{plural} started cold"
_CUT = "…"


@dataclass(frozen=True)
class WarmReport:
    """The envelope's ``warm`` and ``warm_reason``; the reason is None only on a warm result whose providers
    were all warm."""

    warm: bool
    reason: str | None


def warm_report(uses: Iterable[ProviderUse]) -> WarmReport:
    """The warm report of a call that used the providers ``uses``, the host's per-call report (spec 010, FR-066), in
    the order the call reported them. A provider whose process ``started`` for the call is cold."""
    given = list(uses)
    if not given:
        return WarmReport(warm=True, reason=NO_PROVIDER_RAN)
    cold = list(dict.fromkeys(use.name for use in given if use.started))
    if not cold:
        return WarmReport(warm=True, reason=None)
    return WarmReport(warm=False, reason=_cold_reason(cold[0], len(cold) - 1))


def _cold_reason(first: str, others: int) -> str:
    """The reason that names ``first`` and counts ``others``, with the name cut short so the reason fits
    ``WARM_REASON_MAX_CHARS``."""
    template = _ONE_COLD if others == 0 else _SEVERAL_COLD
    plural = "" if others == 1 else "s"
    reason = template.format(name=first, others=others, plural=plural)
    over = len(reason) - WARM_REASON_MAX_CHARS
    if over <= 0:
        return reason
    name = first[: max(len(first) - over - len(_CUT), 0)] + _CUT
    return template.format(name=name, others=others, plural=plural)
