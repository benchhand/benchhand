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
``<name>==<version> --hash=sha256:<the empty file's>``, as the built-in ``requirements.txt`` of the sheet-flatmat,
solver-calculix, topopt-scikit and dynamics-mujoco providers do. Only a provider ``CHECKOUT_PROVIDERS`` names, found built-in at the
manifest that entry names in the checkout, gets wheels in their place, and only for the distributions that entry
lists: the host decides that (``providers/host.py``), and every other lock goes to the builder as it is. A copy of one
that a user lists stays theirs.
``uv_lock_with_workspace_wheels`` gives the lock text with each of those lines replaced by a direct pin of the wheel
built from the entry's member of that name, so the host launches the provider from its shipped manifest in a
checkout. Only the empty file's sha256 marks a pin as unpublished: a pin at ``0.0.0`` with a real wheel's sha256 is
a pin. A release's lock has real pins and none of those lines, and goes to the builder unchanged.

The kernel providers' locks can't have real pins: they ship inside the ``benchhand-kernel`` wheel (spec 016, FR-063),
so a lock can't hold that wheel's sha256. A release stamps their placeholder pins of benchhand's own distributions
(``KERNEL_PINS``) at its version and keeps the empty file's sha256 (lead ruling of 2026-12-23, bhn-qhi2r). On an
installed host, a provider ``INSTALLED_PROVIDERS`` names, found at the manifest that the installed distribution of
the entry ships, has each of those pins replaced by ``uv_lock_with_release_wheels``: the line keeps its name and
version and takes the sha256 of the release's own wheels. With a wheelhouse (``BENCHHAND_WHEELHOUSE``), a release
candidate's downloaded wheels, that is the sha256 of the one wheel of that name and version in it, once that sha256
is the one the release's ``SHA256SUMS`` lists beside the wheels. Without one, as a stable install from an index has
none, it is the sha256 of each wheel uv's configured index lists for that exact name and version, never a source
archive's, which the build's ``uv pip sync --require-hashes --only-binary`` then checks, as it checks every other
pin (lead rulings of 2026-12-29 and 2026-12-30, bhn-l1veq). Every
other pin stays as it is. A placeholder pin of another distribution, or one that holds another hash beside the
placeholder's, is refused before anything is built; so, with a wheelhouse, is one with no ``SHA256SUMS`` as a regular
file, no such wheel, an empty wheel or a wheel whose sha256 isn't the listed one, and without one, a pin at the
unstamped ``0.0.0`` or one the index gives no wheel hashes for. A copy of the manifest
anywhere else stays the user's, placeholders and all.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import stat
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from urllib.parse import unquote, urlsplit

