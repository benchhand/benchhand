# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``kernel.readback.lock`` and ``kernel.readback``: whether a build can read its print files back (design-v8.7 §6
FDM, C-12; bead bhn-pc07o; PR #1810 review r1).

The print kernel, ``kernel-build123d``, reads each part's 3MF and STL back with lib3mf (``py-lib3mf`` on Linux arm64)
and trimesh. An environment without them writes the files and reads none back, so ``fdm.print_readback`` and each
plate's readback stay ``unknown`` with ``readback.oracle_missing``. rc.11's lock resolved no lib3mf on Linux arm64,
and the doctor said nothing of it.

Two checks say what the doctor knows, and no more:

- ``kernel.readback.lock`` reads the print kernel's lock as discovery found it, with the digest its manifest names
  (``check_lock``), and keeps the distributions whose environment marker holds on this platform, for the interpreter
  the manifest requires: the ones its environment installs. It passes when they hold a lib3mf distribution and
  trimesh, with the versions as facts, fails when they hold either not, skips when the print kernel isn't runnable
  or has no lock, and is unknown when the lock can't be read as its manifest names it, with the fix of each. A lock
  that lists both says what the environment installs, not that the native binding loads.
- ``kernel.readback`` is the readback itself, which only the selected environment can tell: a lib3mf that is locked
  and installed may still fail to load there. No probe in that environment has run, so it is ``unknown`` whenever
  the print kernel is runnable, never ``pass``, and the build names a readback it couldn't run,
  ``build.readback_unavailable``. It is optional, so a doctor that can't probe it doesn't fold its unknown into the
  report's status; the lock check is required.

Neither starts a provider, installs or builds anything (FR-023): each reads one file at most."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck, DoctorFact
from packaging.markers import InvalidMarker, Marker, UndefinedComparison, default_environment

from benchhand_core.env.probe import Probe
from benchhand_core.providers.discovery import DiscoveredProvider, Discovery
from benchhand_core.providers.environments.key import ResolvedDistribution
from benchhand_core.providers.environments.lock import ResolvedSetError, parse_resolved_set
from benchhand_core.providers.inputs import MAX_INPUT_BYTES, InputRoots, check_lock, lock_file
from benchhand_core.providers.inspection import Inspection
from benchhand_core.storage.inside import FileOverCapError, read_regular

__all__ = [
    "CHECK_ID",
    "LOCK_CHECK_ID",
    "PRINT_PROVIDER",
    "KernelReadbackCheck",
    "KernelReadbackLockCheck",
    "ReadbackHost",
]

CHECK_ID = "kernel.readback"
LOCK_CHECK_ID = "kernel.readback.lock"
PRINT_PROVIDER = "kernel-build123d"
"""The kernel provider that exports and reads back the print files (``process_stage.PRINT_KERNEL``)."""
LIB3MF = ("lib3mf", "py-lib3mf")
"""Either distribution gives the ``lib3mf`` binding the readback imports."""
TRIMESH = "trimesh"
_FIX = (
    "Install a benchhand release whose kernel-build123d lock holds lib3mf (py-lib3mf on Linux arm64) and trimesh for "
    "this platform, then run benchhand doctor --warm and build the version again."
)
_AGAIN = "Reinstall benchhand or restore the provider's lock, then run benchhand doctor again."
_PROBE = (
    "Build a version and read its parts' fdm.print_readback: readback.oracle_missing there names an environment "
    "whose lib3mf or trimesh doesn't load."
)
_INDEX = "https://pypi.org/simple"
"""The index a lock without ``--index-url`` resolves from; the check reads names and versions only."""


@runtime_checkable
class ReadbackHost(Protocol):
    """What the check reads of the provider host: its inspection, its discovery and the roots its files are under,
    none of which starts anything."""

    def inspect(self) -> Inspection: ...

    def discover(self) -> Discovery: ...

    @property
    def input_roots(self) -> InputRoots: ...


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _installed(resolved: Sequence[ResolvedDistribution], requires_python: str | None) -> dict[str, str]:
    """The version of each distribution of ``resolved`` whose marker holds here, by normalised name, for the
    interpreter ``requires_python`` pins to a minor version when it does. A marker this platform can't evaluate
    keeps its distribution out."""
    environment = {name: str(value) for name, value in default_environment().items()}
    pinned = re.fullmatch(r"\s*==\s*(\d+\.\d+)(\.\*)?\s*", requires_python or "")
    if pinned is not None:
        environment["python_version"] = pinned.group(1)
    found: dict[str, str] = {}
    for each in resolved:
        try:
            holds = not each.marker or Marker(each.marker).evaluate(environment)
        except (InvalidMarker, UndefinedComparison):
            holds = False
        if holds:
            found[_normal(each.name)] = each.version
    return found


