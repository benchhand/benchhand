# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build job directory the topopt-scikit host tests stage, read by the core's evidence reader on every pull
request (bead bhn-1ha4o).

``providers/topopt-scikit/host_tests`` hand-build a job directory with ``staged_build_support.hand_built``, and only
their run, in the FreeCAD qualification, reads it back. A job directory the core refuses, as ``build.reuse_unbound``
once unkeyed part rows were bound to the version commit's staged source (bead bhn-vtrqj), therefore failed only there.
The refusal comes before any meshing, so this reads the same directory through ``stage_source`` with the same helper
and no gmsh, FreeCAD or kernel."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from benchhand_core.project.job import SOURCE_DIR
from benchhand_core.project.open import Opened, open_project
from benchhand_core.topopt import BuildSource
from benchhand_core.topopt.errors import Stopped
from benchhand_core.topopt.source import StagedSource, stage_source
from staged_build_support import hand_built

PART = "BLOCK-0001"
STEP = b"ISO-10303-21;\n/* the block, as a test writes it */\nEND-ISO-10303-21;\n"
FEATURES = json.dumps(
    {
        "format": "benchhand.features/1",
        "parts": {
            PART: {
                "features": {
                    name: {
                        "kind": "plane_face",
                        "source": "drawing_features",
                        "locator": {
                            "patches": [
                                {
                                    "point_mm": [0.0, 0.0, 0.0],
                                    "normal": [1.0, 0.0, 0.0],
                                    "support_type": "plane",
                                }
                            ]
                        },
                    }
                    for name in ("fixed_end", "load_strip")
                }
            }
        },
    }
).encode()
TIP = '\n[[load_case]]\nid = "tip"\nfixed = ["fixed_end"]\nforces = [{ feature = "load_strip", n = [0, -100, 0] }]\n'


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "project"
    folder.mkdir()
    assert isinstance(open_project(folder, init=True), Opened)
    return folder


def _staged(project: Path, source: BuildSource, into: Path) -> StagedSource:
    return stage_source(project, source, into, ["tip"])


def test_the_job_directory_the_host_tests_stage_is_credited_and_gives_the_saved_versions_case_and_material(
    project: Path, tmp_path: Path
) -> None:
    source = hand_built(project, PART, (STEP, FEATURES), TIP)

    staged = _staged(project, source, tmp_path / "run")

    assert (tmp_path / "run" / "part.step").read_bytes() == STEP
    assert (tmp_path / "run" / "features.json").read_bytes() == FEATURES
    assert [case.id for case in staged.cases] == ["tip"]
    assert staged.material.model_dump(by_alias=True) == {"eMpa": 2000.0, "nu": 0.35}


def test_a_job_directory_whose_staged_source_lacks_the_versions_part_files_is_refused_as_reuse_unbound(
    project: Path, tmp_path: Path
) -> None:
    """What the helper left before bead bhn-k7hpp: the version's manifest alone in ``source``."""
    source = hand_built(project, PART, (STEP, FEATURES), TIP)
    staged = project / ".benchhand" / "tmp" / f"job-{source.job_id}" / SOURCE_DIR
    shutil.rmtree(staged / "parts")

    with pytest.raises(Stopped) as refused:
        _staged(project, source, tmp_path / "run")

    assert refused.value.finding.code == "build.reuse_unbound"
    assert not (tmp_path / "run" / "part.step").exists()
    assert not (tmp_path / "run" / "features.json").exists()
