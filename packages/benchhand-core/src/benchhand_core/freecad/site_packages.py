# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lock's packages, installed into an environment's ``site/`` for FreeCAD's Python (spec 015, FR-022, FR-046,
FR-061; research R6).

The installer is ``uv pip install --require-hashes --no-deps --only-binary :all: --target site/`` with FreeCAD's
``--python-version`` and the target ``PythonTags.installer_target`` gives, so it picks, for each pinned distribution, a wheel whose tags
FreeCAD's Python accepts, and checks its sha256. It reads only ``FreecadLock.installer_requirements``, so no addon
archive reaches it. Its package sources are the build's (``sources.UvCall``): ``--no-config`` and, for a lock that
names no index, the configured default index with its credentials as ``UV_DEFAULT_INDEX``, in an environment without
uv's other source variables.

When the install fails, each distribution is tried alone, as a dry run. Those the installer finds no wheel for
under FreeCAD's tags refuse the build with one ``freecad.lock_abi_mismatch`` finding, which names FreeCAD's tag and
each such distribution. Any other failure is spec 010's ``provider-environment-failed`` with the installer's output.
"""

from __future__ import annotations

import tempfile
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.freecad.lock import FreecadLock
from benchhand_core.freecad.python_tags import PythonTags
from benchhand_core.providers.environments.builder import TAIL_BYTES, EnvironmentBuildFailure
from benchhand_core.providers.environments.runner import Bounds, run_tool
from benchhand_core.providers.environments.sources import LOCK_SOURCES, UvCall

LOCK_ABI_MISMATCH = "freecad.lock_abi_mismatch"
DIAGNOSIS_TAIL_BYTES = 65536
NO_MATCHING_WHEEL = "has no wheels with a matching"
"""How uv says a pinned distribution has no wheel for the target's implementation, ABI or platform tag."""


class LockAbiMismatch(EnvironmentBuildFailure):
    """The lock pins distributions with no wheel FreeCAD's Python accepts: one ``freecad.lock_abi_mismatch``
    finding that names FreeCAD's tag and the distributions (FR-046, FR-061)."""

    def __init__(self, tags: PythonTags, distributions: list[str]) -> None:
        names = ", ".join(distributions)
        message = (
            f"the provider's lock has no wheel that FreeCAD's Python {tags.tag} on {tags.platform} accepts for: "
            f"{names}"
        )
        super().__init__(message, state="finished")
        self.finding = Finding(
            code=LOCK_ABI_MISMATCH,
            severity=Severity.error,
            message=message,
            action=f"Lock {names} with wheels for {tags.tag} ({tags.platform}), abi3 or py3-none-any.",
            subject=f"FreeCAD Python {tags.tag}",
        )


def install_packages(  # noqa: PLR0913 - one install's inputs, each keyword-only
    lock: FreecadLock,
    tags: PythonTags,
    site: Path,
    *,
    uv: str,
    bounds: Bounds,
    cwd: Path,
    held_fds: Sequence[int] = (),
    wheelhouse: Path | None = None,
    sources: UvCall = LOCK_SOURCES,
) -> None:
    """Install ``lock``'s packages into ``site`` for the Python ``tags`` describe, from the package sources of the
    build, ``sources``. A lock without packages installs nothing. ``held_fds`` stay open until the installer's group is gone, as for the builder's own tools.
    ``wheelhouse`` is a release candidate's downloaded wheels (``BENCHHAND_WHEELHOUSE``), passed as ``--find-links``
    to the install and to each distribution's diagnostic retry, so benchhand's own pins, which no index has, are
    found by their sha256. It can't change what is installed: each pin's hash names its bytes."""
    if not lock.packages:
        return
    code, output = _run(
        lock.installer_requirements(),
        tags,
        site,
        uv=uv,
        bounds=bounds,
        cwd=cwd,
        held_fds=held_fds,
        wheelhouse=wheelhouse,
        sources=sources,
    )
    if code == 0:
        return
    mismatched = [
        package.name
        for package in lock.packages
        if _has_no_wheel(
            replace(lock, packages=(package,), addons=()), tags, uv, bounds, cwd, wheelhouse, sources
        )
    ]
    if mismatched:
        raise LockAbiMismatch(tags, mismatched)
    raise EnvironmentBuildFailure(
        f"uv pip install ended with status {code} while it installed the lock for FreeCAD's Python {tags.tag}",
        state="finished",
        output=output,
    )


def installer_command(  # noqa: PLR0913 - one installer command's inputs, each keyword-only after the paths
    uv: str,
    tags: PythonTags,
    site: Path,
    requirements: Path,
    *,
    dry_run: bool = False,
    wheelhouse: Path | None = None,
    sources: UvCall = LOCK_SOURCES,
) -> list[str]:
    """The installer's argument list for ``requirements``, installing into ``site`` for FreeCAD's Python, with the
    options of its package sources ``sources`` and ``wheelhouse`` as a ``--find-links`` location when there is one.
    It runs with ``tags.installer_target().env`` in the environment of ``sources``."""
    target = tags.installer_target()
    command = [
        uv,
        "pip",
        "install",
        *sources.options,
        "--require-hashes",
        "--no-deps",
        "--only-binary",
        ":all:",
    ]
    command += ["--target", str(site), "--python-version", tags.python_version, *target.options]
    if wheelhouse is not None:
        command += ["--find-links", str(wheelhouse)]
    return [*command, *(["--dry-run"] if dry_run else []), "-r", str(requirements)]


def _run(  # noqa: PLR0913 - one installer run's inputs
    text: str,
    tags: PythonTags,
    site: Path,
    *,
    uv: str,
    bounds: Bounds,
    cwd: Path,
    dry_run: bool = False,
    held_fds: Sequence[int] = (),
    wheelhouse: Path | None = None,
    sources: UvCall = LOCK_SOURCES,
) -> tuple[int, bytes]:
    with tempfile.TemporaryDirectory(prefix="benchhand-freecad-install-") as scratch:
        requirements = Path(scratch, "requirements.txt")
        requirements.write_text(text, encoding="utf-8")
        command = installer_command(
            uv, tags, site, requirements, dry_run=dry_run, wheelhouse=wheelhouse, sources=sources
        )
        try:
            return run_tool(
                command,
                cwd=cwd,
                bounds=bounds,
                tail_bytes=DIAGNOSIS_TAIL_BYTES if dry_run else TAIL_BYTES,
                env=sources.environ(tags.installer_target().env),
                inherit=False,
                held_fds=held_fds,
            )
        except OSError as error:
            raise EnvironmentBuildFailure(f"can't run {uv!r}: {error}", state="finished") from None


def _has_no_wheel(  # noqa: PLR0913 - one diagnostic run's inputs
    alone: FreecadLock,
    tags: PythonTags,
    uv: str,
    bounds: Bounds,
    cwd: Path,
    wheelhouse: Path | None,
    sources: UvCall,
) -> bool:
    """Whether the installer, given the lock ``alone`` of one package and the same ``wheelhouse`` and ``sources``,
    finds no wheel for FreeCAD's tags."""
    text = alone.installer_requirements()
    with tempfile.TemporaryDirectory(prefix="benchhand-freecad-dry-") as scratch:
        code, output = _run(
            text,
            tags,
            Path(scratch, "site"),
            uv=uv,
            bounds=bounds,
            cwd=cwd,
            dry_run=True,
            wheelhouse=wheelhouse,
            sources=sources,
        )
    return code != 0 and NO_MATCHING_WHEEL in output.decode("utf-8", "replace")
