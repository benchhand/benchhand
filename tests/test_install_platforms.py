# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The install page's supported-platforms table and the platforms the release builds wheels for (bhn-vlro3)."""

from __future__ import annotations

import re
from pathlib import Path

from release_gate.pypi import WHEEL_PLATFORMS

ROOT = Path(__file__).resolve().parents[1]
INSTALL_PAGE = ROOT / "site/src/content/docs/getting-started/install.md"
ROW = re.compile(r"^\|[^|]+\|\s*`([a-z]+-[0-9a-z_.-]+)`\s*\|$")  # the header's `sysconfig` has no dash


def _documented_platforms() -> list[str]:
    """The `sysconfig` platform of each row of the "Supported platforms" table, in the page's order."""
    section = (
        INSTALL_PAGE.read_text(encoding="utf-8")
        .split("\n## Supported platforms\n", 1)[1]
        .split("\n## ", 1)[0]
    )
    return [match.group(1) for line in section.splitlines() if (match := ROW.match(line))]


def test_the_documented_platforms_are_the_platforms_of_the_celcheck_wheels() -> None:
    assert _documented_platforms() == ["linux-x86_64", "linux-aarch64", "macosx-13.0-arm64"]
    assert _documented_platforms() == list(WHEEL_PLATFORMS["benchhand-celcheck"])
