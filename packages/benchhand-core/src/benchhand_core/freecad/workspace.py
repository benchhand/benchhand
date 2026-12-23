# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The workspace wheels a built-in provider's build uses when benchhand runs from its source checkout (spec 015,
FR-060): a ``freecad`` build's, and a ``uv`` build's for the sheet-flatmat provider (``uv_lock_text``).

The shipped lock pins benchhand's own distributions that run under FreeCAD (``benchhand-contracts``,
``benchhand-freecad``, ``benchhand-provider``) at the unpublished placeholder until a release stamps them: version
``0.0.0`` with the empty file's sha256, which no wheel has. A release's lock has real pins and gets no workspace wheels:
``checkout_wheels`` gives none for it, so an installed release builds from the shipped lock unchanged.

From a source checkout, the host builds each placeholder-pinned distribution's wheel from its workspace member with
``uv build`` and hands them to the build (``FreecadEnvironment.workspace_wheels``), which pins each by its real sha256
in place of the placeholder (``FreecadLock.with_workspace_wheels``), as the tests and ``task kernel-env`` do. The
environment key holds those hashes, so a change to the provider's code gives another environment, and the same
sources give the same wheels and the same one. Each wheel is kept once under its sha256 in the cache root's
``workspace-wheels/`` folder. A placeholder pin outside a checkout can't be installed, so it is refused before
anything is built.

The checkout is the folder ``benchhand_core`` runs from, when that folder is the workspace's
``packages/benchhand-core/src/benchhand_core`` and each member above is there under its own name: an editable install
of the workspace. An installed wheel's ``benchhand_core`` lives in a ``site-packages`` folder and has no checkout.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading
import time
import tomllib
from pathlib import Path

from benchhand_core.freecad.lock import (
    PLACEHOLDER_VERSION,
    UNPUBLISHED_SHA256,
    WORKSPACE_DISTRIBUTIONS,
    FreecadLock,
    WorkspaceWheel,
    read_lock,
)
from benchhand_core.providers.environments.builder import EnvironmentBuilder, EnvironmentBuildFailure
from benchhand_core.providers.environments.runner import Bounds, ToolStopped, run_tool

CORE_PACKAGE = Path("packages/benchhand-core/src/benchhand_core")
"""Where ``benchhand_core`` lives in the source checkout, relative to its root."""
WORKSPACE_MEMBERS = {
    "benchhand-contracts": Path("packages/benchhand-contracts"),
    "benchhand-freecad": Path("providers/freecad"),
    "benchhand-provider": Path("packages/benchhand-provider"),
}
"""The workspace member of each of ``WORKSPACE_DISTRIBUTIONS``, relative to the checkout's root."""
WHEELS_FOLDER = "workspace-wheels"
"""The folder under the cache root that keeps each built workspace wheel under its sha256."""


UV_MEMBERS = {
    "benchhand-contracts": Path("packages/benchhand-contracts"),
    "benchhand-flatmat": Path("providers/sheet-flatmat"),
    "benchhand-provider": Path("packages/benchhand-provider"),
}
"""The member of each of benchhand's distributions that a ``uv`` provider's built-in lock pins at the placeholder,
the sheet-flatmat provider's (design-v8.7 §6 Sheet metal, C-15), relative to the checkout's root.
``providers/sheet-flatmat`` is a uv project of its own, outside the root workspace, but a checkout holds it."""
UV_BUILTIN = "sheet-flatmat"
"""The one built-in ``uv`` provider whose lock pins ``UV_MEMBERS`` at the unpublished sha256: the only lock the host
rewrites with checkout wheels."""


