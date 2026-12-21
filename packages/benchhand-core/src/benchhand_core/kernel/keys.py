# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part key and the assembly key, and when a stored build may stand in for one (spec 016, FR-020, FR-058,
FR-059; research R4, R17).

A key is the ``fingerprints.digest`` of every input the build or the assembly reads, and never of an output path:

- **The part key** covers the request a part is built from, with its ``model.py`` path and its output paths left
  out (the part number, the product name, the model frame, the kernel, the manufacturing state and tolerance, the
  expected solid count, and any field the request gains later), the sha256 of each file of the part's folder but
  ``part.yaml``, as the plan's snapshot copied and hashed it (``part_files``), the pinned font's sha256 when the
  part has text, and the runtime.
- **The assembly key** covers the tree message, the STEP and GLB sha256 of every leaf's geometry, and the runtime
  of the provider that assembles.

The part key is a first filter, not the whole rule. A model can read any file of the plan's snapshot, a shared table
elsewhere under ``design/`` too, by a path relative to its own file, and no part's dependencies are tracked yet. So
a stored part stands in only when, besides its key, the digest of the full input map of the build it was built from
(``inputs_digest``, its record's ``inputs_digest``) equals the current plan's: any change to the record's inputs
builds every part again (FR-020).

The runtime input of both is spec 010's environment key of the provider that builds or assembles (010 FR-030),
which the host gives from the manifest and its lock before it starts the provider. Spec 010 owns the key's rule:
this module asks its accessor for the key and hashes no distribution itself. The key covers the provider's code when
the resolved set it was computed from names the provider's own distribution with its wheel sha256 (``Runtime``),
and only then is a stored result eligible to stand in (``eligible``). The code digest a running provider reports in
its ``initialize`` reply (010 FR-029) is provenance, kept on ``Runtime`` and never read by a key. With no key, or one
that doesn't cover the code, every part and assembly of that provider is built again, and the build reports
``kernel.reuse_unkeyed`` once with the provider's name. An absent key is never a match.

The accessor isn't on ``main`` yet: ``NO_ENVIRONMENT_KEYS``, the stand-in marked ``STUB(bhn-cy83)``, gives no key,
so nothing is reused until spec 010's preflight accessor lands and T025 swaps it in.

A key hit doesn't skip the checks before dispatch: ``decide_reuse`` takes their findings, keeps them, and never
reuses a part that one of them refused (FR-017, FR-020, FR-028, FR-072).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.provider.protocol_schema import ExportTree, KernelPartRequest, PartGeometry
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord

from benchhand_core.providers.environments.key import EnvironmentKey, ResolvedDistribution
from benchhand_core.record.evidence.fingerprints import digest

REUSE_UNKEYED = "kernel.reuse_unkeyed"
PART_RECORD = "part.yaml"
"""The part's record file: the request carries every field of it that a build reads, so its bytes aren't keyed."""
LEFT_OUT_REQUEST_FIELDS = frozenset({"model", "outputs"})
"""The request's paths: where the model is and where the files go. Every other field is keyed, a later one too."""


def primary_step_path(pn: str) -> str:
    """The path, relative to ``build/``, a part's record gives its primary STEP (``step`` in the protocol's
    ``outputs``). The optional ``manufactureStep`` is ``parts/<pn>.manufacture.step``."""
    return f"parts/{pn}.step"


@dataclass(frozen=True)
class ResolvedEnvironment:
    """What spec 010's preflight accessor gives for a provider before it starts: its environment key, and apart
    from it the resolved distributions the key was computed from (010 FR-030; spec 016 FR-072)."""

    key: EnvironmentKey
    distributions: tuple[ResolvedDistribution, ...]


class EnvironmentKeys(Protocol):
    """Spec 010's preflight accessor (bead bhn-cy83): a provider's environment key from its manifest and lock, once
    the interpreter, the platform and the locked wheels are selected, before the environment is built or the
    provider starts."""

    def resolve_environment(self, provider: str) -> ResolvedEnvironment | None:
        """The provider's key and resolved distributions, or None when the host can't give them before it starts
        the provider."""
        ...


class _NoEnvironmentKeys:
    """STUB(bhn-cy83): the stand-in for spec 010's preflight accessor, which isn't on main. It gives no key, so no
    stored part or assembly stands in for a build. T025 replaces it with the accessor."""

    def resolve_environment(self, provider: str) -> ResolvedEnvironment | None:
        del provider
        return None


NO_ENVIRONMENT_KEYS: EnvironmentKeys = _NoEnvironmentKeys()
"""STUB(bhn-cy83): the accessor every caller uses until spec 010's lands."""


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
    keys: EnvironmentKeys = NO_ENVIRONMENT_KEYS,
    *,
    reported_code_digest: str | None = None,
) -> Runtime:
    """The runtime of ``provider``, whose code ships as the distribution ``code_distribution``. Its key is the
    environment key the accessor gives, when the resolved set names that distribution with a wheel sha256: such a
    key covers the code. Otherwise it has no key: no accessor answer, or code installed from a folder, an editable
    install or a VCS source, which has no wheel hash."""
    resolved = keys.resolve_environment(provider)
    if resolved is None:
        return Runtime(provider, None, reported_code_digest)
    wanted = _normalised(code_distribution)
    covered = any(_normalised(dist.name) == wanted and dist.sha256 for dist in resolved.distributions)
    return Runtime(provider, resolved.key.digest if covered else None, reported_code_digest)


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


