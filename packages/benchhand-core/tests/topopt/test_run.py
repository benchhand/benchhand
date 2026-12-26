# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A topology run through the real provider host (design-v8.7 §6 Topology optimisation; O25, C-25, C-42, K-3; M3.21,
bead bhn-ni4ib.22).

The design space is a built part: the bracket project's P-0001, saved and built through a job directory by the
in-process kernel of ``kernel/test_build_job.py``, so its receipt lists the part's STEP and features document. The two
solver providers are the fixture ``fake_solver_provider.py``, started as processes by the host from manifests: it
writes a fixed mesh, a group map and a field and runs no solver. The real providers on the real mesh of a STEP are
``providers/topopt-scikit/host_tests/test_topopt_run.py``. What is held here is the core's part: the build it takes the
part from, the groups it asks for, its checks of the mesh reply, the copy it sends on, the field and figures it
reads, the record it publishes with the field, and what it publishes when a build doesn't hold, a provider refuses or
a reply is wrong: nothing. Each case starts one or two provider processes, so a case takes about a second: PR tier
because it is the only run of the core's topology flow over the real host and its artifact checks."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import sys
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from api.host_support import call_report
from api.provider_discovery.support import listed, write_manifest
from benchhand_contracts import violations
from benchhand_core.config.load import ConfigPaths, load_config
from benchhand_core.kernel.build_evidence import BuiltPart
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.topopt import BuildSource, TopoptOutcome, TopoptRequest, run_topopt
from benchhand_core.topopt import run as run_module
from benchhand_core.topopt import source as source_module
from kernel.test_build_job import FakeKernel
from project.save_support import BRACKET, World, saved, world
from topopt_support import MESH, vtu

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "fake_solver_provider.py"
PART = "BRK-0001"
MESH_SHA256 = hashlib.sha256(MESH).hexdigest()
FIELD = vtu([1.0, 1.0, 0.25, 0.0])
SCHEMA = "https://benchhand.dev/contracts/solver/topopt.schema.json"
MECHANICAL = "\n[petg.mechanical]\ne_mpa = 2000\nnu = 0.35\n"
"""The elastic data of the bracket's PETG, which a run takes from the saved version's ``materials.toml``."""


def load_case(newtons: int) -> str:
    """The ``tip`` table of the bracket's ``part.toml`` at ``newtons`` down."""
    return (
        '\n[[load_case]]\nid = "tip"\nfixed = ["fixed_end"]\n'
        f'forces = [{{ feature = "load_strip", n = [0, {newtons}, 0] }}]\n'
    )


CACHE = (".benchhand", "cache", "topopt")


def features_of(pn: str) -> bytes:
    """A features document holding the part ``pn`` alone, with the three features the run names."""
    patch = {"point_mm": [0.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0], "support_type": "plane"}
    feature = {"kind": "plane_face", "source": "drawing_features", "locator": {"patches": [patch]}}
    names = ("fixed_end", "load_strip", "top_pad")
    document = {"format": "benchhand.features/1", "parts": {pn: {"features": dict.fromkeys(names, feature)}}}
    return json.dumps(document).encode()


@dataclass(frozen=True)
class Built:
    """The saved bracket, built: its three versions' commits, ``A``, whose ``tip`` case is -100 N, ``B``, whose
    ``tip`` case is -200 N with the same features, and ``C``, whose PETG has no elastic data, and the build jobs of
    ``A``, ``good`` and ``foreign``, whose kernel wrote a features document of another part for the bracket, and of
    ``C``, ``bare``."""

    world: World
    commits: dict[str, str]
    jobs: dict[str, str]

    @property
    def cache(self) -> Path:
        return self.world.folder.joinpath(*CACHE)

    def source(self, job: str = "good", commit: str = "A") -> BuildSource:
        return BuildSource(self.jobs[job], self.commits[commit], PART)


