# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The list of FreeCAD versions benchhand knows, ``freecad-versions.toml`` (spec 015, FR-001 to FR-004, FR-014,
FR-054, FR-063; ADR-0005; data-model.md, Supported-version list).

The list ships as package data beside this module, and its shape is ``contracts/env/freecad-versions.tsp``. A read
checks it against that contract and then the rules a schema can't hold: each version is listed once, and each
platform at most once in an entry. A list that fails either is refused with one ``freecad.version_list_invalid``
finding, never an exception, and a refused list offers nothing.

Status governs use (FR-003, FR-054): only a ``supported`` version is offered for the managed download, and the
newest one with a download for the host's platform is the offer (FR-014). A ``candidate`` is under qualification
and never offered; ``deprecated`` and ``removed`` aren't offered either, and a ``removed`` entry stays listed so the
lookup can name it. Each entry's ``checksums_url`` is where FreeCAD publishes each download's sha256; setup never
fetches it, and only the compatibility workflow compares the list with it (FR-063).
"""

from __future__ import annotations

import functools
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from importlib.resources import files
from typing import Any

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.env.freecad_versions_schema import (
    FreecadPlatform,
    FreecadPlatformName,
    FreecadVersion,
    FreecadVersions,
    FreecadVersionStatus,
)
from benchhand_contracts.schema_ids import contract_id
from pydantic import ValidationError

from benchhand_core.record.finding import error

FILE_NAME = "freecad-versions.toml"
SCHEMA_ID = contract_id("env/freecad-versions.schema.json")
VERSION_LIST_INVALID = "freecad.version_list_invalid"
"""A FreeCAD version list that breaks its contract or repeats a version or a platform."""
FIX = "reinstall benchhand; if the shipped list is refused again, report it"


@dataclass(frozen=True)
class VersionList:
    """A read version list: ``versions`` when it was accepted, else None and the finding that refuses it."""

    versions: FreecadVersions | None
    findings: tuple[Finding, ...] = ()

    def find(self, version: str) -> FreecadVersion | None:
        """The entry of ``version``, whatever its status, or None when the list doesn't hold it. A ``removed``
        entry is found, so the lookup can name it (FR-003)."""
        if self.versions is None:
            return None
        return next((entry for entry in self.versions.versions if entry.version == version), None)

    def supported(self) -> list[str]:
        """The versions marked ``supported``, newest first: the list the doctor and the refusals name."""
        if self.versions is None:
            return []
        found = [e.version for e in self.versions.versions if e.status is FreecadVersionStatus.supported]
        return sorted(found, key=version_key, reverse=True)

    def offered(self, platform: FreecadPlatformName) -> list[tuple[FreecadVersion, FreecadPlatform]]:
        """Each ``supported`` version with a download for ``platform``, and that download, newest first. A
        ``candidate``, ``deprecated`` or ``removed`` entry is never among them (FR-003, FR-014, FR-054)."""
        if self.versions is None:
            return []
        found = [
            (entry, download)
            for entry in self.versions.versions
            if entry.status is FreecadVersionStatus.supported
            and (download := download_for(entry, platform)) is not None
        ]
        return sorted(found, key=lambda pair: version_key(pair[0].version), reverse=True)

    def offer(self, platform: FreecadPlatformName) -> tuple[FreecadVersion, FreecadPlatform] | None:
        """The one version the managed download offers on ``platform``: the newest ``supported`` one with a
        download there, or None (FR-014)."""
        offered = self.offered(platform)
        return offered[0] if offered else None


def download_for(entry: FreecadVersion, platform: FreecadPlatformName) -> FreecadPlatform | None:
    """The download ``entry`` lists for ``platform``, or None when its release has none there."""
    return next((download for download in downloads(entry) if download.name is platform), None)


def version_key(version: str) -> tuple[int, ...]:
    """A sort key by number, so 1.10.0 is newer than 1.9.0."""
    return tuple(int(part) for part in version.split("."))


def read_versions(raw: bytes, path: str = FILE_NAME) -> VersionList:
    """The version list in ``raw``, or its refusal as one finding about ``path``: never an exception."""
    try:
        data: Any = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as failure:
        return _refused(path, f"the FreeCAD version list isn't valid TOML: {failure}")
    found = violations(SCHEMA_ID, data)
    if found:
        where = found[0].pointer or "/"
        return _refused(
            path, f"the FreeCAD version list breaks its contract at {where}", pointer=found[0].pointer
        )
    try:
        versions = FreecadVersions.model_validate(data)
    except ValidationError:
        return _refused(path, "the FreeCAD version list breaks its contract")
    if (problem := _repeat(versions)) is not None:
        return _refused(path, problem)
    return VersionList(versions)


@functools.cache
def shipped() -> VersionList:
    """The list that ships with this release, read and checked once per process."""
    try:
        raw = (files("benchhand_core.freecad") / FILE_NAME).read_bytes()
    except OSError as failure:
        return _refused(FILE_NAME, f"the shipped FreeCAD version list can't be read: {failure.strerror}")
    return read_versions(raw)


def downloads(entry: FreecadVersion) -> Sequence[FreecadPlatform]:
    # The generated model types the field as a list or an empty helper model; a validated entry holds a list.
    return entry.platforms if isinstance(entry.platforms, list) else []


def _repeat(versions: FreecadVersions) -> str | None:
    """What the schema can't see: a version listed twice, or a platform twice in one entry."""
    seen: set[str] = set()
    for entry in versions.versions:
        if entry.version in seen:
            return f"the FreeCAD version list lists {entry.version} twice"
        seen.add(entry.version)
        names = [download.name for download in downloads(entry)]
        if len(set(names)) != len(names):
            return f"the FreeCAD version list lists a platform twice for {entry.version}"
    return None


def _refused(path: str, message: str, *, pointer: str | None = None) -> VersionList:
    return VersionList(
        None, (error(VERSION_LIST_INVALID, path, message, pointer=pointer or None, action=FIX),)
    )
