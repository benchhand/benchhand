# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Install one FreeCAD version of ``freecad-versions.toml`` for the qualification workflow and print its
``freecadcmd`` (spec 015, FR-054).

``install_pinned`` is the download step's path for the compatibility suite: it installs the archive that the entry pins
for this machine's platform, whether the entry is ``supported`` or a ``candidate``, and checks it against the entry's
sha256. Nothing else calls it, and setup never offers a candidate. The workflow runs this on each platform's runner
and gives the printed path to the tests as ``FREECADCMD``.

Usage: ``python tools/ci/install_freecad.py 1.1.4``. Exit 0 prints the path of ``freecadcmd`` and nothing else; any
other exit prints why on standard error.
"""

from __future__ import annotations

import sys

from benchhand_core.freecad.host import Host
from benchhand_core.freecad.install import Failed, install_pinned
from benchhand_core.freecad.versions import shipped


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: install_freecad.py <version>", file=sys.stderr)
        return 2
    entry = shipped().find(argv[1])
    if entry is None:
        print(f"freecad-versions.toml doesn't list {argv[1]}", file=sys.stderr)
        return 1
    result = install_pinned(Host.current(), entry, consent=True)
    if isinstance(result, Failed):
        print(f"{result.finding.code}: {result.finding.message}", file=sys.stderr)
        return 1
    print(result.folder / result.record.freecadcmd)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