from benchhand_core.freecad.lock import (
    PLACEHOLDER_VERSION,
    UNPUBLISHED_SHA256,
    WORKSPACE_DISTRIBUTIONS,
    FreecadLock,
    WorkspaceWheel,
    read_lock,
)
from benchhand_core.providers.environments.builder import EnvironmentBuilder, EnvironmentBuildFailure
from benchhand_core.providers.environments.key import ResolvedDistribution
from benchhand_core.providers.environments.lock import ResolvedSetError, parse_resolved_set
from benchhand_core.providers.environments.runner import Bounds, ToolStopped, run_tool
from benchhand_core.providers.environments.sources import UvCall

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
        "benchhand-flatmat": Path("providers/flatmat"),
        "benchhand-provider": Path("packages/benchhand-provider"),
    }
)
"""The distributions the sheet-flatmat provider's built-in lock pins at the placeholder (design-v8.7 §6 Sheet metal,
C-15). ``providers/flatmat`` is a uv project of its own, outside the root workspace, but a checkout holds it."""
CALCULIX_MEMBERS: Mapping[str, Path] = MappingProxyType(
    {
        "benchhand-contracts": Path("packages/benchhand-contracts"),
        "benchhand-provider": Path("packages/benchhand-provider"),
        "benchhand-solver-calculix": Path("providers/solver-calculix"),
    }
)
"""The distributions the solver-calculix provider's built-in lock pins at the placeholder (M3.14a)."""
TOPOPT_MEMBERS: Mapping[str, Path] = MappingProxyType(
    {
        "benchhand-contracts": Path("packages/benchhand-contracts"),
        "benchhand-provider": Path("packages/benchhand-provider"),
        "benchhand-topopt-scikit": Path("providers/topopt-scikit"),
    }
)
"""The distributions the topopt-scikit provider's built-in lock pins at the placeholder (M3.21a).
``providers/topopt-scikit`` is a uv project of its own, outside the root workspace, but a checkout holds it."""
DYNAMICS_MEMBERS: Mapping[str, Path] = MappingProxyType(
    {
        "benchhand-contracts": Path("packages/benchhand-contracts"),
        "benchhand-dynamics-mujoco": Path("providers/dynamics-mujoco"),
        "benchhand-provider": Path("packages/benchhand-provider"),
    }
)
"""The distributions the dynamics-mujoco provider's built-in lock pins at the placeholder (M6.9b).
``providers/dynamics-mujoco`` is a uv project of its own, outside the root workspace, but a checkout holds it."""
CHECKOUT_PROVIDERS: Mapping[str, CheckoutProvider] = MappingProxyType(
    {
        "dynamics-mujoco": CheckoutProvider(
            CORE_PACKAGE / "providers/builtin/dynamics-mujoco/benchhand-provider.toml", DYNAMICS_MEMBERS
        ),
        "sheet-flatmat": CheckoutProvider(
            CORE_PACKAGE / "providers/builtin/sheet-flatmat/benchhand-provider.toml", FLATMAT_MEMBERS
        ),
        "solver-calculix": CheckoutProvider(
            CORE_PACKAGE / "providers/builtin/solver-calculix/benchhand-provider.toml", CALCULIX_MEMBERS
        ),
        "topopt-scikit": CheckoutProvider(
            CORE_PACKAGE / "providers/builtin/topopt-scikit/benchhand-provider.toml", TOPOPT_MEMBERS
        ),
    }
)
"""Each ``uv`` provider, by name, whose lock a source checkout's wheels may stand in for, and which of its pins."""


@dataclass(frozen=True)
class InstalledProvider:
    """A ``uv`` provider whose manifest and lock ship inside its own distribution's wheel, so its lock pins that
    wheel, and benchhand's own distributions it runs, at the placeholder sha256 (``INSTALLED_PROVIDERS``)."""

    distribution: str
    """The installed distribution that ships the manifest."""
    manifest: PurePosixPath
    """The manifest, relative to the distribution's install folder: the host rewrites the lock of no other
    manifest of that name."""
    pins: frozenset[str]
    """The distributions the lock may pin at the placeholder. A placeholder pin of any other is refused."""


KERNEL_PINS = frozenset({"benchhand-contracts", "benchhand-kernel", "benchhand-provider", "benchhand-sdk"})
"""benchhand's own distributions each kernel provider's lock pins at the placeholder (``kernel_env.locks``): the
provider, the protocol and contracts it speaks, and the SDK the part models import (spec 016, FR-043)."""
INSTALLED_PROVIDERS: Mapping[str, InstalledProvider] = MappingProxyType(
    {
        f"kernel-{kernel}": InstalledProvider(
            "benchhand-kernel",
            PurePosixPath("benchhand_kernel", kernel, "benchhand-provider.toml"),
            KERNEL_PINS,
        )
        for kernel in ("build123d", "cadquery")
    }
)
"""Each ``uv`` provider, by name, whose lock's placeholder pins the release's wheelhouse fills on an installed
host (lead ruling of 2026-12-23, bhn-qhi2r)."""
SUMS_FILE = "SHA256SUMS"
"""The release's asset that lists the sha256 of each of its files, beside them in the downloaded wheelhouse."""
SUMS_CAP = 1 << 20
"""A release's ``SHA256SUMS`` is a few kilobytes; a larger one is refused rather than read."""
INDEX_ANSWER_CAP = 1 << 20
"""The most bytes read of each answer ``uv pip compile`` writes for the placeholder pins, a few kilobytes; a larger
one is refused rather than read."""
WHEEL_CAP = 1 << 28
"""The most bytes read of a wheelhouse wheel to take its sha256: 256 MiB, many times a benchhand wheel. A larger one
is refused after that many bytes, so a huge file in a wheelhouse can't stall the preflight or a launch."""
_WHEEL_CHUNK = 1 << 20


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
    lines = _placeholder_lines(builder, lock, lock_sha256, members, "built from a source checkout")
    if not lines:
        return lock
    pinned = ", ".join(sorted(_normalised(m["name"]) for m in lines))
    if checkout is None:
        raise EnvironmentBuildFailure(
            f"the lock pins {pinned} at the unpublished placeholder, which only a source checkout's "
            "workspace wheels replace, and benchhand doesn't run from one; a release's lock pins its own wheels",
            state="finished",
        )
    wheels = _wheels_of(
        builder, checkout, members, {_normalised(m["name"]): m["version"] for m in lines}, cancel
    )
    pins = "".join(f"{wheel.name} @ {wheel.path.as_uri()} --hash=sha256:{wheel.sha256}\n" for wheel in wheels)
    return pins + _UNPUBLISHED_LINE.sub("", lock)


