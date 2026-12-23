# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The base cases of a FreeCAD under qualification (spec 015, FR-039, FR-054; research R10), on a real FreeCAD 1.1.4.

A host without FreeCAD 1.1.4 skips them, as CI's pull request runners do; ``freecad-qualification.yml`` installs the
candidate's pinned archive and runs them with ``FREECADCMD`` set to its ``freecadcmd``. They check what the list and
the lookup say about this FreeCAD, and what it does headless: it starts, reports its version, imports Part, TechDraw and
Assembly, and has TechDraw's templates, one of which a page loads. Every run of FreeCAD gets a home, user and temp
folder of its own in the test's folder, so nothing reads or writes the user's FreeCAD folders (FR-067). They are marked
``wheel``, as the other real-FreeCAD tests are.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.freecad.host import Host
from benchhand_core.freecad.lookup import Refused, Selected, lookup
from benchhand_core.freecad.python_tags import USER_DATA_VARIABLE, USER_HOME_VARIABLE, USER_TEMP_VARIABLE
from benchhand_core.freecad.versions import download_for, shipped

VERSION = "1.1.4"
OUT_VARIABLE = "BENCHHAND_QUALIFICATION_OUT"
TEMPLATE = "ISO/A4_Landscape_TD.svg"
"""A template with editable texts, which a headless page loads at its size."""
CASES = f"""\
import json, os
import FreeCAD
report = {{"version": list(FreeCAD.Version()[:3]), "modules": {{}}}}
for name in ("Part", "TechDraw", "Assembly"):
    try:
        __import__(name)
        report["modules"][name] = True
    except Exception as error:
        report["modules"][name] = repr(error)
templates = os.path.join(FreeCAD.getResourceDir(), "Mod", "TechDraw", "Templates")
report["templates"] = sorted(
    os.path.relpath(os.path.join(folder, name), templates)
    for folder, _, names in os.walk(templates) for name in names if name.endswith(".svg")
)
document = FreeCAD.newDocument("qualification")
page = document.addObject("TechDraw::DrawPage", "Page")
template = document.addObject("TechDraw::DrawSVGTemplate", "Template")
template.Template = os.path.join(templates, {TEMPLATE!r})
page.Template = template
document.recompute()
report["template"] = {{
    "size": [float(template.Width), float(template.Height)],
    "texts": sorted(template.EditableTexts),
    "state": list(template.State),
}}
with open(os.environ[{OUT_VARIABLE!r}], "w") as handle:
    json.dump(report, handle)
"""


def real_freecadcmd() -> Path | None:
    """The FreeCAD 1.1.4 ``freecadcmd`` of this host, or None."""
    named = os.environ.get("FREECADCMD") or shutil.which("freecadcmd")
    if not named:
        return None
    try:
        printed = subprocess.run(
            [named, "--version"], capture_output=True, text=True, timeout=60, check=False
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(named).resolve() if printed.startswith(f"FreeCAD {VERSION}") else None


ALLOWED_STATUSES = ("candidate", "supported")
"""The statuses the version may have while it is qualified: the commit that promotes it runs these cases too."""
FREECADCMD = real_freecadcmd()
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.skipif(FREECADCMD is None, reason=f"needs FreeCAD {VERSION}'s freecadcmd"),
]


def private_environment(root: Path) -> dict[str, str]:
    """This process's environment with a home, user and temp folder of FreeCAD's own under ``root``."""
    folders = {name: root / name.lower() for name in ("HOME", USER_HOME_VARIABLE, USER_DATA_VARIABLE)}
    folders[USER_TEMP_VARIABLE] = root / "temp"
    for folder in folders.values():
        folder.mkdir(parents=True)
    drop = ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "FREECADCMD")
    inherited = {key: value for key, value in os.environ.items() if key not in drop}
    return inherited | {name: str(folder) for name, folder in folders.items()}


@pytest.fixture(scope="module")
def cases(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """What the base cases' script reported from one headless run of FreeCAD."""
    assert FREECADCMD is not None
    root = tmp_path_factory.mktemp("cases")
    script, out = root / "cases.py", root / "cases.json"
    script.write_text(CASES)
    env = private_environment(root / "folders") | {OUT_VARIABLE: str(out)}
    done = subprocess.run(
        [str(FREECADCMD), str(script)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-4000:]
    assert out.is_file(), done.stdout[-4000:] + done.stderr[-4000:]
    return json.loads(out.read_text())


def this_host(tmp_path: Path) -> Host:
    """This machine, with ``FREECADCMD`` naming the FreeCAD under test and a data folder of the test's own."""
    assert FREECADCMD is not None
    current = Host.current()
    environ = dict(private_environment(tmp_path / "folders")) | {"FREECADCMD": str(FREECADCMD)}
    return replace(current, environ=environ, data_dir=tmp_path / "data")


def test_the_list_pins_an_archive_of_the_candidate_for_this_platform() -> None:
    """The archive pin is the same before and after promotion; only the status moves from ``candidate`` to
    ``supported``, on the commit whose legs qualify it."""
    entry = shipped().find(VERSION)
    platform = Host.current().platform
    assert entry is not None and platform is not None
    assert entry.status.value in ALLOWED_STATUSES
    assert download_for(entry, platform) is not None


def test_the_lookup_reads_exactly_the_version_and_follows_its_status(tmp_path: Path) -> None:
    """FR-009, FR-054: under ``candidate`` the lookup refuses without ``--allow-unsupported`` and selects as unlisted
    with it, so no verdict under it passes; under ``supported`` it selects the version either way, as supported."""
    entry = shipped().find(VERSION)
    assert entry is not None
    host = this_host(tmp_path)
    plain = lookup(host)
    allowed = lookup(host, allow_unsupported=True)

    assert isinstance(allowed, Selected)
    assert allowed.version == VERSION
    if entry.status.value == "candidate":
        assert isinstance(plain, Refused)
        assert plain.candidate.version == VERSION
        assert allowed.status.value == "unlisted"
    else:
        assert isinstance(plain, Selected)
        assert plain.version == VERSION
        assert plain.status.value == allowed.status.value == "supported"


def test_freecad_starts_headless_and_reports_its_version(cases: dict[str, Any]) -> None:
    assert cases["version"] == VERSION.split(".")


def test_part_techdraw_and_assembly_import(cases: dict[str, Any]) -> None:
    assert cases["modules"] == {"Part": True, "TechDraw": True, "Assembly": True}


def test_the_techdraw_templates_are_there_and_a_page_loads_one(cases: dict[str, Any]) -> None:
    assert TEMPLATE in cases["templates"]
    assert "Default_Template_A4_Landscape.svg" in cases["templates"]
    assert cases["template"]["size"] == [297.0, 210.0]
    assert {"FC-Title", "Drawing_number"} <= set(cases["template"]["texts"])
    assert cases["template"]["state"] == ["Up-to-date"]
