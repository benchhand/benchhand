# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A topology run through the real provider host (design-v8.7 §6 Topology optimisation; O25, C-25, C-42, K-3; M3.21,
bead bhn-ni4ib.22).

The two solver providers are the fixture ``fake_solver_provider.py``, started as processes by the host from manifests:
it writes a fixed mesh, a group map and a field and runs no solver. The real providers on the real mesh of a STEP are
``providers/topopt-scikit/host_tests/test_topopt_run.py``. What is held here is the core's part: the groups it asks for, its
checks of the mesh reply, the copy it sends on, the field it reads, the record it writes beside the field, and what it
writes when a provider refuses or a reply is wrong. Each case starts one or two provider processes, so a case takes
about a second: PR tier because it is the only run of the core's topology flow over the real host and its artifact checks."""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from api.host_support import call_report
from api.test_provider_discovery import listed, write_manifest
from benchhand_contracts import violations
from benchhand_contracts.models.project.part_schema import LoadCase
from benchhand_contracts.models.provider.protocol_schema import SolverElasticMaterial
from benchhand_core.config.load import ConfigPaths, load_config
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.topopt import TopoptOutcome, TopoptRequest, run_topopt
from topopt_support import vtu

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "fake_solver_provider.py"
MESH = b"$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
MESH_SHA256 = hashlib.sha256(MESH).hexdigest()
FIELD = vtu([0.0, 0.5, 0.25, 1.0])
SCHEMA = "https://benchhand.dev/contracts/solver/topopt.schema.json"
TIP = {"id": "tip", "fixed": ["fixed_end"], "forces": [{"feature": "load_strip", "n": [0, -100, 0]}]}


@dataclass
class Run:
    """One run's folders: the host's project, the run's scratch folder, the destination and the providers' log."""

    host: ProviderHost
    root: Path
    mode: str

    @property
    def destination(self) -> Path:
        return self.root / "out"

    @property
    def work(self) -> Path:
        return self.root / "work"

    def log(self) -> list[dict[str, str]]:
        path = self.root / "providers.log"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def request(self, **fields: Any) -> TopoptRequest:
        step, features = self.root / "BEAM-0001.step", self.root / "BEAM-0001.features.json"
        step.write_text("STEP of BEAM-0001")
        features.write_text("{}")
        return (
            TopoptRequest(
                part="BEAM-0001",
                step=step,
                features=features,
                material=SolverElasticMaterial.model_validate({"eMpa": 2000, "nu": 0.35}),
                cases=[LoadCase.model_validate(TIP)],
                keep=["top_pad"],
                size_mm=5.0,
                volume_fraction=0.4,
                filter_radius_mm=7.5,
                max_iterations=200,
                destination=self.destination,
            )
            if not fields
            else TopoptRequest(**{**self.request().__dict__, **fields})
        )

    def run(self, **fields: Any) -> TopoptOutcome:
        self.work.mkdir(exist_ok=True)
        return run_topopt(self.host, call_report(self.host), self.request(**fields), self.work)


def _host(root: Path, mode: str) -> ProviderHost:
    user = root / "user"
    log = root / "providers.log"
    for name, hook in (("solver-calculix", "mesh"), ("topopt-scikit", "density")):
        command = (sys.executable, str(FIXTURE), name, mode, str(log))
        write_manifest(user / name, name, hooks=(("solver", hook),), command=command)
    (user / "benchhand.toml").write_text(
        listed("solver-calculix/benchhand-provider.toml", "topopt-scikit/benchhand-provider.toml")
    )
    for name in ("site", "builtin", "home", "project"):
        (root / name).mkdir(exist_ok=True)
    paths = ConfigPaths(
        user_file=user / "benchhand.toml", project_file=root / "none.toml", home=root / "home"
    )
    roots = InputRoots(
        project=root / "project", user_config=user, package=(root / "builtin",), provider=(root / "site",)
    )
    return ProviderHost(
        load_config(paths),
        project_root=root / "project",
        builtin_root=root / "builtin",
        roots=[root / "site"],
        input_roots=roots,
    )


@pytest.fixture
def make(tmp_path: Path) -> Iterator[Any]:
    """``make(mode)`` is a :class:`Run` over a host of the two fixture providers in the given mode."""
    hosts: list[ProviderHost] = []

    def start(mode: str = "ok", name: str = "run") -> Run:
        root = tmp_path / name
        root.mkdir()
        host = _host(root, mode)
        hosts.append(host)
        return Run(host, root, mode)

    yield start
    for host in hosts:
        host.close()


def _written(folder: Path) -> list[str]:
    return (
        sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())
        if folder.exists()
        else []
    )