def bracket(tmp_path: Path) -> World:
    """The one-part bracket project of ``save_support``, its part numbered ``BRK-0001`` and given the ``tip`` case
    at -100 N and its PETG the elastic data ``MECHANICAL``, saved and committed."""
    source = tmp_path / "source"
    extra = {"part.toml": load_case(-100), "materials.toml": MECHANICAL}
    for path, text in BRACKET.items():
        (source / path.replace("P-0001", PART)).parent.mkdir(parents=True, exist_ok=True)
        (source / path.replace("P-0001", PART)).write_text(text + extra.get(Path(path).name, ""))
    (tmp_path / "world").mkdir()
    return world(tmp_path / "world", source=source)


def _build(found: World, version: str, kernel: FakeKernel) -> BuildDone:
    done = build_version(found.open(), kernel, BuildCall(version, new_ulid()))
    assert isinstance(done, BuildDone) and not done.failed, done
    return done


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Built:
    found = bracket(tmp_path_factory.mktemp("bracket"))
    first = saved(found.save("the bracket"))
    good = _build(found, first.version, FakeKernel(features=features_of))
    foreign = _build(found, first.version, FakeKernel(features=lambda _pn: features_of("BRK-0002")))
    part = found.folder / "parts" / PART / "part.toml"
    part.write_text(part.read_text().replace(load_case(-100), load_case(-200)))
    second = saved(found.save("the bracket, revised"))
    assert second.version_commit != first.version_commit
    materials = found.folder / "materials.toml"
    materials.write_text(materials.read_text().replace(MECHANICAL, ""))
    third = saved(found.save("the bracket, with no elastic data"))
    bare = _build(found, third.version, FakeKernel(features=features_of))
    return Built(
        found,
        {"A": str(first.version_commit), "B": str(second.version_commit), "C": str(third.version_commit)},
        {"good": good.job_id, "foreign": foreign.job_id, "bare": bare.job_id},
    )


@dataclass
class Run:
    """One run's host over the built project, the run's scratch folder and the providers' log."""

    host: ProviderHost
    root: Path
    built: Built

    @property
    def work(self) -> Path:
        return self.root / "work"

    def log(self) -> list[dict[str, str]]:
        path = self.root / "providers.log"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def request(self, **fields: Any) -> TopoptRequest:
        asked = {
            "source": self.built.source(),
            "cases": ["tip"],
            "keep": ["top_pad"],
            "size_mm": 5.0,
            "volume_fraction": 0.4,
            "filter_radius_mm": 7.5,
            "max_iterations": 200,
        }
        return TopoptRequest(**{**asked, **fields})

    def run(self, **fields: Any) -> TopoptOutcome:
        self.work.mkdir(exist_ok=True)
        return run_topopt(self.host, call_report(self.host), self.request(**fields), self.work)


def solver_host(root: Path, mode: str, project: Path) -> ProviderHost:
    """A provider host over the project folder ``project`` with the two fixture solver providers in ``mode``, set up
    in ``root``, where they log their calls to ``providers.log``."""
    user = root / "user"
    log = root / "providers.log"
    for name, hook in (("solver-calculix", "mesh"), ("topopt-scikit", "density")):
        command = (sys.executable, str(FIXTURE), name, mode, str(log))
        write_manifest(user / name, name, hooks=(("solver", hook),), command=command)
    (user / "benchhand.toml").write_text(
        listed("solver-calculix/benchhand-provider.toml", "topopt-scikit/benchhand-provider.toml")
    )
    for name in ("site", "builtin", "home"):
        (root / name).mkdir(exist_ok=True)
    paths = ConfigPaths(
        user_file=user / "benchhand.toml", project_file=root / "none.toml", home=root / "home"
    )
    roots = InputRoots(
        project=project, user_config=user, package=(root / "builtin",), provider=(root / "site",)
    )
    return ProviderHost(
        load_config(paths),
        project_root=project,
        builtin_root=root / "builtin",
        roots=[root / "site"],
        input_roots=roots,
    )


@pytest.fixture
def make(tmp_path: Path, built: Built) -> Iterator[Any]:
    """``make(mode)`` is a :class:`Run` over a host of the two fixture providers in the given mode."""
    hosts: list[ProviderHost] = []

    def start(mode: str = "ok", name: str = "run") -> Run:
        root = tmp_path / name
        root.mkdir()
        host = solver_host(root, mode, built.world.folder)
        hosts.append(host)
        return Run(host, root, built)

    yield start
    for host in hosts:
        host.close()


