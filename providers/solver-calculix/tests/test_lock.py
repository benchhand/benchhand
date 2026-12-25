# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shipped lock (bhn-7np5b): FEA stress images ship in a normal install, so the lock the host builds the
provider's environment from holds PyVista and VTK, and is what ``uv export`` writes from ``uv.lock`` now."""

from __future__ import annotations

import hashlib
import re
import tomllib

from lock import FOLDER, LOCK, MANIFEST, exported_lock

PIN = re.compile(r"^(?P<name>[A-Za-z0-9_.-]+)==(?P<version>\S+) \\$", re.MULTILINE)


def pins() -> dict[str, str]:
    return {each["name"]: each["version"] for each in PIN.finditer(LOCK.read_text(encoding="utf-8"))}


def test_the_lock_pins_pyvista_and_vtk_exactly_with_hashes() -> None:
    found = pins()
    assert (found["pyvista"], found["vtk"]) == ("0.49.3", "9.7.3")
    text = LOCK.read_text(encoding="utf-8")
    assert re.search(r"^vtk==9\.7\.3 \\\n(?:    --hash=sha256:[0-9a-f]{64}(?: \\)?\n)+", text, re.MULTILINE)


def test_the_provider_declares_pyvista_and_vtk_as_dependencies_and_no_render_extra() -> None:
    project = tomllib.loads((FOLDER / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert {"pyvista==0.49.3", "vtk==9.7.3"} <= set(project["dependencies"])
    assert "optional-dependencies" not in project


def test_the_lock_is_what_uv_export_writes_from_uv_lock_now() -> None:
    assert LOCK.read_text(encoding="utf-8") == exported_lock()


def test_the_manifest_digest_matches_the_lock_bytes() -> None:
    manifest = tomllib.loads(MANIFEST.read_text(encoding="utf-8"))
    assert manifest["environment"]["lock"]["sha256"] == hashlib.sha256(LOCK.read_bytes()).hexdigest()
