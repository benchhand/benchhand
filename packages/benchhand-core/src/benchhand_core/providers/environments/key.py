# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment key (spec 010, FR-030; research R9; security review S4).

The key is the sha256 of the RFC 8785 JSON of every build input: the interpreter's exact version, the platform tag,
the resolved set, and the name and sha256 of each pinned file. The resolved set names each distribution by name,
version, the sha256 of the wheels the install checks and its source, as typed fields: the effective default index
with the extra indexes and find-links in order, or a direct URL. Two providers whose keys are equal share one
environment; a different pinned file or a different wheel hash under equal versions gives another key.

The key never reads the declared dependencies, so declaring them in another order can't change it: it reads the
resolved set, which is sorted here.
"""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts import ProviderManifest
from pydantic import JsonValue

from benchhand_core.middleware.digest import canonical_sha256


@dataclass(frozen=True)
class IndexSource:
    """Where an index install looks for a distribution: the effective default index (the lock's ``--index-url``,
    else the one uv is configured with), then each extra index and each find-links location, in the lock's order."""

    default_index: str
    extra_indexes: tuple[str, ...] = ()
    find_links: tuple[str, ...] = ()


@dataclass(frozen=True)
class DirectSource:
    """A distribution installed from one direct URL, which no index setting changes."""

    url: str


Source = IndexSource | DirectSource


@dataclass(frozen=True)
class ResolvedDistribution:
    """One distribution of the resolved set: its normalised name, its exact version ('' for a direct URL), the
    sha256 of each wheel the install accepts, the source it comes from, the environment marker ('' for none) and the
    requested extras, normalised and sorted."""

    name: str
    version: str
    sha256: tuple[str, ...]
    source: Source
    marker: str = ""
    extras: tuple[str, ...] = ()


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


def pinned_files(manifest: ProviderManifest) -> tuple[PinnedFileRef, ...]:
    """The pinned files a manifest lists, as the key and the reuse check read them; none for a ``system`` provider."""
    listed = getattr(manifest.environment, "files", None) or []
    return tuple(PinnedFileRef(pinned.name, pinned.sha256) for pinned in listed)


def _source_value(source: Source) -> dict[str, JsonValue]:
    """The source as typed fields, each list in the order the install reads it. No field is joined into another,
    so two different sources can't give one value."""
    if isinstance(source, DirectSource):
        if not source.url:
            raise ValueError("a direct URL source needs its URL")
        return {"type": "url", "url": source.url}
    if not source.default_index:
        raise ValueError("an index source needs its effective default index")
    extra: list[JsonValue] = [*source.extra_indexes]
    links: list[JsonValue] = [*source.find_links]
    return {
        "type": "index",
        "default_index": source.default_index,
        "extra_indexes": extra,
        "find_links": links,
    }


def _distribution_value(dist: ResolvedDistribution) -> dict[str, JsonValue]:
    hashes: list[JsonValue] = [*sorted(set(dist.sha256))]
    return {
        "name": dist.name,
        "version": dist.version,
        "sha256": hashes,
        "source": _source_value(dist.source),
        "marker": dist.marker,
        "extras": [*sorted(set(dist.extras))],
    }


def environment_key(
    interpreter_version: str,
    platform_tag: str,
    resolved: tuple[ResolvedDistribution, ...] | list[ResolvedDistribution],
    files: tuple[PinnedFileRef, ...] | list[PinnedFileRef] = (),
) -> EnvironmentKey:
    """The key of one environment. ``resolved`` and ``files`` may come in any order. A distribution without a wheel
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