def _written(folder: Path) -> list[str]:
    return (
        sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())
        if folder.exists()
        else []
    )


def _runs(built: Built) -> set[str]:
    """Every entry of the topology cache, run folders and staging folders alike."""
    return {path.name for path in built.cache.iterdir()} if built.cache.exists() else set()


def test_a_run_publishes_the_field_and_a_record_that_names_the_version_the_mesh_the_part_the_cases_and_the_keep_set(
    make: Any, built: Built
) -> None:
    run: Run = make()
    outcome = run.run()

    assert outcome.finding is None, outcome.finding
    assert outcome.field is not None and outcome.record_path is not None
    folder = outcome.field.parent
    assert folder.parent == built.cache and outcome.record_path.parent == folder
    assert _written(folder) == ["density.record.json", "density.vtu"]
    assert (folder / "density.vtu").read_bytes() == FIELD
    document = json.loads((folder / "density.record.json").read_text())
    assert violations(SCHEMA, document) == []
    job = built.world.folder / ".benchhand" / "tmp" / f"job-{built.jobs['good']}"
    features = next(job.glob(f"kernel/*/parts/{PART}/features.json")).read_bytes()
    assert features == features_of(PART)
    assert document == {
        "part": PART,
        "source": {
            "versionCommit": built.commits["A"],
            "stepSha256": hashlib.sha256((job / "step" / f"{PART}.step").read_bytes()).hexdigest(),
            "featuresSha256": hashlib.sha256(features).hexdigest(),
        },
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
        "compliance": [9.0, 8.0, 7.5, 7.25, 7.2, 7.19, 7.1899],
        "achievedVolumeFraction": 0.4,
        "density": {"min": 0.0, "max": 1.0},
        "field": {"name": "density.vtu", "sha256": hashlib.sha256(FIELD).hexdigest(), "elements": 4},
    }


def test_the_mesh_provider_is_sent_the_cores_copy_of_the_built_step_and_the_density_provider_the_cores_mesh(
    make: Any, built: Built
) -> None:
    run: Run = make()
    outcome = run.run()

    assert outcome.record is not None
    mesh_call, density_call = run.log()
    assert (mesh_call["hook"], density_call["hook"]) == ("mesh", "density")
    assert Path(mesh_call["step"]).is_relative_to(run.work)  # the run's copy, never the job directory's file
    assert mesh_call["stepSha256"] == outcome.record.source.step_sha256
    assert density_call["mesh"] != mesh_call["mesh"]
    assert not Path(density_call["mesh"]).is_relative_to(mesh_call["outDir"])
    assert not Path(density_call["mesh"]).is_relative_to(density_call["outDir"])
    assert _written(run.work) == []  # the run removed its scratch folder, with the copies


def test_two_runs_of_one_request_publish_the_same_field_and_record_bytes(make: Any) -> None:
    first, second = make(name="first").run(), make(name="second").run()
    assert first.field is not None and second.field is not None and first.field != second.field
    for name in ("density.vtu", "density.record.json"):
        assert (first.field.parent / name).read_bytes() == (second.field.parent / name).read_bytes()


@pytest.mark.parametrize(
    ("source", "why"),
    [
        ({"commit": "B"}, "receipt names the job"),
        ({"job": "foreign"}, "holds the parts ['BRK-0002'], not BRK-0001 alone"),
    ],
    ids=["another-version", "another-part-s-features"],
)
def test_a_build_that_isnt_the_requested_version_s_or_part_s_stops_before_solver_mesh(
    make: Any, built: Built, source: dict[str, str], why: str
) -> None:
    """P1 regression: a valid build of version A, asked for as version B, and a build whose features document's one
    part is another part, each stop before any provider is called and publish nothing."""
    run: Run = make()
    before = _runs(built)

    outcome = run.run(source=built.source(**source))

    assert outcome.record is None and outcome.finding is not None
    assert why in outcome.finding.message
    assert outcome.finding.code in {"build.evidence_missing", "topopt.source_invalid"}
    assert run.log() == []
    assert _runs(built) == before


