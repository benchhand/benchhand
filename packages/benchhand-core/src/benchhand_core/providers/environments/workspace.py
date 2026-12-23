# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The workspace wheels a ``uv`` provider's build uses when benchhand runs from its source checkout (FR-060).

A built-in ``uv`` provider that lives in its own uv project, such as ``providers/topopt-scikit``, ships a lock the
host can install: an exact, hashed pin of every distribution from the index, and benchhand's own distributions
(``benchhand-contracts``, ``benchhand-provider`` and the provider's own package) pinned at their version with the
empty file's sha256, the unpublished placeholder the FreeCAD lock uses too (``benchhand_core.freecad.lock``). No
wheel has that sha256, so the lock as shipped never installs another file in their place.

From a source checkout, :func:`with_checkout_wheels` builds each placeholder-pinned distribution's wheel from its
member in ``UV_WORKSPACE_MEMBERS`` with ``uv build``, keeps it once under its sha256 in the cache root's
``workspace-wheels/`` folder, and gives the lock with each placeholder replaced by a direct pin of that wheel and its
real sha256. The builder then keys and installs that text, so a change to the provider's code gives another
environment. A pin whose version isn't the member's, or a placeholder pin of a distribution that no member builds,
is refused; so is any placeholder pin outside a checkout, where nothing can replace it. A lock without one is
returned unchanged.
"""

from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path

from benchhand_core.freecad.lock import UNPUBLISHED_SHA256, FreecadLock, WorkspaceWheel
from benchhand_core.freecad.workspace import WHEELS_FOLDER, built_wheel
from benchhand_core.providers.environments.builder import EnvironmentBuilder, EnvironmentBuildFailure
from benchhand_core.providers.environments.key import ResolvedDistribution
from benchhand_core.providers.environments.lock import ResolvedSetError, parse_resolved_set
from benchhand_core.providers.environments.runner import Bounds

UV_WORKSPACE_MEMBERS = {
    "benchhand-contracts": Path("packages/benchhand-contracts"),
    "benchhand-provider": Path("packages/benchhand-provider"),
    "benchhand-topopt-scikit": Path("providers/topopt-scikit"),
}
"""The workspace member of each distribution a ``uv`` provider's lock may pin at the placeholder, relative to the
checkout's root."""


def unpublished(resolved: tuple[ResolvedDistribution, ...]) -> tuple[ResolvedDistribution, ...]:
    """The entries of ``resolved`` pinned at the unpublished placeholder sha256."""
    return tuple(entry for entry in resolved if entry.sha256 == (UNPUBLISHED_SHA256,))


def with_checkout_wheels(
    builder: EnvironmentBuilder, lock: str, *, cancel: threading.Event, checkout: Path | None
) -> str:
    """The text of ``lock`` the builder installs: unchanged when it pins nothing at the placeholder, and otherwise
    with each placeholder pin replaced by the wheel built from ``checkout``, under the builder's time limit and
    ``cancel``. A lock the builder can't parse is returned unchanged, for the builder to refuse with its reason.
    Raises ``EnvironmentBuildFailure``."""
    try:
        resolved = parse_resolved_set(lock, default_index=builder.default_index)
    except ResolvedSetError:
        return lock
    pinned = unpublished(resolved)
    if not pinned:
        return lock
    names = [entry.name for entry in pinned]
    outside = sorted(name for name in names if name not in UV_WORKSPACE_MEMBERS)
    if outside:
        raise EnvironmentBuildFailure(
            f"the lock pins {', '.join(outside)} at the unpublished placeholder sha256, which no workspace member "
            "builds",
            state="finished",
        )
    if checkout is None:
        raise EnvironmentBuildFailure(
            f"the lock pins {', '.join(names)} at the unpublished placeholder sha256, which only a source "
            "checkout's workspace wheels replace, and benchhand doesn't run from one",
            state="finished",
        )
    wheels = _built(builder, checkout, names, cancel)
    replaced = tuple(wheels[entry.name].entry(entry) if entry.name in wheels else entry for entry in resolved)
    return FreecadLock(replaced, ()).installer_requirements()


def _built(
    builder: EnvironmentBuilder, checkout: Path, names: list[str], cancel: threading.Event
) -> dict[str, WorkspaceWheel]:
    """The wheel of each of ``names``, built from its member of ``checkout``, by name. A wheel of another name is
    refused."""
    builder.cache.mkdir(parents=True, exist_ok=True)
    bounds = Bounds(time.monotonic() + builder.build_timeout_s, cancel)
    store = builder.cache / WHEELS_FOLDER
    wheels: dict[str, WorkspaceWheel] = {}
    with tempfile.TemporaryDirectory(prefix="benchhand-workspace-wheels-") as scratch:
        for name in names:
            wheel = built_wheel(
                builder, checkout / UV_WORKSPACE_MEMBERS[name], Path(scratch, name), store, bounds
            )
            if wheel.name != name:
                raise EnvironmentBuildFailure(
                    f"the workspace member of {name} built a wheel of {wheel.name}", state="finished"
                )
            wheels[name] = wheel
    return wheels
