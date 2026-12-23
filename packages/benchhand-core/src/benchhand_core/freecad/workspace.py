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

A ``uv`` provider's lock may pin its own workspace distributions the same way, one to a line,
``<name>==<version> --hash=sha256:<the empty file's>``, as ``providers/solver-calculix/locks/requirements.txt`` does.
``uv_lock_with_workspace_wheels`` gives the lock text with each of those lines replaced by a direct pin of the wheel
built from the workspace member of that name (a folder under ``packages/`` or ``providers/`` whose ``pyproject.toml``
names it), so the host launches the provider from its shipped manifest in a checkout. A release's lock has real
pins and none of those lines, and goes to the builder unchanged.
"""

from __future__ import annotations

import hashlib
import os
import re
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
from benchhand_core.providers.environments.lock import ResolvedSetError, parse_resolved_set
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


_UNPUBLISHED_LINE = re.compile(
    rf"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s;\\]+) --hash=sha256:{UNPUBLISHED_SHA256}[ \t]*\n",
    re.MULTILINE,
)
MEMBER_FOLDERS = ("packages", "providers")
"""Where the workspace's members are, relative to the checkout's root."""


def _normalised(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _members(checkout: Path) -> dict[str, Path]:
    """The workspace member of each distribution name under ``MEMBER_FOLDERS`` of ``checkout``."""
    found: dict[str, Path] = {}
    for folder in MEMBER_FOLDERS:
        for project in sorted((checkout / folder).glob("*/pyproject.toml")):
            try:
                name = tomllib.loads(project.read_text(encoding="utf-8")).get("project", {}).get("name")
            except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
                continue
            if isinstance(name, str):
                found[_normalised(name)] = project.parent
    return found


def uv_lock_with_workspace_wheels(
    builder: EnvironmentBuilder, lock: str, *, cancel: threading.Event, checkout: Path | None
) -> str:
    """``lock``, a ``uv`` provider's lock text, with each distribution it pins at the unpublished placeholder
    (``<name>==<version> --hash=sha256:<the empty file's>`` on a line of its own) replaced by a direct pin of the
    wheel built from the workspace member of that name, with the wheel's sha256. ``lock`` itself when it pins none.
    Raises ``EnvironmentBuildFailure`` for a placeholder with no checkout, with no workspace member, at another
    version than the member's wheel, or on a line that isn't of that form."""
    try:
        resolved = parse_resolved_set(lock, default_index=builder.default_index)
    except ResolvedSetError:
        return lock  # the builder refuses a lock it can't read, with its own message
    pinned = sorted(d.name for d in resolved if d.sha256 == (UNPUBLISHED_SHA256,))
    lines = list(_UNPUBLISHED_LINE.finditer(lock))
    if not pinned:
        return lock
    if len(lines) != len(pinned):
        raise EnvironmentBuildFailure(
            f"the lock pins {', '.join(pinned)} at the unpublished placeholder, each of which must be a line of "
            "its own: <name>==<version> --hash=sha256:<the empty file's>",
            state="finished",
        )
    if checkout is None:
        raise EnvironmentBuildFailure(
            f"the lock pins {', '.join(pinned)} at the unpublished placeholder, which only a source checkout's "
            "workspace wheels replace, and benchhand doesn't run from one; a release's lock pins its own wheels",
            state="finished",
        )
    wheels = _wheels_of(builder, checkout, {_normalised(m["name"]): m["version"] for m in lines}, cancel)
    pins = "".join(f"{wheel.name} @ {wheel.path.as_uri()} --hash=sha256:{wheel.sha256}\n" for wheel in wheels)
    return pins + _UNPUBLISHED_LINE.sub("", lock)


def _wheels_of(
    builder: EnvironmentBuilder, checkout: Path, versions: dict[str, str], cancel: threading.Event
) -> list[WorkspaceWheel]:
    """A wheel of each of ``versions``' distributions from its workspace member, which must be at that version."""
    members = _members(checkout)
    missing = sorted(set(versions) - set(members))
    if missing:
        raise EnvironmentBuildFailure(
            f"the lock pins {', '.join(missing)} at the unpublished placeholder, and the checkout has no "
            "workspace member of that name",
            state="finished",
        )
    builder.cache.mkdir(parents=True, exist_ok=True)
    bounds = Bounds(time.monotonic() + builder.build_timeout_s, cancel)
    store = builder.cache / WHEELS_FOLDER
    wheels: list[WorkspaceWheel] = []
    with tempfile.TemporaryDirectory(prefix="benchhand-workspace-wheels-") as scratch:
        for name in sorted(versions):
            wheel = _built_wheel(builder, members[name], Path(scratch, name), store, bounds)
            if wheel.version != versions[name]:
                raise EnvironmentBuildFailure(
                    f"the lock pins {name} {versions[name]}, but the workspace wheel {wheel.path.name} is "
                    f"{wheel.version}",
                    state="finished",
                )
            wheels.append(wheel)
    return wheels
