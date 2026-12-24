# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The size gate of a topology handoff's reply (design-v8.7 §6 Topology optimisation; M3.21).

The core keeps the bytes of a `solver/mesh` and a `solver/density` reply's artifacts in memory: the mesh and the group
map it copies for the density run, and the field it reads and publishes. Before the host copies any of them
(`artifacts.py`), `size_refusal` refuses a reply of either hook that lists an artifact of a role the hook doesn't
write, a role twice, or a role over its cap, with `solver.reply_too_large`. Each cap is the most its reader takes: the
mesh and the group map, what `topopt-scikit` reads of them, and the field, far past a VTU of the provider's 100,000
elements. They are fixed constants, not settings (ADR-0026). Other hooks' replies pass unchanged."""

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
}
"""The most bytes of each role a hook's reply may list, one artifact of each, by the hook: `topopt-scikit`'s own caps
on the mesh (64 MiB) and the group map (16 MiB) it reads, and 64 MiB for the field."""


def _refused(message: str) -> ProviderFailure:
    return ProviderFailure(PROVIDER_OUTPUT_INVALID, SOLVER_REPLY_TOO_LARGE, message)


def size_refusal(request: HookRequest, entries: Iterable[Mapping[str, Any]]) -> ProviderFailure | None:
    """The refusal of a `solver/mesh` or `solver/density` reply that lists an artifact of another role, a role twice,
    or an artifact with no size or over its role's cap, before any of it is copied, or None. Other hooks get None."""
    caps = ROLE_CAPS.get((request.kind, request.hook_id))
    if caps is None:
        return None
    seen: set[str] = set()
    hook = f"{request.kind}/{request.hook_id}"
    for entry in entries:
        role, size = entry.get("role"), entry.get("bytes")
        if not isinstance(role, str) or role not in caps or role in seen:
            return _refused(
                f"a {hook} reply lists an artifact of the role {role!r} that isn't one of its own, or twice"
            )
        seen.add(role)
        if type(size) is not int or not 0 <= size <= caps[role]:
            return _refused(f"a {hook} reply's {role} advertises {size} bytes, over its cap of {caps[role]}")
    return None
