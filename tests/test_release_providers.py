# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The built-in providers whose code is a uv project of its own, from a release candidate's own artifacts, installed
outside this checkout (design-v8.7 §6 Sheet metal, Static analysis and Topology optimisation; C-15; M3.24;
bhn-mlgww; docs/release/candidates.md, Install a candidate).

With ``BENCHHAND_RC_DIST`` set, as the release workflows' smoke jobs set it, the candidate is that folder of the
release's own wheels, at the version of its ``benchhand`` wheel, and nothing is stamped or built. Without it a copy
of the checkout is stamped and built once, as release.yml's build job does it: ``release_gate stamp``, ``uv build
--all-packages`` and ``uv build`` of each provider's folder (``OWN_PROVIDERS``: sheet-flatmat, solver-calculix and
topopt-scikit). Either way the host wheels go into a fresh venv outside the checkout, and each provider's
distribution stays in the downloaded wheel folder. Each test then runs the installed host with fresh uv and
benchhand caches: its edge finds the provider built-in in the installed ``benchhand_core`` and builds the provider's
environment from the stamped lock, whose pins of benchhand's own three distributions are on no index.
``BENCHHAND_WHEELHOUSE`` names the wheel folder, and the build takes them from there by their sha256; no checkout
wheel takes a pin's place. The provider then answers one call: sheet-flatmat unfolds sheet-bracket's BRK-0001,
solver-calculix answers ``benchhand solver-calculix probe`` over stand-in gmsh and ccx programs, and topopt-scikit
answers a ``solver/density`` call on the cantilever. The kernel providers ship in the installed ``benchhand-kernel``
wheel (spec 016, FR-063), which registers both under the ``benchhand.providers`` entry point; their locks pin
benchhand's own four distributions at the placeholder sha256, and the host fills those pins from the wheelhouse,
checked against the release's ``SHA256SUMS``, before kernel-cadquery and kernel-build123d each build a box part
(bhn-qhi2r).
A copy of lamp-fdm, unpatched, is saved and built through the installed ``benchhand mcp`` on kernel-cadquery
(M3.7e), and so is a copy of sheet-bracket, whose sheet part sheet-flatmat unfolds into its cut files (M4.16a); with ``BENCHHAND_TEST_LAMP_FEA=1``, two clean builds of lamp-fdm-fea solve its load case on the real
gmsh and ccx (M3.18). The builds and the installs of flatmat, OCP, CadQuery, build123d and scikit-topt make it a ``wheel`` test.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import os
import shutil
import stat
import subprocess
import sys
import threading
import tomllib
import zipfile
from base64 import urlsafe_b64encode
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import _rc_candidate
import pytest
import tomlkit
from _fea_evidence import fea_faults, stiffness_bindings
from _rc_candidate import Candidate, user_of
from _rc_candidate import build_candidate as _candidate
from _rc_mcp import Served, init_open
from _rc_wheels import UV, ok_in
from benchhand_core.kernel.field_image import read_png
from release_gate.cli import main as release_gate
from release_gate.dist import (
    FLATMAT,
    OWN_PROVIDERS,
    own_version,
)
from wait_support import wait_until

pytestmark = [pytest.mark.wheel, pytest.mark.skipif(UV is None, reason="needs uv")]

ROOT = Path(__file__).resolve().parents[1]
SWEEP_BUILD_S = 3600
"""How long the sweep's build job may take before the wait for it gives up."""
BRACKET = ROOT / FLATMAT.folder / "tests" / "fixtures" / "BRK-0001.step"
"""sheet-bracket's BRK-0001: a 40 mm U of 2 mm DC01, 30 mm deep. At a K of 0.42 its flat length is
32 + 2 * 16 + 2 * (pi / 2) * (2 + 0.42 * 2) = 72.922123 mm (packages/benchhand-core/tests/api/test_sheet_flatmat_host.py)."""
CANTILEVER = ROOT / "providers" / "topopt-scikit" / "tests" / "fixtures"
"""topopt-cantilever's mesh and group map: held at group 1, 100 N down on group 2 (providers/topopt-scikit)."""
CALL = """
import json, sys
from pathlib import Path
from benchhand.cli.edge import Host, build_edge
from benchhand_core.middleware.step import ToolReport

name, method, params = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
edge = build_edge(None, Host.current())
host = edge.providers
report = ToolReport(edge.context())
inputs = host.open_inputs(report, [name])
try:
    found = {each.name: each.source.value for each in host.discover().providers}
    with host.lease(name, report=report, inputs=inputs) as lease:
        outcome = lease.call(method, params).result(1200)
finally:
    host.close()
failure = outcome.failure
print(json.dumps({
    "source": found.get(name),
    "failure": None if failure is None else str(failure),
    "coverage": outcome.coverage,
    "output": None if outcome.result is None else outcome.result["output"],
    "artifacts": [[each.name, each.role] for each in outcome.artifacts],
}))
"""
"""What the installed host runs from the project folder: the edge's own provider host, a lease on the provider named
over the call's opened inputs, and one call, printed as JSON with the source discovery found the provider at."""


@pytest.fixture(scope="module")
def candidate(tmp_path_factory: pytest.TempPathFactory) -> Candidate:
    """The candidate, once for the module."""
    return _candidate(tmp_path_factory.mktemp("candidate"))


def _call(
    candidate: Candidate, project: Path, env: dict[str, str], name: str, method: str, **params: Any
) -> Any:
    script = project.parent / "script" / "call.py"
    script.parent.mkdir()
    script.write_text(CALL, encoding="utf-8")
    params = {"projectRoot": str(project), "outDir": str(project / "out"), **params}
    out = ok_in(project, env, candidate.venv / "bin" / "python", script, name, method, json.dumps(params))
    return json.loads(out.strip().splitlines()[-1])


def _installed(cache: Path) -> set[str]:
    """The distributions of every provider environment the host built under the benchhand ``cache``."""
    return {path.name for path in (cache / "envs").glob("*/lib/python*/site-packages/*.dist-info")}


def test_an_installed_candidate_builds_sheet_flatmat_from_its_wheel_folder_and_unfolds_sheet_bracket(
    candidate: Candidate, tmp_path: Path
) -> None:
    project, env, cache = user_of(candidate, tmp_path)
    shutil.copyfile(BRACKET, project / "BRK-0001.step")
    unfold = {
        "step": str(project / "BRK-0001.step"),
        "kFactor": 0.42,
        "dxf": str(project / "out" / "BRK-0001.dxf"),
    }
    found = _call(candidate, project, env, "sheet-flatmat", "cad-app/unfold", input=unfold)

    assert (found["source"], found["failure"], found["coverage"]) == ("builtin", None, "pass")
    output = found["output"]
    assert (output["flatSize"], len(output["bends"]), output["readback"]) == (
        {"x": 72.922123, "y": 30.0},
        2,
        {"agrees": True, "problems": []},
    )
    assert found["artifacts"] == [["BRK-0001.dxf", "dxf"]]
    own = own_version(candidate.root, FLATMAT)
    assert {
        f"benchhand_flatmat-{own}.dist-info",
        f"benchhand_provider-{candidate.version}.dist-info",
    } <= _installed(cache)
    assert not (cache / "workspace-wheels").exists()  # no checkout wheel took a pin's place