WHEELHOUSE_FIX = (
    "Download the release's wheels and its SHA256SUMS into one folder, and set BENCHHAND_WHEELHOUSE to that folder "
    "in the environment benchhand runs in"
)
"""The fix of a build whose lock pins benchhand's own distributions at the unpublished version, which no index
holds, when no wheelhouse is set, which the doctor's environment check names (bhn-ph5oq, F3)."""
INDEX_FIX = (
    "Check that uv's configured index can be reached and holds benchhand's own wheels at the version the lock "
    "names, or download the release's wheels and its SHA256SUMS into one folder and set BENCHHAND_WHEELHOUSE to "
    "that folder in the environment benchhand runs in"
)
"""The fix of a build whose placeholder pins uv's configured index couldn't fill (bhn-l1veq)."""


def uv_lock_with_release_wheels(  # noqa: PLR0913 - the lock and its digest, then keyword-only scope and bounds
    builder: EnvironmentBuilder,
    lock: str,
    lock_sha256: str,
    *,
    pins: Collection[str],
    wheelhouse: Path | None,
    cancel: threading.Event | None = None,
) -> str:
    """``lock``, the lock text of a provider ``INSTALLED_PROVIDERS`` names, whose bytes must hash to ``lock_sha256``,
    with each distribution of ``pins`` it pins at the unpublished placeholder given the sha256 of the release's own
    wheels. With a ``wheelhouse``, that is the sha256 of the one wheel of that name and version in it, which must be
    the one the wheelhouse's ``SHA256SUMS`` lists for it. Without one, it is the sha256 of each wheel uv's configured
    index lists for that exact name and version (``_index_hashes``), never a source archive's, trusted as uv trusts the index for any other pin (ADR-0026;
    lead ruling of 2026-12-29, bhn-l1veq). Every other line is left as it is, and ``lock`` itself comes back when it
    pins nothing at the placeholder. Raises ``EnvironmentBuildFailure`` for a lock that doesn't match its sha256, a
    placeholder pin of a distribution ``pins`` doesn't list, one that holds another hash beside the placeholder's or
    isn't on a line of that form; with a wheelhouse, for one with no ``SHA256SUMS`` as a regular file, no one wheel
    of its name and version, an empty wheel, or a wheel whose sha256 isn't the listed one; and without one, for a pin
    at the unpublished version ``0.0.0`` and for an index that doesn't give that version's hashes."""
    lines = _placeholder_lines(builder, lock, lock_sha256, pins, "taken from the release's own wheels")
    if not lines:
        return lock
    if wheelhouse is None:
        hashes = _index_hashes(builder, lines, cancel or threading.Event())

        def indexed(line: re.Match[str]) -> str:
            listed = " ".join(f"--hash=sha256:{digest}" for digest in hashes[_normalised(line["name"])])
            return f"{line['name']}=={line['version']} {listed}\n"

        return _UNPUBLISHED_LINE.sub(indexed, lock)
    listed = _listed_sums(wheelhouse)

    def checked(line: re.Match[str]) -> str:
        digest = _checked_wheel(wheelhouse, listed, line["name"], line["version"])
        return f"{line['name']}=={line['version']} --hash=sha256:{digest}\n"

    return _UNPUBLISHED_LINE.sub(checked, lock)


