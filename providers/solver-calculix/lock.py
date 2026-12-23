# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's lock, ``locks/requirements.txt``, and the manifest's ``sha256`` of it.

``uv export`` writes the lock from this project's ``uv.lock``: an exact, hashed pin of every distribution the
provider needs, with the provider itself (``.``), ``benchhand-provider`` and ``benchhand-contracts`` as path
requirements relative to this folder, since none of them is published. A clean environment installs from here::

    cd providers/solver-calculix && uv pip sync --python <venv>/bin/python locks/requirements.txt

``uv run --project providers/solver-calculix python providers/solver-calculix/lock.py`` writes both. A test checks that
both are current.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
LOCK = FOLDER / "locks" / "requirements.txt"
MANIFEST = FOLDER / "benchhand-provider.toml"
HEADER = (
    "# The solver-calculix provider's lock, written by `lock.py` from uv.lock.\n"
    "# Its paths are relative to the folder of benchhand-provider.toml: install it from there.\n"
)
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
    return HEADER + exported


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