def test_a_run_takes_its_load_case_and_material_from_the_built_version_never_the_caller(
    make: Any, built: Built
) -> None:
    """P0 regression: B keeps A's ``tip`` id and features at -200 N, and the working tree's PETG has lost its elastic
    data since. A run on A's build names the case only by its id, so it records A's -100 N and A's material."""
    run: Run = make()

    kept = run.run(cases=["tip"])

    assert kept.record is not None, kept.finding
    document = kept.record.model_dump(mode="json", by_alias=True)
    assert document["cases"] == [
        {"id": "tip", "held": [1], "loads": [{"group": 2, "forceN": [0.0, -100.0, 0.0]}]}
    ]
    assert document["material"] == {"eMpa": 2000.0, "nu": 0.35}


def test_no_case_id_runs_every_load_case_of_the_saved_part(make: Any) -> None:
    outcome = make().run(cases=[])

    assert outcome.record is not None, outcome.finding
    assert [each.id for each in outcome.record.cases] == ["tip"]


def test_a_load_case_the_saved_part_doesnt_hold_is_refused_before_solver_mesh(make: Any) -> None:
    run: Run = make()

    outcome = run.run(cases=["side"])

    assert outcome.finding is not None and outcome.finding.code == "topopt.source_invalid"
    assert "isn't one of the [[load_case]] tables" in outcome.finding.message
    assert run.log() == []


def test_a_version_whose_material_has_no_elastic_data_is_refused_before_solver_mesh(
    make: Any, built: Built
) -> None:
    run: Run = make()
    before = _runs(built)

    outcome = run.run(source=built.source(job="bare", commit="C"))

    assert outcome.record is None and outcome.finding is not None
    assert outcome.finding.code == "topopt.material_missing"
    assert "states no e_mpa and nu under [petg.mechanical]" in outcome.finding.message
    assert run.log() == []
    assert _runs(built) == before


def test_a_job_id_that_is_a_path_is_refused_before_any_folder_is_opened(make: Any, built: Built) -> None:
    run: Run = make()
    job = f"{built.jobs['good']}/../job-{built.jobs['good']}"

    outcome = run.run(source=BuildSource(job, built.commits["A"], PART))

    assert outcome.finding is not None and outcome.finding.code == "build.evidence_missing"
    assert "isn't a job id" in outcome.finding.message
    assert run.log() == []


def test_a_build_whose_step_changed_after_its_receipt_stops_before_solver_mesh(
    built: Built, tmp_path: Path
) -> None:
    (tmp_path / "changed").mkdir()
    found = bracket(tmp_path / "changed")
    version = saved(found.save("the bracket"))
    done = _build(found, version.version, FakeKernel(features=features_of))
    (done.job.folder / "step" / f"{PART}.step").write_bytes(b"ISO-10303-21; another solid\n")
    root = tmp_path / "host"
    root.mkdir()
    host = solver_host(root, "ok", found.folder)
    try:
        run = Run(host, root, built)
        outcome = run.run(source=BuildSource(done.job_id, str(version.version_commit), PART))
    finally:
        host.close()

    assert outcome.finding is not None and outcome.finding.code == "build.evidence_missing"
    assert "isn't the file its receipt names" in outcome.finding.message
    assert run.log() == []


def test_a_run_that_reached_its_limit_publishes_its_field_and_its_record_says_topopt_not_converged(
    make: Any,
) -> None:
    run: Run = make("not-converged")
    outcome = run.run(max_iterations=7)

    assert outcome.finding is None, outcome.finding
    assert outcome.record is not None and outcome.field is not None
    assert (outcome.record.converged, outcome.record.code, outcome.record.iterations) == (
        False,
        "topopt.not_converged",
        7,
    )
    assert _written(outcome.field.parent) == ["density.record.json", "density.vtu"]