def part_files(inputs: Mapping[str, str], pn: str) -> dict[str, str]:
    """The sha256 of each file of the part ``pn``'s folder, by its path relative to it, but ``part.yaml``, taken
    from ``inputs``, the plan's digests of its snapshot (``build.Plan.inputs``). Those are the files the snapshot
    copied, by the one junk rule of ``storage.hashing``, so every file a worker can read beside its model is keyed:
    a dot-prefixed one such as ``.cad/dimensions.json`` too, and junk such as ``__pycache__`` never, as the copy
    holds none. It reads no file: the key is of the bytes the plan hashed and the build runs from, never of the live
    tree read again (FR-020)."""
    folder = PurePosixPath("parts", pn)
    found: dict[str, str] = {}
    for path, sha256 in sorted(inputs.items()):
        given = PurePosixPath(path)
        if not given.is_relative_to(folder):
            continue
        relative = given.relative_to(folder)
        if relative.as_posix() != PART_RECORD:
            found[relative.as_posix()] = sha256
    return found


def inputs_digest(inputs: Mapping[str, str]) -> str:
    """The digest of a build's full input map: ``inputs``, the sha256 of every file below ``design/`` by its path,
    as the plan hashed its snapshot and ``build.json`` lists them. A part's record holds the digest of the build it
    was built from, and it stands in only for a build of the same digest (``stands_in``)."""
    return digest({"key": "inputs", "inputs": dict(sorted(inputs.items()))})


def part_key(
    request: KernelPartRequest,
    files: Mapping[str, str],
    runtime: Runtime,
    *,
    font_sha256: str | None = None,
) -> str | None:
    """The part's key, or None when its provider's runtime isn't eligible. ``files`` is ``part_files`` of the plan,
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
    return digest(keyed)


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
    return digest({"key": "assembly", "trees": trees_message, "geometry": leaves, "runtime": runtime.key})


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


def stands_in(stored: PartBuildRecord | None, key: str | None, plan_digest: str, outputs_root: Path) -> bool:
    """Whether a stored part build stands in for building the part again: its key matches, it was built from a
    build whose full input map has the digest ``plan_digest``, the current plan's (``inputs_digest``, computed once
    per plan as ``build.Plan.inputs_digest``), it read back valid with
    the solids its record declared, it lists its primary STEP and a GLB output (FR-058), and every output it names is present
    under ``outputs_root`` and still hashes to its recorded sha256 (FR-020)."""
    if stored is None or not matches(stored.part_key, key):
        return False
    if not matches(stored.inputs_digest, plan_digest):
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
    stored: PartBuildRecord | None,
    key: str | None,
    plan_digest: str,
    outputs_root: Path,
    preflight: Sequence[Finding],
) -> ReuseDecision:
    """Whether the part is reused, for a plan whose full input map has the digest ``plan_digest``, after the checks before dispatch ran on it: the budget, completeness, ``PARAMS``
    and header checks (FR-017, FR-028, FR-072). A key hit never skips them: their findings are kept, and a part one
    of them refused with an error is never reused."""
    refused = any(finding.severity == Severity.error for finding in preflight)
    reused = not refused and stands_in(stored, key, plan_digest, outputs_root)
    return ReuseDecision(reused, tuple(preflight))
