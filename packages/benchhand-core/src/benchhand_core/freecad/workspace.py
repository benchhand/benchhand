# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The workspace wheels a built-in provider's build uses when benchhand runs from its source checkout (spec 015,
FR-060): a ``freecad`` build's (``checkout_wheels``), and a ``uv`` build's for each provider ``CHECKOUT_PROVIDERS``
names (``uv_lock_with_workspace_wheels``).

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

A ``uv`` provider's lock may pin benchhand's own distributions the same way, one to a line,
``<name>==<version> --hash=sha256:<the empty file's>``, as the sheet-flatmat provider's built-in ``requirements.txt``,
``providers/solver-calculix/locks/requirements.txt`` and ``providers/topopt-scikit/locks/requirements.txt`` do. Only
a provider ``CHECKOUT_PROVIDERS`` names, found built-in at the manifest that entry names in the checkout, gets wheels
in their place, and only for the distributions that entry lists: the host decides that (``providers/host.py``), and
every other lock goes to the builder as it is. The checkout's solver-calculix and topopt-scikit manifests lie under
``providers/``, outside the built-in providers' folder: ``checkout_builtins`` names them, and the edge has discovery
read them as built-in, so a user's checkout host starts them. A copy of one that a user lists stays theirs.
``uv_lock_with_workspace_wheels`` gives the lock text with each of those lines replaced by a direct pin of the wheel
built from the entry's member of that name, so the host launches the provider from its shipped manifest in a
checkout. Only the empty file's sha256 marks a pin as unpublished: a pin at ``0.0.0`` with a real wheel's sha256 is
a pin. A release's lock has real pins and none of those lines, and goes to the builder unchanged.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import threading
import time
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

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


@dataclass(frozen=True)
class CheckoutProvider:
    """A built-in ``uv`` provider whose shipped lock pins benchhand's own distributions at the unpublished
    placeholder, so that from a source checkout the host builds them from the checkout (``CHECKOUT_PROVIDERS``)."""

    manifest: Path
    """The provider's manifest, relative to the checkout's root: the host rewrites the lock of no other manifest of
    that name."""
    members: Mapping[str, Path]
    """The workspace member of each distribution the lock may pin at the placeholder, relative to the checkout's
    root. A placeholder pin of any other distribution is refused."""


FLATMAT_MEMBERS: Mapping[str, Path] = MappingProxyType(
    {
        "benchhand-contracts": Path("packages/benchhand-contracts"),
        "benchhand-flatmat": Path("providers/sheet-flatmat"),
        "benchhand-provider": Path("packages/benchhand-provider"),
    }
)
"""The distributions the sheet-flatmat provider's built-in lock pins at the placeholder (design-v8.7 §6 Sheet metal,
C-15). ``providers/sheet-flatmat`` is a uv project of its own, outside the root workspace, but a checkout holds it."""
CALCULIX_MEMBERS: Mapping[str, Path] = MappingProxyType(
    {
        "benchhand-contracts": Path("packages/benchhand-contracts"),
        "benchhand-provider": Path("packages/benchhand-provider"),
        "benchhand-solver-calculix": Path("providers/solver-calculix"),
    }
)
"""The distributions ``providers/solver-calculix/locks/requirements.txt`` pins at the placeholder (M3.14a)."""
TOPOPT_MEMBERS: Mapping[str, Path] = MappingProxyType(
    {
        "benchhand-contracts": Path("packages/benchhand-contracts"),
        "benchhand-provider": Path("packages/benchhand-provider"),
        "benchhand-topopt-scikit": Path("providers/topopt-scikit"),
    }
)
"""The distributions ``providers/topopt-scikit/locks/requirements.txt`` pins at the placeholder (M3.21a).
``providers/topopt-scikit`` is a uv project of its own, outside the root workspace, but a checkout holds it."""
CHECKOUT_PROVIDERS: Mapping[str, CheckoutProvider] = MappingProxyType(
    {
        "sheet-flatmat": CheckoutProvider(
            CORE_PACKAGE / "providers/builtin/sheet-flatmat/benchhand-provider.toml", FLATMAT_MEMBERS
        ),
        "solver-calculix": CheckoutProvider(
            Path("providers/solver-calculix/benchhand-provider.toml"), CALCULIX_MEMBERS
        ),
        "topopt-scikit": CheckoutProvider(
            Path("providers/topopt-scikit/benchhand-provider.toml"), TOPOPT_MEMBERS
        ),
    }
)
"""Each ``uv`` provider, by name, whose lock a source checkout's wheels may stand in for, and which of its pins."""


def checkout_builtins(package: Path | None = None) -> tuple[Path, ...]:
    """The manifests discovery reads as built-in besides those of the built-in providers' folder: when the
    ``benchhand_core`` at ``package`` (by default the one in use) runs from a source checkout that holds an entry's
    members, the manifest each ``CHECKOUT_PROVIDERS`` entry names in that checkout, unless it lies in
    ``benchhand_core``'s own package data, the built-in folder discovery reads anyway. An installed release has none.
    A manifest that is missing is still named, so discovery records that it looked there."""
    found: list[Path] = []
    for entry in CHECKOUT_PROVIDERS.values():
        checkout = source_checkout(package, members=entry.members)
        if checkout is not None and not entry.manifest.is_relative_to(CORE_PACKAGE):
            found.append(checkout / entry.manifest)
    return tuple(found)


