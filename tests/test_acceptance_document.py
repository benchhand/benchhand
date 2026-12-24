# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""M4.18's acceptance from installed wheels (design-v8.7 §14, §22; O26, C-45; bead bhn-hdcaj.18): the document builder.

A copy of the checkout is stamped and built as release-candidate.yml does it, and its host wheels go into a fresh venv
outside the checkout, with fresh uv and benchhand caches and the candidate's wheel folder as ``BENCHHAND_WHEELHOUSE``
(``tests/_rc_wheels.py``). A copy of ``tests/fixtures/lamp-fdm`` is placed in the folder ``lamp-fdm`` of a new
repository, so its manifest records the project path ``lamp-fdm``. The installed host then opens it, saves 0.1.0 and
builds it with ``build_version`` over its edge's own provider host: the real ``kernel-cadquery`` builds the parts and
the assembly, and the real ``freecad`` provider, in the environment the host builds from its stamped lock, writes the
document, which the build publishes only when its read-back tree is the core's expected one. The same scene is then
exported a second time, to a folder of its own, and its tree compared with the expected one too.

A ``freecadcmd`` of its own, which imports nothing of benchhand's, then opens the published document and reads its
tree as JSON: the document's Label and ``Meta``, and each object's Label, type, container, placement, link, volume
and material, with the volume of each part's STEP. Each sentence of the bead's acceptance has its test below.

It needs FreeCAD 1.1.4's ``freecadcmd`` (``FREECADCMD`` or ``PATH``) and skips without it, as the other real-FreeCAD
tests do. It stamps and builds every wheel, then builds the CadQuery and FreeCAD environments from their locks and
the lamp on the real kernel: minutes, so it is a ``wheel`` test that runs at the RC, never on a PR.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _rc_wheels import UV, copy_sources, install_host, ok_in, outside_env, stamp_and_build

ROOT = Path(__file__).resolve().parents[1]
LAMP_FDM = ROOT / "tests" / "fixtures" / "lamp-fdm"
VERSION = "0.3.0rc1"
FREECAD_VERSION = "FreeCAD 1.1.4"
PARTS = ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
H2D_TOML = b"""[h2d]
process = "fdm"
build_volume_mm = [325, 320, 325]
nozzle_mm = [0.4]
hotend_max_c = 350
bed_max_c = 120

[h2d.calibrated]
min_feature_mm = 0.45
"""
"""The lamp's printer, as the machine library holds it (``benchhand.toml`` ``[machines] fdm = "h2d"``)."""
APPROVAL_WORDS = ("APPROVED", "RELEASED", "SIGNED")

BUILD = """
import json, subprocess, sys
from pathlib import Path
from benchhand.cli.edge import Host, build_edge
from benchhand_core.freecad.document_input import document_input
from benchhand_core.freecad.document_tree import tree_differences
from benchhand_core.kernel.build_job import BuildCall, BuildDone, HostKernel, build_version
from benchhand_core.kernel.document_stage import expected_tree
from benchhand_contracts.models.provider.protocol_schema import CadAppDocumentExportOutput
from benchhand_core.middleware.step import ToolReport
from benchhand_core.project.named_save import SaveRequest, Saved, save_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid

folder, library, again = Path.cwd(), Path(sys.argv[1]), Path(sys.argv[2])
opened = open_project(folder, init=True, adopt_repository=True)
assert isinstance(opened, Opened), opened
subprocess.run(["git", "add", "-A"], cwd=folder.parent, check=True)
subprocess.run(["git", "commit", "-qm", "the lamp"], cwd=folder.parent, check=True)
saved = save_version(open_project(folder), SaveRequest("the lamp", new_ulid(), library=library))
assert isinstance(saved, Saved), saved
edge = build_edge(None, Host.current(), command=("setup",))  # a v8 command binds the v8 project here
host = edge.providers
assert host is not None, "the edge bound no project"
kernel = HostKernel(host, ToolReport(edge.context()), lambda: False)
try:
    done = build_version(open_project(folder), kernel, BuildCall(saved.version, new_ulid()), kernel)
    assert isinstance(done, BuildDone), done
    job = done.job
    steps = {}
    records = {}
    for pn in PARTS:
        made = job.folder / "step" / f"{pn}.step"
        kept = job.folder / "kernel" / "cadquery" / "parts" / pn
        steps[pn] = made if made.exists() else kept / "part.step"
        records[pn] = (kept / "build.json").read_bytes()
    scene = document_input(job.source, "lamp-fdm", (job.version, str(job.version_commit)), steps)
    expected = expected_tree(scene, records)
    again.mkdir()
    second = kernel.export_document(again, scene)
finally:
    host.close()
output = (second.result or {}).get("output") if second.failure is None else None
print(json.dumps({
    "job": str(job.folder),
    "version": saved.version,
    "commit": str(saved.version_commit),
    "payload": done.payload(),
    "failed": done.failed,
    "findings": [[each.code, each.message] for each in (*done.errors, *done.findings)],
    "scene": scene.model_dump(mode="json", exclude_none=True),
    "expected": expected.model_dump(mode="json", by_alias=True, exclude_none=True),
    "second": {
        "coverage": second.coverage if second.failure is None else "failed",
        "reason": second.reason if second.failure is None else str(second.failure),
        "differs": None if output is None else tree_differences(
            expected, CadAppDocumentExportOutput.model_validate(output)
        ),
    },
}))
""".replace("PARTS", repr(PARTS))
"""What the installed host runs in the project folder: init, a commit, the save of 0.1.0, the build over the edge's
own provider host, and a second export of the same scene to ``argv[2]``, printed as JSON."""

