# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part key and the assembly key, and when a stored build may stand in for one (spec 016, FR-020, FR-058,
FR-059; research R4, R17).

A key is the ``middleware.digest.sorted_json_sha256`` of every input the build or the assembly reads, and never of an output path:

- **The part key** covers the request a part is built from, with its ``model.py`` path and its output paths left
  out (the part number, the product name, the model frame, the kernel, the manufacturing state and tolerance, the
  expected solid count, and any field the request gains later), the sha256 of each file of the part's folder but
  ``part.yaml`` and metadata, the pinned font's sha256 when the part has text, and the runtime.
- **The assembly key** covers the tree message, the STEP and GLB sha256 of every leaf's geometry, and the runtime
  of the provider that assembles.

The runtime input of both is spec 010's environment key of the provider that builds or assembles (010 FR-030),
which the host's preflight accessor, ``ProviderHost.preflight``, gives from the manifest and its lock before it
starts the provider. Spec 010 owns the key's rule: this module asks the accessor for the key and hashes no
distribution itself. The key covers the provider's code when the pinned distributions the key was computed from name
the provider's own distribution with a wheel sha256 and the launch command is that distribution's own entry point
(``python -m <module>``, nothing more; bead bhn-3wzdq), whose pin applies to the target, which the host runs with
the project root off the import path and whose installed files, once built, list the module (``Preflight``), and only
then is a stored result eligible to
stand in (``eligible``). A key computed from a lock that still holds a placeholder pin, the unpublished sha256 or
version a host fills with a workspace or a release wheel before it builds, covers no code: the environment the host
launches has another key, so nothing is keyed, stored or reused under it. The code digest a running provider
reports in its ``initialize`` reply (010 FR-029) is provenance, kept on ``Runtime`` and never read by a key. With no
key, because the accessor refuses with a ``ProviderFailure``, or with one that doesn't cover the code, every part
and assembly of that provider is built again, and the build reports ``kernel.reuse_unkeyed`` once with the
provider's name. An absent key is never a match.

A key hit doesn't skip the checks before dispatch: ``decide_reuse`` takes their findings, keeps them, and never
reuses a part that one of them refused (FR-017, FR-020, FR-028, FR-072).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.provider.protocol_schema import ExportTree, KernelPartRequest, PartGeometry
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord

from benchhand_core.freecad.lock import PLACEHOLDER_VERSION, UNPUBLISHED_SHA256
from benchhand_core.kernel.header import TargetEnvironment, applied_lock
from benchhand_core.middleware.digest import sorted_json_sha256
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.host import PinnedDistribution, Preflight

REUSE_UNKEYED = "kernel.reuse_unkeyed"
PART_RECORD = "part.yaml"
"""The part's record file: the request carries every field of it that a build reads, so its bytes aren't keyed."""
LEFT_OUT_REQUEST_FIELDS = frozenset({"model", "outputs", "sources"})
"""The request's paths: where the model is, where its sources are staged and where the files go. Every other field is keyed, a later one too."""


def primary_step_path(pn: str) -> str:
    """The path, relative to ``build/``, a part's record gives its primary STEP (``step`` in the protocol's
    ``outputs``). The optional ``manufactureStep`` is ``parts/<pn>.manufacture.step``."""
    return f"parts/{pn}.step"


def primary_glb_path(pn: str) -> str:
    """The path, relative to ``build/``, a part's record gives its GLB (``glb`` in the protocol's ``outputs``)."""
    return f"parts/{pn}.glb"


class EnvironmentKeys(Protocol):
    """Spec 010's preflight accessor, as ``ProviderHost`` serves it: a provider's environment key and the pinned
    distributions it covers, from its manifest and lock, before the environment is built or the provider starts."""

    def preflight(self, name: str) -> Preflight:
        """The provider's key and pinned distributions; ``ProviderFailure`` when the host can't give them."""
        ...