def _index_hashes(
    builder: EnvironmentBuilder, lines: Collection[re.Match[str]], cancel: threading.Event
) -> dict[str, tuple[str, ...]]:
    """Each wheel's sha256 uv's configured index lists for the name and version of each placeholder line, by
    normalised name: ``uv pip compile --no-deps --only-binary`` of those exact pins, for the interpreter benchhand
    runs on, which these distributions run on too, as benchhand depends on them. Its ``--generate-hashes`` answer
    gives the sha256s the index lists, and its ``pylock.toml`` answer the file each belongs to: only those of a file
    whose name ends in ``.whl`` are admitted, so a version the index holds only as a source archive is refused
    (lead ruling of 2026-12-30). Both run under the builder's time limit and ``cancel``, install nothing and are read
    up to ``INDEX_ANSWER_CAP``. A pin at ``0.0.0``, the version of an unstamped lock, is refused before uv runs:
    no release has it."""
    wanted = {_normalised(line["name"]): line["version"] for line in lines}
    unstamped = sorted(name for name, version in wanted.items() if version == PLACEHOLDER_VERSION)
    if unstamped:
        raise EnvironmentBuildFailure(
            f"the lock pins {', '.join(unstamped)} at the unpublished version {PLACEHOLDER_VERSION}, which no index "
            "holds, and no wheelhouse is set: set BENCHHAND_WHEELHOUSE to the folder of the release's downloaded "
            "wheels and its SHA256SUMS",
            state="finished",
            fix=WHEELHOUSE_FIX,
        )
    sources = builder.sources()  # the one index the build's key and sync name, or a refusal
    pip = sources.call(names_index=False)
    builder.cache.mkdir(parents=True, exist_ok=True)
    bounds = Bounds(time.monotonic() + builder.build_timeout_s, cancel)
    binary = [flag for name in sorted(wanted) for flag in ("--only-binary", name)]
    with tempfile.TemporaryDirectory(prefix="benchhand-index-pins-") as scratch:
        declared = Path(scratch, "requirements.in")
        declared.write_text("".join(f"{name}=={wanted[name]}\n" for name in sorted(wanted)), encoding="utf-8")
        compiled = [
            builder.uv,
            "pip",
            "compile",
            *pip.options,
            str(declared),
            "--no-deps",
            *binary,
            "--python",
            sys.executable,
        ]
        listed = _compiled(
            builder,
            pip,
            [*compiled, "--generate-hashes", "--no-header", "--no-annotate"],
            Path(scratch, "resolved.txt"),
            wanted,
            bounds,
        )
        files = _compiled(
            builder, pip, [*compiled, "--format", "pylock.toml"], Path(scratch, "pylock.toml"), wanted, bounds
        )
    return _indexed(listed, _wheel_hashes(files, wanted), wanted, sources.keyed)


def _compiled(  # noqa: PLR0913 - one lookup's inputs
    builder: EnvironmentBuilder,
    pip: UvCall,
    command: list[str],
    out: Path,
    wanted: Mapping[str, str],
    bounds: Bounds,
) -> str:
    """The text ``command``, a ``uv pip compile`` of ``wanted``, writes to ``out``, read up to ``INDEX_ANSWER_CAP``."""
    try:
        code, output = run_tool(
            [*command, "-o", str(out)],
            cwd=builder.cache,
            bounds=bounds,
            tail_bytes=builder.tail_bytes,
            env=pip.environ(),
            inherit=False,
        )
    except ToolStopped as stopped:
        raise EnvironmentBuildFailure(stopped.reason, state="stopped", output=stopped.output) from None
    if code != 0:
        raise EnvironmentBuildFailure(
            f"the lock pins {_shown(wanted)} at the unpublished placeholder, and uv's configured index didn't "
            f"give the hashes of their wheels (uv pip compile exited {code}); nothing was installed",
            state="finished",
            output=output,
            tail_bytes=builder.tail_bytes,
            fix=INDEX_FIX,
        )
    try:
        with _regular(out) as handle:
            data = handle.read(INDEX_ANSWER_CAP + 1)
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError, _NotRegularError) as error:
        raise _index_refusal(wanted, f"its answer can't be read ({error.__class__.__name__})") from None
    if len(data) > INDEX_ANSWER_CAP:
        raise _index_refusal(wanted, f"its answer is over {INDEX_ANSWER_CAP} bytes")
    return text


