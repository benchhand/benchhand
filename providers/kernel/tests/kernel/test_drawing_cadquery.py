# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""BRK-0002, ``bracket-sheet``'s CadQuery bracket (design-v8.7 §14, M4.11), built by kernel-cadquery, and that
provider's answer to ``draw_sheet``, which only kernel-build123d serves.

kernel-build123d draws BRK-0002's sheet from the AP242 this provider writes, and no environment holds both kernels,
so the build123d suite reads the committed STEP and ``features.json`` under ``fixtures/bracket-sheet-cq/``, and
``bracket-sheet-fillets``'s under ``fixtures/bracket-sheet-fillets-cq/`` (M6.4a).
``test_brk_0002_builds_to_the_committed_step_and_features`` holds those files to a fresh build, and
``BENCHHAND_WRITE_FIXTURE=1`` writes them again from it. Each test starts a provider and builds or asks once, a few
seconds apiece, so they run in the kernel suites (``provider-conformance``), not on a pull request."""

from __future__ import annotations

import hashlib
import os
import tomllib
from pathlib import Path

import pytest
from _builds import part
from benchhand_kernel import adapters
from provider_driver import provider
from repo_support import CHECKOUT

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
if SUITE != "cadquery":
    pytest.skip(
        "BRK-0002 is a CadQuery part; the build123d suite draws it in test_drawing.py",
        allow_module_level=True,
    )

PROJECT = CHECKOUT / "tests" / "fixtures" / "bracket-sheet"
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "bracket-sheet-cq"
BUILDS = {
    "bracket-sheet": FIXTURE,
    "bracket-sheet-fillets": Path(__file__).resolve().parents[1] / "fixtures" / "bracket-sheet-fillets-cq",
}
"""Each project whose BRK-0002 the build123d suite draws, and the folder of its committed build."""


def _build(base: Path, project_folder: Path = PROJECT) -> Path:
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    source = (project_folder / "parts" / "BRK-0002" / "model.py").read_text(encoding="utf-8")
    with provider(project, scratch) as host:
        parameters = tomllib.loads(
            (project_folder / "parts" / "BRK-0002" / "part.toml").read_text(encoding="utf-8")
        )
        request = {**part(project, out, "BRK-0002", source), "parameters": parameters["parameters"]}
        request["outputs"]["features"] = str(Path(request["outputs"]["record"]).with_name("features.json"))
        built = host.build(out, [request])
    assert [(each["pn"], each["status"]) for each in built.parts] == [("BRK-0002", "pass")]
    return out / "parts" / "BRK-0002"


@pytest.mark.parametrize("project_name", sorted(BUILDS))
def test_brk_0002_builds_to_the_committed_step_and_features(project_name: str, tmp_path: Path) -> None:
    fixture = BUILDS[project_name]
    built = _build(tmp_path, CHECKOUT / "tests" / "fixtures" / project_name)
    files = {"BRK-0002.step": built / "part.step", "features.json": built / "features.json"}
    if os.environ.get("BENCHHAND_WRITE_FIXTURE") == "1":
        fixture.mkdir(parents=True, exist_ok=True)
        for name, path in files.items():
            (fixture / name).write_bytes(path.read_bytes())
    assert {name: path.read_bytes() for name, path in files.items()} == {
        name: (fixture / name).read_bytes() for name in files
    }


def test_kernel_cadquery_answers_draw_sheet_unknown_and_draws_nothing(tmp_path: Path) -> None:
    """The operation is kernel-build123d's; this provider never passes a request it doesn't serve (FR-004)."""
    project, out = tmp_path / "project", tmp_path / "out"
    project.mkdir()
    (tmp_path / "tmp").mkdir()
    step, features = FIXTURE / "BRK-0002.step", FIXTURE / "features.json"

    def ref(path: Path) -> dict[str, str]:
        return {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}

    drawing = tomllib.loads((PROJECT / "parts" / "BRK-0002" / "part.toml").read_text())["drawing"]
    defaults = tomllib.loads((PROJECT / "benchhand.toml").read_text())["drawing"]
    request = {
        "operation": "draw_sheet",
        "pn": "BRK-0002",
        "step": ref(step),
        "features": ref(features),
        "drawing": drawing,
        "defaults": defaults,
        "title_block": {
            "title": "L-bracket 2 mm",
            "material": "PETG",
            "revision": "v0.1.0",
            "date": "2026-12-23",
        },
    }
    with provider(project, tmp_path / "tmp") as host:
        answer = host.inspect(out, request)
    coverage = answer.result["coverage"]
    assert coverage["status"] == "unknown"
    assert coverage["reason"].startswith("kernel-cadquery (cadquery ")
    assert coverage["reason"].endswith("doesn't serve the draw_sheet operation of kernel/inspect yet")
    assert "output" not in answer.result