READ = """
import json
import FreeCAD
import Part

document = FreeCAD.openDocument({document!r})


def container(found):
    return next((each.Label for each in found.InList if found in getattr(each, "Group", ())), None)


objects = []
for each in document.Objects:
    if each.TypeId in ("App::Origin", "App::Line", "App::Plane", "App::Point"):
        continue
    if any(holder.TypeId == "App::Origin" for holder in each.InList):
        continue
    row = {{"label": each.Label, "type": each.TypeId, "container": container(each)}}
    if hasattr(each, "Placement"):
        row["placement"] = list(each.Placement.toMatrix().A)
    if each.TypeId == "App::Link":
        row["linked"] = each.LinkedObject.Label if each.LinkedObject is not None else None
    if each.TypeId == "Part::Feature":
        row["volume"] = each.Shape.Volume
        row["shape"] = each.Shape.ShapeType
        if "MaterialName" in each.PropertiesList:
            row["material"] = [each.MaterialName, each.MaterialDensity.getValueAs("g/cm^3").Value]
    objects.append(row)
found = {{
    "label": document.Label,
    "meta": dict(document.Meta),
    "created_by": document.CreatedBy,
    "comment": document.Comment,
    "objects": objects,
    "steps": {{pn: sum(solid.Volume for solid in Part.read(path).Solids) for pn, path in {steps!r}.items()}},
}}
with open({out!r}, "w") as handle:
    json.dump(found, handle)
"""
"""What a ``freecadcmd`` of its own reads of the document: nothing of benchhand's is imported."""


def real_freecadcmd() -> Path | None:
    """The FreeCAD 1.1.4 ``freecadcmd`` that ``FREECADCMD`` or ``PATH`` names, or None."""
    named = os.environ.get("FREECADCMD") or shutil.which("freecadcmd")
    if not named:
        return None
    try:
        printed = subprocess.run(
            [named, "--version"], capture_output=True, text=True, timeout=60, check=False
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(named).resolve() if printed.startswith(FREECAD_VERSION) else None


FREECADCMD = real_freecadcmd()
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.skipif(FREECADCMD is None, reason="needs FreeCAD 1.1.4's freecadcmd"),
    pytest.mark.skipif(UV is None, reason="needs uv"),
]


def _uv_python_dir() -> str:
    assert UV is not None
    done = subprocess.run([UV, "python", "dir"], capture_output=True, text=True, check=True, timeout=60)
    return done.stdout.strip()


