# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's lock, ``locks/requirements.txt``, and the manifest's ``sha256`` of it.

``uv export`` writes the lock from this project's ``uv.lock``: an exact, hashed pin of every distribution the
provider needs from the index. The three distributions ``uv.lock`` takes from a folder, the provider itself,
``benchhand-provider`` and ``benchhand-contracts``, aren't published, so the export leaves them out and the lock ends
with a pin of each at its own version and the empty file's sha256, the unpublished placeholder of the FreeCAD
provider's lock too. No wheel has that sha256, so the lock as written installs nothing in their place. The host
reads the lock as it is: from a source checkout it replaces each placeholder with a wheel built from the workspace
member and its sha256 (``benchhand_core.providers.environments.workspace``), and a release stamps the wheels'
own.

``uv run --project providers/topopt-scikit python providers/topopt-scikit/lock.py`` writes both. A test checks that
both are current, and one starts the provider from the lock through the host (``host_tests/``).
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
LOCK = FOLDER / "locks" / "requirements.txt"
MANIFEST = FOLDER / "benchhand-provider.toml"
WORKSPACE_FOLDERS = {
    "benchhand-contracts": ROOT / "packages" / "benchhand-contracts",
    "benchhand-provider": ROOT / "packages" / "benchhand-provider",
    "benchhand-topopt-scikit": FOLDER,
}
"""The distributions ``uv.lock`` takes from a folder, and the folder: the lock pins each at the placeholder."""
UNPUBLISHED_SHA256 = hashlib.sha256(b"").hexdigest()
HEADER = (
    "# The topopt-scikit provider's lock, written by `lock.py` from uv.lock.\n"
    "# The host installs it as it is, from any folder: every pin is exact and hashed.\n"
)
WORKSPACE_HEADER = (
    "# The workspace packages, each at its own version, with the empty file's sha256, which no wheel has. From a\n"
    "# source checkout the host builds each from the workspace and pins it by its sha256 instead.\n"
)
EXPORT = (
    "export",
    "--frozen",
    "--no-dev",
    "--no-emit-project",
    *(argument for name in WORKSPACE_FOLDERS for argument in ("--no-emit-package", name)),
    "--no-header",
    "--format",
    "requirements-txt",
)
SHA_LINE = re.compile(r'^sha256 = "[0-9a-f]{64}"$', re.MULTILINE)


def workspace_pins() -> str:
    """The lock's entries of the workspace packages, each at its ``pyproject.toml`` version, with the placeholder."""
    lines = []
    for name, folder in sorted(WORKSPACE_FOLDERS.items()):
        version = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        lines.append(f"{name}=={version} --hash=sha256:{UNPUBLISHED_SHA256}\n")
    return WORKSPACE_HEADER + "".join(lines)


def exported_lock() -> str:
    """The lock as ``uv export`` gives it now, with the workspace packages' placeholder pins."""
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv isn't on PATH, so the lock can't be exported")
    exported = subprocess.run(  # noqa: S603 - a fixed argv
        [uv, *EXPORT, "--project", str(FOLDER)], check=True, capture_output=True, text=True, timeout=120
    ).stdout
    return HEADER + exported + workspace_pins()


def write_lock() -> None:
    """Write the lock and the manifest's ``sha256`` of it."""
    body = exported_lock().encode()
    LOCK.parent.mkdir(exist_ok=True)
    LOCK.write_bytes(body)
    text = MANIFEST.read_text(encoding="utf-8")
    digest = hashlib.sha256(body).hexdigest()
    MANIFEST.write_text(SHA_LINE.sub(f'sha256 = "{digest}"', text, count=1), encoding="utf-8")


if __name__ == "__main__":
    write_lock()