@runtime_checkable
class InputCheck(Protocol):
    """The host's per-call input check, as ``ProviderHost.check_inputs`` serves it: the refusal
    ``infra.provider.manifest_changed`` once a settings or manifest file discovery read changed, else None. An
    accessor that serves it is asked again before each stage's reuse, so an edit made while the build runs keeps a
    later stage from reusing under the key preflight gave at its start (bead bhn-fy5lh)."""

    def check_inputs(self) -> ProviderFailure | None:
        """None while every input discovery read holds the same bytes, else the refusal."""
        ...


@runtime_checkable
class Admitting(Protocol):
    """The host's admission barrier, as ``ProviderHost.admit`` serves it (bead bhn-krsec): a build runs inside one
    admission, so the host adopts no change to how a provider starts until the build ends, and every lease, lookup,
    store and solver credit of the build is of one launch of each provider."""

    def admit(self) -> AbstractContextManager[None]:
        """One admission for the block; raises ``ProviderFailure`` when the host refuses it."""
        ...


@runtime_checkable
class ProviderLaunches(Protocol):
    """The launch digest of each runnable provider of the host's snapshot now, as ``ProviderHost.launch_digests``
    serves it (``providers/snapshot.py``). A build reads them once inside its admission (``Admitting``), which they
    hold for, and keys each part with the digests of the providers it names (``part_key.KeyInputs.launches``)."""

    def launch_digests(self) -> Mapping[str, str]:
        """The launch digest of each runnable provider, by name."""
        ...


@runtime_checkable
class LockCheck(Protocol):
    """The host's lock check, as ``ProviderHost.check_locks`` serves it: the refusal of the first lock of the
    providers named that no longer holds the bytes its manifest's sha256 names, else None. An accessor that serves
    it is asked before a part is looked up in the part cache, for each provider the part's key names, so a part
    stored under a key resolved from a lock since changed or removed is neither reused nor stored again under it
    (bead bhn-qmn20)."""

    def check_locks(self, names: Collection[str]) -> ProviderFailure | None:
        """None while the lock of each of ``names`` holds the bytes it named, else the refusal."""
        ...


@dataclass(frozen=True)
class Runtime:
    """A provider's runtime as the reuse keys read it: its name, and the digest of its environment key when that key
    covers the provider's code, else None. ``reported_code_digest`` is the code digest of its ``initialize`` reply,
    provenance only: no key reads it (010 FR-029)."""

    provider: str
    key: str | None
    reported_code_digest: str | None = None


