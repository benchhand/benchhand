# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment key (spec 010, FR-030; research R9; security review S4).

The key is the sha256 of the RFC 8785 JSON of every build input: the interpreter's exact version, the platform tag,
the resolved set, and the name and sha256 of each pinned file. The resolved set names each distribution by name,
version, the sha256 of the wheels the install checks and its source, as typed fields: the effective default index
with the extra indexes and find-links in order, or a direct URL. Two providers whose keys are equal share one
environment; a different pinned file or a different wheel hash under equal versions gives another key.

A ``freecad`` environment adds its own inputs under one more field (``FreecadKeyInputs``, spec 015, FR-024, FR-059): the
Python ABI tag, the lock's sha256 and each addon's url and commit. A key without them holds no such field, so the
keys of the other kinds don't change.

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
class AddonRef:
    """An addon of a ``freecad`` environment: its repository url and the full commit the environment holds."""

    url: str
    commit: str


@dataclass(frozen=True)
class FreecadKeyInputs:
    """What a ``freecad`` environment's key covers beyond the resolved set and the pinned files: the ABI tag of
    FreeCAD's Python (``cp311``), the sha256 of the lock's bytes and each addon's url and commit. The FreeCAD
    version and the platform go in the key's interpreter and platform fields."""

    abi: str
    lock_sha256: str
    addons: tuple[AddonRef, ...] = ()


@dataclass(frozen=True)
class EnvironmentKey:
    """The complete key, 64 lowercase hex digits. It names the environment's folder and fills its marker."""

    digest: str

    def __str__(self) -> str:
        return self.digest


NO_SOURCE = IndexSource("")
"""The source of each resolved entry a host gives out of a launch or a preflight: none, so no index, link or
credential leaves the host."""


@dataclass(frozen=True)
class LaunchedEnvironment:
    """The environment the host built and launched a provider's process in: its key, the resolved set it was built
    from, each entry's source blanked (:data:`NO_SOURCE`), and the interpreter's exact version and the platform tag
    the key was computed for, None for an environment with no interpreter of its own. The resolved set is the one
    the builder installed, after any replacement of a lock's placeholder pins, never a second resolution."""

    key: EnvironmentKey
    resolved: tuple[ResolvedDistribution, ...] = ()
    target: tuple[str, str] | None = None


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
    freecad: FreecadKeyInputs | None = None,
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
    payload: dict[str, JsonValue] = {
        "interpreter": interpreter_version,
        "platform": platform_tag,
        "resolved": [_distribution_value(dist) for dist in ordered],
        "files": [{"name": ref.name, "sha256": ref.sha256} for ref in pinned],
    }
    if freecad is not None:
        payload["freecad"] = _freecad_value(freecad)
    return EnvironmentKey(canonical_sha256(payload))


def _freecad_value(inputs: FreecadKeyInputs) -> dict[str, JsonValue]:
    if not inputs.abi or not inputs.lock_sha256:
        raise ValueError("the ABI tag and the lock's sha256 are both part of a freecad key")
    addons = sorted({(addon.url, addon.commit) for addon in inputs.addons})
    listed: list[JsonValue] = [{"url": url, "commit": commit} for url, commit in addons]
    return {"abi": inputs.abi, "lock_sha256": inputs.lock_sha256, "addons": listed}
