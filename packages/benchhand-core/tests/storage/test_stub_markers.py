# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Every STUB marker in `storage/` names the bead that owns it (bead `bhn-bh6j5`; spec 003 final gate)."""

from __future__ import annotations

import re
from pathlib import Path

import benchhand_core.storage as storage

MARKER = re.compile(r"STUB\((?P<owner>[^)]*)\)")
BEAD_ID = re.compile(r"^bhn-[a-z0-9]+$")


def test_no_stub_marker_in_storage_lacks_a_bead_id() -> None:
    sources = sorted(Path(storage.__file__).parent.glob("*.py"))
    assert sources  # the glob found the package, so an empty result can't pass
    beadless = [
        f"{source.name}:{number}: {match.group(0)}"
        for source in sources
        for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), start=1)
        for match in MARKER.finditer(line)
        if not BEAD_ID.match(match.group("owner"))
    ]

    assert beadless == []