def _wheel_hashes(text: str, wanted: Mapping[str, str]) -> dict[str, frozenset[str]]:
    """The sha256 of each wheel uv's ``pylock.toml`` answer lists, by normalised distribution name: only a file
    whose name ends in ``.whl`` counts, so a source archive's hash never stands in for a wheel's (lead ruling of
    2026-12-30, bhn-l1veq)."""
    try:
        packages = tomllib.loads(text).get("packages", [])
    except tomllib.TOMLDecodeError as error:
        raise _index_refusal(wanted, f"its answer can't be read ({error})") from None
    found: dict[str, set[str]] = {}
    for package in packages if isinstance(packages, list) else ():
        if not isinstance(package, dict) or not isinstance(package.get("name"), str):
            raise _index_refusal(wanted, "its answer can't be read (a package without a name)")
        found.setdefault(_normalised(package["name"]), set()).update(_wheel_digests(package.get("wheels")))
    return {name: frozenset(digests) for name, digests in found.items()}


def _wheel_digests(wheels: object) -> set[str]:
    """The sha256 of each entry of one package's ``wheels`` list whose file name ends in ``.whl``."""
    digests: set[str] = set()
    for wheel in wheels if isinstance(wheels, list) else ():
        hashes = wheel.get("hashes") if isinstance(wheel, dict) else None
        digest = hashes.get("sha256") if isinstance(hashes, dict) else None
        if isinstance(digest, str) and _file_name(wheel).endswith(".whl"):
            digests.add(digest)
    return digests


def _file_name(wheel: Mapping[str, object]) -> str:
    """The file name of one ``wheels`` entry of a ``pylock.toml``: its ``name``, else the last part of its ``url``
    or ``path``."""
    for key in ("name", "url", "path"):
        value = wheel.get(key)
        if isinstance(value, str) and value:
            return PurePosixPath(unquote(urlsplit(value).path) if key == "url" else value).name
    return ""


def _indexed(
    text: str, wheels: Mapping[str, frozenset[str]], wanted: Mapping[str, str], default_index: str
) -> dict[str, tuple[str, ...]]:
    """The sha256s ``text``, uv's compiled pins, gives each distribution of ``wanted`` that are also the sha256 of
    one of its ``wheels``: it must pin exactly those, each at its wanted version with at least one wheel's sha256
    and none of them the empty file's."""
    try:
        resolved = parse_resolved_set(text, default_index=default_index)
    except ResolvedSetError as error:
        raise _index_refusal(wanted, f"its answer can't be read ({error})") from None
    found = {_normalised(each.name): each for each in resolved}
    if len(found) != len(resolved) or sorted(found) != sorted(wanted):
        raise _index_refusal(wanted, f"it pinned {', '.join(sorted(found)) or 'nothing'}")
    admitted: dict[str, tuple[str, ...]] = {}
    for name, version in wanted.items():
        each = found[name]
        if each.version != version or not each.sha256 or UNPUBLISHED_SHA256 in each.sha256:
            raise _index_refusal(wanted, f"it gave {name} {each.version or 'a URL'} with no usable sha256")
        admitted[name] = tuple(digest for digest in each.sha256 if digest in wheels.get(name, frozenset()))
        if not admitted[name]:
            raise _index_refusal(wanted, f"it gave {name} {version} no wheel with a listed sha256")
    return admitted


def _shown(wanted: Mapping[str, str]) -> str:
    return ", ".join(f"{name} {wanted[name]}" for name in sorted(wanted))


