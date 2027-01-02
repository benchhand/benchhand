# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The warm report of a result (spec 008, FR-002, FR-003; research R7).

A result whose work ran in no provider is warm, with the reason "no provider ran". A result is cold when any
provider it used started cold, and its reason names the first cold provider and counts the others, so the reason
has a fixed maximum (analyze check C1). A provider use is cold when its process ``started`` for the call, or when its
request's result said, in the hook-level ``warm``, that its job ran cold (ADR-0028 decision 7, ADR-0036). A result
without that field reads as cold (``hook_warm``), so a provider that predates it takes no warm credit; a use whose
request got no result is judged by its start alone. A started provider's reason is its start; a running one's is the
reason its result gave."""

from __future__ import annotations

from collections.abc import Callable, Iterable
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
_ONE_RAN_COLD = "the {name} provider ran cold: {reason}"
_SEVERAL_RAN_COLD = "the {name} provider ran cold: {reason}; {others} other{plural} ran cold"
_CUT = "…"


@dataclass(frozen=True)
class WarmReport:
    """The envelope's ``warm`` and ``warm_reason``; the reason is None only on a warm result whose providers
    were all warm."""

    warm: bool
    reason: str | None


def warm_report(uses: Iterable[ProviderUse]) -> WarmReport:
    """The warm report of a call that used the providers ``uses``, the host's per-call report (spec 010, FR-066), in
    the order the call reported them. A provider whose process ``started`` for the call, or whose hook result said it
    ran cold, is cold."""
    given = list(uses)
    if not given:
        return WarmReport(warm=True, reason=NO_PROVIDER_RAN)
    # each cold provider, in order: None for a start, else its hook's reason
    causes: dict[str, str | None] = {}
    for use in given:
        cause = _cold_cause(use)
        if cause == _WARM:
            continue
        if use.name not in causes or cause is None:  # the first reason, and a start outranks any
            causes[use.name] = cause
    if not causes:
        return WarmReport(warm=True, reason=None)
    first, reason = next(iter(causes.items()))
    return WarmReport(warm=False, reason=_cold_reason(first, len(causes) - 1, reason))


_WARM = ""  # a use that is warm: no cause; a hook's reason is never empty (its schema's minLength, and _NO_REASON)
_NO_REASON = "no reason given"


def _cold_cause(use: ProviderUse) -> str | None:
    """Why ``use`` is cold: None when its process started for the call, its hook's reason when its result said it ran
    cold, else ``_WARM``."""
    if use.started:
        return None
    hook = use.hook.warm
    if hook is None or hook.warm:
        return _WARM
    return hook.reason or _NO_REASON


def _cold_reason(first: str, others: int, hook_reason: str | None = None) -> str:
    """The reason that names ``first``, with the hook's reason when its result said it ran cold, and counts
    ``others``, with the hook's reason and then the name cut short so the reason fits ``WARM_REASON_MAX_CHARS``."""
    plural = "" if others == 1 else "s"
    if hook_reason is None:
        template = _ONE_COLD if others == 0 else _SEVERAL_COLD
        return _fitted(lambda name: template.format(name=name, others=others, plural=plural), first)
    template = _ONE_RAN_COLD if others == 0 else _SEVERAL_RAN_COLD
    whole = template.format(name=first, reason=hook_reason, others=others, plural=plural)
    short = _cut(hook_reason, len(whole))
    return _fitted(lambda name: template.format(name=name, reason=short, others=others, plural=plural), first)


def _cut(text: str, length: int) -> str:
    """``text`` cut short by what ``length`` is over ``WARM_REASON_MAX_CHARS``, keeping at least one character."""
    over = length - WARM_REASON_MAX_CHARS
    if over <= 0:
        return text
    return text[: max(len(text) - over - len(_CUT), 1)] + _CUT


def _fitted(render: Callable[[str], str], first: str) -> str:
    """``render`` of ``first``, with ``first`` cut short when the whole is over ``WARM_REASON_MAX_CHARS``."""
    reason = render(first)
    over = len(reason) - WARM_REASON_MAX_CHARS
    if over <= 0:
        return reason
    return render(first[: max(len(first) - over - len(_CUT), 0)] + _CUT)
