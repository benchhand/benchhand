# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A FreeCAD provider's lock, ``requirements.lock`` (spec 015, FR-020, FR-022, FR-046; ruling D1; data-model.md,
Provider lock).

The lock is a requirements file with a sha256 for every entry, as spec 010's ``parse_resolved_set`` reads one. It
holds two kinds of entry:

- the packages FreeCAD's Python needs, the provider's own and the addons', each an exact pin with the hash of each
  of its wheels. They go to the installer (``site_packages.install_packages``);
- one entry for each addon's commit archive: a direct reference to GitHub's codeload tarball of a full commit, with
  the archive's sha256, such as
  ``freecad-sheetmetal @ https://codeload.github.com/shaise/FreeCAD_SheetMetal/tar.gz/<commit> --hash=sha256:<hex>``.
  The addon fetch reads these itself (T009), and the installer never sees them.

The lock also pins benchhand's own distributions that run under FreeCAD (``benchhand-freecad``,
``benchhand-provider``, ``benchhand-contracts``) at benchhand's exact version (FR-060). In development and CI,
``FreecadLock.with_workspace_wheels`` replaces each of those entries with a wheel built from the workspace member
and its sha256, after the lock's bytes were checked, so the install and the key go through the same builder path.
Only those three distributions are replaced, and a wheel whose sha256 differs from the pin's only while the pin is
the unpublished placeholder (version ``0.0.0``, or the empty file's sha256 the exporter writes). A wheel of another
distribution, of another version, or of other bytes than a released pin's is refused.

``read_lock`` refuses the lock unless its bytes match the manifest's ``lock.sha256``, before it parses anything, so
no install starts from a changed lock. A refusal is spec 010's ``provider-environment-failed`` (FR-025).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from pathlib import Path

from benchhand_core.providers.environments.builder import EnvironmentBuildFailure
from benchhand_core.providers.environments.key import DirectSource, IndexSource, ResolvedDistribution
from benchhand_core.providers.environments.lock import ResolvedSetError, names_index, parse_resolved_set
from benchhand_core.providers.environments.sources import DEFAULT_INDEX

_CODELOAD = re.compile(
    r"^https://codeload\.github\.com/(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+)/tar\.gz/"
    r"(?P<commit>[0-9a-f]{40})$"
)
"""GitHub's commit archive of a full commit id (research R7). Another host serves no archive F4 can pin."""
_WHEEL_NAME = re.compile(r"^(?P<name>[A-Za-z0-9_.]+)-(?P<version>[^-]+)(?:-[^-]+)?-[^-]+-[^-]+-[^-]+\.whl$")
"""A wheel's file name: ``<name>-<version>[-<build>]-<python>-<abi>-<platform>.whl``."""
WORKSPACE_DISTRIBUTIONS = ("benchhand-contracts", "benchhand-freecad", "benchhand-provider")
"""benchhand's own distributions that run under FreeCAD (FR-060): the only entries a workspace wheel replaces."""
PLACEHOLDER_VERSION = "0.0.0"
UNPUBLISHED_SHA256 = hashlib.sha256(b"").hexdigest()
"""The sha256 the exporter pins a workspace distribution at until a release stamps its wheel's: no wheel has it."""


def _normalised(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass(frozen=True)
class WorkspaceWheel:
    """A wheel built from a workspace member, which takes the place of the lock's entry of its distribution in
    development and CI (FR-060): its normalised name and version, from the file name, its path and its sha256."""

    name: str
    version: str
    path: Path
    sha256: str

    @classmethod
    def read(cls, path: Path) -> WorkspaceWheel:
        """The wheel at ``path``, hashed. Refuses a file whose name isn't a wheel's."""
        found = _WHEEL_NAME.match(path.name)
        if found is None:
            raise EnvironmentBuildFailure(f"{path.name} isn't a wheel's file name", state="finished")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return cls(_normalised(found["name"]), found["version"], path.resolve(), digest)

    def entry(self, pinned: ResolvedDistribution) -> ResolvedDistribution:
        """The lock's ``pinned`` entry with this wheel as its source and hash. Refuses a version other than the
        pinned one: the workspace member and the lock must be at one version. Refuses a sha256 the pin doesn't
        name unless the pin is the unpublished placeholder: a released pin is never replaced by other bytes."""
        if self.version != pinned.version:
            raise EnvironmentBuildFailure(
                f"the lock pins {pinned.name} {pinned.version}, but the workspace wheel {self.path.name} is "
                f"{self.version}",
                state="finished",
            )
        unpublished = pinned.version == PLACEHOLDER_VERSION or pinned.sha256 == (UNPUBLISHED_SHA256,)
        if self.sha256 not in pinned.sha256 and not unpublished:
            raise EnvironmentBuildFailure(
                f"the lock pins {pinned.name} {pinned.version} at a released wheel's sha256, and the workspace "
                f"wheel {self.path.name} has another; a released pin isn't replaced",
                state="finished",
            )
        return replace(pinned, sha256=(self.sha256,), source=DirectSource(self.path.as_uri()))


@dataclass(frozen=True)
class AddonArchive:
    """One addon's commit archive, as the lock pins it: the repository url and commit the manifest names, and the
    sha256 the archive's bytes must have. The archive's url is GitHub's codeload tarball of that commit."""

    url: str
    commit: str
    sha256: str


@dataclass(frozen=True)
class FreecadLock:
    """A lock whose bytes matched the manifest: the packages for the installer and the addon archives."""

    packages: tuple[ResolvedDistribution, ...]
    addons: tuple[AddonArchive, ...]
    names_index: bool = True
    """Whether the lock names its own ``--index-url``. A lock that names none gets the configured default index as
    the installer's option (``sources.UvSources.options``), with its credentials, and no ``--index-url`` line."""

    def addon(self, url: str, commit: str) -> AddonArchive:
        """The archive the lock pins for the addon at ``url`` and ``commit``. A missing entry refuses the
        environment (FR-020)."""
        for archive in self.addons:
            if (archive.url, archive.commit) == (url.rstrip("/"), commit):
                return archive
        raise EnvironmentBuildFailure(
            f"the lock pins no commit archive for the addon {url} at {commit}", state="finished"
        )

    def installer_requirements(self) -> str:
        """The requirements the installer reads: every package with its hashes, and the index the lock names, if
        it names one, with its extra indexes and find-links. No addon archive is among them."""
        lines = _index_lines(self.packages, names_index=self.names_index)
        lines += [_requirement_line(distribution) for distribution in self.packages]
        return "".join(f"{line}\n" for line in lines)

    def with_workspace_wheels(self, wheels: tuple[WorkspaceWheel, ...]) -> FreecadLock:
        """This lock with each of ``wheels`` in place of the entry of its distribution (FR-060). A wheel of a
        distribution other than ``WORKSPACE_DISTRIBUTIONS``, of one the lock doesn't pin, or two wheels of one,
        are refused."""
        outside = sorted({wheel.name for wheel in wheels} - set(WORKSPACE_DISTRIBUTIONS))
        if outside:
            raise EnvironmentBuildFailure(
                f"the workspace wheels of {', '.join(outside)} aren't of a workspace distribution; only "
                f"{', '.join(WORKSPACE_DISTRIBUTIONS)} are replaced",
                state="finished",
            )
        by_name: dict[str, WorkspaceWheel] = {}
        for wheel in wheels:
            if wheel.name in by_name:
                raise EnvironmentBuildFailure(f"two workspace wheels of {wheel.name}", state="finished")
            by_name[wheel.name] = wheel
        unpinned = sorted(set(by_name) - {package.name for package in self.packages})
        if unpinned:
            raise EnvironmentBuildFailure(
                f"the lock pins no {', '.join(unpinned)} for a workspace wheel to replace", state="finished"
            )
        packages = tuple(
            by_name[package.name].entry(package) if package.name in by_name else package
            for package in self.packages
        )
        return replace(self, packages=packages)


def read_lock(data: bytes, *, expected_sha256: str, default_index: str = DEFAULT_INDEX) -> FreecadLock:
    """The lock in ``data``, refused unless its sha256 is ``expected_sha256``, the manifest's ``lock.sha256``.
    Every package needs a sha256 (spec 010's parse), and an addon archive exactly one. ``default_index`` is the
    index of a lock that names none, as in spec 010's builder."""
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected_sha256:
        raise EnvironmentBuildFailure(
            f"the provider's lock has sha256 {actual}, but its manifest pins {expected_sha256}; "
            "nothing was installed",
            state="finished",
        )
    try:
        text = data.decode("utf-8")
        resolved = parse_resolved_set(text, default_index=default_index)
    except (UnicodeDecodeError, ResolvedSetError) as error:
        raise EnvironmentBuildFailure(
            f"the provider's lock can't be read: {error}", state="finished"
        ) from None
    packages: list[ResolvedDistribution] = []
    addons: list[AddonArchive] = []
    for distribution in resolved:
        archive = _addon_archive(distribution)
        if archive is None:
            packages.append(distribution)
        else:
            addons.append(archive)
    _refuse_repeated_addons(addons)
    return FreecadLock(tuple(packages), tuple(addons), names_index=names_index(text))


def _addon_archive(distribution: ResolvedDistribution) -> AddonArchive | None:
    """The addon archive ``distribution`` pins, or ``None`` for a package."""
    source = distribution.source
    if not isinstance(source, DirectSource) or (found := _CODELOAD.match(source.url)) is None:
        return None
    if distribution.marker or distribution.extras or len(distribution.sha256) != 1:
        raise EnvironmentBuildFailure(
            f"the lock's addon archive {source.url} needs exactly one sha256, no marker and no extras",
            state="finished",
        )
    url = f"https://github.com/{found['owner']}/{found['repo']}"
    return AddonArchive(url, found["commit"], distribution.sha256[0])


def _refuse_repeated_addons(addons: list[AddonArchive]) -> None:
    seen: set[tuple[str, str]] = set()
    for archive in addons:
        if (archive.url, archive.commit) in seen:
            raise EnvironmentBuildFailure(
                f"the lock pins the addon {archive.url} at {archive.commit} twice", state="finished"
            )
        seen.add((archive.url, archive.commit))


def _index_lines(packages: tuple[ResolvedDistribution, ...], *, names_index: bool) -> list[str]:
    sources = [package.source for package in packages if isinstance(package.source, IndexSource)]
    if not sources:
        return []
    source = sources[0]  # one lock has one index source for every pinned package
    lines = [f"--index-url {source.default_index}"] if names_index else []
    lines += [f"--extra-index-url {index}" for index in source.extra_indexes]
    lines += [f"--find-links {links}" for links in source.find_links]
    return lines


def _requirement_line(distribution: ResolvedDistribution) -> str:
    extras = f"[{','.join(distribution.extras)}]" if distribution.extras else ""
    source = distribution.source
    head = (
        f"{distribution.name}{extras} @ {source.url}"
        if isinstance(source, DirectSource)
        else f"{distribution.name}{extras}=={distribution.version}"
    )
    marker = f" ; {distribution.marker}" if distribution.marker else ""
    hashes = "".join(f" --hash=sha256:{digest}" for digest in distribution.sha256)
    return f"{head}{marker}{hashes}"
