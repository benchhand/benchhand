# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""M4.18's acceptance from installed wheels (design-v8.7 §14, §22; O26, C-45; bead bhn-hdcaj.18): the document builder.

A copy of the checkout is stamped and built as release-candidate.yml does it, and its host wheels go into a fresh venv
outside the checkout, with fresh uv and benchhand caches and the candidate's wheel folder as ``BENCHHAND_WHEELHOUSE``
(``tests/_rc_wheels.py``). A copy of ``tests/fixtures/lamp-fdm`` is placed in the folder ``lamp-fdm`` of a new
repository, so its manifest records the project path ``lamp-fdm``, and its ``head-insert`` occurrence is given a
translation and a rotation, so a link's whole pose is checked and not only the identity. The installed ``benchhand``
then serves MCP on stdio, as ``benchhand mcp`` does, with the flag ``kernel-tools`` on through a flags file of the
test's own (``LAUNCH``): the test opens the project with ``init``, gives it its printer with ``machine.new``, saves
0.1.0 with ``version.save`` and builds it with the installed ``model.build``, follows the job with ``jobs.status`` and
reads it with ``jobs.result``, and replays the same key. The real ``kernel-cadquery`` builds the parts and the assembly,
and the real ``freecad`` provider, in the environment the host builds from its stamped lock, writes the document,
which the build publishes only when its read-back tree is the core's expected one. The same scene is then exported a
second time from the job's own record (``AGAIN``), to a folder of its own, and its tree compared with the expected one.

A ``freecadcmd`` of its own, which imports nothing of benchhand's, then opens the published document and reads its
tree as JSON: the document's Label and ``Meta``, and each object's Label, type, container, placement, link, volume
and material, with the volume of each part's STEP. Each sentence of the bead's acceptance has its test below.

It needs FreeCAD 1.1.4's ``freecadcmd`` (``FREECADCMD``, a path or a name on ``PATH``, or ``freecadcmd`` on ``PATH``)
and skips without it, as the other real-FreeCAD tests do. ``freecad-qualification.yml`` installs FreeCAD and runs it,
on a dispatch and on a release-candidate tag, and its evidence record needs each case below passed
(``tools/ci/freecad_evidence.py``, ``REQUIRED_CASES``): a skip or a deselected case fails the leg. That is a
qualification run's evidence, not a gate on publishing the candidate, whose release job waits for the smoke job
only, which installs no FreeCAD. It stamps and builds every wheel, then builds the CadQuery and FreeCAD environments from
their locks and the lamp on the real kernel: minutes, so it is a ``wheel`` test that runs at the RC, never on a PR.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import time
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _rc_mcp import Served
from _rc_wheels import UV, copy_sources, install_host, ok_in, outside_env, stamp_and_build

ROOT = Path(__file__).resolve().parents[1]
LAMP_FDM = ROOT / "tests" / "fixtures" / "lamp-fdm"
VERSION = "0.3.0rc1"
FREECAD_VERSION = "FreeCAD 1.1.4"
PARTS = ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
H2D = {"build_volume_mm": [325, 320, 325], "nozzle_mm": [0.4], "hotend_max_c": 350, "bed_max_c": 120}
"""The lamp's printer, as ``machine.new`` takes it (``benchhand.toml`` ``[machines] fdm = "h2d"``)."""
APPROVAL_WORDS = ("APPROVED", "RELEASED", "SIGNED")
POSED = "head-insert"
POSE_AT = [12.5, -3.25, 7.0]
POSE_ROT = {"axis": [1.0, 1.0, 1.0], "deg": 30.0}
"""The copied occurrence's translation and rotation: a pose that tests every entry of its link's placement."""
BUILD_KEY = "build:acceptance:document"
WAIT_S = 1800.0

LAUNCH = r"""
import dataclasses, os, sys
from pathlib import Path
from benchhand import flags
from benchhand.cli.edge import Host, build_edge
from benchhand.server.serve import serve

head, _, tail = flags.FLAGS_FILE.read_text(encoding="utf-8").partition("  kernel-tools:\n")
on = Path(sys.argv[1])
on.write_text(head + "  kernel-tools:\n" + tail.replace('defaultVariant: "off"', 'defaultVariant: "on"', 1))
host = dataclasses.replace(Host.current(), flag_provider=lambda: flags.file_provider(on))
raise SystemExit(serve(build_edge(None, host, server=True), exit=os._exit, signals=True))
"""
"""``benchhand mcp`` as the installed console script starts it, but with ``kernel-tools`` on in the flags file
``argv[1]``: ``model.build`` is behind it until spec 016 removes the flag."""