def _index_refusal(wanted: Mapping[str, str], why: str) -> EnvironmentBuildFailure:
    return EnvironmentBuildFailure(
        f"the lock pins {_shown(wanted)} at the unpublished placeholder, and uv's configured index can't stand in "
        f"for them: {why}; nothing was installed",
        state="finished",
        fix=INDEX_FIX,
    )


def installed_manifest(entry: InstalledProvider) -> Path | None:
    """The real path of the manifest ``entry``'s installed distribution ships, or None when the distribution isn't
    installed or has no such file, as an editable install of the checkout has none."""
    try:
        distribution = metadata.distribution(entry.distribution)
    except metadata.PackageNotFoundError:
        return None
    try:
        return Path(str(distribution.locate_file(entry.manifest))).resolve(strict=True)
    except (OSError, RuntimeError):
        return None


def _placeholder_lines(
    builder: EnvironmentBuilder, lock: str, lock_sha256: str, members: Collection[str], where: str
) -> list[re.Match[str]]:
    """The placeholder lines of ``lock``, whose bytes must hash to ``lock_sha256``: none when it pins nothing at the
    placeholder or can't be read (the builder refuses it with its own message), and otherwise one for each such
    pin, each of a distribution of ``members``, which are ``where`` (the refusal's words). Any pin that holds the
    placeholder's sha256 must hold it alone, be its distribution's one pin and be on a line of that form: a pin with
    a real hash beside it would reach ``uv`` unreplaced and unchecked."""
    actual = hashlib.sha256(lock.encode("utf-8")).hexdigest()
    if actual != lock_sha256:
        raise EnvironmentBuildFailure(
            f"the provider's lock has sha256 {actual}, but its manifest pins {lock_sha256}; nothing was installed",
            state="finished",
        )
    try:
        resolved = parse_resolved_set(lock, default_index=builder.default_index)
    except ResolvedSetError:
        return []
    marked = [d for d in resolved if UNPUBLISHED_SHA256 in d.sha256]
    pinned = sorted(_normalised(d.name) for d in marked)
    if not pinned:
        return []
    lines = list(_UNPUBLISHED_LINE.finditer(lock))
    outside = sorted({name for name in pinned if name not in members})
    if outside:
        raise EnvironmentBuildFailure(
            f"the lock pins {', '.join(outside)} at the unpublished placeholder, and only "
            f"{', '.join(sorted(members))} are {where} for this provider",
            state="finished",
        )
    problem = placeholder_form_problem(lock, resolved)
    if problem is not None:
        raise EnvironmentBuildFailure(problem, state="finished")
    return lines


def placeholder_form_problem(lock: str, resolved: Collection[ResolvedDistribution]) -> str | None:
    """Why the pins of ``lock`` (parsed as ``resolved``) that hold the placeholder's sha256 aren't of the one form
    the runtime replaces, or None when they are (or there are none): each must hold that sha256 alone, be its
    distribution's one pin and be on a physical line of its own, ``<name>==<version> --hash=sha256:<the empty
    file's>``. ``check-dist`` reads a release's kernel locks with it, so it passes only a lock the host starts."""
    marked = [d for d in resolved if UNPUBLISHED_SHA256 in d.sha256]
    pinned = sorted(_normalised(d.name) for d in marked)
    if not pinned:
        return None
    named = [_normalised(d.name) for d in resolved]
    lines = sorted(_normalised(m["name"]) for m in _UNPUBLISHED_LINE.finditer(lock))
    if (
        any(d.sha256 != (UNPUBLISHED_SHA256,) for d in marked)
        or any(named.count(name) != 1 for name in pinned)
        or lines != pinned
    ):
        return (
            f"the lock pins {', '.join(sorted(set(pinned)))} at the unpublished placeholder, each of which must "
            "be its one pin, on a line of its own, with no other hash: <name>==<version> --hash=sha256:<the "
            "empty file's>"
        )
    return None


_SUMS_LINE = re.compile(r"(?P<sha256>[0-9a-f]{64}) [ *](?P<name>[^/\\]+)")