def _normalised(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def runtime(
    provider: str,
    code_distribution: str,
    keys: EnvironmentKeys,
    *,
    reported_code_digest: str | None = None,
) -> Runtime:
    """The runtime of ``provider``, whose code ships as the distribution ``code_distribution``. Its key is the
    environment key the accessor gives, when its pinned distributions name that distribution with a wheel sha256:
    such a key covers the code. Otherwise it has no key: the accessor refused, or the code is installed from a
    folder, an editable install or a VCS source, which has no wheel hash."""
    try:
        resolved = keys.preflight(provider)
    except ProviderFailure:
        return Runtime(provider, None, reported_code_digest)
    return runtime_of(provider, code_distribution, resolved, reported_code_digest=reported_code_digest)


def runtime_of(
    provider: str,
    code_distribution: str,
    resolved: Preflight | None,
    *,
    reported_code_digest: str | None = None,
) -> Runtime:
    """The runtime of ``provider`` from the accessor's answer ``resolved``, or None when it refused: the rule of
    :func:`runtime`, for a caller that keeps the answer too. An answer with a placeholder pin has no key, and so has
    one whose launch command isn't the code distribution's own entry point (:func:`runs_distribution`): the key
    covers the pinned wheels and not the command, so a key over the wheel credits only a launch that runs it. The
    host must also run that launch with the project root off the import path (``Preflight.safe_path``), the pin's
    marker must apply to the target, and a built environment's installed files must list the module
    (``Preflight.module_owned``)."""
    if resolved is None or any(_placeholder(each) for each in resolved.distributions):
        return Runtime(provider, None, reported_code_digest)
    covered = (
        _pinned_here(resolved, _normalised(code_distribution))
        and runs_distribution(resolved.module, code_distribution)
        and resolved.safe_path
        and resolved.module_owned is not False
    )
    return Runtime(provider, resolved.key.digest if covered else None, reported_code_digest)


def _pinned_here(resolved: Preflight, wanted: str) -> bool:
    """Whether ``resolved`` pins ``wanted`` with a wheel sha256 and, when the host gave the resolved set, that
    distribution's entry applies to the target: a pin whose marker excludes the target, or that the target can't
    decide, installs no wheel there, so it covers no code (bead bhn-3wzdq)."""
    if not any(_normalised(dist.name) == wanted and dist.sha256 for dist in resolved.distributions):
        return False
    if not resolved.resolved:
        return True  # the host gave the pins alone, which carry no marker
    entries = [each for each in resolved.resolved if _normalised(each.name) == wanted]
    if resolved.target is None:
        return len(entries) == 1 and not entries[0].marker
    applied = applied_lock(entries, TargetEnvironment(*resolved.target))
    return wanted in applied.entries and wanted not in applied.undecided


def runs_distribution(module: str | None, code_distribution: str) -> bool:
    """Whether ``module``, the module the launch runs (``Preflight.module``), is the entry point of
    ``code_distribution`` and nothing else: ``python -m <module>``, the module the distribution's normalised name
    gives (``benchhand-kernel`` runs ``benchhand_kernel``), with no interpreter option and no argument. Any other
    launch, a script file, ``-c``, another module or an argument the key doesn't cover, may run code the pinned
    wheel doesn't hold, so its key covers no code (bead bhn-3wzdq)."""
    return module == _normalised(code_distribution).replace("-", "_")


def _placeholder(pinned: PinnedDistribution) -> bool:
    """Whether ``pinned`` is a placeholder pin the host replaces before it builds the environment, so the key it
    went into isn't the key of the environment that runs."""
    return UNPUBLISHED_SHA256 in pinned.sha256 or pinned.version == PLACEHOLDER_VERSION


def eligible(runtime: Runtime) -> bool:
    """Whether a stored result of this provider may stand in for a build: the one rule of both caches (R4)."""
    return runtime.key is not None


def reuse_unkeyed(runtime: Runtime) -> Finding | None:
    """The finding a build reports once for a provider whose stored results can't stand in, or None."""
    if eligible(runtime):
        return None
    return Finding(
        code=REUSE_UNKEYED,
        severity=Severity.info,
        subject=runtime.provider,
        message=f"{runtime.provider}: the host has no environment key that covers its code, so nothing it built "
        "is reused and each of its parts is built again",
    )


def lock_unkeyed(provider: str, failure: ProviderFailure) -> Finding:
    """The finding a build reports once for ``provider`` when its lock no longer holds the bytes the key of its
    stored results was resolved from (``LockCheck``): no part keyed by it is reused or stored under that key, and
    each is built again."""
    return Finding(
        code=REUSE_UNKEYED,
        severity=Severity.info,
        subject=provider,
        message=f"{provider}: {failure.message}, so nothing stored under its environment key is reused or stored, "
        "and each of its parts is built again",
    )


def export_unkeyed(provider: str, pns: Sequence[str]) -> Finding:
    """The finding a build reports once for the print exporter ``provider`` when it exported the print files of
    ``pns`` in another environment than the key their key documents hold, or in one the host reported no key of:
    those parts are neither stored nor keyed."""
    return Finding(
        code=REUSE_UNKEYED,
        severity=Severity.info,
        subject=provider,
        message=f"{provider}: the host launched it for the print files of {', '.join(pns)} in another environment "
        "than the one their key holds, or reported none, so those parts aren't stored or keyed",
    )


def _is_metadata(relative: Path) -> bool:
    parts = relative.parts
    return relative.as_posix() == PART_RECORD or any(
        part.startswith(".") or part == "__pycache__" for part in parts
    )


def part_files(folder: Path) -> dict[str, str]:
    """The sha256 of each file of a part's folder, by its path relative to it, but ``part.yaml`` and metadata: a
    file or folder whose name starts with ``.``, and ``__pycache__``."""
    found: dict[str, str] = {}
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder)
        if _is_metadata(relative) or not path.is_file():
            continue
        with path.open("rb") as file:
            found[relative.as_posix()] = hashlib.file_digest(file, "sha256").hexdigest()
    return found


