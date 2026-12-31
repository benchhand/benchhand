# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``lamp-fdm-motion`` built through the real host, with the real kernels and the real ``dynamics-mujoco``
(design-v8.8 M6.9b; O29 (c); bead bhn-bn3w.9.25).

These run in the root workspace's environment, which has ``benchhand_core`` and not MuJoCo: ``task
provider-dynamics-mujoco-host`` runs them, in CI's own job, apart from the provider's own suite. The host is the one ``benchhand`` builds from this
checkout, through its edge (``build_edge`` over ``Host.current()``), given no built-in folder: it finds the shipped
``dynamics-mujoco`` manifest built-in and builds its environment from the lock's bytes, with benchhand's own
distributions and the provider's package as wheels built from this checkout. The kernel providers' locks pin
benchhand's own distributions at the placeholder, which only a wheelhouse replaces, so the test builds those four
wheels from the checkout into one, with its ``SHA256SUMS``, as a release's downloaded wheels are. A copy of ``tests/fixtures/lamp-fdm-motion`` is saved and built twice by the real ``build_version``
over the host's kernel port, which also carries the build's ``mass_props`` and ``dynamics/hold`` requests, the
low-end run of a failing case among them. The builds
fetch OCP, cadquery, build123d and mujoco-core from the index, so these need the network and take minutes on a cold
cache.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand_core.kernel.build_job import BuildCall, BuildDone, HostKernel, build_version
from benchhand_core.middleware.step import ToolReport
from benchhand_core.project.named_save import Saved, SaveRequest, save_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from repo_support import CHECKOUT

ROOT = CHECKOUT
LAMP_MOTION = ROOT / "tests" / "fixtures" / "lamp-fdm-motion"
SUBJECT = "head-reach/j-003"
KERNEL_PINS = ("benchhand-contracts", "benchhand-kernel", "benchhand-provider", "benchhand-sdk")
UV = shutil.which("uv")
pytestmark = pytest.mark.skipif(UV is None, reason="needs uv")


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Edge, Opened, str]]:
    """The edge over a saved copy of ``lamp-fdm-motion``, with the user's folders and the environment cache fresh."""
    root = tmp_path_factory.mktemp("lamp-motion")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setenv("HOME", str(root / "home"))
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(root / "home" / name.lower()))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(root / "cache"))
    monkeypatch.delenv("BENCHHAND_STATE_DIR", raising=False)
    monkeypatch.setenv("BENCHHAND_WHEELHOUSE", str(_wheelhouse(root / "wheelhouse")))
    project = root / "project"
    shutil.copytree(LAMP_MOTION, project, ignore=shutil.ignore_patterns("__pycache__"))
    _without_joint_sweep(project / "flow.toml")
    opened = open_project(project, init=True)
    assert isinstance(opened, Opened), opened
    done = save_version(opened, SaveRequest("the lamp at full reach", new_ulid()))
    assert isinstance(done, Saved), done
    monkeypatch.chdir(project)
    edge = build_edge(project, Host.current(), server=True)
    try:
        yield edge, opened, done.version
    finally:
        edge.close()
        monkeypatch.undo()


def _without_joint_sweep(flow: Path) -> None:
    """Take ``joint_sweep`` out of the copy's build checks. These tests read ``motion.hold`` alone, and the sweep is
    most of a build: one ``kernel/inspect`` run of about 30 s on the build123d kernel, where MuJoCo's whole run takes
    about 1 s. Left in, the first test builds three times and passes 120 s under load."""
    line = '  "joint_sweep",\n'
    text = flow.read_text(encoding="utf-8")
    assert text.count(line) == 1
    flow.write_text(text.replace(line, ""), encoding="utf-8")


def _wheelhouse(folder: Path) -> Path:
    """The kernel locks' four workspace distributions as wheels built from this checkout, with their ``SHA256SUMS``."""
    assert UV is not None
    for name in KERNEL_PINS:
        subprocess.run(  # noqa: S603 - a fixed argv
            [UV, "build", "--package", name, "--wheel", "--out-dir", str(folder)],
            cwd=ROOT,
            check=True,
            capture_output=True,
            timeout=600,
        )
    sums = [
        f"{hashlib.sha256(each.read_bytes()).hexdigest()}  {each.name}\n"
        for each in sorted(folder.glob("*.whl"))
    ]
    (folder / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")
    return folder


def _build(edge: Edge, opened: Opened, version: str) -> BuildDone:
    host = edge.providers
    assert host is not None, "the edge bound no project"
    kernel = HostKernel(host, ToolReport(edge.context()), lambda: False)
    done = build_version(opened, kernel, BuildCall(version, new_ulid(), dynamics=kernel), host)
    assert isinstance(done, BuildDone), done
    assert not done.failed, [each.message for each in done.errors]
    return done


def _held(done: BuildDone) -> dict[str, Any]:
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    ((one),) = [each for each in checks if each["check"] == "motion.hold"]
    return one


def test_the_lamp_s_head_at_full_reach_gets_a_measured_drift_from_mujoco_and_the_same_one_twice(
    lamp: tuple[Edge, Opened, str],
) -> None:
    """The head pivot's declared 1.5 N m holds the head and REQ-004's 0.8 kg load level at the head's solid mass, and
    the drift is measured within REQ-008's 1 degree. The head is printed with no infill stated, so that mass is only
    an estimate, and the hold earns no pass: it is unknown with motion.mass_estimated, the drift kept as information.
    A second build of the same version on the same host gives the same number, to the bit."""
    first = _held(_build(*lamp))
    second = _held(_build(*lamp))

    assert first["subject"] == SUBJECT
    assert (first["status"], first.get("reason")) == ("unknown", "motion.mass_estimated"), first
    assert "LMP-0004" in first["message"]
    assert first["measured"]["quantity"] == "drift"
    assert first["measured"]["unit"] == "deg"
    assert 0 <= first["measured"]["value"] < 1
    assert second["measured"] == first["measured"]


def test_the_lamp_s_head_with_friction_below_its_load_s_torque_drifts_past_req_008_s_limit(
    lamp: tuple[Edge, Opened, str],
) -> None:
    """0.8 kg at 70 mm beyond the pivot alone is 0.55 N m, so a pivot of 0.3 N m lets the head fall: the masses and
    the payload reach the run, and the drift fails REQ-008 measured. The head's printed mass is only an estimate, so
    the case also runs with the head at the low end of its mass, where the load alone still lets it fall, and the
    failure stands."""
    edge, opened, _ = lamp
    assembly = opened.folder / "assembly.toml"
    text = assembly.read_text(encoding="utf-8")
    assert text.count("friction_nm = { value = 1.5,") == 1
    assembly.write_text(
        text.replace("friction_nm = { value = 1.5,", "friction_nm = { value = 0.3,"), encoding="utf-8"
    )
    reopened = open_project(opened.folder)
    assert isinstance(reopened, Opened), reopened
    done = save_version(reopened, SaveRequest("a slack head pivot", new_ulid()))
    assert isinstance(done, Saved), done

    held = _held(_build(edge, reopened, done.version))

    assert (held["status"], held["measured"]["unit"]) == ("fail", "deg"), held
    assert held["measured"]["value"] > 1
    assert "at the low end of the estimated mass of LMP-0004" in held["message"]