class _PrintKernel:
    """What the two readback checks share: their identity and the print kernel that the host runs, if any."""

    id: str
    title: str
    owner = "kernel-provider"
    required: bool
    probe: Probe | None = None

    def __init__(self, host: ReadbackHost) -> None:
        self._host = host

    def _check(self, status: CheckStatus, **fields: object) -> DoctorCheck:
        identity = {"id": self.id, "title": self.title, "owner": self.owner, "required": self.required}
        return DoctorCheck.model_validate({**identity, "status": status, **fields})

    def _provider(self) -> DiscoveredProvider | None:
        """The print kernel when it is runnable, else None."""
        runnable = any(
            each.name == PRINT_PROVIDER and each.authorization == "runnable"
            for each in self._host.inspect().providers
        )
        if not runnable:
            return None
        return next((each for each in self._host.discover().providers if each.name == PRINT_PROVIDER), None)

    def _not_runnable(self) -> DoctorCheck:
        reason = f"{PRINT_PROVIDER} isn't a runnable provider, so no build exports or reads back print files."
        return self._check(CheckStatus.skip, reason=reason)


class KernelReadbackLockCheck(_PrintKernel):
    """The ``kernel.readback.lock`` source over ``host``: what the print kernel's lock installs here."""

    id = LOCK_CHECK_ID
    title = "Print-kernel lock: readback packages"
    required = True

    def run(self) -> Sequence[DoctorCheck]:
        provider = self._provider()
        return [self._not_runnable() if provider is None else self._locked(provider)]

    def _locked(self, provider: DiscoveredProvider) -> DoctorCheck:
        lock = lock_file(provider, self._host.input_roots)
        if lock is None:
            reason = f"{PRINT_PROVIDER} has no lock, so what its environment installs isn't known before it builds."
            return self._check(CheckStatus.skip, reason=reason)
        refused = check_lock(lock)
        if refused is not None:
            return self._unknown(refused.code)
        try:
            text = read_regular(lock.real, MAX_INPUT_BYTES).decode("utf-8")
            resolved = parse_resolved_set(text, default_index=_INDEX)
        except (OSError, ValueError, FileOverCapError, ResolvedSetError):
            return self._unknown(None)
        requires = getattr(provider.manifest.environment, "requires_python", None)
        return self._judged(_installed(resolved, requires if isinstance(requires, str) else None))

    def _unknown(self, code: str | None) -> DoctorCheck:
        return self._check(
            CheckStatus.unknown,
            reason=f"The lock of {PRINT_PROVIDER} can't be read as its manifest names it.",
            fix=_AGAIN,
            facts=[] if code is None else [DoctorFact(name="code", value=code)],
        )

    def _judged(self, versions: dict[str, str]) -> DoctorCheck:
        lib3mf = next((name for name in LIB3MF if name in versions), None)
        facts = [
            DoctorFact(name=name, value=versions[name]) for name in (lib3mf, TRIMESH) if name in versions
        ]
        missing = [
            name
            for name, found in (("lib3mf", lib3mf is not None), (TRIMESH, TRIMESH in versions))
            if not found
        ]
        if missing:
            reason = (
                f"The {PRINT_PROVIDER} lock installs no {' and no '.join(missing)} on this platform, so a build "
                "reads no print file back and fdm.print_readback stays unknown."
            )
            return self._check(CheckStatus.fail, reason=reason, fix=_FIX, facts=facts)
        reason = (
            f"The {PRINT_PROVIDER} lock lists lib3mf and trimesh for this platform; whether they load is "
            f"{CHECK_ID}'s to tell."
        )
        return self._check(CheckStatus.pass_, reason=reason, facts=facts)


class KernelReadbackCheck(_PrintKernel):
    """The ``kernel.readback`` source over ``host``: the readback in the print kernel's environment, ``unknown``
    until a probe there succeeds, which none does yet."""

    id = CHECK_ID
    title = "Print-file readback"
    required = False

    def run(self) -> Sequence[DoctorCheck]:
        if self._provider() is None:
            return [self._not_runnable()]
        reason = (
            f"Whether lib3mf and trimesh load is known only inside {PRINT_PROVIDER}'s environment, and no probe has "
            f"run there; {LOCK_CHECK_ID} says what its lock installs."
        )
        return [self._check(CheckStatus.unknown, reason=reason, fix=_PROBE)]