def part_key(
    request: KernelPartRequest,
    files: Mapping[str, str],
    runtime: Runtime,
    *,
    font_sha256: str | None = None,
) -> str | None:
    """The part's key, or None when its provider's runtime isn't eligible. ``files`` is ``part_files`` of its folder,
    and ``font_sha256`` the pinned font's sha256, given only when the part has text."""
    if not eligible(runtime):
        return None
    built_from = {
        name: value
        for name, value in request.model_dump(mode="json", by_alias=True, exclude_none=True).items()
        if name not in LEFT_OUT_REQUEST_FIELDS
    }
    keyed: dict[str, Any] = {
        "key": "part",
        "request": built_from,
        "files": dict(sorted(files.items())),
        "runtime": runtime.key,
    }
    if font_sha256 is not None:
        keyed["font_sha256"] = font_sha256
    return sorted_json_sha256(keyed)


def assembly_key(
    trees: Sequence[ExportTree], geometry: Iterable[PartGeometry], runtime: Runtime
) -> str | None:
    """The assembly's key, over the tree message, every leaf's STEP and GLB sha256 and the assembling provider's
    runtime, or None when that runtime isn't eligible. The geometry's paths and its source are left out: a reused
    part and a built one with the same bytes assemble the same."""
    if not eligible(runtime):
        return None
    leaves = sorted(
        ({"pn": each.pn, "step": each.step.sha256, "glb": each.glb.sha256} for each in geometry),
        key=lambda leaf: leaf["pn"],
    )
    trees_message = [tree.model_dump(mode="json", by_alias=True, exclude_none=True) for tree in trees]
    return sorted_json_sha256(
        {"key": "assembly", "trees": trees_message, "geometry": leaves, "runtime": runtime.key}
    )


def matches(stored: str | None, current: str | None) -> bool:
    """Whether a stored key matches the current one. An absent key on either side is never a match."""
    return stored is not None and current is not None and stored == current


def _holds(root: Path, relative: str, sha256: str) -> bool:
    path = root / relative
    try:
        if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
            return False
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest() == sha256
    except OSError:
        return False


def _lists_mandatory_outputs(stored: PartBuildRecord) -> bool:
    """Whether the record lists the part's primary STEP, by its path ``parts/<pn>.step`` (a manufacturing STEP,
    ``parts/<pn>.manufacture.step``, is a different role and doesn't count), and a GLB."""
    paths = [output.path for output in stored.outputs]
    return primary_step_path(stored.pn) in paths and any(path.endswith(".glb") for path in paths)


def stands_in(stored: PartBuildRecord | None, key: str | None, outputs_root: Path) -> bool:
    """Whether a stored part build stands in for building the part again: its key matches, it read back valid with
    the solids its record declared, it lists its primary STEP and a GLB output (FR-058), and every output it names is present
    under ``outputs_root`` and still hashes to its recorded sha256 (FR-020)."""
    if stored is None or not matches(stored.part_key, key):
        return False
    if not (stored.readback.valid and stored.readback.solids_match):
        return False
    if not _lists_mandatory_outputs(stored):
        return False
    return all(_holds(outputs_root, output.path, output.sha256) for output in stored.outputs)


@dataclass(frozen=True)
class ReuseDecision:
    """Whether a part is reused, and the findings the checks before dispatch gave it, kept either way."""

    reused: bool
    findings: tuple[Finding, ...]


def decide_reuse(
    stored: PartBuildRecord | None, key: str | None, outputs_root: Path, preflight: Sequence[Finding]
) -> ReuseDecision:
    """Whether the part is reused, after the checks before dispatch ran on it: the budget, completeness, ``PARAMS``
    and header checks (FR-017, FR-028, FR-072). A key hit never skips them: their findings are kept, and a part one
    of them refused with an error is never reused."""
    refused = any(finding.severity == Severity.error for finding in preflight)
    reused = not refused and stands_in(stored, key, outputs_root)
    return ReuseDecision(reused, tuple(preflight))