def _listed_sums(wheelhouse: Path) -> dict[str, str]:
    """Each file the wheelhouse's ``SHA256SUMS`` lists, by name, with its sha256. Refuses a list that is missing,
    isn't a regular file (a FIFO is never waited on), is over ``SUMS_CAP``, isn't text, holds a line that isn't
    ``<sha256>  <name>`` or names one file twice."""
    try:
        with _regular(wheelhouse / SUMS_FILE) as handle:
            data = handle.read(SUMS_CAP + 1)
        text = data.decode("utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise _wheelhouse_refusal(f"its {SUMS_FILE} can't be read ({error.__class__.__name__})") from None
    except _NotRegularError:
        raise _wheelhouse_refusal(f"its {SUMS_FILE} isn't a regular file") from None
    if len(data) > SUMS_CAP:
        raise _wheelhouse_refusal(f"its {SUMS_FILE} is over {SUMS_CAP} bytes")
    listed: dict[str, str] = {}
    for line in text.splitlines():
        found = _SUMS_LINE.fullmatch(line)
        if found is None or found["name"] in listed:
            raise _wheelhouse_refusal(f"its {SUMS_FILE} holds a line that isn't one file's <sha256>  <name>")
        listed[found["name"]] = found["sha256"]
    return listed


def _checked_wheel(wheelhouse: Path, listed: Mapping[str, str], name: str, version: str) -> str:
    """The sha256 of the one wheel of ``name`` at ``version`` in ``wheelhouse``, which must be ``listed``'s for it."""
    prefix = f"{_normalised(name).replace('-', '_')}-{version}-"
    wheels = sorted(path for path in wheelhouse.glob(f"{prefix}*.whl") if path.is_file())
    if len(wheels) != 1:
        raise _wheelhouse_refusal(f"it holds {len(wheels)} wheels of {name} {version}, not one")
    wheel = wheels[0]
    try:
        with _regular(wheel) as handle:
            digest = _bounded_digest(handle)
    except _TooLargeError:
        raise _wheelhouse_refusal(f"its {wheel.name} is over {WHEEL_CAP} bytes") from None
    except OSError as error:
        raise _wheelhouse_refusal(f"its {wheel.name} can't be read ({error.__class__.__name__})") from None
    except _NotRegularError:
        raise _wheelhouse_refusal(f"its {wheel.name} isn't a regular file") from None
    if digest == UNPUBLISHED_SHA256:
        raise _wheelhouse_refusal(f"its {wheel.name} is empty, so it can't stand in for the placeholder")
    if listed.get(wheel.name) != digest:
        raise _wheelhouse_refusal(
            f"its {wheel.name} has sha256 {digest}, which its {SUMS_FILE} doesn't list for it"
        )
    return digest


class _TooLargeError(Exception):
    """A wheelhouse wheel past ``WHEEL_CAP``."""


def _bounded_digest(handle: io.BufferedReader) -> str:
    """The sha256 of ``handle``'s bytes, read in chunks and at most ``WHEEL_CAP`` of them: raises ``_TooLargeError``
    on one more byte."""
    digest = hashlib.sha256()
    size = 0
    while chunk := handle.read(min(_WHEEL_CHUNK, WHEEL_CAP + 1 - size)):
        size += len(chunk)
        if size > WHEEL_CAP:
            raise _TooLargeError
        digest.update(chunk)
    return digest.hexdigest()


class _NotRegularError(Exception):
    """A wheelhouse file that isn't a regular file, such as a FIFO, a device or a folder."""


def _regular(path: Path) -> io.BufferedReader:
    """``path`` open for reading, once it is a regular file: it is opened without blocking, so a FIFO with no
    writer is refused at once rather than waited on."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise _NotRegularError(path.name)
        os.set_blocking(fd, True)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def _wheelhouse_refusal(why: str) -> EnvironmentBuildFailure:
    return EnvironmentBuildFailure(
        f"the lock pins benchhand's own wheels at the unpublished placeholder, and the wheelhouse can't stand in "
        f"for them: {why}; nothing was installed",
        state="finished",
    )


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
