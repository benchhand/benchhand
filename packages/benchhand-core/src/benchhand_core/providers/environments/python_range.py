# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether a provider's ``requires-python`` can meet the CPythons benchhand supports (bhn-yy42e).

A manifest's ``requires-python`` is a PEP 440 specifier set (``>=3.12,<3.14``, ``==3.13.*``), never a bare selector
such as ``3.12``. Whether it leaves any supported CPython is a question about version intervals, which
``packaging`` doesn't answer directly: the check tries the versions where an interval can start or end.
"""

from __future__ import annotations

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import Version

PATCHES = 3
"""Release parts a candidate has: ``3.14`` and ``3.14.0`` are the same version, so each is padded to three."""
LATEST_PATCH = 10_000
"""A micro version no CPython reaches, to stand for 'the end of this minor' where a range ends open."""


class NotPep440(ValueError):
    """A ``requires-python`` that isn't a PEP 440 specifier set."""


def parse_specifiers(requires_python: str) -> SpecifierSet:
    """The PEP 440 specifier set ``requires_python`` holds. The empty string is the empty set, which every Python
    meets. A bare version (``3.12``) or any other text that isn't one is a ``NotPep440``."""
    try:
        return SpecifierSet(requires_python)
    except InvalidSpecifier:
        raise NotPep440(requires_python) from None


def _padded(release: tuple[int, ...]) -> tuple[int, ...]:
    return (*release, *([0] * PATCHES))[: max(PATCHES, len(release))]


def _candidates(declared: SpecifierSet, supported: SpecifierSet) -> set[Version]:
    """The versions to try: each version a clause names, the next micro after it, and the last micro of its minor
    and of the minor before. A set of version intervals that isn't empty holds one of them."""
    found: set[tuple[int, ...]] = set()
    for clause in (*declared, *supported):
        release = _padded(Version(clause.version.removesuffix(".*")).release)
        found.add(release)
        found.add((*release[:-1], release[-1] + 1))
        found.add((*release[:2], LATEST_PATCH))
        if release[1] > 0:
            found.add((release[0], release[1] - 1, LATEST_PATCH))
    return {Version(".".join(map(str, each))) for each in found}


def meets_supported(requires_python: str, supported: str) -> bool:
    """Whether some CPython in ``supported`` satisfies ``requires_python``. Text that isn't PEP 440 passes: the
    manifest check refuses it where it is read, and a caller that built a request by hand gets uv's own refusal."""
    try:
        declared = parse_specifiers(requires_python)
    except NotPep440:
        return True
    limit = SpecifierSet(supported)
    return any(version in declared and version in limit for version in _candidates(declared, limit))
