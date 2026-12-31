# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which zip the M5 gate (tests/test_gate_m5.py) opens for each project of the owner's run: the one ``benchhand
verify`` names, present and at the sha256 it names (tests/_rc_release.py's ``verified_zip``), whatever the project's
tag prefix and whatever else ``exports/`` holds (PR #1742 review, P1 #1)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from _rc_release import verified_zip

SIBLINGS = {
    "lamp-fdm-full": "lamp-fdm-full-lamp-0.1.0-1a2b3c4d.zip",
    "sheet-bracket": "sheet-bracket-brk-0.1.0-5e6f7a8b.zip",
}
"""Two projects of one repository, each with a tag prefix of its own, which its zip name holds."""


def untagged(project: str) -> tuple[str, ...]:
    """Zips of ``project`` no release tag names, each lexically after its verified one: the old gate's glob
    ``<project>-v*.zip`` took the last."""
    return (f"{project}-zz-9.9.9-ffffffff.zip", f"{project}-v9.9.9-ffffffff.zip")


def exports(repo: Path, project: str, names: tuple[str, ...]) -> dict[str, str]:
    """``names`` written under ``repo/project/exports/``, each with bytes of its own; their sha256, by name."""
    folder = repo / project / "exports"
    folder.mkdir(parents=True)
    written = {}
    for name in names:
        data = f"{project} {name}".encode()
        (folder / name).write_bytes(data)
        written[name] = hashlib.sha256(data).hexdigest()
    return written


def payload(name: str, sha256: str, *, present: bool = True) -> dict[str, Any]:
    return {"zip": {"name": name, "sha256": sha256, "present": present}}


def test_sibling_projects_with_their_own_prefixes_each_open_the_zip_verify_names_never_a_newer_untagged_one(
    tmp_path: Path,
) -> None:
    opened = {}
    for project, name in SIBLINGS.items():
        held = exports(tmp_path, project, (name, *untagged(project)))
        assert max(held) != name
        opened[project] = verified_zip(tmp_path / project, payload(name, held[name]))

    assert opened == {project: tmp_path / project / "exports" / name for project, name in SIBLINGS.items()}


def test_a_zip_verify_finds_absent_names_with_other_bytes_or_outside_exports_is_not_credited(
    tmp_path: Path,
) -> None:
    name = SIBLINGS["lamp-fdm-full"]
    held = exports(tmp_path, "lamp-fdm-full", (name, *untagged("lamp-fdm-full")))
    folder = tmp_path / "lamp-fdm-full"

    assert (
        verified_zip(folder, payload(name, held[name], present=False))
        == f"the verified zip {name} is not present"
    )
    other = verified_zip(folder, payload(name, held[untagged("lamp-fdm-full")[0]]))
    assert isinstance(other, str) and other.startswith(f"exports/{name} has sha256 "), other
    assert verified_zip(folder, payload("../outside.zip", held[name])) == (
        "the verified zip ../outside.zip is no file of exports/"
    )
    assert verified_zip(folder, {"checks": []}) == "the verify payload names no zip"