def _stand_in(folder: Path, name: str, output: str) -> None:
    path = folder / name
    path.write_text(f"#!{sys.executable}\nimport sys\nsys.stdout.write({output!r})\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def test_an_installed_candidate_builds_solver_calculix_from_its_wheel_folder_and_its_probe_answers(
    candidate: Candidate, tmp_path: Path
) -> None:
    """``benchhand solver-calculix probe``, run as the user runs the installed CLI. Stand-in gmsh 5.0.0 and ccx 2.24
    on PATH are the only fakes; no FreeCAD install is there, so the provider takes them from PATH."""
    project, env, cache = user_of(candidate, tmp_path)
    tools = tmp_path / "tools"
    tools.mkdir()
    _stand_in(tools, "gmsh", "5.0.0\n")
    _stand_in(tools, "ccx", "\n  This is Version 2.24\n")
    env |= {"PATH": f"{tools}{os.pathsep}{env['PATH']}", "BENCHHAND_FREECAD_ROOT": str(tmp_path / "freecad")}
    benchhand = candidate.venv / "bin" / "benchhand"
    done = subprocess.run(
        [benchhand, "solver-calculix", "probe", "--json"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    envelope = json.loads(done.stdout)
    # Both tools run and report a version the provider accepts, so the probe is ready: coverage pass, exit 0.
    assert (done.returncode, envelope["status"], envelope["verdict"]) == (0, "ok", "pass"), done.stderr
    assert envelope["payload"]["output"]["verdict"] == "ready"
    needs = {need["name"]: need for need in envelope["payload"]["output"]["needs"]}
    assert {name: need["version"] for name, need in needs.items()} == {"gmsh": "5.0.0", "ccx": "2.24"}
    inputs = {(each.get("root"), each["path"]) for each in envelope["provenance"]["inputs"]}
    assert {
        ("package", "providers/builtin/solver-calculix/benchhand-provider.toml"),
        ("package", "providers/builtin/solver-calculix/requirements.txt"),
    } <= inputs
    assert {
        "benchhand_solver_calculix-0.1.0.dist-info",
        f"benchhand_provider-{candidate.version}.dist-info",
    } <= _installed(cache)
    assert not (cache / "workspace-wheels").exists()


def test_an_installed_candidate_builds_topopt_scikit_from_its_wheel_folder_and_answers_a_density_call(
    candidate: Candidate, tmp_path: Path
) -> None:
    _answers_a_density_call(candidate, tmp_path)


def _answers_a_density_call(candidate: Candidate, tmp_path: Path) -> None:
    """Two iterations on the cantilever: the run stops short of converging, so it returns its field with
    ``topopt.not_converged``, which is the provider's answer, not a failure of the start."""
    project, env, cache = user_of(candidate, tmp_path)
    mesh, groups = project / "mesh.msh", project / "groups.json"
    shutil.copyfile(CANTILEVER / "cantilever.msh", mesh)
    shutil.copyfile(CANTILEVER / "cantilever.groups.json", groups)
    density = {
        "mesh": str(mesh),
        "meshSha256": hashlib.sha256(mesh.read_bytes()).hexdigest(),
        "groupMap": str(groups),
        "material": {"eMpa": 2000.0, "nu": 0.35},
        "cases": [{"id": "tip", "held": [1], "loads": [{"group": 2, "forceN": [0.0, -100.0, 0.0]}]}],
        "keep": [],
        "volumeFraction": 0.4,
        "filterRadiusMm": 7.5,
        "maxIterations": 2,
        "field": str(project / "out" / "density.vtu"),
    }
    found = _call(candidate, project, env, "topopt-scikit", "solver/density", input=density)

    assert (found["source"], found["failure"], found["coverage"]) == ("builtin", None, "unknown")
    assert (found["output"]["iterations"], found["output"]["code"]) == (2, "topopt.not_converged")
    assert found["artifacts"] == [["density.vtu", "density-field"]]
    assert {
        "benchhand_topopt_scikit-1.0.0.dist-info",
        f"benchhand_provider-{candidate.version}.dist-info",
    } <= _installed(cache)
    assert not (cache / "workspace-wheels").exists()


BOXES = {
    "kernel-cadquery": (
        "cadquery",
        "import cadquery as cq\n\nPARAMS = {}\n\n\ndef build(params):\n    return cq.Workplane('XY').box(10, 20, 30)\n",
    ),
    "kernel-build123d": (
        "build123d",
        "from build123d import Box\n\nPARAMS = {}\n\n\ndef build(params):\n    return Box(10, 20, 30)\n",
    ),
}
"""Each kernel provider's fixture part: a 10 by 20 by 30 mm box in its kernel, as the kernel suites build it."""


@pytest.mark.parametrize("name", sorted(BOXES))
def test_an_installed_candidate_starts_each_kernel_provider_from_its_wheelhouse_and_builds_a_part(
    candidate: Candidate, tmp_path: Path, name: str
) -> None:
    """The installed benchhand-kernel's entry point names the provider; its lock's pins of benchhand-contracts,
    benchhand-kernel, benchhand-provider and benchhand-sdk take the candidate's wheels from the wheelhouse, and a
    ``kernel/build`` of the ``parts`` stage builds the box. About 20 to 30 s, since it builds the kernel's whole
    environment: a ``wheel`` test, which the merge queue and the release smoke run, never a PR's fast tier."""
    project, env, cache = user_of(candidate, tmp_path)
    _builds_a_box(candidate, project, env, cache, name)


@pytest.mark.enable_socket  # the loopback index
@pytest.mark.parametrize("name", sorted(BOXES))
def test_a_tool_install_from_an_index_with_no_wheelhouse_takes_benchhands_own_pins_from_it_and_builds_a_part(
    candidate: Candidate, tmp_path: Path, name: str
) -> None:
    """A stable install as a user makes it (bhn-l1veq): a clean home whose ``UV_DEFAULT_INDEX`` names the one index
    uv takes packages from, which holds the release's wheels and sends uv to PyPI for every other project, as a
    company mirror does; ``uv tool install benchhand`` from it, and no ``BENCHHAND_*`` variable. The only other
    ``UV_*`` one names the runner's Pythons, which a user's own uv has. The kernel's lock pins benchhand's own four
    distributions at the placeholder; with no wheelhouse the host takes the sha256s that index lists for their exact
    version, the sync takes every wheel from it, and the box builds. ``UV_DEFAULT_INDEX`` is the supported way to
    name the index: a second source in uv's settings is refused (PR #1581 review). It builds the kernel's whole
    environment: a ``wheel`` test, never a PR's fast tier."""
    assert UV is not None
    project, env, _ = user_of(candidate, tmp_path)
    env = {key: value for key, value in env.items() if not key.startswith(("BENCHHAND_", "UV_"))}
    with _index_over_pypi(candidate.dist) as index:
        env["UV_DEFAULT_INDEX"] = index
        install = (
            "tool",
            "install",
            "--quiet",
            "--python",
            sys.executable,
            f"benchhand=={candidate.version}",
        )
        ok_in(tmp_path, env, UV, *install)
        tool = Path(ok_in(tmp_path, env, UV, "tool", "dir").strip()) / "benchhand"
        assert (Path(ok_in(tmp_path, env, UV, "tool", "dir", "--bin").strip()) / "benchhand").exists()
        cache = Path(env["HOME"]) / ".cache" / "benchhand"
        env["PATH"] = os.pathsep.join([str(Path(UV).parent), "/usr/bin", "/bin"])
        env["UV_PYTHON_INSTALL_DIR"] = (
            _rc_candidate.python_dir()
        )  # the runner's Pythons, which a user's uv has
        _builds_a_box(dataclasses.replace(candidate, venv=tool), project, env, cache, name)


@contextmanager
def _index_over_pypi(dist: Path) -> Iterator[str]:
    """A loopback simple index (PEP 503) while the block runs, its URL: the page of each project of a wheel in
    ``dist`` lists those wheels with their sha256, and any other project's page is a redirect to PyPI's."""
    wheels = {wheel.name: wheel for wheel in sorted(dist.glob("*.whl"))}
    projects: dict[str, list[Path]] = {}
    for wheel in wheels.values():
        projects.setdefault(wheel.name.split("-")[0].replace("_", "-").lower(), []).append(wheel)

    class Index(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parts = [part for part in self.path.split("?")[0].split("/") if part]
            if len(parts) == 2 and parts[0] == "files" and parts[1] in wheels:
                self._send(200, wheels[parts[1]].read_bytes(), "application/octet-stream")
            elif len(parts) == 1 and parts[0] in projects:
                links = "".join(
                    f'<a href="/files/{wheel.name}#sha256={hashlib.sha256(wheel.read_bytes()).hexdigest()}">'
                    f"{wheel.name}</a>\n"
                    for wheel in projects[parts[0]]
                )
                self._send(200, f"<html><body>\n{links}</body></html>\n".encode(), "text/html")
            elif len(parts) == 1:
                self.send_response(302)
                self.send_header("Location", f"https://pypi.org/simple/{parts[0]}/")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self._send(404, b"", "text/plain")

        do_HEAD = do_GET  # uv asks a wheel's size before it reads its metadata

        def _send(self, status: int, body: bytes, kind: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - the handler's own signature
            """No request log on the test's stderr."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Index)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_an_installed_candidate_with_no_managed_python_installs_one_and_starts_the_kernel_provider(
    candidate: Candidate, tmp_path: Path
) -> None:
    """A user whose uv has no Python of the lock's ``requires-python`` (an empty ``UV_PYTHON_INSTALL_DIR``, and only
    managed Pythons, so the runner's own 3.12 isn't found): the host runs ``uv python install`` once, which
    downloads the CPython, then builds kernel-build123d's environment and the box (bhn-w4kce). It downloads a CPython
    and builds the kernel's whole environment: a ``wheel`` test, never a PR's fast tier."""
    project, env, cache = user_of(candidate, tmp_path)
    pythons = tmp_path / "no-pythons"
    pythons.mkdir()
    env |= {"UV_PYTHON_INSTALL_DIR": str(pythons), "UV_PYTHON_PREFERENCE": "only-managed"}
    _builds_a_box(candidate, project, env, cache, "kernel-build123d")
    installed = [path.name for path in pythons.glob("cpython-*")]
    assert installed and all(name.startswith("cpython-3.12") for name in installed), installed
    assert not (tmp_path / "home" / ".local" / "bin").exists()  # --no-bin: no python3.12 on the user's PATH


def _builds_a_box(candidate: Candidate, project: Path, env: dict[str, str], cache: Path, name: str) -> None:
    """The kernel provider ``name`` of the installed candidate builds its fixture box from the ``parts`` stage."""
    kernel, source = BOXES[name]
    model = project / "parts" / "TST-0001" / "model.py"
    model.parent.mkdir(parents=True)
    model.write_text(source, encoding="utf-8")
    folder = project / "out" / "parts" / "TST-0001"
    folder.mkdir(parents=True)
    outputs = {"step": folder / "part.step", "glb": folder / "part.glb", "record": folder / "build.json"}
    part = {
        "pn": "TST-0001",
        "model": str(model),
        "kernel": kernel,
        "outputs": {role: str(path) for role, path in outputs.items()},
        "expectedSolids": 1,
    }
    found = _call(
        candidate, project, env, name, "kernel/build", input={"stage": "parts", "parts": [part], "workers": 1}
    )

    assert (found["source"], found["failure"], found["coverage"]) == ("entry-point", None, "pass"), found[
        "failure"
    ]
    assert [(each["pn"], each["status"]) for each in found["output"]["parts"]] == [("TST-0001", "pass")]
    assert json.loads(outputs["record"].read_text(encoding="utf-8"))["kernel"] == {
        "name": kernel,
        "version": {"build123d": "0.14.0", "cadquery": "2.8.0"}[kernel],
    }
    assert outputs["step"].read_text(encoding="utf-8").startswith("ISO-10303-21;")
    assert {
        f"{distribution}-{candidate.version}.dist-info"
        for distribution in ("benchhand_contracts", "benchhand_kernel", "benchhand_provider", "benchhand_sdk")
    } <= _installed(cache)
    assert not (cache / "workspace-wheels").exists()


LAMP_FDM = ROOT / "tests" / "fixtures" / "lamp-fdm"
H2D = {"build_volume_mm": [325, 320, 325], "nozzle_mm": [0.4], "hotend_max_c": 350, "bed_max_c": 120}
LAMP_PARTS = ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
ENVIRONMENT_MARKER = "benchhand-environment.json"
"""The marker a finished environment holds (``providers/environments/store.py``, ``MARKER_FILE``): a build or
warm-up the server's exit cut short leaves a ``<key>.partial-<random>`` folder without it."""


def _ok(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["status"] == "ok", envelope
    return envelope["payload"]


def _served(candidate: Candidate, env: dict[str, str], cwd: Path, home: Path) -> Served:
    """The installed ``benchhand mcp`` in ``cwd``, with the user's environment ``env`` of ``user_of``."""
    return Served(candidate.venv, cwd, home, env)


def _built_lamp(candidate: Candidate, tmp_path: Path) -> tuple[dict[str, Any], Path]:
    """A copy of lamp-fdm initialised, given its printer, saved and built through the installed ``benchhand mcp``:
    the job's ``jobs.result`` payload and its job folder. The server starts twice, since ``init`` writes the project
    id into ``benchhand.toml``, which a server started before it would find changed."""
    project, env, _ = user_of(candidate, tmp_path)
    shutil.rmtree(project)
    shutil.copytree(LAMP_FDM, project)
    lamp = project.resolve()
    home = Path(env["HOME"])
    first = _served(candidate, env, tmp_path, home)
    try:
        _ok(init_open(first.call, {"folder": str(lamp), "init": True}))
        _ok(first.call("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D}))
        first.close()
    finally:
        first.kill()
    server = _served(candidate, env, lamp, home)
    try:
        _ok(server.call("project.open", {}))
        saved = _ok(
            server.call("version.save", {"message": "The lamp", "op_id": "01JH0000000000000000000001"})
        )
        started = server.call("model.build", {"version": saved["version"]})
        assert started["status"] == "pending", started
        job_id = started["job"]["jobId"]
        # The job ends on its own: each provider call has its deadline (the default 300 s for the sweep), and the
        # wheel tier's pytest timeout bounds the test. The wait's own bound only keeps a lost job from hanging it.
        wait_until(
            lambda: (
                _ok(server.call("jobs.status", {"job_id": job_id}))["status"] not in ("queued", "running")
            ),
            SWEEP_BUILD_S,
            what="the sweep's build job to end",
            interval=1.0,
        )
        result = _ok(server.call("jobs.result", {"job_id": job_id}))
        server.close()
    finally:
        server.kill()
    return result, lamp / ".benchhand" / "tmp" / f"job-{job_id}"


def test_an_installed_candidate_sweeps_every_joint_of_lamp_fdm_on_the_real_kernels_one_result_per_side(
    candidate: Candidate, tmp_path: Path
) -> None:
    """M3.12b (bhn-ni4ib.47): the lamp's parts are CadQuery models, built in the cadquery environment, and the sweep
    goes to the build123d environment over their STEP files, which both kernels read through OCCT. From the installed
    candidate, ``model.build`` of a saved copy of lamp-fdm builds its parts with kernel-cadquery, assembles them
    and sends one ``joint_sweep`` to kernel-build123d: each side of the revolute j-003 gets its own result, and the
    fixed j-007, j-008 and j-009 are not applicable. It builds two kernel environments and six parts: a ``wheel``
    test, never a PR's fast tier."""
    result, job = _built_lamp(candidate, tmp_path)

    kept = result["result"]
    assert (kept["status"], {row["state"] for row in kept["payload"]["parts"]}) == ("ok", {"built"}), kept
    checks = json.loads((job / "checks.json").read_bytes())["checks"]
    rows = [each for each in checks if each["check"] == "joint_sweep"]
    assert sorted(each["subject"] for each in rows) == ["j-003/high", "j-003/low", "j-007", "j-008", "j-009"]
    swept = {each["subject"]: each for each in rows}
    travel = {"quantity": "travel", "unit": "deg", "value": 45}
    assert {
        subject: (each["status"], each.get("reason"), each.get("measured")) for subject, each in swept.items()
    } == {
        "j-003/low": ("pass", None, travel),
        "j-003/high": ("pass", None, travel),
        **{joint: ("not_applicable", "joint.fixed", None) for joint in ("j-007", "j-008", "j-009")},
    }
    for side in ("j-003/low", "j-003/high"):
        assert swept[side]["report"]["left_out"] == []
        assert swept[side]["report"]["samples"] >= 46, "fewer poses than one per degree of the 45 deg travel"
    # The parts are CadQuery models, built by kernel-cadquery; the sweep ran where python-fcl is, in build123d's own.
    # The server also warms every runnable provider's environment once the project binds (spec 014 FR-003), so the
    # cache holds those as well: only the finished environments that hold a kernel are the build's, one per kernel,
    # shared with the warm-up.
    records = sorted((job / "kernel" / "cadquery" / "parts").glob("*/build.json"))
    assert [path.parent.name for path in records] == LAMP_PARTS
    assert {json.loads(path.read_bytes())["kernel"]["name"] for path in records} == {"cadquery"}
    assert [path.name for path in (job / "kernel").iterdir()] == ["cadquery"]
    environments = {
        marker.parent.name: {
            path.name for path in marker.parent.glob("lib/python*/site-packages/*.dist-info")
        }
        for marker in (_cache(tmp_path) / "envs").glob(f"*/{ENVIRONMENT_MARKER}")
    }
    kernels = [
        flags
        for flags in (
            (
                "cadquery-2.8.0.dist-info" in names,
                "build123d-0.14.0.dist-info" in names,
                "python_fcl-0.7.0.11.dist-info" in names,
            )
            for names in environments.values()
        )
        if any(flags)
    ]
    assert sorted(kernels) == [(False, True, True), (True, False, False)], environments


def _cache(tmp_path: Path) -> Path:
    """The benchhand cache folder of the user ``_built_lamp`` ran as."""
    return tmp_path / "benchhand-cache"


TOPOPT_MANIFEST = "benchhand_core/providers/builtin/topopt-scikit/benchhand-provider.toml"


def _break_topopt_command(dist: Path) -> None:
    """The benchhand-core wheel of ``dist`` rewritten with its topopt-scikit manifest's command naming a module no
    wheel holds, and its RECORD line to match: a manifest ``check_own_dist`` passes, since its lock still agrees."""
    _rewrite(
        dist,
        "benchhand_core-*.whl",
        TOPOPT_MANIFEST,
        b'"-m", "benchhand_topopt_scikit"]',
        b'"-m", "benchhand_topopt_scikit_missing"]',
    )


def _rewrite(dist: Path, pattern: str, member: str, old: bytes, new: bytes) -> None:
    """The one wheel of ``dist`` that ``pattern`` matches, rewritten with ``old`` replaced by ``new`` in its
    ``member``, and its RECORD line to match, as a wheel built that way would hold it."""
    (wheel,) = dist.glob(pattern)
    with zipfile.ZipFile(wheel) as archive:
        members = [(info, archive.read(info)) for info in archive.infolist()]
    data = {info.filename: data for info, data in members}[member]
    broken = data.replace(old, new)
    assert broken != data
    record = f"{member},{_record_hash(data)},{len(data)}"
    wheel.unlink()
    with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as archive:
        for info, each in members:
            if info.filename == member:
                each = broken
            elif info.filename.endswith(".dist-info/RECORD"):
                fixed = f"{member},{_record_hash(broken)},{len(broken)}"
                assert record in each.decode()
                each = each.decode().replace(record, fixed).encode()
            archive.writestr(info, each)


def _record_hash(data: bytes) -> str:
    return "sha256=" + urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def test_release_smoke_uses_supplied_candidate_wheels(
    candidate: Candidate, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Given the release's wheels in ``BENCHHAND_RC_DIST``, the smoke starts the providers from those and builds
    none of its own: in a complete wheel folder whose benchhand-core wheel's topopt-scikit manifest names a module no
    wheel holds, the density call fails, and nothing was stamped or built."""

    def refused(*_: object, **__: object) -> None:
        raise RuntimeError("the smoke stamped or built a candidate of its own")

    supplied = tmp_path / "supplied"
    shutil.copytree(candidate.dist, supplied)
    _break_topopt_command(supplied)
    monkeypatch.setenv("BENCHHAND_RC_DIST", str(supplied))
    monkeypatch.setattr(_rc_candidate, "stamp_and_build", refused)
    monkeypatch.setattr(_rc_candidate, "release", refused)
    (tmp_path / "candidate").mkdir()
    broken = _candidate(tmp_path / "candidate")
    assert (broken.dist, broken.version) == (supplied, candidate.version)
    (tmp_path / "user").mkdir()
    with pytest.raises(AssertionError, match="infra.provider.exited: the provider exited"):
        _answers_a_density_call(broken, tmp_path / "user")


CADQUERY_MANIFEST = "benchhand_kernel/cadquery/benchhand-provider.toml"


def test_check_dist_refuses_a_candidate_whose_kernel_manifest_pins_benchhand_kernel_at_the_placeholder(
    candidate: Candidate, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-063: each kernel manifest pins benchhand-kernel at the release. The builder installs from the lock, not
    the manifest's dependencies, so only check-dist sees a stale pin: once one packaged manifest's pin is back at
    0.0.0, with the wheel's RECORD to match, check-dist fails and names that manifest (PR #1139 review). A scratch
    candidate holds wheels alone, so what check-dist says of the folder before the edit is the baseline."""
    supplied = tmp_path / "dist"
    shutil.copytree(candidate.dist, supplied, ignore=shutil.ignore_patterns("SHA256SUMS"))
    check = ["check-dist", str(supplied), candidate.version, "--root", str(candidate.root)]
    release_gate(check)
    before = capsys.readouterr().err.splitlines()
    assert not [line for line in before if "benchhand_kernel" in line]
    pin = f'"benchhand-kernel=={candidate.version}"'.encode()
    _rewrite(supplied, "benchhand_kernel-*.whl", CADQUERY_MANIFEST, pin, b'"benchhand-kernel==0.0.0"')

    assert release_gate(check) == 1
    added = [line for line in capsys.readouterr().err.splitlines() if line not in before]
    assert added == [
        f"release-gate: benchhand_kernel-{candidate.version}-py3-none-any.whl: {CADQUERY_MANIFEST} pins "
        f"['benchhand-kernel==0.0.0'], not benchhand-kernel=={candidate.version} alone (FR-063)"
    ]


LAMP = ROOT / "tests" / "fixtures" / "lamp-fdm"
LAMP_PRINTER = {"build_volume_mm": [325, 320, 325], "nozzle_mm": [0.4], "hotend_max_c": 350, "bed_max_c": 120}
"""The lamp's printer, h2d, as its ``[machines]`` names it: a Bambu Lab H2D's build volume, nozzle and limits."""
LAMP_ALL = ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
LAMP_MADE = ["LMP-0001", "LMP-0004"]
LAMP_DOCUMENTS = ["viewer/index.html", "report/report.json", "report/index.html", "report/report.pdf"]
LAMP_SWEEP_S = 60
"""The deadline the copy's ``benchhand.toml`` gives kernel-build123d's ``kernel/inspect``: the joint sweep is
``test_an_installed_candidate_sweeps_every_joint_of_lamp_fdm_*``'s (M3.12b), so here it may read ``unknown``."""
LAMP_BUILD_S = 3600


def _payload(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["status"] == "ok", envelope
    return envelope["payload"]


def _lamp_build(candidate: Candidate, tmp_path: Path, fixture: Path = LAMP) -> tuple[dict[str, Any], Path]:
    """A copy of ``fixture``, lamp-fdm unless another is given, initialised, given its printer, saved and built
    through the installed ``benchhand mcp``: the ``jobs.result`` payload and the job folder. The server starts twice, since ``init`` writes the project id
    into ``benchhand.toml``, which a server started before it would find changed."""
    project, env, _ = user_of(candidate, tmp_path)
    shutil.rmtree(project)
    shutil.copytree(fixture, project)
    with (project / "benchhand.toml").open("a", encoding="utf-8") as settings:
        settings.write(f'\n[providers.timeouts]\n"kernel-build123d:kernel/inspect" = {LAMP_SWEEP_S}\n')
    lamp = project.resolve()
    home = Path(env["HOME"])
    first = Served(candidate.venv, tmp_path, home, env)
    try:
        _payload(init_open(first.call, {"folder": str(lamp), "init": True}))
        _payload(first.call("machine.new", {"process": "fdm", "id": "h2d", "fields": LAMP_PRINTER}))
        first.close()
    finally:
        first.kill()
    server = Served(candidate.venv, lamp, home, env)
    try:
        _payload(server.call("project.open", {}))
        saved = _payload(
            server.call("version.save", {"message": "The lamp", "op_id": "01JH0000000000000000000002"})
        )
        started = server.call("model.build", {"version": saved["version"]})
        assert started["status"] == "pending", started
        job_id = started["job"]["jobId"]
        wait_until(
            lambda: (
                _payload(server.call("jobs.status", {"job_id": job_id}))["status"]
                not in ("queued", "running")
            ),
            LAMP_BUILD_S,
            what="the lamp's build to finish",
            interval=2.0,
        )
        result = _payload(server.call("jobs.result", {"job_id": job_id}))
        server.close()
    finally:
        server.kill()
    return result, lamp / ".benchhand" / "tmp" / f"job-{job_id}"


@pytest.fixture(scope="module")
def lamp_built(candidate: Candidate, tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], Path]:
    """One build of lamp-fdm through the installed candidate, for the module's lamp cases: the ``jobs.result`` payload
    and the job folder. Each case reads it and changes nothing, and each carries ``LAMP_BUILT_GROUP``."""
    return _lamp_build(candidate, tmp_path_factory.mktemp("lamp"))


LAMP_BUILT_GROUP = pytest.mark.xdist_group("release-providers-lamp")
"""The ``--dist loadgroup`` group of ``lamp_built``'s cases: they share one worker, so the module builds lamp-fdm once
rather than once on each worker that takes one of them."""


@LAMP_BUILT_GROUP
def test_an_installed_candidate_builds_lamp_fdm_unpatched_on_cadquery_with_its_viewer_report_and_print_files(
    lamp_built: tuple[dict[str, Any], Path],
) -> None:
    """M3.7e (bhn-ni4ib.46): from the installed candidate, ``model.build`` of a saved copy of lamp-fdm, its models
    as the fixture holds them, builds every part and the assembly on kernel-cadquery and publishes the viewer and
    the report, each listed in the receipt. The FDM plugin measures each made part on the same kernel: both fit the
    printer. Each has its 3MF and STL from one kernel-build123d export, whose lib3mf and trimesh read both back
    (M3.20, bhn-ni4ib.21): LMP-0001's ``fdm.print_readback`` passes. LMP-0004's STEP reference mesh lies
    0.0784 mm from a 1.2 mm fillet's torus, past its 0.0625 mm budget, so that face is measured on the B-rep (M3.20b,
    bhn-g8glc). At the fixture's 2.4 mm shade wall its rim torus's own mesh lies past the reach, so LMP-0004's readback
    is unknown with ``readback.not_compared`` (bhn-iradr, bhn-l0vrv). It builds the kernel environments and six real
    parts: a ``wheel`` test, never a PR's fast tier."""
    result, job = lamp_built

    kept = result["result"]
    assert kept["status"] == "ok", kept
    payload = kept["payload"]
    assert ({row["pn"]: row["state"] for row in payload["parts"]}, payload["assembly"]) == (
        dict.fromkeys(LAMP_ALL, "built"),
        "built",
    )
    receipt = json.loads((job / "receipt.json").read_bytes())
    producers = {row["role"]: row["producer"] for row in receipt["outputs"]}
    prints = [f"print/{pn}.{fmt}" for pn in LAMP_MADE for fmt in ("3mf", "stl")]
    assert {role: producers.get(role) for role in [*LAMP_DOCUMENTS, *prints]} == {
        **dict.fromkeys(LAMP_DOCUMENTS, "benchhand"),
        **dict.fromkeys(prints, "kernel-build123d"),
    }
    assert (job / "viewer" / "index.html").stat().st_size > 0
    assert (job / "report" / "report.pdf").read_bytes().startswith(b"%PDF")
    report = json.loads((job / "report" / "report.json").read_bytes())
    assert report["version"] == payload["version"]
    checks = json.loads((job / "checks.json").read_bytes())["checks"]
    fits = {each["subject"]: each["status"] for each in checks if each["check"] == "fdm.fits_build_volume"}
    assert fits == dict.fromkeys(LAMP_MADE, "pass")
    readback = {each["subject"]: each for each in checks if each["check"] == "fdm.print_readback"}
    # lib3mf has no Linux arm64 wheel, and py-lib3mf reads the files there, so every host reads them back (bhn-g0han).
    read = {"LMP-0001": ("pass", None), "LMP-0004": ("unknown", "readback.not_compared")}
    assert {pn: (each["status"], each.get("reason")) for pn, each in readback.items()} == read
    assert {pn: sorted(each["report"]["files"]) for pn, each in readback.items()} == dict.fromkeys(
        LAMP_MADE, ["3mf", "stl"]
    )


PLATES = ("print/plates/h2d-1.3mf", "print/plates/h2d-1.step")
"""The lamp's one plate on the H2D's bed (M6.6a): its two parts are PETG, so they share a plate."""


def _receipt_rows(job: Path, prefix: str) -> dict[str, dict[str, Any]]:
    """The rows of ``job``'s receipt whose role starts with ``prefix``, by role."""
    receipt = json.loads((job / "receipt.json").read_bytes())
    return {row["role"]: row for row in receipt["outputs"] if row["role"].startswith(prefix)}


CORE_3MF = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
"""The 3MF core specification's namespace, in ElementTree's notation."""


def _placed_parts(plate: Path) -> list[str]:
    """The names of the objects ``plate``'s build items place, sorted: each item's ``objectid`` resolved to the object
    it points at. An object id that repeats, an object with no name, and an item that names no object fail."""
    with zipfile.ZipFile(plate) as archive:
        model = ElementTree.fromstring(archive.read("3D/3dmodel.model"))  # noqa: S314 - the build's own file
    named: dict[str, str] = {}
    for each in model.iterfind(f"{CORE_3MF}resources/{CORE_3MF}object"):
        number, name = each.get("id"), each.get("name")
        assert number is not None and name is not None and number not in named, (number, name, named)
        named[number] = name
    ids = [each.get("objectid") for each in model.iterfind(f"{CORE_3MF}build/{CORE_3MF}item")]
    unresolved = [each for each in ids if each not in named]
    assert not unresolved, (ids, named)
    return sorted(named[each] for each in ids if each is not None)


@LAMP_BUILT_GROUP
def test_an_installed_candidate_lays_the_lamp_s_printed_parts_on_one_plate_of_the_h2d_and_publishes_its_files(
    lamp_built: tuple[dict[str, Any], Path],
) -> None:
    """M6.6a (bhn-bn3w.9.18), from the installed candidate: the build of lamp-fdm lists ``print/plates/h2d-1.3mf`` and
    ``.step`` and no other plate, kernel-build123d produced both, and each file in the job folder is the bytes its
    row's sha256 and size name. The 3MF holds one object named for each of the lamp's two printed parts, LMP-0001
    and LMP-0004, and one build item each, which places that object, so each part is placed once, and the STEP is a STEP file."""
    _, job = lamp_built

    rows = _receipt_rows(job, "print/plates/")
    assert {role: row["producer"] for role, row in rows.items()} == dict.fromkeys(PLATES, "kernel-build123d")
    assert sorted(path.name for path in (job / "print" / "plates").iterdir()) == ["h2d-1.3mf", "h2d-1.step"]
    for role, row in rows.items():
        held = (job / role).read_bytes()
        assert (hashlib.sha256(held).hexdigest(), len(held)) == (row["sha256"], row["size"]), role
    assert (job / PLATES[1]).read_bytes().startswith(b"ISO-10303-21;")
    assert _placed_parts(job / PLATES[0]) == sorted(LAMP_MADE)


@LAMP_BUILT_GROUP
def test_an_installed_candidate_names_the_plate_and_its_files_in_each_printed_part_s_print_readback(
    lamp_built: tuple[dict[str, Any], Path],
) -> None:
    """M6.6a: each of LMP-0001 and LMP-0004 has its ``fdm.print_readback`` report name its plate, ``h2d-1``, and the
    sha256 of the plate's 3MF and STEP as the build published them, which are the files in the job folder."""
    _, job = lamp_built

    checks = json.loads((job / "checks.json").read_bytes())["checks"]
    readback = {each["subject"]: each for each in checks if each["check"] == "fdm.print_readback"}
    files = {
        fmt: hashlib.sha256((job / f"print/plates/h2d-1.{fmt}").read_bytes()).hexdigest()
        for fmt in ("3mf", "step")
    }
    assert {pn: each["report"].get("plate") for pn, each in readback.items()} == dict.fromkeys(
        LAMP_MADE, {"name": "h2d-1", "files": files}
    )


SHEET_BRACKET = ROOT / "tests" / "fixtures" / "sheet-bracket"
BRACKET_CHECKS = {
    "sheet.unfold": ("pass", None),
    "sheet.k_factor": ("pass", None),
    "sheet.min_flange": ("unknown", "bend.tooling_missing"),
    "sheet.hole_to_bend": ("unknown", "bend.tooling_missing"),
    "sheet.bend_relief": ("pass", None),
    "sheet.bend_sequence": ("unknown", "bend.tooling_missing"),
    "sheet.other_rules": ("unknown", "bend.tooling_missing"),
}
"""BRK-0001's sheet results on the fixture's ``brake-a``, whose v12 isn't flatmat's catalogue die
(``packages/benchhand-core/tests/kernel/test_build_sheet_process.py``)."""


def test_an_installed_candidate_builds_sheet_bracket_with_its_cut_files_and_sheet_results(
    candidate: Candidate, tmp_path: Path
) -> None:
    """M4.16a (bhn-hdcaj.37): from the installed candidate, ``model.build`` of a saved copy of sheet-bracket builds
    BRK-0001 on kernel-cadquery and runs the sheet plugin: both rounds of ``cad-app/unfold`` on the installed
    sheet-flatmat, ``cut/BRK-0001.dxf`` from the second, produced by it, and ``cut/BRK-0001.bends.json`` with K
    0.42 from the press brake's coupon row, each listed in the receipt, and the seven sheet checks judged. It builds
    the kernel and flatmat environments: a ``wheel`` test, never a PR's fast tier."""
    result, job = _lamp_build(candidate, tmp_path, SHEET_BRACKET)

    kept = result["result"]
    assert kept["status"] == "ok", kept
    assert {row["pn"]: row["state"] for row in kept["payload"]["parts"]} == {"BRK-0001": "built"}
    receipt = json.loads((job / "receipt.json").read_bytes())
    producers = {row["role"]: row["producer"] for row in receipt["outputs"]}
    assert {role: producers.get(role) for role in ("cut/BRK-0001.dxf", "cut/BRK-0001.bends.json")} == {
        "cut/BRK-0001.dxf": "sheet-flatmat",
        "cut/BRK-0001.bends.json": "benchhand",
    }
    bends = json.loads((job / "cut" / "BRK-0001.bends.json").read_bytes())
    assert {bend["kFactor"] for bend in bends["bends"]} == {0.42}
    checks = json.loads((job / "checks.json").read_bytes())["checks"]
    sheet = {
        each["check"]: (each["status"], each.get("reason"))
        for each in checks
        if each["check"].startswith("sheet.")
    }
    assert sheet == BRACKET_CHECKS


LAMP_MOTION = ROOT / "tests" / "fixtures" / "lamp-fdm-motion"
DYNAMICS = next(each for each in OWN_PROVIDERS if each.name == "dynamics-mujoco")
HOLD_SUBJECT = "head-reach/j-003"
HOLD_LIMIT_DEG = tomllib.loads((LAMP_MOTION / "requirements.toml").read_text(encoding="utf-8"))["REQ-008"][
    "limit"
]["max"]
"""REQ-008's drift limit in degrees, which ``motion.hold`` judges inclusively (``checks/motion.py``, ``_within``)."""
SLACK_FRICTION_NM = 0.3
"""A head pivot slacker than REQ-004's load needs (0.8 kg at 70 mm is 0.55 N m): the head falls."""


def _motion_copy(fixture: Path, *, friction_nm: float | None) -> None:
    """Copy lamp-fdm-motion into ``fixture``, with ``joint_sweep`` out of its build checks (it is most of a build, and
    the cases read ``motion.hold`` alone) and, when given, the head pivot's friction set to ``friction_nm``. Both are
    edited as TOML, so a reformatted fixture still gives the same copy."""
    shutil.copytree(LAMP_MOTION, fixture, ignore=shutil.ignore_patterns("__pycache__"))
    flow = fixture / "flow.toml"
    document = tomlkit.parse(flow.read_text(encoding="utf-8"))
    checks = document["build"]["checks"]  # type: ignore[index]
    assert "joint_sweep" in checks
    checks.remove("joint_sweep")
    flow.write_text(tomlkit.dumps(document), encoding="utf-8")
    if friction_nm is not None:
        assembly = fixture / "assembly.toml"
        document = tomlkit.parse(assembly.read_text(encoding="utf-8"))
        (case,) = [each for each in document["motion_case"] if each["id"] == "head-reach"]  # type: ignore[union-attr]
        case["joint"]["j-003"]["friction_nm"]["value"] = friction_nm
        assembly.write_text(tomlkit.dumps(document), encoding="utf-8")


def _installed_hold(candidate: Candidate, tmp_path: Path, *, friction_nm: float | None) -> dict[str, Any]:
    """lamp-fdm-motion's ``motion.hold`` result from a build through the installed candidate, with dynamics-mujoco
    built from the host's stamped lock beside its own wheel from the wheel folder, and no workspace wheel."""
    fixture = tmp_path / "fixture"
    _motion_copy(fixture, friction_nm=friction_nm)

    result, job = _lamp_build(candidate, tmp_path / "run", fixture)

    kept = result["result"]
    assert kept["status"] == "ok", kept
    checks = json.loads((job / "checks.json").read_bytes())["checks"]
    (held,) = [each for each in checks if each["check"] == "motion.hold"]
    assert held["subject"] == HOLD_SUBJECT, held
    assert (held["measured"]["quantity"], held["measured"]["unit"]) == ("drift", "deg"), held
    own = own_version(candidate.root, DYNAMICS)
    installed = _installed(tmp_path / "run" / "benchhand-cache")
    assert {
        f"benchhand_dynamics_mujoco-{own}.dist-info",
        f"benchhand_provider-{candidate.version}.dist-info",
    } <= installed
    assert any(name.startswith("mujoco") for name in installed), sorted(installed)
    assert not (tmp_path / "run" / "benchhand-cache" / "workspace-wheels").exists()
    return held


def test_an_installed_candidate_starts_dynamics_mujoco_and_gets_a_measured_motion_hold_drift_of_lamp_fdm_motion(
    candidate: Candidate, tmp_path: Path
) -> None:
    """M6.9b (bhn-bn3w.9.25), from the installed candidate: ``model.build`` of a saved copy of lamp-fdm-motion builds
    the parts, asks kernel-build123d for their masses and sends ``head-reach`` to dynamics-mujoco, which the host
    builds from its stamped lock, with its own wheel from the wheel folder. The head pivot's 1.5 N m holds the head
    within REQ-008's limit, measured in degrees; the printed head's mass is only an estimate, so the result is
    ``unknown`` with ``motion.mass_estimated``, never a pass. The copy's flow leaves ``joint_sweep`` out: it is
    most of a build, and the case reads ``motion.hold`` alone. It builds three kernel environments and MuJoCo's:
    a ``wheel`` test, never a PR's fast tier."""
    held = _installed_hold(candidate, tmp_path, friction_nm=None)

    assert (held["status"], held.get("reason")) == ("unknown", "motion.mass_estimated"), held
    assert 0 <= held["measured"]["value"] <= HOLD_LIMIT_DEG


def test_an_installed_candidate_gets_a_measured_motion_hold_drift_past_the_limit_from_a_slack_head_pivot(
    candidate: Candidate, tmp_path: Path
) -> None:
    """M6.9b, from the installed candidate, as ``providers/dynamics-mujoco/host_tests/test_lamp_motion.py`` does from
    the checkout: with the head pivot's friction at 0.3 N m, below the 0.55 N m of REQ-004's load, the head falls, and
    ``motion.hold`` fails with a measured drift above REQ-008's limit. A provider that reports every drift as zero,
    as the held case alone can't tell from a measurement, fails here. It builds the same environments as the held
    case: a ``wheel`` test, never a PR's fast tier."""
    held = _installed_hold(candidate, tmp_path, friction_nm=SLACK_FRICTION_NM)

    assert held["status"] == "fail", held
    assert held["measured"]["value"] > HOLD_LIMIT_DEG


LAMP_FEA = ROOT / "tests" / "fixtures" / "lamp-fdm-fea"
LAMP_FEA_STRENGTH_MPA = float(
    tomllib.loads((LAMP_FEA / "materials.toml").read_text(encoding="utf-8"))["petg"]["mechanical"][
        "strength_mpa"
    ]
)
"""The strength lamp-fdm-fea's PETG states, which a credited safety factor is judged against."""
SOLVER_TOOLS = {name: shutil.which(name) for name in ("gmsh", "ccx")}
"""The gmsh and ccx the installed solver provider finds on ``PATH``, as ``freecad-qualification.yml`` puts the bundle's
first."""
LAMP_FEA_OPT_IN = "BENCHHAND_TEST_LAMP_FEA"
"""Set to 1 by ``freecad-qualification.yml`` alone: the two builds take about 13 minutes on one thread each, which the
wheels job's time limit can't hold, so a ``-m wheel`` run without it skips them, even with a gmsh and a ccx on
``PATH``. That workflow's evidence needs each case passed, so there a skip fails."""
FEA_CASE = "LMP-0001/head"


def _fea_checks(job: Path) -> dict[str, dict[str, Any]]:
    """The build's ``fea.*`` results by check id, for the lamp's one load case."""
    rows = json.loads((job / "checks.json").read_bytes())["checks"]
    found = {each["check"]: each for each in rows if each["check"].startswith("fea.")}
    assert {each["subject"] for each in found.values()} == {FEA_CASE}, found
    return found


@pytest.fixture(scope="module")
def lamp_fea(
    candidate: Candidate, tmp_path_factory: pytest.TempPathFactory
) -> list[tuple[dict[str, Any], Path]]:
    """Two clean builds of lamp-fdm-fea through the installed candidate, each in a project, caches and part cache of
    its own, so neither reuses the other's solves."""
    return [_lamp_build(candidate, tmp_path_factory.mktemp(f"fea{run}"), LAMP_FEA) for run in (1, 2)]


LAMP_FEA_GROUP = pytest.mark.xdist_group("release-providers-lamp-fea")
"""The ``--dist loadgroup`` group of ``lamp_fea``'s cases, for the same reason as ``LAMP_BUILT_GROUP``."""


pytestmark_fea = pytest.mark.skipif(
    os.environ.get(LAMP_FEA_OPT_IN) != "1" or None in SOLVER_TOOLS.values(),
    reason=f"needs {LAMP_FEA_OPT_IN}=1 and a gmsh and a ccx on PATH, as qualification gives the bundle's",
)


@pytestmark_fea
@LAMP_FEA_GROUP
def test_an_installed_candidate_records_fea_strength_and_stiffness_of_lamp_fdm_fea_converged_with_measured_or_unknown_not_converged(
    lamp_fea: list[tuple[dict[str, Any], Path]],
) -> None:
    """M3.18 (bhn-ni4ib.19): through the installed ``benchhand mcp`` on kernel-cadquery, the real gmsh and ccx, a build
    of a saved copy of lamp-fdm-fea builds every part and the assembly and records ``fea.strength`` and
    ``fea.stiffness`` for the load case of LMP-0001, and for no other subject, and their outcome is evidence
    (``_fea_evidence.fea_faults``): ``unknown`` with ``fea.not_converged`` after all five levels, or converged by
    both changes between the last two levels recomputed under 3 %, with each measured value the report's in its
    quantity and unit, a strength never ``pass`` (bead bhn-1n1pz), and one ``unknown`` with ``fea.strength_regional``
    or withheld as ``fea.strength_ineligible`` only with no ``measured``. A solver
    failure, such as the ``nonpositive jacobian`` of a second-order mesh of the lamp's curved base plate that gmsh's
    default nodes gave before M3.18, is none of these."""
    for result, job in lamp_fea:
        payload = result["result"]["payload"]
        assert (result["result"]["status"], payload["assembly"]) == ("ok", "built"), result["result"]
        assert {row["pn"]: row["state"] for row in payload["parts"]} == dict.fromkeys(LAMP_ALL, "built")
        found = _fea_checks(job)
        assert fea_faults(found, LAMP_FEA_STRENGTH_MPA, stiffness_bindings(LAMP_FEA, FEA_CASE)) == [], found


@pytestmark_fea
@LAMP_FEA_GROUP
def test_two_clean_builds_of_lamp_fdm_fea_on_one_host_give_identical_numbers(
    lamp_fea: list[tuple[dict[str, Any], Path]],
) -> None:
    """Each build has a project, caches and part cache of its own, so neither reuses the other's solves: every
    level's size, node count and values, the convergence, and each result's outcome and measured value are those of
    both, and both are evidence of that outcome, so two equal truncated or misreported studies don't pass."""
    first, second = (_fea_checks(job) for _, job in lamp_fea)

    assert [
        fea_faults(each, LAMP_FEA_STRENGTH_MPA, stiffness_bindings(LAMP_FEA, FEA_CASE))
        for each in (first, second)
    ] == [[], []]
    for check in ("fea.strength", "fea.stiffness"):
        assert first[check]["report"] == second[check]["report"]
        outcome = [
            (each[check]["status"], each[check].get("reason"), each[check].get("measured"))
            for each in (first, second)
        ]
        assert outcome[0] == outcome[1]


MODEL_CAVEAT = "homogeneous solid model; infill and orientation not modelled"
"""What every FEA picture says last: its model is a homogeneous solid, with no infill or orientation."""
FEA_PICTURE = "analysis/LMP-0001/head.png"
"""The picture of lamp-fdm-fea's one load case, at the study's finest mesh level (M6.8b)."""


@pytestmark_fea
@LAMP_FEA_GROUP
def test_an_installed_candidate_publishes_the_picture_of_lamp_fdm_fea_s_load_case_and_it_says_what_its_study_found(
    lamp_fea: list[tuple[dict[str, Any], Path]],
) -> None:
    """M6.8b (bhn-bn3w.9.23), from the installed candidate, on the real gmsh, ccx and the solver provider's own
    rendering: each build lists ``analysis/LMP-0001/head.png``, made by the core, and no other picture, the file is the bytes its row's
    sha256 and size name, and a PNG the build takes (``read_png``). Its caption says the study's finest mesh level, and
    ``converged`` or ``not converged`` as the study's own report does, then the displacement's scale, then the model's
    label. It says nothing of strength. A host that can't draw offscreen leaves no picture, so this fails there."""
    for _, job in lamp_fea:
        rows = _receipt_rows(job, "analysis/")
        assert {role: row["producer"] for role, row in rows.items()} == {FEA_PICTURE: "benchhand"}
        held = (job / FEA_PICTURE).read_bytes()
        assert (hashlib.sha256(held).hexdigest(), len(held)) == (
            rows[FEA_PICTURE]["sha256"],
            rows[FEA_PICTURE]["size"],
        )
        picture = read_png(held)
        assert picture is not None, "the file is not a PNG the build takes"
        report = _fea_checks(job)["fea.strength"]["report"]
        converged = {"converged": "converged", "not_converged": "not converged"}[report["status"]]
        level = report["levels"][-1]["level"]
        assert len(picture.caption) == 4  # noqa: PLR2004 - the level, the convergence, the scale and the caveat
        assert picture.caption[:2] == (f"mesh level {level}", converged)
        prefix, _, scale = picture.caption[2].partition(" x")
        assert prefix == "displacement scale", picture.caption
        assert math.isfinite(float(scale)) and float(scale) > 0, picture.caption
        assert picture.caption[3] == MODEL_CAVEAT


@pytestmark_fea
@LAMP_FEA_GROUP
def test_an_installed_candidate_lists_the_picture_of_lamp_fdm_fea_s_load_case_in_its_report(
    lamp_fea: list[tuple[dict[str, Any], Path]],
) -> None:
    """M6.8b: ``report/report.json`` holds one analysis case, LMP-0001's ``head``, whose ``image`` is the picture the
    build published: its role, the sha256 of its bytes and the lines its PNG says."""
    for _, job in lamp_fea:
        report = json.loads((job / "report" / "report.json").read_bytes())
        cases = [(each["part"], each["load_case"]) for each in report["analyses"]]
        assert cases == [("LMP-0001", "head")]
        held = (job / FEA_PICTURE).read_bytes()
        picture = read_png(held)
        assert picture is not None
        assert report["analyses"][0].get("image") == {
            "path": FEA_PICTURE,
            "sha256": hashlib.sha256(held).hexdigest(),
            "caption": list(picture.caption),
        }
