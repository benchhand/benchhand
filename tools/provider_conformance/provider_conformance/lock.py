# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The reference provider's lock, ``packages/benchhand-provider/examples/echo/locks/requirements.txt``.

``uv export`` writes it from ``uv.lock``: an exact, hashed pin of every distribution the echo provider needs, and
``benchhand-provider`` and ``benchhand-contracts`` as path requirements, since neither is published. ``uv export``
writes those paths from the repository root; this module makes them relative to the provider's folder, the folder
the manifest's lock path is relative to. A clean environment installs from that folder::

    cd packages/benchhand-provider/examples/echo && uv pip sync --python <venv>/bin/python locks/requirements.txt

``python -m provider_conformance.lock`` writes the lock and the manifest's ``sha256``. A test checks that both are
current.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from pathlib import Path

from .cli import MANIFEST_NAME, REFERENCE

ROOT = REFERENCE.parents[3]
LOCK = REFERENCE / "locks" / "requirements.txt"
HEADER = (
    "# The echo provider's lock, written by `python -m provider_conformance.lock` from uv.lock.\n"
    "# Its paths are relative to the folder of benchhand-provider.toml: install it from there.\n"
)
EXPORT = (
    "export",
    "--frozen",
    "--package",
    "benchhand-provider",
    "--no-dev",
    "--no-editable",
    "--no-header",
    "--format",
    "requirements-txt",
)
SHA_LINE = re.compile(r'^sha256 = "[0-9a-f]{64}"$', re.MULTILINE)


def _relative(line: str) -> str:
    """A path requirement of ``uv export``, relative to the repository root, made relative to the provider."""
    if not line.startswith("./"):
        return line
    return Path(os.path.relpath(ROOT / line, REFERENCE)).as_posix()


def echo_lock() -> str:
    """The lock as ``uv export`` gives it now."""
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv isn't on PATH, so the lock can't be exported")
    exported = subprocess.run(  # noqa: S603 - a fixed argv
        [uv, *EXPORT, "--project", str(ROOT)], check=True, capture_output=True, text=True, timeout=120
    ).stdout
    return HEADER + "".join(_relative(line) + "\n" for line in exported.splitlines())


def write_echo_lock() -> None:
    """Write the lock and the manifest's ``sha256`` of it."""
    body = echo_lock().encode()
    LOCK.write_bytes(body)
    manifest = REFERENCE / MANIFEST_NAME
    text = manifest.read_text(encoding="utf-8")
    digest = hashlib.sha256(body).hexdigest()
    manifest.write_text(SHA_LINE.sub(f'sha256 = "{digest}"', text, count=1), encoding="utf-8")


if __name__ == "__main__":
    write_echo_lock()
