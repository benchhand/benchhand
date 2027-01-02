# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A model whose imports name another kernel than its part builds on (bead bhn-l7ke0): read from its imports, and
refused at build before any part is sent to a kernel provider."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest
from benchhand_core.kernel.part_plan import StagedFile, part_stages
from benchhand_core.project.model_kernel import imported_kernel, model_kernel_mismatch
from git_support import LAMP_FDM

FONT = "assets/fonts/base-engraving.ttf"


@pytest.mark.parametrize(
    ("text", "kernel"),
    [
        ("import cadquery as cq\n", "cadquery"),
        ("from build123d import *\n", "build123d"),
        ("def make():\n    import build123d.topology\n", "build123d"),
        ("import cadquery\nimport build123d\n", None),
        ("import OCP\n", None),
        ("from . import cadquery\n", None),
        ("import cadquery as\n", None),
        # PR #1810 review r1: an import for the type checker names no kernel; one that may not run proves none
        (
            "from typing import TYPE_CHECKING\nimport build123d\nif TYPE_CHECKING:\n    import cadquery\n",
            "build123d",
        ),
        (
            "import typing\nif typing.TYPE_CHECKING:\n    import cadquery\nelse:\n    import build123d\n",
            "build123d",
        ),
        ("import build123d\ntry:\n    import cadquery\nexcept ImportError:\n    pass\n", None),
        ("import build123d\nif USE_CQ:\n    import cadquery\n", None),
        ("try:\n    import lib\nexcept ImportError:\n    import cadquery\n", None),
    ],
)
def test_a_models_kernel_is_the_one_its_imports_name_alone(text: str, kernel: str | None) -> None:
    assert imported_kernel(text) == kernel


def _staged(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    source = tmp_path / "source"
    shutil.copytree(LAMP_FDM, source)
    saved = {
        str(path.relative_to(source)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(source.rglob("*"))
        if path.is_file()
    }
    return source, saved


def test_a_build_refuses_a_cadquery_model_on_the_build123d_default_and_sends_nothing_of_it(
    tmp_path: Path,
) -> None:
    """lamp-fdm's models import cadquery. With [build] kernel gone they build on the build123d default: each part
    with a model is refused with part.kernel_mismatch and is in no stage; with the kernel named, none is."""
    source, saved = _staged(tmp_path)
    font = source / FONT
    inputs = {"font": StagedFile(font, hashlib.sha256(font.read_bytes()).hexdigest())}
    named = part_stages(source, inputs, tmp_path / "named", saved=saved, make_folders=False)
    config = source / "benchhand.toml"
    config.write_text(config.read_text().replace('kernel = "cadquery"\n', ""))
    saved["benchhand.toml"] = hashlib.sha256(config.read_bytes()).hexdigest()

    planned = part_stages(source, inputs, tmp_path / "default", saved=saved, make_folders=False)

    assert not [each for each in named.findings if each.code == "part.kernel_mismatch"]
    refused = {each.subject for each in planned.findings if each.code == "part.kernel_mismatch"}
    assert "LMP-0001" in refused
    sent = {part.pn for stage in planned.stages.values() for part in stage.parts}
    assert not refused & sent


def test_a_kernel_no_provider_builds_is_left_to_its_own_refusal(tmp_path: Path) -> None:
    """build.kernel_unknown names a kernel no provider builds; the import judge adds no second refusal to it."""
    model = tmp_path / "model.py"
    model.write_text("import cadquery as cq\n")

    assert model_kernel_mismatch("LMP-0004", model, "nonesuch", named=True) is None
    found = model_kernel_mismatch("LMP-0004", model, "build123d", named=False)
    assert found is not None and (found.code, found.subject) == ("part.kernel_mismatch", "LMP-0004")
