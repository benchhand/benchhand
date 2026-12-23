# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The workspace wheels a ``freecad`` build uses when benchhand runs from its source checkout (spec 015, FR-060).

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


def source_checkout(package: Path | None = None) -> Path | None:
    """The root of the source checkout whose ``benchhand_core`` is ``package`` (by default the one in use), or None
    when it isn't one: an installed release, or a checkout that lacks a workspace member above."""
    here = (package or Path(__file__).parents[1]).resolve()
    if len(here.parents) < 4:
        return None
    root = here.parents[3]
    if root / CORE_PACKAGE != here:
        return None
    for name, member in WORKSPACE_MEMBERS.items():
        try:
            project = tomllib.loads((root / member / "pyproject.toml").read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
            return None
        if project.get("project", {}).get("name") != name:
            return None
    return root


def unpublished_pins(lock: FreecadLock) -> tuple[str, ...]:
    """The distributions of ``WORKSPACE_DISTRIBUTIONS`` that ``lock`` pins at the unpublished placeholder, sorted."""
    return tuple(
        sorted(
            package.name
            for package in lock.packages
            if package.name in WORKSPACE_DISTRIBUTIONS
            and (package.version == PLACEHOLDER_VERSION or package.sha256 == (UNPUBLISHED_SHA256,))
        )
    )


def checkout_wheels(
    builder: EnvironmentBuilder,
    lock: bytes,
    lock_sha256: str,
    *,
    cancel: threading.Event,
    checkout: Path | None,
) -> tuple[WorkspaceWheel, ...]:
    """The workspace wheels for the build of ``lock``, whose bytes must hash to ``lock_sha256``: none when it pins
    no workspace distribution at the placeholder, and otherwise one built from ``checkout`` for each it does, under
    the builder's time limit and ``cancel``. Raises ``EnvironmentBuildFailure`` for a lock that doesn't match or
    can't be read, for a placeholder pin with no checkout, and for a wheel that doesn't build."""
    names = unpublished_pins(
        read_lock(lock, expected_sha256=lock_sha256, default_index=builder.default_index)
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
            _built_wheel(builder, checkout / WORKSPACE_MEMBERS[name], Path(scratch, name), store, bounds)
            for name in names
        )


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
