# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release tags and the versions they give (docs/release/candidates.md).

A candidate tag is ``rc/vX.Y.Z-rc.N``, a stable tag ``vX.Y.Z``. The tag is the only source of a package
version: the committed ``pyproject.toml`` files keep ``0.0.0``, and the release workflow stamps the tag's
Python version into its own checkout before it builds. Contract versions are separate: each published
schema carries its own ``x-version`` (docs/contract/versioning.md).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# SemVer forbids a leading zero in a numeric field, and \d would also accept non-ASCII digits.
_NUM = r"(?:0|[1-9][0-9]*)"
_BASE = rf"(?P<base>{_NUM}\.{_NUM}\.{_NUM})"
RC_TAG = re.compile(rf"rc/v{_BASE}-rc\.(?P<n>[1-9][0-9]*)")
STABLE_TAG = re.compile(rf"v{_BASE}")

RC, STABLE = "rc", "stable"


@dataclass(frozen=True)
class Tag:
    """A parsed release tag."""

    name: str
    kind: str  # RC or STABLE
    base: str  # X.Y.Z
    candidate: int | None  # N of a candidate, None on a stable tag

    @property
    def python_version(self) -> str:
        """The PEP 440 version the tag's wheels carry: ``X.Y.ZrcN`` or ``X.Y.Z``."""
        return self.base if self.candidate is None else f"{self.base}rc{self.candidate}"

    @property
    def prerelease(self) -> bool:
        return self.kind == RC


def parse_tag(name: str) -> Tag:
    """Parse a whole tag name. Raises ``ValueError`` on any other text, a ref prefix included."""
    rc = RC_TAG.fullmatch(name)
    if rc is not None:
        return Tag(name, RC, rc["base"], int(rc["n"]))
    stable = STABLE_TAG.fullmatch(name)
    if stable is not None:
        return Tag(name, STABLE, stable["base"], None)
    raise ValueError(f"{name!r} is neither rc/vX.Y.Z-rc.N nor vX.Y.Z")