@pytest.mark.parametrize(
    ("mode", "max_iterations", "expected"),
    [
        ("coverage-fail", 200, ("topopt.density_refused", "a density field is a suggestion")),
        ("short-history", 200, ("topopt.field_invalid", "with 6 compliance values")),
        ("unconverged-history", 200, ("topopt.field_invalid", "isn't under 0.001 of its last compliance")),
        ("not-converged", 200, ("topopt.field_invalid", "after 7 of 200 iterations")),
        ("ok", 5, ("topopt.field_invalid", "7 iterations of a limit of 5")),
    ],
)
def test_a_density_reply_whose_figures_contradict_themselves_or_the_request_is_refused_and_publishes_nothing(
    make: Any, built: Built, mode: str, max_iterations: int, expected: tuple[str, str]
) -> None:
    """P1 regression: a converged reply under a ``fail`` coverage, a history shorter than its iterations, a
    converged history whose last change is over the 0.1 % criterion, ``topopt.not_converged`` short of the limit and
    more iterations than the limit are each a finding (its code and a part of its message), and no field or record
    is published."""
    run: Run = make(mode)
    before = _runs(built)

    outcome = run.run(max_iterations=max_iterations)

    assert outcome.record is None and outcome.finding is not None
    code, why = expected
    assert (outcome.finding.code, why in outcome.finding.message) == (code, True), outcome.finding.message
    assert _runs(built) == before


@pytest.mark.parametrize(
    ("mode", "why"),
    [
        ("out-of-range", "from 0 to 1"),
        ("short", "the field holds 3 values, the output says 4"),
        ("keep-soft", "missing or below a density of 1, such as 2"),
        ("id-missing", "aren't the mesh's volume elements: 2 are in one and not the other, such as 2"),
        ("id-duplicate", "each listed once"),
        ("foreign-id", "aren't the mesh's volume elements: 2 are in one and not the other, such as 4"),
        ("all-solid", "keeps 1.000000 of the mesh's volume, over the volume fraction of 0.4"),
    ],
)
def test_a_field_the_core_cant_keep_is_refused_and_neither_file_is_published(
    make: Any, built: Built, mode: str, why: str
) -> None:
    """P1 regression for the keep set: a kept element at 0.5, and its id missing or another listed twice at the same
    array length, are each ``topopt.field_invalid``; the same field with every kept element at 1 is the ``ok`` run.
    P0 regressions: a field whose ids are 1, 2, 3 and 5 on the mesh's 1 to 4, its kept 1 and 2 at 1, and an all-solid
    field the reply says keeps 0.4 of the volume are ``topopt.field_invalid`` too."""
    run: Run = make(mode)
    before = _runs(built)

    outcome = run.run()

    assert outcome.record is None and outcome.finding is not None
    assert (outcome.finding.code, why in outcome.finding.message) == ("topopt.field_invalid", True), (
        outcome.finding.message
    )
    assert _runs(built) == before


def test_a_field_past_the_hosts_cap_is_refused_before_it_is_copied(make: Any, built: Built) -> None:
    """P2 regression: a density field advertised past 64 MiB is refused by the host, and nothing is published."""
    run: Run = make("huge-field")
    before = _runs(built)

    outcome = run.run()

    assert outcome.record is None and outcome.finding is not None
    assert outcome.finding.code == "solver.reply_too_large", outcome.finding
    assert _runs(built) == before


@pytest.mark.parametrize(
    ("mode", "code", "reason"),
    [
        ("refuse-mesh", "topopt.mesh_refused", "fea.feature_unknown"),
        ("no-support", "topopt.density_refused", "topopt.no_support"),
    ],
)
def test_a_refusal_of_either_provider_is_a_finding_with_its_reason_and_publishes_nothing(
    make: Any, built: Built, mode: str, code: str, reason: str
) -> None:
    run: Run = make(mode)
    before = _runs(built)

    outcome = run.run()

    assert outcome.record is None and outcome.finding is not None
    assert outcome.finding.code == code
    assert outcome.reason is not None and outcome.reason.startswith(reason)
    assert _runs(built) == before
    assert _written(run.work) == []


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("stale-map", "names another mesh"),
        ("swapped-groups", "aren't the groups the mesh request named"),
        ("miscount", "aren't the group map's"),
        ("second-order", "aren't the group map's"),
        ("empty-keep", "the keep group 3 of top_pad holds no node or no volume element"),
    ],
)
def test_a_mesh_reply_that_doesnt_match_the_request_is_refused_before_any_density_run(
    make: Any, built: Built, mode: str, message: str
) -> None:
    run: Run = make(mode)
    before = _runs(built)

    outcome = run.run()

    assert outcome.finding is not None
    assert (outcome.finding.code, message in outcome.finding.message) == ("topopt.mesh_invalid", True)
    assert [call["hook"] for call in run.log()] == ["mesh"]
    assert _runs(built) == before


