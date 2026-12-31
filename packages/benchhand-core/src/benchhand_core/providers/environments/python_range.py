# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CPythons benchhand supports, and whether a provider's ``requires-python`` can meet one (bhn-yy42e).

A manifest's ``requires-python`` is a PEP 440 specifier set (``>=3.12,<3.14``, ``==3.13.*``), never a bare selector
such as ``3.12``. Whether it leaves a supported CPython is a question over the versions that exist, not over the
clauses' own endpoints: ``!=3.12.*,<3.13.1`` holds 3.13.0, which no endpoint is, and ``>=3.12.0.1,<3.12.1`` holds no
CPython, though the four-part version 3.12.0.1 fits it. So the check intersects the declared set and the supported
range over the CPython versions uv can select: the ones it lists for download and the ones installed on the host.
``packaging`` decides each version, prereleases included (an installed ``3.14.0rc1`` meets ``==3.14.0rc1``).

This module holds the supported range in one place. The recovery text derives from it, and a test holds it to the
install page's platform table.
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

OLDEST_MINOR = 12
"""The oldest supported CPython, ``3.<this>``."""
NEWEST_MINOR = 14
"""The newest supported CPython, ``3.<this>``: one newer has no wheels for some providers' packages (bhn-k2jkn)."""
SUPPORTED_PYTHON = f">=3.{OLDEST_MINOR},<3.{NEWEST_MINOR + 1}"
"""The CPythons benchhand supports, as the specifier set every provider environment is built within: uv's own pick
is the newest, which can be newer than the install page's platform table."""
SUPPORTED_PYTHON_NAMES = f"3.{OLDEST_MINOR} to 3.{NEWEST_MINOR}"
"""``SUPPORTED_PYTHON`` as a finding says it."""


class NotPep440(ValueError):
    """A ``requires-python`` that isn't a PEP 440 specifier set."""


def parse_specifiers(requires_python: str) -> SpecifierSet:
    """The PEP 440 specifier set ``requires_python`` holds. The empty string is the empty set, which every Python
    meets. A bare version (``3.12``) or any other text that isn't one is a ``NotPep440``. Arbitrary equality
    (``===text``) is a specifier, and is not an error."""
    try:
        return SpecifierSet(requires_python)
    except InvalidSpecifier:
        raise NotPep440(requires_python) from None


def cpython_versions(listing: bytes) -> list[Version] | None:
    """The CPython versions in the output of ``uv python list --output-format json``, or None when it isn't that
    list: not a JSON array of objects. Another implementation's entry (PyPy, GraalPy) and an entry with no version
    PEP 440 reads are left out, for they name no CPython uv could select."""
    try:
        entries = json.loads(listing)
    except ValueError:
        return None
    if not isinstance(entries, list) or not all(isinstance(each, dict) for each in entries):
        return None
    versions = []
    for each in entries:
        if str(each.get("implementation", "")).lower() != "cpython":
            continue
        try:
            versions.append(Version(str(each.get("version", ""))))
        except InvalidVersion:
            continue
    return versions


def meets_supported(
    requires_python: str, versions: Iterable[Version], supported: str = SUPPORTED_PYTHON
) -> bool:
    """Whether some CPython of ``versions`` satisfies both ``requires_python`` and ``supported``, prereleases
    included. Text that isn't PEP 440 passes: the manifest check refuses it where it is read, and a caller that
    built a request by hand gets uv's own refusal. A declared set that holds no version (``===vendor-build``) is
    one no CPython meets."""
    try:
        declared = parse_specifiers(requires_python)
    except NotPep440:
        return True
    limit = SpecifierSet(supported)
    return any(
        declared.contains(version, prereleases=True) and limit.contains(version, prereleases=True)
        for version in versions
    )
