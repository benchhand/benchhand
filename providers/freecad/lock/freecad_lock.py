# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD provider's lock (spec 015, FR-046, FR-061; ruling D1): ``task freecad-lock``.

``uv.lock`` beside this file pins the packages ``benchhand-provider`` and ``benchhand-contracts`` bring, for CPython
3.11 on the three platforms, with the sha256 of every wheel. The lock the manifest names is its export,
``requirements.lock`` beside the built-in manifest, and the manifest's ``lock.sha256`` is that file's.

The export ends with the workspace packages (``benchhand-freecad``, ``benchhand-provider``, ``benchhand-contracts``),
each pinned at benchhand's exact version, the version of every one of their ``pyproject.toml`` files (FR-060). The
committed version is the placeholder ``0.0.0``, and its sha256 is the empty file's, which no wheel has: an install
of the lock as committed fails its hash check. A release stamps the version and the sha256 of each release wheel
(``tools/release/release_gate/dist.py``); in development and CI the environment build replaces each entry with a
wheel built from the workspace member (``benchhand_core.freecad.lock.WorkspaceWheel``).

``python freecad_lock.py`` locks, writes the export and sets the manifest's sha256; with ``--check`` it writes
nothing and exits 1 on any drift.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BUILTIN = (
    ROOT / "packages" / "benchhand-core" / "src" / "benchhand_core" / "providers" / "builtin" / "freecad"
)
LOCK = BUILTIN / "requirements.lock"
MANIFEST = BUILTIN / "benchhand-provider.toml"
WORKSPACE_FOLDERS = {
    "benchhand-freecad": ROOT / "providers" / "freecad",
    "benchhand-provider": ROOT / "packages" / "benchhand-provider",
    "benchhand-contracts": ROOT / "packages" / "benchhand-contracts",
}
UNPUBLISHED_SHA256 = hashlib.sha256(b"").hexdigest()
"""The sha256 of a workspace package's entry until a release stamps its wheel's: no wheel has it."""
HEADER = "# The lock of the FreeCAD provider, exported by `task freecad-lock` from providers/freecad/lock/uv.lock for CPython 3.11.\n"
WORKSPACE_HEADER = (
    "# The workspace packages, at benchhand's exact version (FR-060). A release stamps the version and each release wheel's\n"
    "# sha256. Until then the sha256 is the empty file's, which no wheel has, and the environment build replaces each entry\n"
    "# with a wheel built from the workspace member.\n"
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
    left_out = [argument for name in WORKSPACE_FOLDERS for argument in ("--no-emit-package", name)]
    arguments = ["export", "--frozen", "--no-default-groups", "--no-emit-project", *left_out]
    arguments += ["--no-header", "--format", "requirements-txt", "--project", str(HERE)]
    return HEADER + _uv(*arguments) + workspace_pins()


def workspace_version() -> str:
    """benchhand's version: the one version of the workspace packages the lock pins."""
    versions = {
        tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        for folder in WORKSPACE_FOLDERS.values()
    }
    if len(versions) != 1:
        raise SystemExit(f"the workspace packages have more than one version: {sorted(versions)}")
    return versions.pop()


def workspace_pins() -> str:
    """The lock's entries of the workspace packages, at benchhand's version, with the unpublished sha256."""
    version = workspace_version()
    pins = "".join(
        f"{name}=={version} --hash=sha256:{UNPUBLISHED_SHA256}\n" for name in sorted(WORKSPACE_FOLDERS)
    )
    return WORKSPACE_HEADER + pins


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
