# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand-flatmat`` installed from a wheelhouse into an empty folder, then unfolding ``sheet-bracket``
(design-v8.7 §6 Sheet metal, C-15; M3.24).

The release's own steps, outside the checkout: the wheels of the provider and the two packages it needs go to a
wheelhouse, the release stamp (``tools/release/release_gate/dist.py``, ``stamp_flatmat_lock``) pins each by its
sha256 in a copy of the shipped lock, and ``uv pip sync --require-hashes`` installs that lock into a fresh venv in an
empty folder, with benchhand's wheels from the wheelhouse and the rest from the index. The provider then runs from
that venv, as the host starts it, and unfolds BRK-0001. It builds three wheels and an environment with OCP, so it runs
with this suite in the provider-conformance job and the macOS workflow, never on a pull request.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from benchhand_provider.conformance import load_manifest
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment
from lock import BUILTIN, FOLDER, MANIFEST, ROOT

sys.path.insert(0, str(ROOT / "tools" / "release"))
from release_gate.dist import FLATMAT_FOLDER, FLATMAT_LOCK_FILE, MANIFEST_FILE, stamp_flatmat_lock  # noqa: E402

UV = shutil.which("uv")
pytestmark = pytest.mark.skipif(UV is None, reason="needs uv")
BRACKET = FOLDER / "tests" / "fixtures" / "BRK-0001.step"
"""sheet-bracket's BRK-0001 as CadQuery builds it from its model.py. At the coupon row's K of 0.42 its flat length is
32 + 2 * 16 + 2 * (pi / 2) * (2 + 0.42 * 2) = 72.922123 mm."""
SOURCES = {
    "benchhand-contracts": ROOT / "packages" / "benchhand-contracts",
    "benchhand-flatmat": FOLDER,
    "benchhand-provider": ROOT / "packages" / "benchhand-provider",
}


def _uv(*arguments: str, cwd: Path) -> None:
    assert UV is not None
    subprocess.run([UV, *arguments], cwd=cwd, check=True, capture_output=True, timeout=600)  # noqa: S603


def _wheelhouse(folder: Path) -> dict[str, str]:
    """The wheel of each of ``SOURCES`` built into ``folder``, and each one's sha256 by name."""
    folder.mkdir()
    digests = {}
    for name, source in SOURCES.items():
        _uv("build", "--wheel", "--quiet", "--out-dir", str(folder), str(source), cwd=folder)
        [wheel] = folder.glob(f"{name.replace('-', '_')}-*.whl")
        digests[name] = hashlib.sha256(wheel.read_bytes()).hexdigest()
    return digests


def _stamped_lock(scratch: Path, digests: dict[str, str]) -> Path:
    """A copy of the shipped manifest and lock, stamped by the release's own function at the checkout's version of
    benchhand, ``0.0.0``, with the wheelhouse's sha256 of each of benchhand's three distributions."""
    builtin = scratch / "builtin"
    builtin.mkdir(parents=True)
    shutil.copy(MANIFEST, builtin / MANIFEST_FILE)
    shutil.copy(BUILTIN / FLATMAT_LOCK_FILE, builtin / FLATMAT_LOCK_FILE)
    (scratch / FLATMAT_FOLDER).mkdir(parents=True)
    shutil.copy(FOLDER / "pyproject.toml", scratch / FLATMAT_FOLDER / "pyproject.toml")
    stamp_flatmat_lock(scratch, builtin, "0.0.0", lambda _root, name: digests[name])
    return builtin / FLATMAT_LOCK_FILE


def test_benchhand_flatmat_installs_from_a_wheelhouse_in_an_empty_folder_and_unfolds_sheet_bracket(
    tmp_path: Path,
) -> None:
    wheelhouse = tmp_path / "wheelhouse"
    lock = _stamped_lock(tmp_path / "stamp", _wheelhouse(wheelhouse))
    empty = tmp_path / "empty"
    empty.mkdir()
    _uv("venv", "--quiet", "--python", "3.12", str(empty / ".venv"), cwd=empty)
    python = empty / ".venv" / "bin" / "python"
    sync = [
        "pip",
        "sync",
        "--quiet",
        "--python",
        str(python),
        "--require-hashes",
        "--find-links",
        str(wheelhouse),
    ]
    _uv(*sync, str(lock), cwd=empty)
    installed = sorted(path.name for path in (empty / ".venv").glob("lib/python*/site-packages/*.dist-info"))
    assert {"benchhand_flatmat-1.1.0.dist-info", "flatmat-0.2.1.dist-info"} <= set(installed)

    command = [str(python), *load_manifest(MANIFEST)["command"][1:]]
    kit = Kit(
        command=command,
        scratch=tmp_path / "kit",
        env=provider_environment([]),
        manifest=load_manifest(MANIFEST),
    )
    (tmp_path / "kit").mkdir()
    with kit.ready() as (session, initialized):
        params = kit.hook_params(session, "cad-app/unfold")
        params["input"] = {"step": str(BRACKET), "kFactor": 0.42, "dxf": f"{params['outDir']}/BRK-0001.dxf"}
        result = kit.checked_call(session, "cad-app/unfold", params).message["result"]
    assert initialized["provider"]["version"] == "1.1.0"
    assert result["coverage"] == {"status": "pass"}
    output = result["output"]
    assert (output["flatSize"], len(output["bends"]), output["warnings"]) == (
        {"x": 72.922123, "y": 30.0},
        2,
        [],
    )
    assert output["readback"] == {"agrees": True, "problems": []}
