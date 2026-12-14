# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment key (spec 010, FR-030; research R9; security review S4).

The key is the sha256 of the RFC 8785 JSON of every build input: the interpreter's exact version, the platform tag,
the resolved set, and the name and sha256 of each pinned file. The resolved set names each distribution by name,
version, the sha256 of the wheels the install checks and its source. Two providers whose keys are equal share one
environment; a different pinned file or a different wheel hash under equal versions gives another key.

The key never reads the declared dependencies, so declaring them in another order can't change it: it reads the
resolved set, which is sorted here.
"""

from __future__ import annotations

import sysconfig
from dataclasses import dataclass

from benchhand_contracts import ProviderManifest
from pydantic import JsonValue

from benchhand_core.middleware.digest import canonical_sha256


@dataclass(frozen=True)
class ResolvedDistribution:
    """One distribution of the resolved set: its normalised name, its exact version ('' for a direct URL), the
    sha256 of each wheel the install accepts, the source it comes from and the environment marker ('' for none)."""

    name: str
    version: str
    sha256: tuple[str, ...]
    source: str
    marker: str = ""


@dataclass(frozen=True)
class PinnedFileRef:
    """A pinned file the manifest lists: its name in the environment's files folder and the sha256 it must have."""

    name: str
    sha256: str


@dataclass(frozen=True)
class EnvironmentKey:
    """The complete key, 64 lowercase hex digits. It names the environment's folder and fills its marker."""

    digest: str

    def __str__(self) -> str:
        return self.digest


def host_platform_tag() -> str:
    """The platform tag of this interpreter, such as linux-x86_64."""
    return sysconfig.get_platform()


def pinned_files(manifest: ProviderManifest) -> tuple[PinnedFileRef, ...]:
    """The pinned files a manifest lists, as the key and the reuse check read them; none for a ``system`` provider."""
    listed = getattr(manifest.environment, "files", None) or []
    return tuple(PinnedFileRef(pinned.name, pinned.sha256) for pinned in listed)


def _distribution_value(dist: ResolvedDistribution) -> dict[str, JsonValue]:
    hashes: list[JsonValue] = [*sorted(set(dist.sha256))]
    return {
        "name": dist.name,
        "version": dist.version,
        "sha256": hashes,
        "source": dist.source,
        "marker": dist.marker,
    }


def environment_key(
    interpreter_version: str,
    platform_tag: str,
    resolved: tuple[ResolvedDistribution, ...] | list[ResolvedDistribution],
    files: tuple[PinnedFileRef, ...] | list[PinnedFileRef] = (),
) -> EnvironmentKey:
    """The key of one environment. resolved and files may come in any order. A distribution without a wheel
    hash, or a name that repeats, can't be keyed: the key must tell two wheels apart (FR-030)."""
    if not interpreter_version or not platform_tag:
        raise ValueError("the interpreter version and the platform tag are both part of the key")
    for dist in resolved:
        if not dist.sha256:
            raise ValueError(f"the distribution {dist.name} has no wheel sha256")
    ordered = sorted(resolved, key=lambda dist: (dist.name, dist.marker))
    names = [(dist.name, dist.marker) for dist in ordered]
    if len(set(names)) != len(names):
        raise ValueError("a distribution appears twice in the resolved set")
    pinned = sorted(files, key=lambda ref: ref.name)
    if len({ref.name for ref in pinned}) != len(pinned):
        raise ValueError("a pinned file name appears twice")
    payload: JsonValue = {
        "interpreter": interpreter_version,
        "platform": platform_tag,
        "resolved": [_distribution_value(dist) for dist in ordered],
        "files": [{"name": ref.name, "sha256": ref.sha256} for ref in pinned],
    }
    return EnvironmentKey(canonical_sha256(payload))