def test_a_cache_with_no_atomic_no_replace_rename_publishes_no_run_folder(
    make: Any, built: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0 regression: the no-replace rename is missing, and the second of two moves would fail with ENOSPC. The run
    is ``topopt.write_failed``, no run folder is made, and an earlier run's pair is unchanged."""
    good = make(name="good").run()
    assert good.field is not None and good.record_path is not None
    pair = (good.field.read_bytes(), good.record_path.read_bytes())
    before = _runs(built)
    monkeypatch.setattr("benchhand_core.topopt.publish.rename_new_at", lambda *_: False)
    rename, moves = os.rename, []

    def second_fails(*args: Any, **kwargs: Any) -> None:
        moves.append(args)
        if len(moves) == 2:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        rename(*args, **kwargs)

    monkeypatch.setattr(os, "rename", second_fails)
    run_id = new_ulid()

    outcome = make("other-field", name="other").run(run=run_id)

    assert outcome.finding is not None and outcome.finding.code == "topopt.write_failed"
    assert not (built.cache / run_id).exists()
    assert _runs(built) == before
    assert (good.field.read_bytes(), good.record_path.read_bytes()) == pair
    assert "no atomic no-replace rename" in outcome.finding.message


def _failing_record_write(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every write of a topology record's bytes fails with ENOSPC, as on a full disk: the record is JSON with sorted
    keys, so its bytes start with its first key."""
    write = os.write

    def full(fd: int, data: Any) -> int:
        if bytes(data[:40]).startswith(b'{\n  "achievedVolumeFraction"'):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return write(fd, data)

    monkeypatch.setattr(os, "write", full)


def test_a_run_that_fails_to_write_its_record_leaves_the_good_field_and_record_of_an_earlier_run(
    make: Any, built: Built, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1 regression: a good pair is published, then a run to the same folder with other VTU bytes fails with
    ENOSPC on its record. Both earlier files are byte for byte as they were, and still match, and nothing else of
    the run is left in the cache."""
    run_id = new_ulid()
    good = make(name="good").run(run=run_id)
    assert good.field is not None and good.record_path is not None
    field, record = good.field.read_bytes(), good.record_path.read_bytes()
    before = _runs(built)
    _failing_record_write(monkeypatch)

    outcome = make("other-field", name="other").run(run=run_id)

    assert outcome.finding is not None and outcome.finding.code == "topopt.write_failed"
    assert (good.field.read_bytes(), good.record_path.read_bytes()) == (field, record)
    assert json.loads(record)["field"]["sha256"] == hashlib.sha256(field).hexdigest()
    assert _runs(built) == before


def test_a_run_never_replaces_a_run_folder_that_is_there(make: Any, built: Built) -> None:
    run_id = new_ulid()
    good = make(name="good").run(run=run_id)
    assert good.field is not None
    field = good.field.read_bytes()

    outcome = make("other-field", name="other").run(run=run_id)

    assert outcome.finding is not None and outcome.finding.code == "topopt.write_failed"
    assert "is there already" in outcome.finding.message
    assert good.field.read_bytes() == field


@pytest.mark.parametrize("linked", ["run", "cache"])
def test_a_link_to_an_outside_folder_in_the_cache_is_refused_and_nothing_outside_changes(
    make: Any, built: Built, tmp_path: Path, linked: str
) -> None:
    """P1 regression: the run's folder, or the topology cache itself, is a link to a folder outside the project that
    holds a sentinel pair. The run is refused, and the outside folder holds what it held."""
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = {"density.vtu": b"sentinel field\n", "density.record.json": b"{}\n"}
    for name, data in sentinel.items():
        (outside / name).write_bytes(data)
    run_id = new_ulid()
    built.cache.mkdir(parents=True, exist_ok=True)
    aside = built.cache.with_name("topopt.aside")
    if linked == "run":
        (built.cache / run_id).symlink_to(outside, target_is_directory=True)
    else:
        built.cache.rename(aside)
        built.cache.symlink_to(outside, target_is_directory=True)
    try:
        outcome = make().run(run=run_id)
    finally:
        if linked == "cache":
            built.cache.unlink()
            aside.rename(built.cache)
        else:
            (built.cache / run_id).unlink()

    assert outcome.finding is not None and outcome.finding.code == "topopt.write_failed"
    assert {path.name: path.read_bytes() for path in outside.iterdir()} == sentinel


def test_a_run_folder_name_that_isnt_a_ulid_is_refused_before_anything_runs(make: Any) -> None:
    run: Run = make()
    outcome = run.run(run="../escape")

    assert outcome.finding is not None and outcome.finding.code == "topopt.write_failed"
    assert run.log() == []


@pytest.mark.parametrize("replacement", ["link", "folder"])
def test_a_project_moved_while_the_run_ran_publishes_nothing_at_its_old_path(
    make: Any, built: Built, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replacement: str
) -> None:
    """P1 regression (PR #1269 review r1): once the density reply is checked, the project folder is renamed and a
    link to an empty sibling, or a new empty folder, is put at its path. The run is ``topopt.write_failed``, and
    the sibling or the new folder stays empty. About a second, two provider processes: PR tier because it guards
    the one write of the tool, which must never land outside the project (ADR-0026 containment)."""
    folder = built.world.folder
    moved = folder.with_name(f"{folder.name}.moved")
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    record = run_module.build_record

    def then_moved(*args: Any) -> Any:
        built_record = record(*args)
        folder.rename(moved)
        if replacement == "link":
            folder.symlink_to(sibling, target_is_directory=True)
        else:
            folder.mkdir()
        return built_record

    monkeypatch.setattr(run_module, "build_record", then_moved)
    run: Run = make()
    before = _runs(built)
    try:
        outcome = run.run()
    finally:
        if folder.is_symlink():
            folder.unlink()
        elif moved.exists():
            shutil.rmtree(folder)
        moved.rename(folder)

    assert outcome.finding is not None and outcome.finding.code == "topopt.write_failed", outcome.finding
    assert "moved or replaced" in outcome.finding.message
    assert [each["hook"] for each in run.log()] == ["mesh", "density"]  # the run got as far as publication
    assert list(sibling.iterdir()) == []
    assert _runs(built) == before


@pytest.mark.parametrize("cases", [["tip"], []], ids=["named", "every-case"])
def test_a_version_whose_part_holds_two_load_cases_of_one_id_is_refused_before_solver_mesh(
    make: Any, built: Built, monkeypatch: pytest.MonkeyPatch, cases: list[str]
) -> None:
    """P2 regression (PR #1269 review r1): the part.toml the version commit holds has two ``tip`` cases, at -100 N
    and -300 N, as a commit made outside ``version.save`` may (a save refuses it). A run that names ``tip``, and
    one that names no case and so runs every case, are each ``topopt.source_invalid`` before any provider is
    called, never a field of one of the two."""
    copy = source_module.copy_built_part

    def twice(*args: Any) -> Any:
        found = copy(*args)
        assert isinstance(found, BuiltPart), found
        return replace(found, part_file=found.part_file + load_case(-300))

    monkeypatch.setattr(source_module, "copy_built_part", twice)
    run: Run = make()
    before = _runs(built)

    outcome = run.run(cases=cases)

    assert outcome.finding is not None and outcome.finding.code == "topopt.source_invalid", outcome.finding
    assert "more than one [[load_case]] table of the id tip" in outcome.finding.message
    assert run.log() == []
    assert _runs(built) == before
