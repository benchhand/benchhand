# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's guard of a `kernel/build` request's integer parameters against an older kernel provider (bead
bhn-ni4ib.43).

Provider protocol schema 2.9.0 keeps a part.toml integer, such as lamp-fdm's `grip_flutes = 20`, an integer on the
wire. A kernel provider built against 2.8.0 or earlier accepts that `20`, since its schema reads it as a number,
and its generated model turns it into `20.0`: the model then gets a float it didn't ask for, and it may fail, or
build other geometry that still passes. The wire protocol stays 1, so the version doesn't tell the two apart. The
feature `integer-parameters` does: a kernel provider lists it, required or optional, when it hands an integer to
its model as an integer (protocol section 3).

So the host never sends an integer parameter to a kernel provider whose negotiated features lack it. The build job
refuses each such part before its stage is sent (`kernel.build_stage`), and builds the others, which carry no
integer; `send_hook` refuses any other `kernel/build` request that holds one (`calls.py`). Either refusal is
`kernel.provider_outdated`, whose fix is to upgrade the kernel provider. Nothing is coerced: a float the part
didn't declare is never sent in its place.

An integer is a JSON integer, which Python reads as `int`. A boolean is not one, though Python's `bool` is an
`int`: both schemas carry it as a boolean. A vector's items are numbers in both schemas, so they don't count.

