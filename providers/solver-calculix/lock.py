# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's lock, ``requirements.txt`` beside the built-in manifest, and the manifest's ``sha256`` of it.

``uv export`` writes the lock from this project's ``uv.lock``: an exact, hashed pin of every distribution the
provider needs from an index. The host builds the environment from exactly that: each requirement an exact pin or a
direct URL, each with a hash. benchhand's own distributions (the provider, ``benchhand-provider`` and
``benchhand-contracts``) aren't published, so the export leaves them out and the lock ends with a pin of each at its
exact version and the sha256 of the empty file, which no wheel has, as the FreeCAD provider's lock does
(``providers/freecad/lock/freecad_lock.py``). From a source checkout the host builds each of those from its folder
(``benchhand_core.freecad.workspace``) and pins the wheel by its real sha256 in the pin's place; a release stamps the
real wheels' sha256 instead.

``uv run --project providers/solver-calculix python providers/solver-calculix/lock.py`` writes both. A test checks that
both are current.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
ROOT = FOLDER.parents[1]
BUILTIN = ROOT / "packages/benchhand-core/src/benchhand_core/providers/builtin/solver-calculix"
LOCK = BUILTIN / "requirements.txt"
MANIFEST = BUILTIN / "benchhand-provider.toml"
WORKSPACE = {
    "benchhand-contracts": ROOT / "packages" / "benchhand-contracts",
    "benchhand-provider": ROOT / "packages" / "benchhand-provider",
    "benchhand-solver-calculix": FOLDER,
}
"""benchhand's own distributions that the provider's environment holds, and the folder each is built from."""
UNPUBLISHED_SHA256 = hashlib.sha256(b"").hexdigest()
"""The sha256 a workspace distribution is pinned at: no wheel has it, so a lock that no host replaced can't install."""
HEADER = (
    "# The solver-calculix provider's lock, written by `lock.py` from uv.lock.\n"
    "# The distributions of an index, each pinned with the sha256 of every file.\n"
)
WORKSPACE_HEADER = (
    "# benchhand's own distributions, at their exact version. Until a release stamps each release wheel's sha256 the\n"
    "# sha256 is the empty file's, which no wheel has, and the host builds each from its folder in a source checkout.\n"
)
EXPORT = ("export", "--frozen", "--no-dev", "--no-editable", "--no-header", "--format", "requirements-txt")
SHA_LINE = re.compile(r'^sha256 = "[0-9a-f]{64}"$', re.MULTILINE)


def exported_lock() -> str:
    """The lock as ``uv export`` gives it now."""
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv isn't on PATH, so the lock can't be exported")
    left_out = [argument for name in WORKSPACE for argument in ("--no-emit-package", name)]
    exported = subprocess.run(  # noqa: S603 - a fixed argv
        [uv, *EXPORT, *left_out, "--project", str(FOLDER)],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    ).stdout
    return HEADER + exported + workspace_pins()


def workspace_pins() -> str:
    """The lock's entries of benchhand's own distributions, each at the version of its ``pyproject.toml``."""
    pins = ""
    for name in sorted(WORKSPACE):
        project = tomllib.loads((WORKSPACE[name] / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        pins += f"{name}=={project['version']} --hash=sha256:{UNPUBLISHED_SHA256}\n"
    return WORKSPACE_HEADER + pins


def write_lock() -> None:
    """Write the lock and the manifest's ``sha256`` of it."""
    body = exported_lock().encode()
    LOCK.write_bytes(body)
    text = MANIFEST.read_text(encoding="utf-8")
    digest = hashlib.sha256(body).hexdigest()
    MANIFEST.write_text(SHA_LINE.sub(f'sha256 = "{digest}"', text, count=1), encoding="utf-8")


if __name__ == "__main__":
    write_lock()
