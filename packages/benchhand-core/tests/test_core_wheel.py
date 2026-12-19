# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The built benchhand-core wheel runs a job, loads a shipped rule-scope profile, loads both shipped flow profiles and
loads the shipped service-class table and the shipped FreeCAD version list, when installed outside this checkout."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGES = Path(__file__).resolve().parents[2]
UV = shutil.which("uv")

# Runs in the fresh venv, from a directory outside the checkout.
SMOKE_SCRIPT = """
import sys
import time
from pathlib import Path

import benchhand_core
from benchhand_core.jobs import JobService, JobSpec, JobStart


class Empty:
    def finalise(self, finished):
        return b"{}"


assert not benchhand_core.__file__.startswith(sys.argv[1]), benchhand_core.__file__
with JobService(Path(sys.argv[2])) as service:
    job_id = service.start(JobStart("jobs.start", {}, JobSpec("smoke/run", [sys.executable, "-c", "pass"]), finaliser=Empty())).job_id
    deadline = time.monotonic() + 60
    while service.status(job_id).status.value in ("queued", "running"):
        assert time.monotonic() < deadline, "the job never ended"
        time.sleep(0.05)
    assert service.status(job_id).status.value == "succeeded", service.status(job_id)
"""

# Runs in the fresh venv: each shipped manifest validates against Cel.Profile, names the descriptor set beside it
# by the SHA-256 of its bytes, has a profile digest, and loads in the CEL host.
PROFILE_SCRIPT = """
import hashlib
import json
import sys
from importlib.resources import files

import benchhand_contracts
from benchhand_contracts.models.cel.profile_schema import EnvironmentProfile
from benchhand_core.cel.profile import profile_digest

assert not benchhand_contracts.__file__.startswith(sys.argv[1]), benchhand_contracts.__file__
cel = files("benchhand_contracts") / "cel"
manifests = sorted(entry for entry in cel.iterdir() if entry.name.endswith(".profile.json"))
assert manifests, "the wheel ships no profile manifest"
for entry in manifests:
    manifest = json.loads(entry.read_text(encoding="utf-8"))
    profile = EnvironmentProfile.model_validate(manifest)
    descriptor_set = (cel / profile.descriptor_set.file).read_bytes()
    assert hashlib.sha256(descriptor_set).hexdigest() == profile.descriptor_set.sha256, entry.name
    assert (cel / f"{profile.name}.env.yaml").is_file(), entry.name
    assert len(profile_digest(manifest, f"benchhand_contracts/cel/{entry.name}")) == 64

# The core wheel's own dependencies bring the host's engine: every shipped scope loads and checks.
from benchhand_core.cel import CelHost

host = CelHost({})
for entry in manifests:
    scope = entry.name.removesuffix(".profile.json")
    assert host.load(scope).env.compile("true").eval().value() is True, scope
"""

# Runs in the fresh venv: the packaged flow/data/flow.yaml, hybrid.yaml and hybrid-2.yaml load with no issue. The CEL
# check is the syntax-only stand-in of tests/flow/conftest.py, as pytest isn't installed there.
# STUB(bhn-fl87): spec 002's host adapter replaces the stand-in.
# STUB(bhn-6dy): the prototype's rule lists, read from the checkout, stand in for spec 002's shipped lists.
FLOW_SCRIPT = """
import copy
import hashlib
import sys
from importlib.resources import files
from pathlib import Path

import benchhand_core
from benchhand_contracts import schema_at
from benchhand_core.flow.cel import CelCheck, CelIssue
from benchhand_core.flow.definition import RuleListKind, RulesBundle, VerifiedRuleList
from benchhand_core.flow.loader import load_flow
from cel_expr_python import cel

assert not benchhand_core.__file__.startswith(sys.argv[1]), benchhand_core.__file__
ACTIVATION = "https://benchhand.github.io/benchhand/contracts/flow/activation.schema.json"
MODELS = {
    "gate_requirement": "GateActivation",
    "edge_guard": "EdgeActivation",
    "void_scope": "VoidScopeActivation",
    "stage_check": "StageCheckActivation",
}


class SyntaxOnlyCel:
    def check(self, scope, expression):
        model = schema_at(f"{ACTIVATION}#/$defs/{MODELS[scope.value]}")
        env = cel.NewEnv(variables=dict.fromkeys(model["properties"], cel.Type.DYN))
        try:
            return CelCheck((), None, env.compile(expression))
        except RuntimeError:
            return CelCheck((CelIssue(1, 1, "a syntax error"),), None, None)

    def eval(self, program, activation):
        return program.eval(data=dict(activation)).plain_value()


example = schema_at("https://benchhand.github.io/benchhand/contracts/cel/bundle.schema.json")["examples"][0]
rule_lists = {}
for kind in RuleListKind:
    file = f"{kind.value.replace('_', '-')}.celpolicy"
    source = (Path(sys.argv[2]) / file).read_bytes()
    bundle = copy.deepcopy(example)
    bundle["rule_list"] |= {
        "file": file,
        "source_sha256": hashlib.sha256(source).hexdigest(),
        "scope": f"rule_list.{kind.value}",
        "kind": kind.value,
        "output_type": "list(string)" if kind.value in ("checks_by_iteration", "rigor") else "string",
    }
    rule_lists[kind] = VerifiedRuleList(kind, source, RulesBundle.model_validate(bundle))

data = files("benchhand_core.flow") / "data"
for name in ("flow.yaml", "hybrid.yaml", "hybrid-2.yaml"):
    load = load_flow((data / name).read_bytes(), cel=SyntaxOnlyCel(), rule_lists=rule_lists)
    assert load.issues == () and load.flow is not None, (name, load.issues)
"""


