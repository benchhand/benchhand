# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The size gate of a topology handoff's reply (design-v8.7 §6 Topology optimisation; M3.21), and of the results file a
`solver/solve` keeps and the picture a `solver/render` draws (M6.8b).

The core keeps the bytes of a `solver/mesh` and a `solver/density` reply's artifacts in memory: the mesh and the group
map it copies for the density run, and the field it reads and publishes. Before the host copies any of them
(`artifacts.py`), `size_refusal` refuses a reply of either hook that lists one of the hook's roles twice, a role over
its cap, an artifact with no size, or artifacts over the hook's caps together, with `solver.reply_too_large`. Each cap
is the most its reader takes: the mesh and the group map, what `topopt-scikit` reads of them, and the field, far past
a VTU of the provider's 100,000 elements. They are fixed constants, not settings (ADR-0026). Other hooks' replies pass
unchanged.

The gate bounds bytes; it doesn't judge roles. An artifact of a role the hook doesn't write counts toward the total
and is left to the rule that names it: `density.py` refuses a run whose field sits under another role as
`provider-output-invalid`, and the core's topology run refuses a mesh reply without exactly its two roles."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING, Any, Final

from benchhand_core.providers.diagnostics import PROVIDER_OUTPUT_INVALID, ProviderFailure

if TYPE_CHECKING:
    from benchhand_core.providers.connection import HookRequest

SOLVER_REPLY_TOO_LARGE = "solver.reply_too_large"
ROLE_CAPS: Final[Mapping[tuple[str, str], Mapping[str, int]]] = {
    ("solver", "mesh"): {"mesh": 64 * 1024**2, "group-map": 16 * 1024**2},
    ("solver", "density"): {"density-field": 64 * 1024**2},
    ("solver", "solve"): {"results": 512 * 1024**2},
    ("solver", "render"): {"image": 16 * 1024**2},
}
"""The most bytes of each role a hook's reply may list, one artifact of each, by the hook: `topopt-scikit`'s own caps
on the mesh (64 MiB) and the group map (16 MiB) it reads, and 64 MiB for the field. A reply's artifacts together,
of any role, may list at most the sum of its hook's caps."""


def _refused(message: str) -> ProviderFailure:
    return ProviderFailure(PROVIDER_OUTPUT_INVALID, SOLVER_REPLY_TOO_LARGE, message)


def size_refusal(request: HookRequest, entries: Iterable[Mapping[str, Any]]) -> ProviderFailure | None:
    """The refusal of a `solver/mesh` or `solver/density` reply that lists one of its roles twice, an artifact with
    no size or over its role's cap, or artifacts over the hook's caps together, before any of it is copied, or None.
    An artifact of another role is held only to the total. Other hooks get None."""
    caps = ROLE_CAPS.get((request.kind, request.hook_id))
    if caps is None:
        return None
    seen: set[str] = set()
    hook, budget, total = f"{request.kind}/{request.hook_id}", sum(caps.values()), 0
    for entry in entries:
        role, size = entry.get("role"), entry.get("bytes")
        if type(size) is not int or size < 0:
            return _refused(f"a {hook} reply lists an artifact of the role {role!r} with no size")
        if isinstance(role, str) and (refusal := _role_refusal(hook, caps, seen, role, size)) is not None:
            return refusal
        total += size
        if total > budget:
            return _refused(f"a {hook} reply's artifacts advertise more than {budget} bytes together")
    return None


def _role_refusal(
    hook: str, caps: Mapping[str, int], seen: set[str], role: str, size: int
) -> ProviderFailure | None:
    """The refusal of an artifact of one of the hook's roles that is listed twice or over the role's cap, or None;
    `seen` gains the role. An artifact of another role gets None."""
    if role not in caps:
        return None
    if role in seen:
        return _refused(f"a {hook} reply lists its {role} twice")
    seen.add(role)
    if size > caps[role]:
        return _refused(f"a {hook} reply's {role} advertises {size} bytes, over its cap of {caps[role]}")
    return None
