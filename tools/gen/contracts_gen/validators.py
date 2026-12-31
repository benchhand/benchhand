# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The Ajv standalone validators the tests run, generated where the tests run and never committed.

Each contract change rewrote many of the 161 validators, so two contract changes conflicted on them, and nothing
outside the tests loads them. ``ensure_validators`` writes them into ui/shared/.validators/ (git ignores it)
when the folder's stamp doesn't match the digest of what they are generated from: the published schemas, the
node generator, the Python side of the generator and the installed Ajv. A pytest session pays for one
generation, and a rerun on the same inputs pays for none.

The fresh set is written into a scratch folder beside the old one and renamed into place, so a kill leaves the
old set or the new one, never a mix, and the stamp is in the set it describes. One ``flock`` serialises the
pytest-xdist workers, and every worker after the first finds the stamp current.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from .sources import REPO_ROOT, SCHEMA_SUFFIX, SCHEMAS_OUT, VALIDATORS_OUT, load_contracts
from .typescript import NODE_SCRIPT, write_validators

STAMP = ".inputs.sha256"
"""The file in the validators' folder that holds the digest of the inputs they were generated from."""
AJV_PACKAGE = "ui/shared/node_modules/ajv/package.json"
PYTHON_GENERATORS = (
    "tools/gen/contracts_gen/typescript.py",
    "tools/gen/contracts_gen/validators.py",
)
"""The Python side of the generator, which decides what the node script is asked to compile and how the set is
written, so a change to it makes the stamped set stale too."""
PARTS = 4
"""Node processes side by side: 161 validators take about 17 s in one, 6 s in four."""


def inputs_digest(schemas_dir: Path) -> str:
    """The sha256 of every published schema below ``schemas_dir`` (by path and bytes), the node generator, its
    Python side (``PYTHON_GENERATORS``), and the installed Ajv's package.json, which names its version. A
    missing Ajv counts as an input too, so the generation that follows reports it."""
    digest = hashlib.sha256()
    for path in sorted(schemas_dir.rglob(f"*{SCHEMA_SUFFIX}")):
        digest.update(_framed(path.relative_to(schemas_dir).as_posix(), path.read_bytes()))
    for rel in (NODE_SCRIPT, *PYTHON_GENERATORS, AJV_PACKAGE):
        path = REPO_ROOT / rel
        digest.update(_framed(rel, path.read_bytes() if path.is_file() else b""))
    return digest.hexdigest()


def _framed(name: str, data: bytes) -> bytes:
    """``name`` and ``data``, each prefixed with its length, so no two lists of them hash the same stream."""
    encoded = name.encode()
    return len(encoded).to_bytes(8, "big") + encoded + len(data).to_bytes(8, "big") + data


def _stamp(out_dir: Path) -> str | None:
    try:
        return (out_dir / STAMP).read_text(encoding="ascii").strip()
    except (FileNotFoundError, NotADirectoryError, UnicodeDecodeError):
        return None


def validators_are_current(
    out_dir: Path = REPO_ROOT / VALIDATORS_OUT, schemas_dir: Path = REPO_ROOT / SCHEMAS_OUT
) -> bool:
    """Whether ``out_dir`` holds the validators of the inputs as they are now, by its stamp. Writes nothing: the
    page's build asks this before it bundles them, so a stale set fails the build instead of shipping."""
    return _stamp(out_dir) == inputs_digest(schemas_dir)


def ensure_validators(
    out_dir: Path = REPO_ROOT / VALIDATORS_OUT, schemas_dir: Path = REPO_ROOT / SCHEMAS_OUT
) -> Path:
    """``out_dir``, holding the validators of the published schemas in ``schemas_dir``, generated first unless
    its stamp matches their inputs. Raises ``TypeScriptGenerationError`` when node, Ajv or a compile fails."""
    digest = inputs_digest(schemas_dir)
    if _stamp(out_dir) == digest:
        return out_dir
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    lock = os.open(out_dir.parent / f"{out_dir.name}.lock", os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if _stamp(out_dir) != digest:
            _regenerate(out_dir, schemas_dir, digest)
    finally:
        os.close(lock)
    return out_dir


def _regenerate(out_dir: Path, schemas_dir: Path, digest: str) -> None:
    fresh = Path(tempfile.mkdtemp(prefix=f"{out_dir.name}-new-", dir=out_dir.parent))
    try:
        write_validators(load_contracts(schemas_dir), schemas_dir, fresh, PARTS)
        (fresh / STAMP).write_text(digest + "\n", encoding="ascii")
        if out_dir.exists():
            old = Path(tempfile.mkdtemp(prefix=f"{out_dir.name}-old-", dir=out_dir.parent))
            out_dir.rename(old / out_dir.name)
            fresh.rename(out_dir)
            shutil.rmtree(old)
        else:
            fresh.rename(out_dir)
    finally:
        if fresh.exists():
            shutil.rmtree(fresh)