def _candidate(base: Path) -> tuple[Path, Path]:
    """The candidate's wheel folder, with its ``SHA256SUMS``, and the venv outside the checkout that holds its host."""
    assert UV is not None
    root, dist = base / "root", base / "wheels"
    root.mkdir()
    copy_sources(root)
    stamp_and_build(root, dist, VERSION)
    sums = [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(dist.iterdir())
    ]
    (dist / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")
    env = {**outside_env(), "UV_CACHE_DIR": str(base / "uv-cache"), "UV_NO_CONFIG": "1"}
    return dist, install_host(base, env, dist)


def _user_env(base: Path, dist: Path) -> dict[str, str]:
    caches = {name: base / name for name in ("uv-cache-user", "benchhand-cache", "config", "state", "home")}
    for folder in caches.values():
        folder.mkdir()
    who = {"GIT_AUTHOR_NAME": "Lamp", "GIT_AUTHOR_EMAIL": "lamp@example.com"}
    return {
        **outside_env(),
        **who,
        "GIT_COMMITTER_NAME": who["GIT_AUTHOR_NAME"],
        "GIT_COMMITTER_EMAIL": who["GIT_AUTHOR_EMAIL"],
        "HOME": str(caches["home"]),
        "UV_CACHE_DIR": str(caches["uv-cache-user"]),
        "UV_NO_CONFIG": "1",
        "UV_PYTHON_INSTALL_DIR": _uv_python_dir(),
        "XDG_CONFIG_HOME": str(caches["config"]),
        "BENCHHAND_CACHE_DIR": str(caches["benchhand-cache"]),
        "BENCHHAND_STATE_DIR": str(caches["state"]),
        "BENCHHAND_WHEELHOUSE": str(dist),
    }


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The lamp built once from the installed candidate, and what a fresh ``freecadcmd`` reads of its document."""
    base = tmp_path_factory.mktemp("document")
    assert not base.resolve().is_relative_to(ROOT)
    dist, venv = _candidate(base)
    env = _user_env(base, dist)
    repo = base / "repo"
    folder = repo / "lamp-fdm"
    shutil.copytree(LAMP_FDM, folder, ignore=shutil.ignore_patterns("__pycache__"))
    ok_in(repo, env, "git", "init", "-q", "-b", "main")
    library = base / "config" / "benchhand"
    library.mkdir(parents=True)
    (library / "machines.toml").write_bytes(H2D_TOML)
    script = base / "script" / "build.py"
    script.parent.mkdir()
    script.write_text(BUILD, encoding="utf-8")
    printed = ok_in(folder, env, venv / "bin" / "python", script, library, base / "again")
    built = json.loads(printed.strip().splitlines()[-1])
    document = Path(built["job"]) / "cad" / "lamp-fdm.FCStd"
    steps = {part["pn"]: part["step"] for part in built["scene"]["parts"]}
    read, out = base / "read.py", base / "read.json"
    read.write_text(READ.format(document=str(document), steps=steps, out=str(out)), encoding="utf-8")
    assert FREECADCMD is not None
    subprocess.run([FREECADCMD, str(read)], check=True, capture_output=True, cwd=base, timeout=600)
    return {"built": built, "tree": json.loads(out.read_text(encoding="utf-8")), "document": document}


def by_label(lamp: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {each["label"]: each for each in lamp["tree"]["objects"]}


def lamp_parts() -> dict[str, dict[str, Any]]:
    return {pn: tomllib.loads((LAMP_FDM / "parts" / pn / "part.toml").read_text()) for pn in PARTS}


def lamp_assembly() -> dict[str, Any]:
    return tomllib.loads((LAMP_FDM / "assembly.toml").read_text())


def test_the_build_publishes_the_document_with_no_document_finding(lamp: dict[str, Any]) -> None:
    built = lamp["built"]

    assert not built["failed"], built["findings"]
    assert built["payload"]["assembly"] == "built"
    assert [code for code, _ in built["findings"] if code.startswith("build.document")] == []
    assert lamp["document"].is_file()
    receipt = json.loads((lamp["document"].parents[1] / "receipt.json").read_bytes())
    assert {row["role"]: row["producer"] for row in receipt["outputs"]}["cad/lamp-fdm.FCStd"] == "freecad"


def test_the_document_is_labelled_after_the_saved_project_path_and_holds_one_assembly_at_its_root(
    lamp: dict[str, Any],
) -> None:
    """C-45: ``lamp-fdm`` is the manifest's project path, and the scene the build planned carries it."""
    assert lamp["tree"]["label"] == lamp["built"]["scene"]["project"] == "lamp-fdm"
    roots = [each for each in lamp["tree"]["objects"] if each["container"] is None]
    assert [each["label"] for each in roots if each["type"] == "Assembly::AssemblyObject"] == ["Assembly"]


def test_each_part_number_has_one_app_part_labelled_with_its_title(lamp: dict[str, Any]) -> None:
    found = by_label(lamp)
    parts = sorted(each["label"] for each in lamp["tree"]["objects"] if each["type"] == "App::Part")

    assert parts == sorted(f"{pn} {part['title']}" for pn, part in lamp_parts().items())
    assert "LMP-0001 Base plate and pivot boss" in found


def test_each_app_part_holds_its_solid_of_its_steps_volume_and_its_material(lamp: dict[str, Any]) -> None:
    found = by_label(lamp)
    materials = tomllib.loads((LAMP_FDM / "materials.toml").read_text())
    for pn, part in lamp_parts().items():
        solid = found[f"{pn} solid"]
        assert (solid["type"], solid["shape"], solid["container"]) == (
            "Part::Feature",
            "Solid",
            f"{pn} {part['title']}",
        )
        step = lamp["tree"]["steps"][pn]
        assert abs(solid["volume"] - step) <= 1e-5 * step, pn  # within 0.001 %
        entry = materials[part["material"]]
        assert solid["material"][0] == entry["name"], pn
        assert solid["material"][1] == pytest.approx(entry["density_g_cm3"], abs=1e-12), pn


def test_each_occurrence_has_one_link_to_its_app_part_in_its_subassembly_at_its_at_and_rot(
    lamp: dict[str, Any],
) -> None:
    found = by_label(lamp)
    parts, subs = lamp_parts(), lamp_assembly()["subassembly"]
    for ident, each in lamp_assembly()["occurrence"].items():
        link = found[ident]
        holder = f"{each['parent']} {subs[each['parent']]['title']}" if "parent" in each else "Assembly"
        assert (link["type"], link["linked"], link["container"]) == (
            "App::Link",
            f"{each['pn']} {parts[each['pn']]['title']}",
            holder,
        )
        at = each.get("at", [0.0, 0.0, 0.0])
        assert link["placement"][3::4][:3] == pytest.approx(at, abs=1e-9)  # the lamp turns no occurrence
        assert [link["placement"][i] for i in (0, 5, 10, 15)] == pytest.approx([1.0] * 4, abs=1e-9)


def test_each_subassembly_is_an_assembly_labelled_with_its_title_in_its_parents(lamp: dict[str, Any]) -> None:
    found = by_label(lamp)
    for ident, sub in lamp_assembly()["subassembly"].items():
        assembly = found[f"{ident} {sub['title']}"]
        assert (assembly["type"], assembly["container"]) == ("Assembly::AssemblyObject", "Assembly")


def test_the_meta_stamps_the_version_and_draft_and_no_field_holds_an_approval_word(
    lamp: dict[str, Any],
) -> None:
    tree, built = lamp["tree"], lamp["built"]

    assert {key: tree["meta"].get(key) for key in ("benchhand.version", "benchhand.version_commit")} == {
        "benchhand.version": built["version"],
        "benchhand.version_commit": built["commit"],
    }
    assert tree["meta"]["benchhand.status"] == "DRAFT"
    words = [str(value).upper() for value in (*tree["meta"].values(), tree["created_by"], tree["comment"])]
    assert [
        word
        for word in APPROVAL_WORDS
        if any(word in value and "NOT " + word not in value for value in words)
    ] == []


def test_the_hooks_tree_is_the_expected_one_and_a_second_export_gives_the_same_tree(
    lamp: dict[str, Any],
) -> None:
    """The build published the document only once its read-back tree was the expected one; the second export of
    the same scene reads back as that tree too."""
    second = lamp["built"]["second"]

    assert lamp["document"].is_file()
    assert (second["coverage"], second["differs"]) == ("pass", []), second["reason"]
