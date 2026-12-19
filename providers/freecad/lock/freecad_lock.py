# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD provider's lock (spec 015, FR-046, FR-061; ruling D1): ``just freecad-lock``.

``uv.lock`` beside this file pins the packages ``benchhand-provider`` and ``benchhand-contracts`` bring, for CPython
3.11 on the three platforms, with the sha256 of every wheel. The lock the manifest names is its export,
``requirements.lock`` beside the built-in manifest, and the manifest's ``lock.sha256`` is that file's. The
workspace packages are left out of the export: they aren't on PyPI yet, so the environment build adds each as a wheel
built from the checkout.

``python freecad_lock.py`` locks, writes the export and sets the manifest's sha256; with ``--check`` it writes
nothing and exits 1 on any drift.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BUILTIN = (
    ROOT / "packages" / "benchhand-core" / "src" / "benchhand_core" / "providers" / "builtin" / "freecad"
)
LOCK = BUILTIN / "requirements.lock"
MANIFEST = BUILTIN / "benchhand-provider.toml"
WORKSPACE_PACKAGES = ("benchhand-freecad", "benchhand-provider", "benchhand-contracts")
HEADER = (
    "# The lock of the FreeCAD provider, exported by `just freecad-lock` from providers/freecad/lock/uv.lock for CPython 3.11.\n"
    "# The workspace packages (benchhand-freecad, benchhand-provider, benchhand-contracts) are left out: they are not on PyPI\n"
    "# yet, so the environment build adds each as a wheel built from the checkout until list item 42 publishes them.\n"
)
_SHA_LINE = re.compile(r'^sha256 = "[0-9a-f]{64}"$', re.MULTILINE)
TIMEOUT_S = 300


def _uv(*arguments: str) -> str:
    done = subprocess.run(
        ["uv", *arguments], capture_output=True, text=True, check=False, timeout=TIMEOUT_S, cwd=ROOT
    )
    if done.returncode != 0:
        raise SystemExit(f"uv {' '.join(arguments)} failed:\n{done.stdout}{done.stderr}")
    return done.stdout


def export() -> str:
    """The lock text: the header and the export of ``uv.lock`` without the workspace packages."""
    left_out = [argument for name in WORKSPACE_PACKAGES for argument in ("--no-emit-package", name)]
    arguments = ["export", "--frozen", "--no-default-groups", "--no-emit-project", *left_out]
    arguments += ["--no-header", "--format", "requirements-txt", "--project", str(HERE)]
    return HEADER + _uv(*arguments)


def drift() -> list[str]:
    """Each way the committed lock and manifest differ from what ``main`` would write."""
    body = export()
    found = []
    if not LOCK.is_file() or LOCK.read_text(encoding="utf-8") != body:
        found.append("requirements.lock isn't the export of uv.lock")
    digest = hashlib.sha256(body.encode()).hexdigest()
    if f'sha256 = "{digest}"' not in MANIFEST.read_text(encoding="utf-8"):
        found.append("the manifest's lock sha256 isn't the export's")
    return found


def write() -> None:
    _uv("lock", "--project", str(HERE))
    body = export()
    LOCK.write_text(body, encoding="utf-8")
    digest = hashlib.sha256(body.encode()).hexdigest()
    text = MANIFEST.read_text(encoding="utf-8")
    MANIFEST.write_text(_SHA_LINE.sub(f'sha256 = "{digest}"', text, count=1), encoding="utf-8")


def main(argv: list[str]) -> int:
    if argv == ["--check"]:
        found = drift()
        print("\n".join(found) or "the FreeCAD lock is current")
        return 1 if found else 0
    write()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
