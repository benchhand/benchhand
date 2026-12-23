# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's lock, ``requirements.txt`` beside the built-in manifest, and the manifest's ``sha256`` of it.

``uv export`` writes the lock from this project's ``uv.lock``: an exact, hashed pin of every distribution the
provider needs, with the provider itself, ``benchhand-provider`` and ``benchhand-contracts`` as path requirements
relative to the manifest's folder, since none of them is published. A clean environment installs from there::

    cd packages/benchhand-core/src/benchhand_core/providers/builtin/sheet-flatmat
    uv pip sync --python <venv>/bin/python requirements.txt

``uv run --project providers/sheet-flatmat python providers/sheet-flatmat/lock.py`` writes both. A test checks that
both are current.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
BUILTIN = FOLDER.parents[1] / "packages/benchhand-core/src/benchhand_core/providers/builtin/sheet-flatmat"
LOCK = BUILTIN / "requirements.txt"
MANIFEST = BUILTIN / "benchhand-provider.toml"
HEADER = (
    "# The sheet-flatmat provider's lock, written by `lock.py` from uv.lock.\n"
    "# Its paths are relative to the folder of benchhand-provider.toml: install it from there.\n"
)
PATH_LINE = re.compile(r"^\.[^\s]*$", re.MULTILINE)
"""A path requirement of ``uv export``: ``.`` or ``../../packages/...``, relative to the project's folder."""
EXPORT = ("export", "--frozen", "--no-dev", "--no-editable", "--no-header", "--format", "requirements-txt")
SHA_LINE = re.compile(r'^sha256 = "[0-9a-f]{64}"$', re.MULTILINE)


def exported_lock() -> str:
    """The lock as ``uv export`` gives it now."""
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv isn't on PATH, so the lock can't be exported")
    exported = subprocess.run(  # noqa: S603 - a fixed argv
        [uv, *EXPORT, "--project", str(FOLDER)], check=True, capture_output=True, text=True, timeout=120
    ).stdout
    return HEADER + PATH_LINE.sub(_from_manifest_folder, exported)


def _from_manifest_folder(found: re.Match[str]) -> str:
    """A path requirement of the project's folder, as the manifest's folder spells it."""
    return os.path.relpath((FOLDER / found.group()).resolve(), BUILTIN)


def write_lock() -> None:
    """Write the lock and the manifest's ``sha256`` of it."""
    body = exported_lock().encode()
    LOCK.write_bytes(body)
    text = MANIFEST.read_text(encoding="utf-8")
    digest = hashlib.sha256(body).hexdigest()
    MANIFEST.write_text(SHA_LINE.sub(f'sha256 = "{digest}"', text, count=1), encoding="utf-8")


if __name__ == "__main__":
    write_lock()