def source_checkout(package: Path | None = None, members: dict[str, Path] = WORKSPACE_MEMBERS) -> Path | None:
    """The root of the source checkout whose ``benchhand_core`` is ``package`` (by default the one in use), or None
    when it isn't one: an installed release, or a checkout that lacks one of ``members`` (by default the FreeCAD
    provider's ``WORKSPACE_MEMBERS``)."""
    here = (package or Path(__file__).parents[1]).resolve()
    if len(here.parents) < 4:
        return None
    root = here.parents[3]
    if root / CORE_PACKAGE != here:
        return None
    for name, member in members.items():
        try:
            project = tomllib.loads((root / member / "pyproject.toml").read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            return None
        if project.get("project", {}).get("name") != name:
            return None
    return root


def unpublished_pins(
    lock: FreecadLock, names: tuple[str, ...] = WORKSPACE_DISTRIBUTIONS, *, sentinel_only: bool = False
) -> tuple[str, ...]:
    """The distributions of ``names`` (by default ``WORKSPACE_DISTRIBUTIONS``) that ``lock`` pins at the unpublished
    placeholder, sorted: version ``0.0.0`` or the empty file's sha256, or with ``sentinel_only`` the sha256 alone,
    so a pin at ``0.0.0`` with a real wheel's sha256 is left as it is."""
    return tuple(
        sorted(
            package.name
            for package in lock.packages
            if package.name in names
            and (
                package.sha256 == (UNPUBLISHED_SHA256,)
                or (not sentinel_only and package.version == PLACEHOLDER_VERSION)
            )
        )
    )


def checkout_wheels(  # noqa: PLR0913 - the lock and its digest, then keyword-only bounds and members
    builder: EnvironmentBuilder,
    lock: bytes,
    lock_sha256: str,
    *,
    cancel: threading.Event,
    checkout: Path | None,
    members: dict[str, Path] = WORKSPACE_MEMBERS,
    sentinel_only: bool = False,
) -> tuple[WorkspaceWheel, ...]:
    """The workspace wheels for the build of ``lock``, whose bytes must hash to ``lock_sha256``: none when it pins
    none of ``members``' distributions at the placeholder (``unpublished_pins``, with ``sentinel_only``), and
    otherwise one built from ``checkout`` for each it does, under the builder's time limit and ``cancel``. Raises
    ``EnvironmentBuildFailure`` for a lock that doesn't match or can't be read, for a placeholder pin with no
    checkout, and for a wheel that doesn't build."""
    names = unpublished_pins(
        read_lock(lock, expected_sha256=lock_sha256, default_index=builder.default_index),
        tuple(members),
        sentinel_only=sentinel_only,
    )
    if not names:
        return ()
    if checkout is None:
        raise EnvironmentBuildFailure(
            f"the lock pins {', '.join(names)} at the unpublished placeholder {PLACEHOLDER_VERSION}, which only a "
            "source checkout's workspace wheels replace, and benchhand doesn't run from one; a release's lock "
            "pins its own wheels",
            state="finished",
        )
    builder.cache.mkdir(parents=True, exist_ok=True)
    bounds = Bounds(time.monotonic() + builder.build_timeout_s, cancel)
    store = builder.cache / WHEELS_FOLDER
    with tempfile.TemporaryDirectory(prefix="benchhand-workspace-wheels-") as scratch:
        return tuple(
            _built_wheel(builder, checkout / members[name], Path(scratch, name), store, bounds)
            for name in names
        )


def uv_lock_text(
    builder: EnvironmentBuilder,
    lock: str,
    lock_sha256: str,
    *,
    cancel: threading.Event,
    checkout: Path | None,
) -> str:
    """The text the built-in sheet-flatmat provider's environment is built from, for its lock's text ``lock``: the
    lock as it is when it pins none of ``UV_MEMBERS``' distributions at the unpublished sha256, as a release's
    stamped lock does, and otherwise the lock with each of those entries replaced by the wheel built from
    ``checkout``, pinned by its sha256 (``FreecadLock.with_workspace_wheels``). A pin at ``0.0.0`` with a real wheel's
    sha256 stays. Raises ``EnvironmentBuildFailure`` as ``checkout_wheels`` does."""
    data = lock.encode("utf-8")
    wheels = checkout_wheels(
        builder, data, lock_sha256, cancel=cancel, checkout=checkout, members=UV_MEMBERS, sentinel_only=True
    )
    if not wheels:
        return lock
    pinned = read_lock(data, expected_sha256=lock_sha256, default_index=builder.default_index)
    return pinned.with_workspace_wheels(wheels, tuple(UV_MEMBERS)).installer_requirements()


def _built_wheel(
    builder: EnvironmentBuilder, member: Path, out: Path, store: Path, bounds: Bounds
) -> WorkspaceWheel:
    """The wheel of the workspace ``member``, built into ``out`` and kept in ``store`` under its sha256."""
    command = [builder.uv, "build", "--wheel", "--quiet", "--out-dir", str(out), str(member)]
    try:
        code, output = run_tool(command, cwd=builder.cache, bounds=bounds, tail_bytes=builder.tail_bytes)
    except ToolStopped as stopped:
        raise EnvironmentBuildFailure(stopped.reason, state="stopped", output=stopped.output) from None
    built = sorted(out.glob("*.whl"))
    if code != 0 or len(built) != 1:
        raise EnvironmentBuildFailure(
            f"the workspace wheel of {member.name} didn't build (uv build exited {code})",
            state="finished",
            output=output,
            tail_bytes=builder.tail_bytes,
        )
    return WorkspaceWheel.read(_kept(built[0], store))


def _kept(wheel: Path, store: Path) -> Path:
    """``wheel`` kept in ``store`` under its sha256: one rename, so a concurrent build of the same bytes is harmless."""
    data = wheel.read_bytes()
    folder = store / hashlib.sha256(data).hexdigest()
    final = folder / wheel.name
    if not final.is_file():
        folder.mkdir(parents=True, exist_ok=True)
        partial = folder / f".{wheel.name}.{os.urandom(4).hex()}"
        partial.write_bytes(data)
        partial.replace(final)
    return final