# Runs in the fresh venv: every guide fragment the packaged flow.yaml, hybrid.yaml and hybrid-2.yaml name resolves to
# a packaged guide file and heading (spec 001 B3, bhn-51k4; spec 008 FR-021).
GUIDE_SCRIPT = """
from importlib.resources import files

import yaml
from benchhand_core.guide.fragments import GuidePackage, GuideReader

reader = GuideReader(GuidePackage.shipped(), lambda _read: None)
data = files("benchhand_core.flow") / "data"
named = 0
for name in ("flow.yaml", "hybrid.yaml", "hybrid-2.yaml"):
    flow = yaml.safe_load((data / name).read_bytes())
    for stage, entry in flow["stages"].items():
        for role, fragment in entry["guides"].items():
            reader.fragment(fragment)
            named += 1
assert named > 0
"""


# Runs in the fresh venv: the packaged record/evidence/data/service-scope.yaml loads with no finding and keys every
# service class but unknown (spec 007, FR-032).
SCOPE_SCRIPT = """
import sys

from benchhand_core.record.evidence import scope

assert not scope.__file__.startswith(sys.argv[1]), scope.__file__
table = scope.shipped()
assert table.findings == (), table.findings
assert len(table.classes) == 6, table.classes
"""


# Runs in the fresh venv: the packaged freecad/freecad-versions.toml loads with no finding and holds 1.1.4 (spec 015,
# FR-001).
FREECAD_VERSIONS_SCRIPT = """
import sys

from benchhand_core.freecad import versions

assert not versions.__file__.startswith(sys.argv[1]), versions.__file__
listed = versions.shipped()
assert listed.findings == (), listed.findings
assert listed.find("1.1.4") is not None
"""


@pytest.fixture(scope="module")
def installed_python(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A fresh venv with the built benchhand-contracts, benchhand-provider, benchhand-sdk and benchhand-core
    wheels."""
    assert UV is not None
    root = tmp_path_factory.mktemp("wheels")
    dist, venv = root / "dist", root / "venv"
    for package in ("benchhand-contracts", "benchhand-provider", "benchhand-sdk", "benchhand-core"):
        _run(root, UV, "build", "--wheel", "--quiet", "--out-dir", dist, PACKAGES / package)
    _run(root, UV, "venv", "--quiet", "--python", sys.executable, venv)
    python = venv / "bin" / "python"
    _run(root, UV, "pip", "install", "--quiet", "--python", python, *sorted(dist.glob("*.whl")))
    return python


def _run(cwd: Path, *command: str | Path) -> None:
    env = {key: value for key, value in os.environ.items() if key not in ("PYTHONPATH", "VIRTUAL_ENV")}
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"{command}:\n{result.stdout}{result.stderr}"


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_the_installed_wheel_runs_a_job_without_a_checkout(installed_python: Path, tmp_path: Path) -> None:
    project = tmp_path / "project"
    project.mkdir()
    _run(tmp_path, installed_python, "-c", SMOKE_SCRIPT, PACKAGES.parent, project)


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_the_installed_wheels_load_a_shipped_profile_without_a_checkout(
    installed_python: Path, tmp_path: Path
) -> None:
    _run(tmp_path, installed_python, "-c", PROFILE_SCRIPT, PACKAGES.parent)


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_the_installed_wheel_loads_the_shipped_flow_profiles_without_a_checkout(
    installed_python: Path, tmp_path: Path
) -> None:
    prototype_lists = PACKAGES.parent / "tests" / "fixtures" / "flow" / "prototype-412b5d9"
    _run(tmp_path, installed_python, "-c", FLOW_SCRIPT, PACKAGES.parent, prototype_lists)


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_the_installed_wheel_loads_the_shipped_service_class_table_without_a_checkout(
    installed_python: Path, tmp_path: Path
) -> None:
    _run(tmp_path, installed_python, "-c", SCOPE_SCRIPT, PACKAGES.parent)


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_the_installed_wheel_resolves_every_guide_fragment_of_the_shipped_flow_without_a_checkout(
    installed_python: Path, tmp_path: Path
) -> None:
    _run(tmp_path, installed_python, "-c", GUIDE_SCRIPT)


@pytest.mark.wheel
@pytest.mark.skipif(UV is None, reason="needs uv")
def test_the_installed_wheel_loads_the_shipped_freecad_version_list_without_a_checkout(
    installed_python: Path, tmp_path: Path
) -> None:
    _run(tmp_path, installed_python, "-c", FREECAD_VERSIONS_SCRIPT, PACKAGES.parent)