AGAIN = """
import hashlib, json, sys
from pathlib import Path
from benchhand.cli.edge import Host, build_edge
from benchhand_contracts.models.provider.protocol_schema import CadAppDocumentExportOutput
from benchhand_core.freecad.document_input import document_input
from benchhand_core.freecad.document_tree import tree_differences
from benchhand_core.kernel.build_job import HostKernel
from benchhand_core.kernel.document_stage import expected_tree
from benchhand_core.middleware.step import ToolReport
from benchhand_core.project.checks.loaded import load_project

job, again, project, name = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
receipt = json.loads((job / "receipt.json").read_bytes())
steps, records = {}, {}
for pn in PARTS:
    made = job / "step" / f"{pn}.step"
    kept = job / "kernel" / "cadquery" / "parts" / pn
    steps[pn] = made if made.exists() else kept / "part.step"
    records[pn] = (kept / "build.json").read_bytes()
version = (name, receipt["recipe"]["version_commit"])
scene = document_input(load_project(job / "source"), project, version, steps)
digests = {pn: hashlib.sha256(path.read_bytes()).hexdigest() for pn, path in steps.items()}
expected = expected_tree(scene, records, digests)
edge = build_edge(None, Host.current(), command=("setup",))
host = edge.providers
assert host is not None, "the edge bound no project"
try:
    again.mkdir()
    second = HostKernel(host, ToolReport(edge.context()), lambda: False).export_document(again, scene)
finally:
    host.close()
output = (second.result or {}).get("output") if second.failure is None else None
print(json.dumps({
    "scene": scene.model_dump(mode="json", exclude_none=True),
    "second": {
        "coverage": second.coverage if second.failure is None else "failed",
        "reason": second.reason if second.failure is None else str(second.failure),
        "differs": None if output is None else tree_differences(
            expected, CadAppDocumentExportOutput.model_validate(output)
        ),
    },
}))
""".replace("PARTS", repr(PARTS))
"""A second export of the build's scene, from the job's staged record and its parts' records, to ``argv[2]``."""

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
    """The FreeCAD 1.1.4 ``freecadcmd`` that ``FREECADCMD`` names, as a path or a name on ``PATH``, or the one on
    ``PATH``, made absolute; None when there is none of that version."""
    found = shutil.which(os.environ.get("FREECADCMD") or "freecadcmd")
    if found is None:
        return None
    try:
        printed = subprocess.run(
            [found, "--version"], capture_output=True, text=True, timeout=60, check=False
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return Path(found).absolute() if printed.startswith(FREECAD_VERSION) else None


FREECADCMD = real_freecadcmd()
# One xdist group: the module's `lamp` fixture builds the lamp once, on one worker (`task test-wheel`).
pytestmark = [
    pytest.mark.wheel,
    pytest.mark.xdist_group("acceptance-document"),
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


def _user_env(base: Path, dist: Path, venv: Path) -> dict[str, str]:
    caches = {name: base / name for name in ("uv-cache-user", "benchhand-cache", "config", "state", "home")}
    for folder in caches.values():
        folder.mkdir()
    who = {"GIT_AUTHOR_NAME": "Lamp", "GIT_AUTHOR_EMAIL": "lamp@example.com"}
    outside = outside_env()
    assert FREECADCMD is not None
    return {
        **outside,
        **who,
        "PATH": f"{venv / 'bin'}{os.pathsep}{outside.get('PATH', '')}",
        "FREECADCMD": str(FREECADCMD),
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


class Client(Served):
    """The installed server over stdio, whose replies are matched by id: a notification the server sends between
    them, such as a job's progress, is read past."""

    def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        stdout = self._process.stdout
        assert stdout is not None
        self.send(method, params)
        while True:
            line = stdout.readline()
            assert line, f"the server ended before it answered {method}"
            reply = json.loads(line)
            if reply.get("id") == self._next:
                assert "error" not in reply, reply
                return reply["result"]


def _ok(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["status"] == "ok", envelope
    return envelope["payload"]


def _finished(served: Served, job_id: str) -> dict[str, Any]:
    """The job's handle once it left queued and running, through jobs.status."""
    deadline = time.monotonic() + WAIT_S
    while True:
        handle = _ok(served.call("jobs.status", {"job_id": job_id}))
        if handle["status"] not in ("queued", "running") or time.monotonic() > deadline:
            return handle
        time.sleep(1.0)


def _posed_copy(folder: Path) -> None:
    """The lamp copied to ``folder``, its ``POSED`` occurrence at ``POSE_AT`` turned by ``POSE_ROT``."""
    shutil.copytree(LAMP_FDM, folder, ignore=shutil.ignore_patterns("__pycache__"))
    assembly = folder / "assembly.toml"
    text = assembly.read_text(encoding="utf-8")
    placed = '[occurrence.head-insert]\npn = "LMP-0010"\nparent = "arm_sub"\n'
    assert placed in text
    axis = ", ".join(str(each) for each in POSE_ROT["axis"])
    pose = f"at = [{', '.join(str(each) for each in POSE_AT)}]\nrot = {{ axis = [{axis}], deg = {POSE_ROT['deg']} }}\n"
    assembly.write_text(text.replace(placed, placed + pose), encoding="utf-8")


def _built_through_mcp(venv: Path, env: dict[str, str], base: Path, folder: Path) -> dict[str, Any]:
    """The lamp opened, given its printer, saved and built through the installed server's own tools: the build's
    kept result, its handle, and the answer of a same-key replay."""
    launch = base / "script" / "launch.py"
    command = [str(venv / "bin" / "python"), str(launch), str(base / "flags.yaml")]
    first = Client(venv, base, base / "home", env, command=command)
    try:
        _ok(first.call("project.open", {"folder": str(folder), "init": True, "adopt_repository": True}))
        _ok(first.call("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D}))
    finally:
        first.close()
    served = Client(venv, folder, base / "home", env, command=command)
    try:
        _ok(served.call("project.open", {}))
        saved = _ok(
            served.call("version.save", {"message": "the lamp", "op_id": "01JH0000000000000000000001"})
        )
        started = served.call("model.build", {"version": saved["version"], "idempotency_key": BUILD_KEY})
        assert started["status"] == "pending", started
        job_id = started["job"]["jobId"]
        handle = _finished(served, job_id)
        kept = _ok(served.call("jobs.result", {"job_id": job_id}))["result"]
        replayed = served.call("model.build", {"version": saved["version"], "idempotency_key": BUILD_KEY})
    finally:
        served.close()
    return {
        "version": saved["version"],
        "job_id": job_id,
        "handle": handle,
        "kept": kept,
        "replayed": replayed,
    }


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The lamp built once through the installed candidate's ``model.build``, a second export of its scene, and what
    a fresh ``freecadcmd`` reads of its document."""
    base = tmp_path_factory.mktemp("document")
    assert not base.resolve().is_relative_to(ROOT)
    dist, venv = _candidate(base)
    env = _user_env(base, dist, venv)
    repo = base / "repo"
    folder = repo / "lamp-fdm"
    _posed_copy(folder)
    ok_in(repo, env, "git", "init", "-q", "-b", "main")
    (base / "script").mkdir()
    (base / "script" / "launch.py").write_text(LAUNCH, encoding="utf-8")
    (base / "script" / "again.py").write_text(AGAIN, encoding="utf-8")
    built = _built_through_mcp(venv, env, base, folder)
    job = folder / ".benchhand" / "tmp" / f"job-{built['job_id']}"
    receipt = json.loads((job / "receipt.json").read_bytes())
    (role,) = [row["role"] for row in receipt["outputs"] if row["role"].startswith("cad/")]
    project = role.removeprefix("cad/").removesuffix(".FCStd")
    again = (base / "script" / "again.py", job, base / "again", project, built["version"])
    printed = ok_in(folder, env, venv / "bin" / "python", *again)
    built |= json.loads(printed.strip().splitlines()[-1])
    document = job / role
    steps = {part["pn"]: part["step"] for part in built["scene"]["parts"]}
    read, out = base / "read.py", base / "read.json"
    read.write_text(READ.format(document=str(document), steps=steps, out=str(out)), encoding="utf-8")
    assert FREECADCMD is not None
    subprocess.run([FREECADCMD, str(read)], check=True, capture_output=True, cwd=base, timeout=600)
    tree = json.loads(out.read_text(encoding="utf-8"))
    return {"built": built, "tree": tree, "document": document, "receipt": receipt}


def by_label(lamp: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {each["label"]: each for each in lamp["tree"]["objects"]}


def lamp_parts() -> dict[str, dict[str, Any]]:
    return {pn: tomllib.loads((LAMP_FDM / "parts" / pn / "part.toml").read_text()) for pn in PARTS}


def lamp_assembly() -> dict[str, Any]:
    """The copied lamp's assembly: the fixture's, with ``POSED`` at ``POSE_AT`` turned by ``POSE_ROT``."""
    assembly = tomllib.loads((LAMP_FDM / "assembly.toml").read_text())
    assembly["occurrence"][POSED] |= {"at": POSE_AT, "rot": POSE_ROT}
    return assembly


def pose_of(at: list[float], rot: dict[str, Any]) -> list[float]:
    """The 4×4 row-major placement of a turn by ``rot["deg"]`` about ``rot["axis"]``, then ``at``: Rodrigues'
    formula, written here apart from the core's."""
    length = math.sqrt(sum(each * each for each in rot["axis"]))
    x, y, z = (each / length for each in rot["axis"])
    angle = math.radians(rot["deg"])
    c, s, t = math.cos(angle), math.sin(angle), 1 - math.cos(angle)
    return [
        t * x * x + c, t * x * y - s * z, t * x * z + s * y, at[0],
        t * x * y + s * z, t * y * y + c, t * y * z - s * x, at[1],
        t * x * z - s * y, t * y * z + s * x, t * z * z + c, at[2],
        0.0, 0.0, 0.0, 1.0,
    ]  # fmt: skip


def pose_apart(expected: list[float], found: list[float]) -> tuple[float, float]:
    """How far two placements are apart: their origins' distance in mm, and the angle in radians of the turn between
    their rotations, from the Frobenius norm of the difference, ``2·asin(‖R₁ − R₂‖ / 2√2)``."""
    distance = math.dist([expected[3], expected[7], expected[11]], [found[3], found[7], found[11]])
    norm = math.sqrt(sum((expected[i] - found[i]) ** 2 for i in (0, 1, 2, 4, 5, 6, 8, 9, 10)))
    return distance, 2 * math.asin(min(1.0, norm / (2 * math.sqrt(2))))


def test_the_installed_model_build_succeeds_and_publishes_the_document_with_no_document_finding(
    lamp: dict[str, Any],
) -> None:
    built = lamp["built"]
    kept = built["kept"]

    assert (built["handle"]["status"], kept["status"]) == ("succeeded", "ok"), kept
    assert kept["payload"]["assembly"] == "built"
    assert {row["state"] for row in kept["payload"]["parts"]} == {"built"}
    assert [
        each["code"] for each in kept.get("findings", []) if each["code"].startswith("build.document")
    ] == []
    (row,) = [row for row in lamp["receipt"]["outputs"] if row["role"] == "cad/lamp-fdm.FCStd"]
    data = lamp["document"].read_bytes()
    assert (row["producer"], row["sha256"], row["size"]) == (
        "freecad",
        hashlib.sha256(data).hexdigest(),
        len(data),
    )


def test_a_same_key_model_build_replays_the_credited_build(lamp: dict[str, Any]) -> None:
    """The installed ``model.build`` under the same key answers the build's own succeeded handle: its evidence, the
    FCStd among the outputs its receipt lists, holds."""
    replayed = lamp["built"]["replayed"]

    assert replayed["status"] == "pending", replayed
    assert (replayed["job"]["jobId"], replayed["job"]["status"]) == (lamp["built"]["job_id"], "succeeded")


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
        expected = pose_of(each.get("at", [0.0, 0.0, 0.0]), each.get("rot", {"axis": [0, 0, 1], "deg": 0}))
        distance, angle = pose_apart(expected, link["placement"])
        assert (distance <= 1e-9, angle <= 1e-9) == (True, True), (ident, distance, angle)
        assert link["placement"][12:] == pytest.approx([0.0, 0.0, 0.0, 1.0], abs=1e-12), ident
    posed = found[POSED]["placement"]
    assert posed[3::4][:3] == pytest.approx(POSE_AT, abs=1e-9)
    assert abs(posed[1]) > 0.1  # the posed link is turned, so the comparison above is of a whole pose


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
        "benchhand.version_commit": built["kept"]["payload"]["version_commit"],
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
