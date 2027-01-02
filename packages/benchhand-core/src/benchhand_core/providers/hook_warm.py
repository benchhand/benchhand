# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The hook-level warm report of a provider's reply (ADR-0028 decision 7, ADR-0036; provider protocol 2.41.0).

A hook result says in ``warm`` whether its job ran on a warm process, with a reason when it didn't. The host reads it
fail closed: a result without ``warm``, as from a provider that predates the field, reads as cold with the reason
``NO_WARM_REPORT``, so no call takes warm credit that its provider didn't give. A use whose request got no result, as
one that failed or was never sent, has no hook report at all, and the host judges it by its process start alone."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

NO_WARM_REPORT = "it sent no warm report"
"""The reason of a hook result that carries no ``warm``: it reads as cold."""


@dataclass(frozen=True)
class HookWarm:
    """A hook result's ``warm``: whether its job ran warm, and the provider's reason when it didn't."""

    warm: bool
    reason: str | None = None


def hook_warm(result: Mapping[str, Any]) -> HookWarm:
    """The warm report of a validated hook ``result``: cold with ``NO_WARM_REPORT`` when it carries none."""
    report = result.get("warm")
    if not isinstance(report, Mapping) or report.get("warm") is not True:
        reason = report.get("reason") if isinstance(report, Mapping) else None
        return HookWarm(warm=False, reason=reason or NO_WARM_REPORT)
    return HookWarm(warm=True)


class HookReply:
    """Where one provider use keeps the warm report of its request's result. The host records it on the reader's
    thread as the result is read, before the call's future completes, so a caller that has the result sees it. It is
    None until then, and stays None for a request that got no result."""

    __slots__ = ("_warm",)

    def __init__(self) -> None:
        self._warm: HookWarm | None = None

    @property
    def warm(self) -> HookWarm | None:
        return self._warm

    def heard(self, result: Mapping[str, Any]) -> None:
        """Record the warm report of the validated hook ``result``."""
        self._warm = hook_warm(result)