def source_checkout(
    package: Path | None = None, members: Mapping[str, Path] = WORKSPACE_MEMBERS
) -> Path | None:
    """The root of the source checkout whose ``benchhand_core`` is ``package`` (by default the one in use), or None
    when it isn't one: an installed release, or a checkout that lacks one of ``members`` under its own name (by
    default the FreeCAD provider's ``WORKSPACE_MEMBERS``)."""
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


def _normalised(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def uv_lock_with_workspace_wheels(  # noqa: PLR0913 - the lock and its digest, then keyword-only scope and bounds
    builder: EnvironmentBuilder,
    lock: str,
    lock_sha256: str,
    *,
    members: Mapping[str, Path],
    cancel: threading.Event,
    checkout: Path | None,
) -> str:
    """``lock``, a ``uv`` provider's lock text whose bytes must hash to ``lock_sha256`` (its manifest's), with each
    distribution of ``members`` it pins at the unpublished placeholder (``<name>==<version> --hash=sha256:<the empty
    file's>`` on a line of its own) replaced by a direct pin of the wheel built from ``checkout``'s member of that
    name, with the wheel's sha256, under the builder's time limit and ``cancel``. ``lock`` itself when it pins
    nothing at the placeholder, as a release's stamped lock does; a pin at ``0.0.0`` with a real sha256 stays. Raises
    ``EnvironmentBuildFailure`` for a lock that doesn't match its sha256, a placeholder pin of a distribution
    ``members`` doesn't list, one on a line that isn't of that form, one with no checkout, and a wheel that doesn't
    build or isn't at the pinned version."""
    actual = hashlib.sha256(lock.encode("utf-8")).hexdigest()
    if actual != lock_sha256:
        raise EnvironmentBuildFailure(
            f"the provider's lock has sha256 {actual}, but its manifest pins {lock_sha256}; nothing was installed",
            state="finished",
        )
    try:
        resolved = parse_resolved_set(lock, default_index=builder.default_index)
    except ResolvedSetError:
        return lock  # the builder refuses a lock it can't read, with its own message
    pinned = sorted(_normalised(d.name) for d in resolved if d.sha256 == (UNPUBLISHED_SHA256,))
    if not pinned:
        return lock
    lines = list(_UNPUBLISHED_LINE.finditer(lock))
    root = _placeholder_checkout(pinned, members, len(lines), checkout)
    wheels = _wheels_of(builder, root, members, {_normalised(m["name"]): m["version"] for m in lines}, cancel)
    pins = "".join(f"{wheel.name} @ {wheel.path.as_uri()} --hash=sha256:{wheel.sha256}\n" for wheel in wheels)
    return pins + _UNPUBLISHED_LINE.sub("", lock)


def _placeholder_checkout(
    pinned: list[str], members: Mapping[str, Path], lines: int, checkout: Path | None
) -> Path:
    """The ``checkout`` to build the placeholder pins ``pinned`` from, or the refusal of a pin that isn't of
    ``members`` or isn't on a line of its own (``lines`` of the form), or of any with no checkout."""
    outside = [name for name in pinned if name not in members]
    if outside:
        raise EnvironmentBuildFailure(
            f"the lock pins {', '.join(outside)} at the unpublished placeholder, and only "
            f"{', '.join(sorted(members))} are built from a source checkout for this provider",
            state="finished",
        )
    if lines != len(pinned):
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
    return checkout


def _wheels_of(
    builder: EnvironmentBuilder,
    checkout: Path,
    members: Mapping[str, Path],
    versions: dict[str, str],
    cancel: threading.Event,
) -> list[WorkspaceWheel]:
    """A wheel of each of ``versions``' distributions from its member of ``members`` in ``checkout``, which must
    build that distribution at that version."""
    builder.cache.mkdir(parents=True, exist_ok=True)
    bounds = Bounds(time.monotonic() + builder.build_timeout_s, cancel)
    store = builder.cache / WHEELS_FOLDER
    wheels: list[WorkspaceWheel] = []
    with tempfile.TemporaryDirectory(prefix="benchhand-workspace-wheels-") as scratch:
        for name in sorted(versions):
            wheel = _built_wheel(builder, checkout / members[name], Path(scratch, name), store, bounds)
            if (_normalised(wheel.name), wheel.version) != (name, versions[name]):
                raise EnvironmentBuildFailure(
                    f"the lock pins {name} {versions[name]}, but the workspace wheel {wheel.path.name} is "
                    f"{wheel.name} {wheel.version}",
                    state="finished",
                )
            wheels.append(wheel)
    return wheels
