# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build123d model.py runs standalone (spec 016, FR-050, FR-054; SC-009; spec A-11).

`task kernel-test -- standalone` builds a bare environment beside the test one: build123d, its dependencies and a
benchhand-sdk wheel built from this checkout, with no test tool, no benchhand package and no benchhand-kernel. Until list
item 42 publishes the SDK to PyPI, that wheel stands in for the version the model's inline header pins (A-11); the
install from the index replaces it then (T033). The tests run `part/model.py`, with its parameters file, in that
environment, with no variable a runner would set.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

if os.environ.get("BENCHHAND_KERNEL_SUITE") != "standalone" or not os.environ.get("BENCHHAND_STANDALONE_ENV"):
    pytest.fail("run this suite through `task kernel-test -- standalone`", pytrace=False)

from packaging.requirements import Requirement  # noqa: E402

BARE = Path(os.environ["BENCHHAND_STANDALONE_ENV"])
PART = Path(__file__).resolve().parent / "part"
PYTHON = str(BARE / "bin" / "python")
ABSENT = (
    "benchhand",
    "benchhand_contracts",
    "benchhand_core",
    "benchhand_kernel",
    "benchhand_provider",
    "cadquery",
    "pytest",
)

LISTING = """
import importlib.metadata, json
print(json.dumps({d.metadata["Name"]: [d.version, d.requires or []] for d in importlib.metadata.distributions()}))
"""
MEASURE = """
import json, sys
from build123d import import_step
shape = import_step(sys.argv[1])
print(json.dumps({"solids": len(shape.solids()), "volume": shape.volume, "valid": shape.is_valid}))
"""


def run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """``command`` with the bare environment's Python and nothing of a runner's: its own PATH-less environment."""
    environ = {"HOME": str(cwd), "LANG": "C.UTF-8", "PATH": "/usr/bin:/bin"}
    return subprocess.run(  # noqa: S603 - the bare environment's own python and the fixture
        command, cwd=cwd, env=environ, capture_output=True, text=True, timeout=300, check=False
    )


def workspace(tmp_path: Path, parameters: dict[str, object] | None = None) -> Path:
    """A folder holding a copy of the part, as a released bundle holds it, with the parameters edited."""
    folder = tmp_path / "part"
    shutil.copytree(PART, folder)
    if parameters:
        path = folder / "parameters.json"
        specs = json.loads(path.read_text(encoding="utf-8"))
        for name, value in parameters.items():
            specs[name]["value"] = value
        path.write_text(json.dumps(specs), encoding="utf-8")
    return folder


def build(folder: Path) -> subprocess.CompletedProcess[str]:
    return run([PYTHON, "model.py", "parameters.json", "part.step"], folder)


def measured(step: Path, folder: Path) -> dict[str, object]:
    done = run([PYTHON, "-c", MEASURE, str(step)], folder)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def installed() -> dict[str, tuple[str, list[str]]]:
    done = run([PYTHON, "-c", LISTING], PART)
    assert done.returncode == 0, done.stderr[-2000:]
    return {
        name.lower().replace("_", "-"): (version, requires)
        for name, (version, requires) in json.loads(done.stdout).items()
    }


def header_pins() -> dict[str, str]:
    """The exact pins of the model's inline script header (PEP 723): name to version."""
    text = (PART / "model.py").read_text(encoding="utf-8")
    block = re.search(r"^# /// script\n((?:#.*\n)+?)# ///$", text, re.MULTILINE)
    assert block is not None
    body = "\n".join(line.removeprefix("# ").removeprefix("#") for line in block.group(1).splitlines())
    pins = tomllib.loads(body)["dependencies"]
    return dict(pin.split("==") for pin in pins)


def test_the_header_pins_the_exact_versions_of_build123d_and_benchhand_sdk_and_nothing_else() -> None:
    assert header_pins() == {"build123d": "0.13.0", "benchhand-sdk": "0.0.0"}


def test_the_bare_environment_holds_only_build123d_its_dependencies_and_the_pinned_sdk() -> None:
    found = installed()
    pins = header_pins()
    assert {name: found[name][0] for name in pins} == pins
    needed: set[str] = set()
    pending = ["build123d"]
    while pending:
        name = pending.pop()
        if name in needed:
            continue
        needed.add(name)
        for text in found[name][1]:
            requirement = Requirement(text)
            if requirement.marker is None or requirement.marker.evaluate({"extra": ""}):
                pending.append(requirement.name.lower().replace("_", "-"))
    assert set(found) - needed == {"benchhand-sdk"}


def test_no_benchhand_package_but_the_sdk_and_no_test_tool_is_in_the_bare_environment() -> None:
    probe = "import importlib.util, sys; print([m for m in sys.argv[1:] if importlib.util.find_spec(m)])"
    done = run([PYTHON, "-c", probe, *ABSENT], PART)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.strip() == "[]"


def test_the_sdk_comes_from_the_installed_wheel_and_the_model_vendors_no_copy() -> None:
    done = run([PYTHON, "-c", "import benchhand_sdk; print(benchhand_sdk.__file__)"], PART)
    assert done.returncode == 0, done.stderr[-2000:]
    assert Path(done.stdout.strip()).resolve().is_relative_to(BARE.resolve())
    assert sorted(path.name for path in PART.iterdir()) == ["model.py", "parameters.json"]


def test_a_synthetic_part_rebuilds_from_its_parameters_file_with_no_context_a_runner_supplies(
    tmp_path: Path,
) -> None:
    folder = workspace(tmp_path)
    done = build(folder)
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout == "wrote part.step\n"
    # 60 x 40 x 5 mm less two through holes of 6 mm diameter.
    assert measured(folder / "part.step", folder) == {
        "solids": 1,
        "volume": pytest.approx(11717.2573),
        "valid": True,
    }


def test_a_parameter_changed_within_its_range_changes_the_part(tmp_path: Path) -> None:
    folder = workspace(tmp_path, {"length_mm": 100.0, "holes": 4})
    assert build(folder).returncode == 0
    # 100 x 40 x 5 mm less four holes of 6 mm diameter.
    assert measured(folder / "part.step", folder) == {
        "solids": 1,
        "volume": pytest.approx(19434.5133),
        "valid": True,
    }


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("length_mm", 500.0, "parameter length_mm is 500.0, outside its range 20.0 to 200.0"),
        ("hole_diameter_mm", 1.0, "parameter hole_diameter_mm is 1.0, outside its range 2.0 to 8.0"),
        ("holes", 2.5, "parameter holes is 2.5, but it must be a whole number"),
    ],
)
def test_an_out_of_range_parameter_exits_non_zero_with_a_message_naming_the_parameter(
    tmp_path: Path, name: str, value: float, message: str
) -> None:
    folder = workspace(tmp_path, {name: value})
    done = build(folder)
    assert done.returncode != 0
    assert done.stderr.strip() == message
    assert not (folder / "part.step").exists()
