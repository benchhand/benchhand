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

``read_lock`` refuses the lock unless its bytes match the manifest's ``lock.sha256``, before it parses anything, so
no install starts from a changed lock. A refusal is spec 010's ``provider-environment-failed`` (FR-025).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from benchhand_core.providers.environments.builder import DEFAULT_INDEX, EnvironmentBuildFailure
from benchhand_core.providers.environments.key import DirectSource, IndexSource, ResolvedDistribution
from benchhand_core.providers.environments.lock import ResolvedSetError, parse_resolved_set

_CODELOAD = re.compile(
    r"^https://codeload\.github\.com/(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+)/tar\.gz/"
    r"(?P<commit>[0-9a-f]{40})$"
)
"""GitHub's commit archive of a full commit id (research R7). Another host serves no archive F4 can pin."""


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
        """The requirements the installer reads: every package with its hashes, and the index it comes from.
        No addon archive is among them."""
        lines = _index_lines(self.packages)
        lines += [_requirement_line(distribution) for distribution in self.packages]
        return "".join(f"{line}\n" for line in lines)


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
    return FreecadLock(tuple(packages), tuple(addons))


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


def _index_lines(packages: tuple[ResolvedDistribution, ...]) -> list[str]:
    sources = [package.source for package in packages if isinstance(package.source, IndexSource)]
    if not sources:
        return []
    source = sources[0]  # one lock has one index source for every pinned package
    lines = [f"--index-url {source.default_index}"]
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
