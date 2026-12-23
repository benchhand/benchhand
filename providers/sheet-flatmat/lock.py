# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's lock, ``requirements.txt`` beside the built-in manifest, and the manifest's ``sha256`` of it.

``uv export`` writes the lock from this project's ``uv.lock``: an exact, hashed pin of every distribution the
provider needs from the index. benchhand's own three distributions follow, each an exact pin as the host's lock
reader requires (design-v8.7 §6 Sheet metal, C-15), with the empty file's sha256, which no wheel has:

- ``benchhand-flatmat``, this project, at its own version (``pyproject.toml``);
- ``benchhand-provider`` and ``benchhand-contracts``, at benchhand's version, the placeholder ``0.0.0`` until a release
  stamps it.

A release stamps each with its version and the sha256 of its release wheel (``tools/release/release_gate/dist.py``),
so a wheelhouse of the release installs the lock as it is. From a source checkout the host replaces each with a wheel
built from the checkout, pinned by its sha256 (``benchhand_core.freecad.workspace.uv_lock_with_workspace_wheels``,
for the distributions its ``CHECKOUT_PROVIDERS`` entry lists).

``uv run --project providers/sheet-flatmat python providers/sheet-flatmat/lock.py`` writes both. A test checks that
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
BUILTIN = ROOT / "packages/benchhand-core/src/benchhand_core/providers/builtin/sheet-flatmat"
LOCK = BUILTIN / "requirements.txt"
MANIFEST = BUILTIN / "benchhand-provider.toml"
OWN = {
    "benchhand-contracts": ROOT / "packages/benchhand-contracts",
    "benchhand-flatmat": FOLDER,
    "benchhand-provider": ROOT / "packages/benchhand-provider",
}
"""benchhand's own distributions the lock pins at the unpublished sha256, with the folder of each."""
UNPUBLISHED_SHA256 = hashlib.sha256(b"").hexdigest()
HEADER = "# The sheet-flatmat provider's lock, written by `lock.py` from providers/sheet-flatmat/uv.lock.\n"
OWN_HEADER = (
    "# benchhand's own distributions. A release stamps each one's version and its release wheel's sha256. Until then\n"
    "# the sha256 is the empty file's, which no wheel has, and the environment build replaces each entry with a wheel\n"
    "# built from the source checkout.\n"
)
LEFT_OUT = tuple(
    argument for name in OWN if name != "benchhand-flatmat" for argument in ("--no-emit-package", name)
)
EXPORT = (
    "export",
    "--frozen",
    "--no-dev",
    "--no-emit-project",
    *LEFT_OUT,
    "--no-header",
    "--format",
    "requirements-txt",
)
SHA_LINE = re.compile(r'^sha256 = "[0-9a-f]{64}"$', re.MULTILINE)


def exported_lock() -> str:
    """The lock as ``uv export`` and the pins of benchhand's own distributions give it now."""
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv isn't on PATH, so the lock can't be exported")
    exported = subprocess.run(  # noqa: S603 - a fixed argv
        [uv, *EXPORT, "--project", str(FOLDER)], check=True, capture_output=True, text=True, timeout=120
    ).stdout
    return HEADER + exported + own_pins()


def version_of(folder: Path) -> str:
    return tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def own_pins() -> str:
    """The lock's entries of benchhand's own distributions, each at its folder's version, with the unpublished
    sha256."""
    pins = "".join(
        f"{name}=={version_of(folder)} --hash=sha256:{UNPUBLISHED_SHA256}\n"
        for name, folder in sorted(OWN.items())
    )
    return OWN_HEADER + pins


def write_lock() -> None:
    """Write the lock and the manifest's ``sha256`` of it."""
    body = exported_lock().encode()
    LOCK.write_bytes(body)
    text = MANIFEST.read_text(encoding="utf-8")
    digest = hashlib.sha256(body).hexdigest()
    MANIFEST.write_text(SHA_LINE.sub(f'sha256 = "{digest}"', text, count=1), encoding="utf-8")


if __name__ == "__main__":
    write_lock()