A part imported as STEP is guarded the same way (schema 2.24.0, bead bhn-jathi; PR #1412 review r1, P0). A kernel
provider built against 2.22.0 or earlier doesn't know `modelFormat`, and a receiver drops a field its schema doesn't
define (protocol section 9), so it would take the STEP file for a model.py and run it, or run a saved model.py that
`step` names by mistake, and pass. So the host sends a part whose `modelFormat` is `step` only to a provider whose
negotiated features hold `step-import`; any other such part fails with `kernel.provider_outdated`, never sent with
the field stripped.

A `tool_reach` request is guarded too (schema 2.26.0, bead bhn-bn3w.9.21; PR #1441 review r2, P0). Its shapes didn't
change, but a pass means more: a provider before 2.26.0 leaves the operated part and its unit out of the obstacles
over the whole travel, so its valid pass may hide a collision with them. So the host sends `tool_reach` only to a
provider whose negotiated features hold `reach-engagement`; any other is refused with `kernel.provider_outdated`
and nothing sent, and every reach of the request stays unknown. A reach with `unit_travels`, a part's own insertion
path (schema 2.36.0, bead bhn-i1lhf), needs `reach-insertion` too: a provider before it drops the field and meets the
unit as an obstacle."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any

from benchhand_core.providers import sinks
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.negotiation import (
    INTEGER_PARAMETERS,
    REACH_ENGAGEMENT,
    REACH_INSERTION,
    STEP_IMPORT,
)

if TYPE_CHECKING:
    from benchhand_core.providers.connection import HookRequest

__all__ = [
    "OUTDATED_FIX",
    "PROVIDER_OUTDATED",
    "REACH_OUTDATED_FIX",
    "REACH_INSERTION_FIX",
    "STEP_OUTDATED_FIX",
    "integer_parameters",
    "outdated_build_refusal",
    "outdated_part_failure",
    "outdated_parts",
    "outdated_reach_refusal",
    "step_outdated_failure",
    "step_outdated_parts",
]

BUILD_HOOK = ("kernel", "build")
INSPECT_HOOK = ("kernel", "inspect")
REACH_OPERATION = "tool_reach"
PROVIDER_OUTDATED = "kernel.provider_outdated"
OUTDATED = "provider-outdated"
OUTDATED_FIX = (
    f"upgrade the kernel provider to one built for provider protocol schema 2.9.0 or later, which lists "
    f"{INTEGER_PARAMETERS}"
)
STEP_FORMAT = "step"
STEP_OUTDATED_FIX = f"upgrade the kernel provider to one built for provider protocol schema 2.24.0 or later, which lists {STEP_IMPORT}"
REACH_OUTDATED_FIX = (
    f"upgrade the kernel provider to one built for provider protocol schema 2.26.0 or later, which lists "
    f"{REACH_ENGAGEMENT}"
)


REACH_INSERTION_FIX = (
    f"upgrade the kernel provider to one built for provider protocol schema 2.36.0 or later, which lists "
    f"{REACH_INSERTION}"
)


def integer_parameters(parameters: Mapping[str, Any] | None) -> list[str]:
    """The names of the parameters in ``parameters`` whose value is an integer, sorted; a boolean isn't one."""
    return sorted(name for name, value in (parameters or {}).items() if type(value) is int)


def outdated_parts(parts: Iterable[Mapping[str, Any]], features: frozenset[str]) -> dict[str, list[str]]:
    """Each part of a ``parts`` stage, by its part number, that holds an integer parameter, with those parameters'
    names, when the negotiated ``features`` lack ``integer-parameters``; empty when they hold it."""
    if INTEGER_PARAMETERS in features:
        return {}
    return {
        str(part.get("pn")): names for part in parts if (names := integer_parameters(part.get("parameters")))
    }


def outdated_part_failure(pn: str, names: Iterable[str]) -> ProviderFailure:
    """`kernel.provider_outdated` for the part ``pn``, whose parameters ``names`` are integers: the provider would
    retype them as floats, so the part isn't sent."""
    listed = sinks.cap(", ".join(names), sinks.EXCERPT_BYTES)
    return ProviderFailure(
        OUTDATED,
        code=PROVIDER_OUTDATED,
        message=f"the kernel provider doesn't list {INTEGER_PARAMETERS}, so it would read {pn}'s integer "
        f"parameters {listed} as floats; the part isn't sent",
        detail={"parameters": list(names), "fix": OUTDATED_FIX},
    )


def step_outdated_parts(parts: Iterable[Mapping[str, Any]], features: frozenset[str]) -> list[str]:
    """The part number of each part of a ``parts`` stage imported as STEP, its ``modelFormat`` ``step``, when the
    negotiated ``features`` lack ``step-import``; empty when they hold it."""
    if STEP_IMPORT in features:
        return []
    return [str(part.get("pn")) for part in parts if part.get("modelFormat") == STEP_FORMAT]


def step_outdated_failure(pn: str) -> ProviderFailure:
    """`kernel.provider_outdated` for the part ``pn``, imported as STEP: the provider would drop ``modelFormat`` and
    take the STEP file for a model, so the part isn't sent."""
    return ProviderFailure(
        OUTDATED,
        code=PROVIDER_OUTDATED,
        message=f"the kernel provider doesn't list {STEP_IMPORT}, so it would take {pn}'s STEP file for a model.py; "
        "the part isn't sent",
        detail={"fix": STEP_OUTDATED_FIX},
    )


def outdated_build_refusal(request: HookRequest, features: frozenset[str]) -> ProviderFailure | None:
    """`kernel.provider_outdated` for a `kernel/build` ``parts`` request to a provider that can't take one of its
    parts: one with an integer parameter when its negotiated ``features`` lack ``integer-parameters``, or one
    imported as STEP when they lack ``step-import``, naming each such part in ``detail.parts``; None for any other
    request. The request isn't sent, so the call is UNKNOWN."""
    if (request.kind, request.hook_id) != BUILD_HOOK:
        return None
    given = request.params.get("input")
    parts = given.get("parts") if isinstance(given, dict) and given.get("stage") == "parts" else None
    if not isinstance(parts, list):
        return None
    asked = [part for part in parts if isinstance(part, dict)]
    imported = step_outdated_parts(asked, features)
    if imported:
        named = sinks.cap(", ".join(imported), sinks.EXCERPT_BYTES)
        return ProviderFailure(
            OUTDATED,
            code=PROVIDER_OUTDATED,
            message=f"the kernel provider doesn't list {STEP_IMPORT}, so it would take the STEP files of {named} "
            "for models; the request isn't sent",
            detail={"parts": {pn: [] for pn in imported}, "fix": STEP_OUTDATED_FIX},
        )
    needs = outdated_parts(asked, features)
    if not needs:
        return None
    named = sinks.cap(", ".join(needs), sinks.EXCERPT_BYTES)
    return ProviderFailure(
        OUTDATED,
        code=PROVIDER_OUTDATED,
        message=f"the kernel provider doesn't list {INTEGER_PARAMETERS}, so it would read the integer parameters "
        f"of {named} as floats; the request isn't sent",
        detail={"parts": needs, "fix": OUTDATED_FIX},
    )


def outdated_reach_refusal(request: HookRequest, features: frozenset[str]) -> ProviderFailure | None:
    """`kernel.provider_outdated` for a `kernel/inspect` `tool_reach` request to a provider whose negotiated
    ``features`` lack `reach-engagement`: it would exempt the operated part and its unit over the whole travel, so its
    pass could hide a collision with them. None for any other request. The request isn't sent, so the call is
    UNKNOWN."""
    if (request.kind, request.hook_id) != INSPECT_HOOK or {REACH_ENGAGEMENT, REACH_INSERTION} <= features:
        return None
    given = request.params.get("input")
    if not isinstance(given, dict) or given.get("operation") != REACH_OPERATION:
        return None
    if REACH_ENGAGEMENT in features:
        return _insertion_refusal(given)
    return ProviderFailure(
        OUTDATED,
        code=PROVIDER_OUTDATED,
        message=f"the kernel provider doesn't list {REACH_ENGAGEMENT}, so it would leave the operated part and its "
        "unit out of a tool reach's obstacles and could pass a reach that collides with them; the request isn't sent",
        detail={"fix": REACH_OUTDATED_FIX},
    )


def _insertion_refusal(given: dict[str, Any]) -> ProviderFailure | None:
    """`kernel.provider_outdated` for a `tool_reach` request that holds a reach with `unit_travels` to a provider that
    doesn't list `reach-insertion`, else None."""
    reaches = given.get("reaches")
    if not isinstance(reaches, list) or not any(
        isinstance(each, dict) and each.get("unit_travels") for each in reaches
    ):
        return None
    return ProviderFailure(
        OUTDATED,
        code=PROVIDER_OUTDATED,
        message=f"the kernel provider doesn't list {REACH_INSERTION}, so it would drop a reach's unit_travels and meet "
        "the travelling part as an obstacle of its own path; the request isn't sent",
        detail={"fix": REACH_INSERTION_FIX},
    )