def test_a_run_writes_the_field_and_a_record_that_names_the_mesh_the_version_the_part_the_cases_and_the_keep_set(
    make: Any,
) -> None:
    run: Run = make()
    outcome = run.run()

    assert outcome.finding is None, outcome.finding
    assert _written(run.destination) == ["density.record.json", "density.vtu"]
    assert (run.destination / "density.vtu").read_bytes() == FIELD
    document = json.loads((run.destination / "density.record.json").read_text())
    assert violations(SCHEMA, document) == []
    assert document == {
        "part": "BEAM-0001",
        "label": "density field; a suggestion, not a solid or a check result",
        "units": {"length": "mm", "force": "N", "stress": "MPa"},
        "library": {"name": "scikit-topt", "version": "0.3.15"},
        "mesh": {
            "sha256": MESH_SHA256,
            "groupMapSha256": document["mesh"]["groupMapSha256"],
            "gmshVersion": "4.15.0",
            "sizeMm": 5.0,
            "nodes": 5,
            "elements": 4,
            "quality": {"worst": 0.5, "mean": 0.75},
            "groups": [
                {"id": 1, "role": "held", "feature": "fixed_end", "nodes": 3, "elements": 2},
                {"id": 2, "role": "loaded", "feature": "load_strip", "nodes": 3, "elements": 2},
                {"id": 3, "role": "keep", "feature": "top_pad", "nodes": 3, "elements": 2},
            ],
        },
        "material": {"eMpa": 2000.0, "nu": 0.35},
        "cases": [{"id": "tip", "held": [1], "loads": [{"group": 2, "forceN": [0.0, -100.0, 0.0]}]}],
        "keep": [{"group": 3, "feature": "top_pad"}],
        "volumeFraction": 0.4,
        "filterRadiusMm": 7.5,
        "maxIterations": 200,
        "converged": True,
        "iterations": 7,
        "compliance": [9.0, 8.0, 7.5, 7.25, 7.2, 7.19, 7.18],
        "achievedVolumeFraction": 0.4,
        "density": {"min": 0.0, "max": 1.0},
        "field": {"name": "density.vtu", "sha256": hashlib.sha256(FIELD).hexdigest(), "elements": 4},
    }
    assert (outcome.field, outcome.record_path) == (
        run.destination / "density.vtu",
        run.destination / "density.record.json",
    )


def test_the_density_provider_is_sent_the_cores_copy_of_the_mesh_never_the_file_the_mesh_provider_wrote(
    make: Any,
) -> None:
    run: Run = make()
    run.run()

    mesh_call, density_call = run.log()
    assert (mesh_call["hook"], density_call["hook"]) == ("mesh", "density")
    assert density_call["mesh"] != mesh_call["mesh"]
    assert not Path(density_call["mesh"]).is_relative_to(mesh_call["outDir"])
    assert not Path(density_call["mesh"]).is_relative_to(density_call["outDir"])
    assert _written(run.work) == []  # the run removed its scratch folder, with the copy


def test_two_runs_of_one_request_write_the_same_field_and_record_bytes(make: Any) -> None:
    first: Run = make(name="first")
    second: Run = make(name="second")
    assert first.run().finding is None and second.run().finding is None
    for name in ("density.vtu", "density.record.json"):
        assert (first.destination / name).read_bytes() == (second.destination / name).read_bytes()


def test_a_run_that_reached_its_limit_keeps_its_field_and_its_record_says_topopt_not_converged(
    make: Any,
) -> None:
    run: Run = make("not-converged")
    outcome = run.run()

    assert outcome.finding is None
    assert outcome.record is not None
    assert (outcome.record.converged, outcome.record.code) == (False, "topopt.not_converged")
    assert _written(run.destination) == ["density.record.json", "density.vtu"]


@pytest.mark.parametrize(
    ("mode", "code", "reason"),
    [
        ("refuse-mesh", "topopt.mesh_refused", "fea.feature_unknown"),
        ("no-support", "topopt.density_refused", "topopt.no_support"),
    ],
)
def test_a_refusal_of_either_provider_is_a_finding_with_its_reason_and_writes_nothing(
    make: Any, mode: str, code: str, reason: str
) -> None:
    run: Run = make(mode)
    outcome = run.run()

    assert outcome.record is None and outcome.finding is not None
    assert outcome.finding.code == code
    assert outcome.reason is not None and outcome.reason.startswith(reason)
    assert _written(run.destination) == []
    assert _written(run.work) == []


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("stale-map", "names another mesh"),
        ("swapped-groups", "aren't the groups the mesh request named"),
        ("miscount", "aren't the group map's"),
        ("second-order", "aren't the group map's"),
    ],
)
def test_a_mesh_reply_that_doesnt_match_the_request_is_refused_before_any_density_run(
    make: Any, mode: str, message: str
) -> None:
    run: Run = make(mode)
    outcome = run.run()

    assert outcome.finding is not None
    assert (outcome.finding.code, message in outcome.finding.message) == ("topopt.mesh_invalid", True)
    assert [call["hook"] for call in run.log()] == ["mesh"]
    assert _written(run.destination) == []


@pytest.mark.parametrize("mode", ["out-of-range", "short"])
def test_a_field_the_core_cant_keep_is_refused_and_neither_file_is_written(make: Any, mode: str) -> None:
    run: Run = make(mode)
    outcome = run.run()

    assert outcome.record is None and outcome.finding is not None
    assert outcome.finding.code == "topopt.field_invalid"
    assert _written(run.destination) == []


def test_a_destination_that_cant_be_made_is_a_write_failure_not_an_exception(
    make: Any, tmp_path: Path
) -> None:
    run: Run = make()
    blocker = tmp_path / "blocker"
    blocker.write_text("a file")
    outcome = run.run(destination=blocker / "out")

    assert outcome.finding is not None and outcome.finding.code == "topopt.write_failed"
