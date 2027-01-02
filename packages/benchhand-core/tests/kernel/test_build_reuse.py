# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build job reuses each part whose part-cache entry verifies, stores each part it built, and binds each reused
part to its version in the receipt (design-v8.7 §9 Part cache, §14 M3.9; bead bhn-ni4ib.10).

A saved ``lamp-fdm`` is built by the real ``build_version`` through its job directory, with the real part cache in
the repository's common dir. The kernel is an in-process stand-in for the ``kernel/build`` hook whose STEP bytes
are a digest of what the part's build reads: its request without paths, the bytes of each bound input it opens,
its ``model.py`` and each ``lib/`` helper the model imports. So a part built from other inputs gets other bytes and
a reused part keeps the bytes of the build that stored it. Its build record is a real ``record/part-build`` that
lists the files it wrote. Spec 010's preflight accessor is faked with one environment key per provider."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildPartsInput,
    KernelBuildPartsOutput,
    KernelName,
    KernelPartRequest,
)
from benchhand_contracts.models.store.part_cache_entry_schema import PartCacheEntry
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from benchhand_core.checks.outputs import DOCUMENT_ROLES
from benchhand_core.kernel import build_evidence as evidence
from benchhand_core.kernel import build_job, part_key
from benchhand_core.kernel.build_evidence import build_evidence
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.kernel.part_cache import CachedOutput, Evicted, KernelResult, PartCache, evict, store
from benchhand_core.kernel.part_key import part_key as key_of
from benchhand_core.kernel.reuse import reused_paths
from benchhand_core.kernel.stage_times import BUILD_STAGES, INNER_STAGES
from benchhand_core.project import job as job_module
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.load import load_part
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import PinnedDistribution, Preflight
from benchhand_core.providers.artifacts import VerifiedArtifact, verify_artifacts
from benchhand_core.providers.diagnostics import PROVIDER_ENVIRONMENT_FAILED, host_failure
from benchhand_core.providers.environments.key import EnvironmentKey, ResolvedDistribution
from benchhand_core.providers.environments.lock import parse_resolved_set
from metrics_support import Point, collected, drained, reader
from project.save_support import World, saved, saving_failed_checks, world
from repo_support import CHECKOUT

from kernel.test_build_job import FakeKernel, artifact, late_lost

RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
LAMP_PARTS = ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
CADQUERY, BUILD123D = "c" * 64, "b" * 64
KEYS = {"kernel-cadquery": CADQUERY, "kernel-build123d": BUILD123D}
FONT = "assets/fonts/base-engraving.ttf"
ROLES = {
    "step": "step",
    "glb": "glb",
    "record": "part-build",
    "features": "features",
    "manufactureStep": "manufacture-step",
}
CADQUERY_LOCK = CHECKOUT / "providers/kernel/manifests/locks/kernel-cadquery.txt"
LINUX = ("3.12.7", "linux-x86_64")
KERNEL_ENTRY = ("python", "-m", "benchhand_kernel")
"""The shipped kernel manifests' launch command: the pinned wheel's own entry point."""
SCRIPT = ("python", "run_kernel.py")
"""A python-script launcher: the host runs it in the same environment, so the key over the wheel doesn't cover it."""
MANUFACTURED = (
    'model = "model.py"\nmanufacture = { relationship = "different", state = "flat", reason = "elastic_bending", '
    "volume_rel_tolerance = 0.005 }\n"
)
_IMPORT = re.compile(r"^(?:from|import) lib\.(\w+)", re.MULTILINE)


@dataclass
class Accessor:
    """Spec 010's preflight accessor, faked: the environment key of each provider ``keys`` names, over a pinned
    kernel wheel, with its wheel sha256 unless ``wheel_hash`` is False, so it covers the provider's code, the
    resolved set ``resolved`` on Linux and the launch ``command``, the kernel's own entry point unless named; a
    provider it doesn't name is refused."""

    keys: Mapping[str, str] = field(default_factory=lambda: dict(KEYS))
    wheel_hash: bool = True
    resolved: tuple[ResolvedDistribution, ...] = ()
    command: tuple[str, ...] = KERNEL_ENTRY

    def preflight(self, name: str) -> Preflight:
        key = self.keys.get(name)
        if key is None:
            raise host_failure(PROVIDER_ENVIRONMENT_FAILED, f"{name} has no environment key")
        wheel = PinnedDistribution("benchhand-kernel", "0.3.0", ("1" * 64,) if self.wheel_hash else ())
        return Preflight(
            name, EnvironmentKey(key), (wheel,), self.resolved, LINUX, self.command, safe_path=True
        )


def _read(part: KernelPartRequest) -> bytes:
    """What the part's build reads, as bytes: its request without paths, the bytes of each bound input it opens,
    its ``model.py`` and each ``lib/`` helper the model imports."""
    model = Path(part.model)
    source = model.parents[2]
    text = model.read_text()
    request = part.model_dump(mode="json", by_alias=True, exclude={"model", "outputs", "inputs", "sources"})
    bound = {
        name: hashlib.sha256(Path(ref.path).read_bytes()).hexdigest()
        for name, ref in (part.inputs or {}).items()
    }
    lib = {
        name: (source / "lib" / f"{name}.py").read_bytes().hex()
        for name in sorted(set(_IMPORT.findall(text)))
    }
    read = {"request": request, "inputs": bound, "model": text, "lib": lib}
    return json.dumps(read, sort_keys=True).encode()


def step_of(part: KernelPartRequest) -> bytes:
    return b"ISO-10303-21; " + hashlib.sha256(_read(part)).hexdigest().encode() + b"\n"


def _source_changed(part: KernelPartRequest) -> bool:
    """Whether a source file the request names is missing or isn't the sha256 it names, as the kernel's verified
    read of the model and the files beside it finds them (``benchhand_kernel.sources``)."""
    sources = getattr(part, "sources", None)  # a request that names none loads the model from its path
    if sources is None:
        return False
    root = Path(sources.root)
    for relative, sha256 in sources.files.items():
        path = root / relative
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != sha256:
            return True
    return False


def _input_changed(part: KernelPartRequest) -> bool:
    """Whether a bound input's bytes aren't the sha256 its ref names, as the kernel's verified read finds them."""
    refs = (part.inputs or {}).values()
    return any(hashlib.sha256(Path(ref.path).read_bytes()).hexdigest() != ref.sha256 for ref in refs)


def _record(part: KernelPartRequest, kernel: KernelName, files: Mapping[str, bytes]) -> dict[str, Any]:
    """The part's build record, a valid ``record/part-build`` that lists the STEP, GLB and manufacturing STEP it
    wrote, read back valid with its declared solids."""
    listed = [("step", f"parts/{part.pn}.step"), ("glb", f"parts/{part.pn}.glb")]
    if "manufactureStep" in files:
        listed.append(("manufactureStep", f"parts/{part.pn}.manufacture.step"))
    outputs: list[dict[str, Any]] = []
    for key, path in listed:
        row = {"path": path, "sha256": hashlib.sha256(files[key]).hexdigest()}
        if path.endswith(".step"):
            row["step_data_sha256"] = hashlib.sha256(b"DATA " + files[key]).hexdigest()
        outputs.append(row)
    return {
        "pn": part.pn,
        "kernel": {"name": kernel.value, "version": "2.5.2"},
        "outputs": outputs,
        "metrics": {
            "volume_mm3": 1200.0,
            "solids": 1,
            "faces": 6,
            "bounds_mm": {"min": [0, 0, 0], "max": [1, 1, 1]},
        },
        "readback": {"valid": True, "solids_match": True, "agreement": "agree"},
        "glb": {"faces": 6, "edges_node": 1},
        "warnings": [],
    }


@dataclass
class Kernel(FakeKernel):
    """:class:`FakeKernel` whose STEP is :func:`step_of` the part and whose build record is a real one. It fails a part
    whose bound input isn't the bytes its ref's sha256 names, as the kernel's verified read does. ``before``
    runs on each part before the kernel reads it, ``tamper`` may change a part's record, ``omit`` names, by part,
    an output the reply leaves out, and ``sent`` keeps each stage it was sent."""

    before: Callable[[KernelPartRequest], None] | None = None
    tamper: Callable[[str, dict[str, Any]], None] | None = None
    omit: Mapping[str, str] = field(default_factory=dict)
    sent: list[KernelBuildPartsInput] = field(default_factory=list)

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        verify_artifacts(
            str(out_dir), []
        )  # the host refuses a file its result doesn't list, a reused part's too
        self.asked.append((kernel, out_dir, [each.pn for each in stage.parts]))
        self.sent.append(stage)
        rows: list[dict[str, Any]] = []
        artifacts: list[VerifiedArtifact] = []
        for part in stage.parts:
            if part.pn in self.failing:
                failure = {"code": "kernel.model_failed", "message": f"{part.pn}'s model raised"}
                rows.append({"pn": part.pn, "status": "fail", "error": failure, "warnings": []})
                continue
            if self.before is not None:
                self.before(part)
            if _source_changed(part):  # the kernel's verified read of the model and the files beside it
                failure = {"code": "kernel.source_changed", "message": f"{part.pn}'s source changed"}
                rows.append({"pn": part.pn, "status": "fail", "error": failure, "warnings": []})
                continue
            if _input_changed(part):  # the kernel's verified read of each bound input
                failure = {"code": "kernel.font_unusable", "message": f"{part.pn}'s bound input changed"}
                rows.append({"pn": part.pn, "status": "fail", "error": failure, "warnings": []})
                continue
            artifacts.extend(self._files(kernel, out_dir, part))
            record = Path(part.outputs.record).relative_to(out_dir).as_posix()
            rows.append({"pn": part.pn, "status": "pass", "warnings": [], "record": record})
        output = KernelBuildPartsOutput.model_validate(
            {"stage": "parts", "kernel": {"name": kernel.value, "version": "0.13.0"}, "parts": rows}
        )
        return KernelParts(f"kernel-{kernel.value}", output, tuple(artifacts))

    def _files(self, kernel: KernelName, out_dir: Path, part: KernelPartRequest) -> list[VerifiedArtifact]:
        outputs = part.outputs.model_dump(by_alias=True, exclude_none=True)
        step = step_of(part)
        files = {"step": step, "glb": b"glTF " + step, "features": b'{"of": "' + part.pn.encode() + b'"}'}
        if "manufactureStep" in outputs:
            files["manufactureStep"] = b"ISO-10303-21; flat " + step
        record = _record(part, kernel, files)
        if self.tamper is not None:
            self.tamper(part.pn, record)
        files["record"] = json.dumps(record).encode()
        return [
            artifact(out_dir, outputs[key], role, files[key])
            for key, role in ROLES.items()
            if key in outputs and self.omit.get(part.pn) != key
        ]

    @property
    def parts(self) -> list[str]:
        """Every part the kernel was asked to build, in order."""
        return [pn for _, _, pns in self.asked for pn in pns]


def _lamp(tmp_path: Path) -> World:
    return world(tmp_path, lamp=True)


def _run(
    project: World, version: str, accessor: Accessor | None = None, **options: Any
) -> tuple[BuildDone, Kernel]:
    """One build job of ``version`` with a :class:`Kernel` made from ``options``, whatever its outcome."""
    kernel = Kernel(**{k: v for k, v in options.items() if k not in ("parts", "cancelled")})
    call = BuildCall(version, new_ulid(), options.get("parts"), options.get("cancelled", lambda: False))
    done = build_version(project.open(), kernel, call, accessor or Accessor())
    assert isinstance(done, BuildDone), done
    return done, kernel


def _build(
    project: World, version: str, accessor: Accessor | None = None, **options: Any
) -> tuple[BuildDone, Kernel]:
    done, kernel = _run(project, version, accessor, **options)
    assert not done.failed, done.errors
    return done, kernel


def _save(project: World, version: str) -> str:
    return saved(project.save(f"version {version}", version=version)).version


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


def _receipt(done: BuildDone) -> dict[str, Any]:
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    assert violations(RECEIPT, receipt) == []
    return receipt


def _rows(done: BuildDone) -> dict[str, dict[str, Any]]:
    return {row["pn"]: row for row in _receipt(done)["parts"]}


def _digests(done: BuildDone) -> dict[str, str]:
    return {row["role"]: row["sha256"] for row in _receipt(done)["outputs"]}


def _states(done: BuildDone) -> dict[str, str]:
    return {row["pn"]: row["state"] for row in done.payload()["parts"]}


def _step(done: BuildDone, pn: str) -> str:
    """The sha256 the receipt records for ``pn``'s STEP, published or in its kernel's folder."""
    rows = _receipt(done)["outputs"]
    published = [row["sha256"] for row in rows if row["role"] == f"step/{pn}.step"]
    found = published or [row["sha256"] for row in rows if row["role"].endswith(f"/{pn}/part.step")]
    return found[0]


def _cache(project: World) -> Path:
    store = find_store(project.folder)
    assert isinstance(store, Store)
    return project_store_dir(store, project.open().project_id) / "part-cache"


def _credit(project: World, done: BuildDone) -> object:
    return build_evidence(project.folder, done.job_id, {"payload": done.payload()})


def _code(found: object) -> str | None:
    return getattr(found, "code", None)


def _codes(done: BuildDone) -> list[str]:
    return [each.code for each in (*done.findings, *done.errors)]


def _files_of(done: BuildDone, pn: str) -> dict[str, bytes]:
    """The bytes of each file of ``pn``'s part folder of its kernel's stage, by name."""
    (folder,) = done.job.folder.glob(f"kernel/*/parts/{pn}")
    return {path.name: path.read_bytes() for path in sorted(folder.iterdir())}


def _assert_build_metrics(points: list[Point], project: World) -> None:
    """The metrics of the lamp's second build (ADR-0035): its stages by name, the kernel's by provider, one part
    lookup missed (LMP-0004) and every other hit, and no attribute naming the project's folder, a version or a
    part, however plain the name."""
    stages = [point for point in points if point.metric == "benchhand.build.stage.duration"]
    by_stage = {point.attributes["stage"] for point in stages}
    assert {"parts", "assemble", "checks", "finish", "kernel"} <= by_stage, by_stage
    assert by_stage <= {*BUILD_STAGES, *INNER_STAGES}, by_stage
    assert {
        point.attributes.get("provider") for point in stages if point.attributes["stage"] == "kernel"
    } == {"kernel-cadquery"}
    lookups = {
        (point.metric, point.attributes["kind"]): point.amount
        for point in points
        if point.metric.startswith("benchhand.cache.")
    }
    assert lookups == {("benchhand.cache.misses", "part"): 1, ("benchhand.cache.hits", "part"): 5}
    values = {value for point in points for value in point.attributes.values()}
    assert values <= {*BUILD_STAGES, *INNER_STAGES, "kernel-cadquery", "part"}, values
    assert project.folder.name not in values  # a plain name, which the label pattern alone would let through


def test_a_changed_part_alone_is_dispatched_and_every_other_made_part_is_reused(tmp_path: Path) -> None:
    """PR-justified: design-v8.7 §9 Part cache, reuse never credits a part from other inputs; it is the one test of
    a reused part keeping every stored byte while a changed one is built, and a wrong hit is false credit."""
    reader()
    project = _lamp(tmp_path)
    first, _ = _build(project, _save(project, "0.1.0"))
    _edit(project.folder / "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.2")
    drained()

    done, kernel = _build(project, _save(project, "0.2.0"))

    _assert_build_metrics(collected(), project)
    assert kernel.parts == ["LMP-0004"]
    assert _states(done) == {pn: "built" if pn == "LMP-0004" else "reused" for pn in LAMP_PARTS}
    rows, before, outputs = (
        _rows(done),
        _digests(first),
        {row["role"]: row for row in _receipt(done)["outputs"]},
    )
    for pn in LAMP_PARTS:
        row = rows[pn]
        document = PartKeyDocument.model_validate(row["key_document"])
        assert row["key"] == key_of(document)
        if pn == "LMP-0004":
            assert (row["source"], "entry" in row) == ("built", False)
            assert _step(done, pn) != _step(first, pn)
            assert _files_of(done, pn) != _files_of(first, pn)
            continue
        assert (row["source"], row["entry"]) == ("reused", f"part-cache/{row['key']}")
        assert _files_of(done, pn) == _files_of(first, pn)  # every role and the record, byte for byte
        paths = reused_paths(document)
        assert paths is not None
        for path in paths.values():
            stored = hashlib.sha256((first.job.folder / path).read_bytes()).hexdigest()
            assert (outputs[path]["producer"], outputs[path]["sha256"]) == (row["entry"], stored)
    assert outputs["step/LMP-0001.step"]["producer"] == rows["LMP-0001"]["entry"]
    assert outputs["step/LMP-0001.step"]["sha256"] == before["step/LMP-0001.step"]
    assert outputs["step/LMP-0004.step"]["producer"] == "kernel-cadquery"
    ((_, _, stage),) = kernel.assembles
    sent = {each.pn: (each.source.value, each.step.sha256) for each in stage.geometry}
    assert sent == {pn: ("built" if pn == "LMP-0004" else "reused", _step(done, pn)) for pn in sent}
    assert set(sent) == set(LAMP_PARTS)
    assert done.assembly == "built"
    assert _credit(project, done) is None


def test_a_built_and_a_reused_part_copy_out_of_their_build_with_the_saved_part_file(tmp_path: Path) -> None:
    """The source of a topology run (design-v8.7 §6 Topology optimisation; M3.21) from a build that reused parts:
    the built LMP-0004, the reused made LMP-0001, whose receipt lists its published STEP and its kernel STEP, and
    the reused scene part LMP-0009 each copy out as the STEP and features document the receipt lists, with the
    version commit's ``part.toml``. A part with no row gets no copy."""
    project = _lamp(tmp_path)
    _build(project, _save(project, "0.1.0"))
    _edit(project.folder / "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.2")
    done, _ = _build(project, _save(project, "0.2.0"))
    build = (done.job_id, str(done.job.version_commit))

    for pn, state in (("LMP-0004", "built"), ("LMP-0001", "reused"), ("LMP-0009", "reused")):
        assert _states(done)[pn] == state
        into = tmp_path / "copies" / pn
        into.mkdir(parents=True)
        copied = evidence.copy_built_part(project.folder, build, pn, into, (1 << 30, 1 << 30))
        assert isinstance(copied, evidence.BuiltPart), copied
        assert (
            copied.step.sha256 == _step(done, pn) == hashlib.sha256(copied.step.path.read_bytes()).hexdigest()
        )
        assert copied.features.path.read_bytes() == _files_of(done, pn)["features.json"]
        assert copied.part_file == (project.folder / "parts" / pn / "part.toml").read_text()
    (tmp_path / "copies" / "none").mkdir()
    refused = evidence.copy_built_part(
        project.folder, build, "LMP-9999", tmp_path / "copies" / "none", (1, 1)
    )
    assert _code(refused) == "build.evidence_missing"


def test_a_receipt_of_a_build_with_an_assembly_that_lists_no_document_copies_no_part(tmp_path: Path) -> None:
    """The rule of #1225 kept in the topology run's source (M3.21): a read with no kept payload still needs a row of
    every document the core renders when its receipt lists the product GLB, so a receipt written before the build
    made them, which the contract accepts, copies no part."""
    project = _lamp(tmp_path)
    done, _ = _build(project, _save(project, "0.1.0"))
    roles = {row["role"] for row in _receipt(done)["outputs"]}
    assert {"viewer/product.glb", *DOCUMENT_ROLES} <= roles

    def no_documents(receipt: dict[str, Any]) -> None:
        receipt["outputs"] = [row for row in receipt["outputs"] if row["role"] not in DOCUMENT_ROLES]

    _rewrite(done, no_documents)
    assert violations(RECEIPT, json.loads((done.job.folder / "receipt.json").read_bytes())) == []
    into = tmp_path / "copy"
    into.mkdir()
    refused = evidence.copy_built_part(
        project.folder, (done.job_id, str(done.job.version_commit)), "LMP-0004", into, (1 << 30, 1 << 30)
    )

    assert _code(refused) == "build.evidence_missing"
    assert list(into.iterdir()) == []


def test_a_change_outside_every_part_key_reuses_every_part_and_runs_every_check_again(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    first, _ = _build(project, _save(project, "0.1.0"))
    _edit(project.folder / "flow.toml", "tolerance_pct = 10", "tolerance_pct = 15")
    _edit(
        project.folder / "assembly.toml",
        'type = "fixed"\nparent = "base"',
        'type = "revolute"\nparent = "base"',
    )
    _edit(project.folder / "assembly.toml", "nominal = 0\nrange = [0, 0]", "nominal = 0\nrange = [-10, 10]")

    done, kernel = _build(project, _save(project, "0.2.0"))

    assert kernel.parts == []
    assert set(_states(done).values()) == {"reused"}
    assert {pn: _step(done, pn) for pn in LAMP_PARTS} == {pn: _step(first, pn) for pn in LAMP_PARTS}

    def results(build: BuildDone) -> set[tuple[str, str, str]]:
        checks = json.loads((build.job.folder / "checks.json").read_bytes())["checks"]
        return {(each["check"], each["subject"], each["status"]) for each in checks}

    assert ("joint_sweep", "j-007", "not_applicable") in results(first)
    assert not any(
        subject.startswith("j-007") and status == "not_applicable" for _, subject, status in results(done)
    )
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    assert [(each["check"], each["subject"]) for each in checks] == [
        (pair["check"], pair["subject"]) for pair in _receipt(done)["expected"]
    ]
    assert done.assembly == "built"


def test_a_changed_joint_range_is_a_patch_swept_again_over_the_new_range_with_every_part_reused(
    tmp_path: Path,
) -> None:
    project = _lamp(tmp_path)
    first, first_kernel = _build(project, _save(project, "0.1.0"))
    _edit(
        project.folder / "assembly.toml", "nominal = 0\nrange = [-45, 45]", "nominal = 0\nrange = [-30, 60]"
    )

    patch = saved(project.save("a wider head"))
    done, kernel = _build(project, patch.version)

    assert patch.suggestion is not None
    assert (patch.version, patch.suggestion.bump.value if patch.suggestion.bump else None) == (
        "0.1.1",
        "patch",
    )
    assert kernel.parts == []
    assert set(_states(done).values()) == {"reused"}
    ((_, before),), ((_, after),) = first_kernel.sweeps, kernel.sweeps
    assert (before.joints[0].joint, before.joints[0].range) == ("j-003", [-45.0, 45.0])
    assert (after.joints[0].joint, after.joints[0].range) == ("j-003", [-30.0, 60.0])
    assert {each.pn: each.source.value for each in after.geometry} == dict.fromkeys(LAMP_PARTS, "reused")

    def travel(build: BuildDone) -> dict[str, tuple[str, float]]:
        checks = json.loads((build.job.folder / "checks.json").read_bytes())["checks"]
        return {
            each["subject"]: (each["status"], each["measured"]["value"])
            for each in checks
            if each["check"] == "joint_sweep" and "measured" in each
        }

    assert travel(first) == {"j-003/low": ("pass", 45.0), "j-003/high": ("pass", 45.0)}
    assert travel(done) == {"j-003/low": ("pass", 30.0), "j-003/high": ("pass", 60.0)}
    assert _credit(project, done) is None


def test_a_changed_mount_is_a_patch_measured_again_with_every_part_reused(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    seat = 'child = "base-bushing"\n'
    _edit(project.folder / "assembly.toml", seat, seat + "mount = { point = [3.935, 0.0, 21.5] }\n")
    _edit(project.folder / "flow.toml", '  "joint_sweep",\n', '  "joint_sweep",\n  "mount",\n')
    first, first_kernel = _build(project, _save(project, "0.1.0"))
    _edit(project.folder / "assembly.toml", "point = [3.935, 0.0, 21.5]", "point = [3.935, 0.1, 21.5]")

    patch = saved(project.save("a mount moved 0.1 mm"))
    done, kernel = _build(project, patch.version)

    assert patch.suggestion is not None
    assert (patch.version, patch.suggestion.bump.value if patch.suggestion.bump else None) == (
        "0.1.1",
        "patch",
    )
    assert kernel.parts == []
    assert set(_states(done).values()) == {"reused"}
    ((_, _, before),), ((_, _, after),) = first_kernel.mounts, kernel.mounts
    assert (before.mounts[0].joint, before.mounts[0].point) == ("j-007", [3.935, 0.0, 21.5])
    assert (after.mounts[0].joint, after.mounts[0].point) == ("j-007", [3.935, 0.1, 21.5])
    assert {each.pn: each.source.value for each in after.geometry} == dict.fromkeys(LAMP_PARTS, "reused")
    assert _credit(project, done) is None


def test_a_reused_output_misses_after_a_consumed_input_changes(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    first, _ = _build(project, _save(project, "0.1.0"))
    font = project.folder / FONT
    font.write_bytes(font.read_bytes() + b"\0\0\0\0")
    changed = hashlib.sha256(font.read_bytes()).hexdigest()

    done, kernel = _build(project, _save(project, "0.2.0"))

    assert kernel.parts == ["LMP-0001"]
    ((sent,),) = [stage.parts for stage in kernel.sent]
    assert {name: ref.sha256 for name, ref in (sent.inputs or {}).items()} == {"font_path": changed}
    assert _rows(done)["LMP-0001"]["key"] != _rows(first)["LMP-0001"]["key"]
    assert _step(done, "LMP-0001") != _step(first, "LMP-0001")
    assert _receipt(done)["recipe"]["inputs"]["font"] == changed
    assert _states(done)["LMP-0004"] == "reused"


def test_a_reused_output_misses_after_a_lib_helper_it_imports_changes(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    helper = project.folder / "lib" / "shade.py"
    helper.parent.mkdir()
    helper.write_text("WALL = 2.4\n")
    model = project.folder / "parts/LMP-0004/model.py"
    model.write_text(model.read_text() + "\nfrom lib.shade import WALL  # noqa: E402\n")
    first, _ = _build(project, _save(project, "0.1.0"))
    helper.write_text("WALL = 2.6\n")

    done, kernel = _build(project, _save(project, "0.2.0"))

    assert "LMP-0004" in kernel.parts
    assert _states(done)["LMP-0004"] == "built"
    assert _step(done, "LMP-0004") != _step(first, "LMP-0004")


def _helped(tmp_path: Path) -> tuple[World, str]:
    """The lamp whose LMP-0004 model imports ``lib/shade.py``, saved."""
    project = _lamp(tmp_path)
    helper = project.folder / "lib" / "shade.py"
    helper.parent.mkdir()
    helper.write_text("WALL = 2.4\n")
    model = project.folder / "parts/LMP-0004/model.py"
    model.write_text(model.read_text() + "\nfrom lib.shade import WALL  # noqa: E402\n")
    return project, _save(project, "0.1.0")


def _swap_helper(source: Path, text: str) -> bytes:
    """Replace the staged ``lib/shade.py`` below ``source`` with ``text``, atomically, as an editor saves it, and
    give its bytes before."""
    helper = source / "lib" / "shade.py"
    before = helper.read_bytes()
    fresh = helper.with_name("shade.py.new")
    fresh.write_text(text)
    os.replace(fresh, helper)
    return before


def _refused_source(project: World, done: BuildDone) -> None:
    """LMP-0004 failed with ``build.source_changed``, and the build has no receipt and no credit."""
    rows = {row["pn"]: row for row in done.rows}
    assert (rows["LMP-0004"]["state"], rows["LMP-0004"]["error"]["code"]) == (
        "failed",
        "build.source_changed",
    )
    assert not (done.job.folder / "receipt.json").exists()
    assert _code(_credit(project, done)) == "build.evidence_missing"


def test_a_lib_helper_changed_after_staging_with_no_runtime_key_is_never_built_or_credited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-zr467 (PR #1384 review, P0): the staged ``lib/shade.py`` that LMP-0004's model imports is changed
    just after the job stages it, before any key is read, and no kernel has a runtime key, so no key document holds
    the saved bytes. The kernel reads the model's sources once against the saved version's sha256, so LMP-0004 is
    never built from the edit: it fails with ``build.source_changed``, there is no receipt, and the credit reader
    refuses the build."""
    project, version = _helped(tmp_path)
    real = build_job.open_job

    def opened(*args: Any, **kwargs: Any) -> Any:
        job = real(*args, **kwargs)
        assert isinstance(job, job_module.Job), job
        _swap_helper(job.source, "WALL = 9.9\n")
        return job

    monkeypatch.setattr(build_job, "open_job", opened)

    done, _ = _run(project, version, Accessor(keys={}))

    _refused_source(project, done)


@dataclass
class _SwappingKernel(Kernel):
    """:class:`Kernel` that swaps the staged ``lib/shade.py`` for the length of each ``parts`` request it reads, and
    restores the saved bytes before it replies."""

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        source = Path(stage.parts[0].model).parents[2]
        saved_bytes = _swap_helper(source, "WALL = 9.9\n")
        try:
            return super().build_parts(kernel, out_dir, stage)
        finally:
            (source / "lib" / "shade.py").write_bytes(saved_bytes)


def test_a_lib_helper_swapped_only_while_the_kernel_reads_it_is_never_built_stored_or_credited(
    tmp_path: Path,
) -> None:
    """Bead bhn-zr467 (PR #1384 review, P0): with every kernel keyed, the staged ``lib/shade.py`` is swapped only
    while the kernel reads the parts and restored before it replies, so the core's check of the staged source after
    the build finds the saved bytes. The kernel's own verified read finds the swap: LMP-0004 fails with
    ``build.source_changed``, nothing is stored under its key, there is no receipt, and the credit reader refuses the
    build. A later build of the version builds LMP-0004 again."""
    project, version = _helped(tmp_path)
    kernel = _SwappingKernel()

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid()), Accessor())

    assert isinstance(done, BuildDone), done
    _refused_source(project, done)
    again, rebuilt = _build(project, version)
    assert "LMP-0004" in rebuilt.parts
    assert _credit(project, again) is None


def test_a_file_staged_but_not_saved_never_enters_a_key_and_a_version_that_saves_it_builds_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-zr467 (PR #1387 review, P0): ``lib/width.py`` is added to the staged source of 0.1.0
    just after the job stages it, before any key is read. The kernel reads only the saved version's files, so the key
    is the manifest's: the added file is in no receipt row's key and no stored entry's. 0.2.0 then saves the file,
    so its key is another one: LMP-0004 is built again, never reused from 0.1.0's entry."""
    project = _lamp(tmp_path)
    added = "lib/width.py"
    real = build_job.open_job

    def opened(*args: Any, **kwargs: Any) -> Any:
        job = real(*args, **kwargs)
        assert isinstance(job, job_module.Job), job
        (job.source / "lib").mkdir(exist_ok=True)
        (job.source / added).write_text("WIDTH = 9.0\n")
        return job

    monkeypatch.setattr(build_job, "open_job", opened)
    first, _ = _build(project, _save(project, "0.1.0"))
    monkeypatch.undo()

    assert added not in _rows(first)["LMP-0004"]["key_document"]["files"]
    stored = [entry["key_document"]["files"] for entry in _entries(project)["LMP-0004"]]
    assert stored
    assert all(added not in files for files in stored)
    (project.folder / "lib").mkdir()
    (project.folder / added).write_text("WIDTH = 9.0\n")
    done, kernel = _build(project, _save(project, "0.2.0"))
    assert "LMP-0004" in kernel.parts
    assert _states(done)["LMP-0004"] == "built"
    assert added in _rows(done)["LMP-0004"]["key_document"]["files"]


def test_a_machine_edit_misses_every_fdm_part_and_no_other(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    _build(project, _save(project, "0.1.0"))
    _edit(project.library / "machines.toml", "bed_max_c = 120", "bed_max_c = 110")

    _, kernel = _build(project, _save(project, "0.2.0"))

    staged = project.folder
    fdm = [pn for pn in LAMP_PARTS if (load_part(staged, pn).model or pytest.fail(pn)).process == "fdm"]
    assert fdm
    assert kernel.parts == fdm


def _mixed(tmp_path: Path) -> World:
    """The lamp with LMP-0003 built on build123d, a project of two kernels, and LMP-0004 in a different
    manufacturing state, so its entry holds a manufacturing STEP."""
    project = _lamp(tmp_path)
    _edit(
        project.folder / "parts/LMP-0003/part.toml",
        'model = "model.py"',
        'model = "model.py"\nkernel = "build123d"',
    )
    _edit(project.folder / "parts/LMP-0003/model.py", "import cadquery as cq", "import build123d as cq")
    _edit(project.folder / "parts/LMP-0004/part.toml", 'model = "model.py"\n', MANUFACTURED)
    return project


@pytest.fixture(scope="module")
def mixed(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """The two-kernel lamp saved as 0.1.0. A test that needs every entry warm builds it first, so no test depends
    on what another one left in the part cache."""
    project = _mixed(tmp_path_factory.mktemp("mixed"))
    return project, _save(project, "0.1.0")


@contextmanager
def _evicted(project: World) -> Iterator[Path]:
    """The part cache evicted: moved aside, then put back whatever the test left at its path, so the next test
    finds the entries warm and stays as fast in any order."""
    cache = _cache(project)
    aside = cache.with_name("part-cache.aside")
    held = cache.is_dir()
    if held:
        cache.rename(aside)
    try:
        yield cache
    finally:
        if cache.is_dir():
            shutil.rmtree(cache)
        cache.unlink(missing_ok=True)
        if held:
            aside.rename(cache)


def _warm(project: World, version: str) -> BuildDone:
    """A build that leaves every part's entry in the part cache, then one that reuses every part."""
    _build(project, version)
    done, kernel = _build(project, version)
    assert kernel.parts == []
    return done


def test_a_new_environment_key_misses_every_part_of_that_kernel_alone(mixed: tuple[World, str]) -> None:
    project, version = mixed
    again = _warm(project, version)

    rekeyed, kernel = _build(project, version, Accessor({**KEYS, "kernel-build123d": "e" * 64}))

    assert kernel.parts == ["LMP-0003"]
    assert [row["key_document"]["runtime_key"] for row in _receipt(rekeyed)["parts"]] == [
        "e" * 64 if pn == "LMP-0003" else CADQUERY for pn in LAMP_PARTS
    ]
    assert [_credit(project, each) for each in (again, rekeyed)] == [None, None]


@pytest.mark.parametrize(
    "accessor",
    [
        pytest.param(Accessor({}), id="an accessor that refuses"),
        pytest.param(Accessor(wheel_hash=False), id="a kernel wheel with no sha256"),
        pytest.param(Accessor(command=SCRIPT), id="the same wheel pin under a python-script launcher"),
    ],
)
def test_a_warm_entry_is_never_reused_without_a_key_that_covers_the_kernel(
    mixed: tuple[World, str], accessor: Accessor
) -> None:
    project, version = mixed
    _warm(project, version)

    done, kernel = _build(project, version, accessor)

    assert sorted(kernel.parts) == LAMP_PARTS
    unkeyed = [each.subject for each in done.findings if each.code == "kernel.reuse_unkeyed"]
    assert unkeyed == ["kernel-build123d", "kernel-cadquery"]
    assert [("key" in row, row["source"]) for row in _receipt(done)["parts"]] == [(False, "built")] * 6


def test_a_python_script_launcher_stores_nothing_an_entry_point_launch_reuses(
    mixed: tuple[World, str],
) -> None:
    """Bead bhn-3wzdq: the environment key holds no launch command, so a build under ``python <script>`` over the
    same wheel pin keys nothing, and the entry-point launch after it finds no entry of it: no hit crosses the
    two, either way."""
    project, version = mixed
    with _evicted(project) as cache:
        scripted, by_script = _build(project, version, Accessor(command=SCRIPT))
        stored = sorted(each.name for each in cache.iterdir()) if cache.is_dir() else []
        entry, by_entry = _build(project, version)
        again, after = _build(project, version)

    assert sorted(by_script.parts) == LAMP_PARTS
    assert [("key" in row, row["source"]) for row in _receipt(scripted)["parts"]] == [(False, "built")] * 6
    assert stored == []
    assert sorted(by_entry.parts) == LAMP_PARTS  # nothing the script built stands in
    assert [row["source"] for row in _receipt(entry)["parts"]] == ["built"] * 6
    assert after.parts == []  # the entry point's own launches still reuse
    assert [row["source"] for row in _receipt(again)["parts"]] == ["reused"] * 6


@pytest.mark.parametrize(
    "name",
    [
        "outputs/part.step",
        "outputs/part.glb",
        "outputs/features.json",
        "outputs/manufacture.step",
        "measurements.json",
    ],
)
def test_a_damaged_entry_is_built_again_and_replaced(mixed: tuple[World, str], name: str) -> None:
    project, version = mixed
    key = _rows(_warm(project, version))["LMP-0004"]["key"]
    stored = _cache(project) / key / name
    good = stored.read_bytes()
    stored.write_bytes(b"X" * len(good))

    done, kernel = _build(project, version)

    assert kernel.parts == ["LMP-0004"]
    damaged = [each for each in done.findings if each.code == "cache.entry_damaged"]
    assert [(each.subject, each.path) for each in damaged] == [("LMP-0004", f"part-cache/{key}")]
    assert stored.read_bytes() == good
    _, after = _build(project, version)
    assert after.parts == []


def test_an_entry_changed_after_its_lookup_publishes_the_bytes_the_lookup_verified(
    mixed: tuple[World, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, version = mixed
    key = _rows(_warm(project, version))["LMP-0004"]["key"]
    stored = _cache(project) / key / "outputs" / "part.glb"
    good = stored.read_bytes()
    stage = build_job.stage_reused

    def changed_first(*args: Any) -> Any:
        if args[2].pn == "LMP-0004":  # after its lookup verified the entry
            stored.write_bytes(b"X" * len(good))
        return stage(*args)

    monkeypatch.setattr(build_job, "stage_reused", changed_first)
    try:
        done, kernel = _build(project, version)
    finally:
        stored.write_bytes(good)

    assert kernel.parts == []
    assert _files_of(done, "LMP-0004")["part.glb"] == good
    assert _credit(project, done) is None


def test_a_blocked_part_cache_misses_builds_every_part_and_warns_of_each_store(
    mixed: tuple[World, str],
) -> None:
    project, version = mixed
    with _evicted(project) as cache:
        cache.parent.mkdir(parents=True, exist_ok=True)  # a store no build has made yet
        cache.write_bytes(b"not a folder")
        done, kernel = _build(project, version)

    assert sorted(kernel.parts) == LAMP_PARTS
    damaged = sorted(each.subject or "" for each in done.findings if each.code == "cache.entry_damaged")
    failed = sorted(each.subject or "" for each in done.findings if each.code == "cache.store_failed")
    assert damaged == failed == LAMP_PARTS
    assert _credit(project, done) is None


def test_a_reused_build_is_credited_after_every_entry_is_evicted_and_with_no_provider(
    mixed: tuple[World, str],
) -> None:
    project, version = mixed
    done = _warm(project, version)
    with _evicted(project):
        assert _credit(project, done) is None
    assert {row["source"] for row in _receipt(done)["parts"]} == {"reused"}


@pytest.mark.parametrize(
    ("pn", "name"),
    [
        pytest.param("LMP-0004", "build.json", id="its build record removed"),
        pytest.param("LMP-0004", "part.glb", id="its GLB replaced"),
        pytest.param("LMP-0004", "features.json", id="its features replaced"),
        pytest.param("LMP-0004", "manufacture.step", id="its manufacturing STEP replaced"),
        pytest.param("LMP-0009", "build.json", id="a scene part's build record removed"),
        pytest.param("LMP-0004", "step/LMP-0004.step", id="its published STEP and its row removed"),
    ],
)
def test_a_file_a_reused_entry_gave_that_changes_withdraws_the_credit(
    mixed: tuple[World, str], pn: str, name: str
) -> None:
    project, version = mixed
    done = _warm(project, version)
    with _evicted(project):
        assert _credit(project, done) is None
        if name.startswith("step/"):
            (done.job.folder / name).unlink()
            _rewrite(done, lambda receipt: _unlisted(receipt, name))
        elif name == "build.json":
            (path,) = done.job.folder.glob(f"kernel/*/parts/{pn}/{name}")
            path.unlink()
        else:
            (path,) = done.job.folder.glob(f"kernel/*/parts/{pn}/{name}")
            path.write_bytes(b"X" * path.stat().st_size)

        assert _code(_credit(project, done)) == "build.evidence_missing"


def _unlisted(receipt: dict[str, Any], role: str) -> None:
    """The receipt without its output row at ``role``, which it listed."""
    kept = [output for output in receipt["outputs"] if output["role"] != role]
    assert len(kept) == len(receipt["outputs"]) - 1
    receipt["outputs"] = kept


def test_a_file_a_reused_entry_gave_that_changes_before_the_receipt_fails_its_part(
    mixed: tuple[World, str],
) -> None:
    project, version = mixed
    _warm(project, version)
    replaced: list[Path] = []

    def replace_features() -> bool:
        found = [
            *Path(project.folder).glob(".benchhand/tmp/job-*/kernel/cadquery/parts/LMP-0004/features.json")
        ]
        for path in found:
            if path not in replaced and not (path.parents[4] / "receipt.json").exists():
                path.write_bytes(b"X" * path.stat().st_size)
                replaced.append(path)
        return False

    done, kernel = _run(project, version, cancelled=replace_features)

    assert kernel.parts == []
    assert replaced
    assert done.failed
    assert _states(done)["LMP-0004"] == "failed"
    assert "build.output_changed" in _codes(done)
    assert not (done.job.folder / "receipt.json").exists()


def _rewrite(done: BuildDone, change: Callable[[dict[str, Any]], None]) -> None:
    path = done.job.folder / "receipt.json"
    receipt = json.loads(path.read_bytes())
    change(receipt)
    path.write_bytes(json.dumps(receipt).encode())


def _rekey(receipt: dict[str, Any], key: str) -> None:
    """The first row's key ``key``, with the entry of that key named by its row and by every output of its own."""
    row = receipt["parts"][0]
    old, row["key"], row["entry"] = row["entry"], key, f"part-cache/{key}"
    for output in receipt["outputs"]:
        if output["producer"] == old:
            output["producer"] = row["entry"]


def _rekeyed_row(receipt: dict[str, Any]) -> None:
    """A row whose key document names another model.py, with the key of that document."""
    document = receipt["parts"][0]["key_document"]
    document["files"]["parts/LMP-0001/model.py"] = "0" * 64
    _rekey(receipt, key_of(PartKeyDocument.model_validate(document)))


def _staged_model_edited(done: BuildDone) -> None:
    model = done.job.folder / "source/parts/LMP-0001/model.py"
    model.write_text(model.read_text() + "\nCHANGED = True\n")


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(
            lambda done: _rewrite(done, lambda receipt: _rekey(receipt, "0" * 64)),
            id="a key its document doesn't give",
        ),
        pytest.param(
            lambda done: _rewrite(done, _rekeyed_row), id="a key document the version's source doesn't give"
        ),
        pytest.param(_staged_model_edited, id="a staged model the key document doesn't hash"),
    ],
)
def test_a_part_row_the_version_doesnt_give_gets_no_credit(
    mixed: tuple[World, str], change: Callable[[BuildDone], None]
) -> None:
    project, version = mixed
    done = _warm(project, version)
    assert _receipt(done)["parts"][0]["source"] == "reused"
    assert _credit(project, done) is None
    change(done)

    assert _code(_credit(project, done)) == "build.reuse_unbound"


def _drop_reuse_fields(receipt: dict[str, Any]) -> None:
    for name in ("entry", "measurements_sha256"):
        receipt["parts"][0].pop(name)


def _unkey(receipt: dict[str, Any]) -> None:
    for name in ("key", "key_document", "entry", "measurements_sha256"):
        receipt["parts"][0].pop(name)


def _other_entry(receipt: dict[str, Any]) -> None:
    first, second = receipt["parts"][:2]
    first["entry"] = second["entry"]


def _other_producer(receipt: dict[str, Any]) -> None:
    first, second = receipt["parts"][:2]
    (output,) = [each for each in receipt["outputs"] if each["role"] == f"step/{first['pn']}.step"]
    output["producer"] = second["entry"]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda receipt: receipt["parts"].pop(0), id="its part row dropped"),
        pytest.param(_drop_reuse_fields, id="its reuse fields removed"),
        pytest.param(_unkey, id="its key and reuse fields removed"),
        pytest.param(lambda receipt: receipt["parts"].append(receipt["parts"][0]), id="its row duplicated"),
        pytest.param(_other_entry, id="another part's entry"),
        pytest.param(_other_producer, id="an output produced by another part's entry"),
    ],
)
def test_a_receipt_whose_part_rows_dont_match_its_build_gets_no_credit(
    mixed: tuple[World, str], change: Callable[[dict[str, Any]], None]
) -> None:
    project, version = mixed
    done = _warm(project, version)
    assert _credit(project, done) is None
    _rewrite(done, change)

    assert _code(_credit(project, done)) == "build.evidence_missing"


def test_a_job_directory_holding_another_versions_source_and_key_binds_nothing(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    first, _ = _build(project, _save(project, "0.1.0"))
    _edit(project.folder / "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.2")
    other, _ = _build(project, _save(project, "0.2.0"))
    assert _rows(first)["LMP-0004"]["key"] != _rows(other)["LMP-0004"]["key"]
    source = first.job.folder / "source"
    shutil.rmtree(source)
    shutil.copytree(other.job.folder / "source", source)
    theirs = _rows(other)["LMP-0004"]

    _rewrite(
        first,
        lambda receipt: receipt.update(
            parts=[theirs if row["pn"] == "LMP-0004" else row for row in receipt["parts"]]
        ),
    )

    assert _code(_credit(project, first)) == "build.reuse_unbound"


def test_a_source_folder_replaced_by_a_link_to_a_copy_binds_nothing(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    done, _ = _build(project, _save(project, "0.1.0"))
    source = done.job.folder / "source"
    shutil.copytree(source, done.job.folder / "copy")
    shutil.rmtree(source)
    os.symlink("copy", source)

    assert _code(_credit(project, done)) == "build.evidence_missing"


def _unkeyed(tmp_path: Path) -> tuple[World, BuildDone]:
    """A build of the lamp through a provider whose environment has no key, so no part has one."""
    project = _lamp(tmp_path)
    done, _ = _build(project, _save(project, "0.1.0"), Accessor(keys={}))
    assert {("key" in row, row["source"]) for row in _rows(done).values()} == {(False, "built")}
    return project, done


def _edit_part_toml(source: Path) -> None:
    _edit(source / "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.2")


def _edit_model_py(source: Path) -> None:
    model = source / "parts/LMP-0004/model.py"
    model.write_text(model.read_text() + "\nCHANGED = True\n")


def _add_file(source: Path) -> None:
    (source / "parts/LMP-0004/extra.py").write_text("EXTRA = True\n")


def test_a_build_whose_parts_have_no_key_is_credited_from_its_unedited_source(tmp_path: Path) -> None:
    project, done = _unkeyed(tmp_path)

    assert _credit(project, done) is None


@pytest.mark.parametrize("edit", [_edit_model_py, _edit_part_toml, _add_file])
def test_a_part_with_no_key_whose_staged_source_was_edited_gets_no_credit(
    tmp_path: Path, edit: Callable[[Path], None]
) -> None:
    """Bead bhn-vtrqj: the evidence reader binds every part row to the version's manifest, keyed or not, so an edit
    of the staged model, its record or a file beside it, left in place after the build, is the version's no more."""
    project, done = _unkeyed(tmp_path)

    edit(done.job.folder / "source")

    assert _code(_credit(project, done)) == "build.reuse_unbound"


def _read_inodes(monkeypatch: pytest.MonkeyPatch) -> set[int]:
    """The inode of each file the evidence reader or the key code hashes from now on, recorded as they are read."""
    read: set[int] = set()
    hash_into, file_digest = evidence._hash_into, hashlib.file_digest  # noqa: SLF001

    def noted_into(source: int, cap: int) -> tuple[str, int]:
        read.add(os.fstat(source).st_ino)
        return hash_into(source, cap)

    def noted_digest(stream: Any, algorithm: str) -> Any:
        read.add(os.fstat(stream.fileno()).st_ino)
        return file_digest(stream, algorithm)

    monkeypatch.setattr(evidence, "_hash_into", noted_into)
    monkeypatch.setattr(hashlib, "file_digest", noted_digest)
    return read


def test_a_part_with_no_key_whose_part_folder_holds_an_unlisted_file_is_refused_before_that_file_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1539 review r1, P2: the names the staged tree holds are compared to the manifest's before any file is
    hashed, so a large file the manifest doesn't list costs no read."""
    project, done = _unkeyed(tmp_path)
    extra = done.job.folder / "source" / "parts/LMP-0004/extra.bin"
    extra.write_bytes(b"x" * 4096)
    read = _read_inodes(monkeypatch)

    assert _code(_credit(project, done)) == "build.reuse_unbound"
    assert extra.stat().st_ino not in read


def test_a_part_with_no_key_whose_listed_file_is_over_the_read_bound_gets_no_credit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1539 review r1, P2: a staged file the manifest lists is read within a fixed bound, and one over it is
    not the manifest's, whatever its bytes."""
    project, done = _unkeyed(tmp_path)
    monkeypatch.setattr(evidence, "STAGED_MAX_BYTES", 8, raising=False)

    assert _code(_credit(project, done)) == "build.reuse_unbound"


def test_a_part_with_no_key_gets_no_credit_for_an_unlisted_read_file_over_the_read_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1547 review r1, P0: a version saved without ``materials.toml`` lists none, and the staged job's holding
    one the reader refuses to read is not absence, so it earns no credit."""
    project = _lamp(tmp_path)
    (project.folder / "materials.toml").unlink()
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        done, _ = _build(project, _save(project, "0.1.0"), Accessor(keys={}))
    source = done.job.folder / "source"
    assert not (source / "materials.toml").exists()
    largest = max(path.stat().st_size for path in source.rglob("*") if path.is_file())
    monkeypatch.setattr(evidence, "STAGED_MAX_BYTES", largest, raising=False)
    assert _credit(project, done) is None, (
        "every staged file is within the bound, so the build keeps its credit"
    )

    (source / "materials.toml").write_bytes(b"#" * (largest + 1))

    assert _code(_credit(project, done)) == "build.reuse_unbound"


def _edit_model(part: KernelPartRequest) -> None:
    model = Path(part.model)
    model.write_text(model.read_text() + "\nCHANGED = True\n")


def test_a_source_edit_while_the_kernel_builds_stores_nothing_under_the_key(tmp_path: Path) -> None:
    """PR-justified: the part cache is shared and outlives the job, so an entry that holds geometry its key doesn't
    name poisons every later build of that version (design-v8.7 §9 Store); nightly is too late. The kernel's verified
    read of the model finds the edit, so the part is never built from it (bead bhn-zr467): it fails, nothing is
    stored or published for it, and the build has no receipt."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    first, _ = _run(project, version, parts=["LMP-0004"], before=_edit_model)
    assert [(row["state"], row["error"]["code"]) for row in first.rows] == [
        ("failed", "build.source_changed")
    ]
    assert not (first.job.folder / "receipt.json").exists()
    assert not (first.job.folder / "step/LMP-0004.step").exists()

    done, kernel = _build(project, version, parts=["LMP-0004"])

    assert kernel.parts == ["LMP-0004"], "nothing was stored under the key, so the part is built again"
    (sent,) = kernel.asked[0][2]
    assert sent == "LMP-0004"
    original = (done.job.folder / "source/parts/LMP-0004/model.py").read_text()
    assert "CHANGED" not in original


def _other_step(pn: str, record: dict[str, Any]) -> None:
    if pn == "LMP-0004":
        record["outputs"][0]["sha256"] = "0" * 64


SWITCHED = "LMP-0004"


def _switch_model(job: job_module.Job) -> None:
    """Select ``alternate.py`` in the staged ``part.toml`` of :data:`SWITCHED`, atomically, as an editor saves it."""
    staged = job.source / "parts" / SWITCHED / "part.toml"
    text = staged.read_text()
    assert 'model = "model.py"' in text
    written = staged.with_name("part.toml.new")
    written.write_text(text.replace('model = "model.py"', 'model = "alternate.py"', 1))
    os.replace(written, staged)


def test_a_model_switched_in_the_staged_record_after_dispatch_is_pinned_is_never_keyed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR-justified: the part cache is shared and outlives the job, so an entry keyed by one script that holds
    another's geometry credits the wrong STEP in every later build of a version that selects it (design-v8.7 §9
    Store); nightly is too late."""
    project = _lamp(tmp_path)
    folder = project.folder / "parts" / SWITCHED
    (folder / "alternate.py").write_text((folder / "model.py").read_text() + "\nALTERNATE = True\n")
    config = project.folder / "benchhand.toml"
    config.write_text(f'{config.read_text()}\n[source]\nextra = ["parts/*/alternate.py"]\n')
    first_version = _save(project, "0.1.0")
    staged = build_job._stage_folder

    def switched(job: job_module.Job, name: KernelName, pns: list[str]) -> object:
        if SWITCHED in pns:
            _switch_model(job)
        return staged(job, name, pns)

    monkeypatch.setattr(build_job, "_stage_folder", switched)
    first, kernel = _run(project, first_version, parts=[SWITCHED])
    monkeypatch.undo()
    ((sent,),) = [stage.parts for stage in kernel.sent]
    assert Path(sent.model).name == "model.py"
    _edit(folder / "part.toml", 'model = "model.py"', 'model = "alternate.py"')
    version = _save(project, "0.2.0")

    done, _ = _build(project, version)
    with _evicted(project):
        cold, _ = _build(project, version)

    assert _credit(project, done) is None
    assert _step(done, SWITCHED) == _step(cold, SWITCHED)
    assert _states(done)[SWITCHED] == "built"
    unkeyed = [each.subject for each in first.findings if each.code == "kernel.reuse_unkeyed"]
    assert (unkeyed, "key" in _rows(first)[SWITCHED]) == ([SWITCHED], False)


def _readback_one(pn: str, record: dict[str, Any]) -> None:
    if pn == "LMP-0004":
        record["readback"]["valid"] = 1


@pytest.mark.parametrize(
    "tamper",
    [
        pytest.param(_other_step, id="a record of another STEP"),
        pytest.param(_readback_one, id="a read-back valid of 1"),
    ],
)
def test_a_build_record_that_doesnt_hold_for_its_files_is_never_stored(
    tmp_path: Path, tamper: Callable[[str, dict[str, Any]], None]
) -> None:
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    first, _ = _build(project, version, tamper=tamper)
    assert not (_cache(project) / _rows(first)["LMP-0004"]["key"]).exists()

    _, kernel = _build(project, version)

    assert kernel.parts == ["LMP-0004"]


def _resolved(cadquery: str) -> tuple[ResolvedDistribution, ...]:
    locked = parse_resolved_set(
        CADQUERY_LOCK.read_text(encoding="utf-8"), default_index="https://pypi.org/simple"
    )
    return tuple(
        dataclasses.replace(each, version=cadquery) if each.name == "cadquery" else each for each in locked
    )


def test_a_hit_whose_inline_header_the_environment_doesnt_satisfy_is_refused(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    model = project.folder / "parts/LMP-0004/model.py"
    header = '# /// script\n# requires-python = ">=3.12,<3.13"\n# dependencies = ["cadquery==2.4.0"]\n# ///\n'
    model.write_text(header + model.read_text())
    version = _save(project, "0.1.0")
    warm, _ = _build(project, version, Accessor(resolved=_resolved("2.4.0")))
    assert (_cache(project) / _rows(warm)["LMP-0004"]["key"]).is_dir()

    done, kernel = _run(project, version, Accessor(resolved=_resolved("2.8.0")))

    assert "LMP-0004" not in kernel.parts
    assert _states(done)["LMP-0004"] == "failed"
    assert "kernel.header_incompatible" in _codes(done)
    assert done.failed
    assert not (done.job.folder / "receipt.json").exists()


def test_a_receipt_past_the_bound_its_reader_reads_is_never_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    first, _ = _build(project, version)
    receipt = len((first.job.folder / "receipt.json").read_bytes())
    checks = len((first.job.folder / "checks.json").read_bytes())
    assert checks < receipt
    bound = (checks + receipt) // 2
    monkeypatch.setattr(job_module, "RECEIPT_MAX_BYTES", bound, raising=False)
    monkeypatch.setattr(evidence, "DOCUMENT_MAX_BYTES", bound)

    done, _ = _run(project, version)

    assert done.failed
    assert "build.receipt_too_large" in _codes(done)
    assert not (done.job.folder / "receipt.json").exists()


def test_one_binding_pass_hashes_a_shared_lib_file_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _lamp(tmp_path)
    helper = project.folder / "lib" / "shade.py"
    helper.parent.mkdir()
    helper.write_text("WALL = 2.4\n")
    done, _ = _build(project, _save(project, "0.1.0"))
    hashed: list[Path] = []
    digest = part_key.file_sha256

    def counted(path: Any) -> str:
        hashed.append(Path(path))
        return digest(path)

    monkeypatch.setattr(part_key, "file_sha256", counted)

    assert _credit(project, done) is None
    assert [path.name for path in hashed].count("shade.py") == 1


def test_only_the_verified_parts_of_a_build_that_fails_one_are_stored(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    failed, _ = _run(project, version, failing={"LMP-0001"})
    assert _states(failed)["LMP-0001"] == "failed"

    done, kernel = _build(project, version)

    assert kernel.parts == ["LMP-0001"]
    assert _states(done) == {pn: "built" if pn == "LMP-0001" else "reused" for pn in LAMP_PARTS}


def test_a_stage_whose_reply_lacks_a_part_output_stores_none_of_its_parts(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    failed, _ = _run(project, version, omit={"LMP-0004": "glb"})
    assert failed.failed

    _, kernel = _build(project, version)

    assert sorted(kernel.parts) == LAMP_PARTS


def test_the_verified_parts_of_a_build_whose_assembly_fails_are_stored(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    failed, _ = _run(project, version, assembly="fail")
    assert failed.failed and set(_states(failed).values()) == {"built"}

    done, kernel = _build(project, version)

    assert kernel.parts == []
    assert set(_states(done).values()) == {"reused"}


TWO = ["LMP-0001", "LMP-0004"]
CAP_WALLS = ["3.0", "3.1", "3.2", "3.3", "3.4", "3.5", "3.6", "3.7"]


def _entries(project: World) -> dict[str, list[dict[str, Any]]]:
    """Each ``entry.json`` of the part cache, by its part number."""
    found: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(_cache(project).glob("*/entry.json")):
        entry = json.loads(path.read_bytes())
        found.setdefault(entry["pn"], []).append(entry)
    return found


def _part_cache(project: World) -> PartCache:
    found = find_store(project.folder)
    assert isinstance(found, Store)
    return PartCache.of(found, project.open().project_id)


def _files(folder: Path) -> dict[Path, bytes]:
    return {path.relative_to(folder): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def test_seven_saves_that_each_change_lmp_0004_keep_its_five_newest_entries_and_lmp_0001s_one(
    tmp_path: Path,
) -> None:
    project = _lamp(tmp_path)
    keys: list[str] = []
    for n in range(7):
        _edit(
            project.folder / "parts/LMP-0004/part.toml",
            f"cap_wall = {CAP_WALLS[n]}",
            f"cap_wall = {CAP_WALLS[n + 1]}",
        )
        done, kernel = _build(project, _save(project, f"0.{n + 1}.0"), parts=TWO)
        assert kernel.parts == (TWO if n == 0 else ["LMP-0004"])
        keys.append(_rows(done)["LMP-0004"]["key"])

    entries = _entries(project)

    assert len(set(keys)) == 7
    assert sorted(entry["key"] for entry in entries["LMP-0004"]) == sorted(keys[2:])
    assert len(entries["LMP-0001"]) == 1
    assert set(entries) == {"LMP-0001", "LMP-0004"}
    assert evict(_part_cache(project)) == Evicted()


def test_wb29_entries_a_linked_worktree_stored_outlive_its_removal_and_serve_the_main_worktree(
    tmp_path: Path,
) -> None:
    project = _lamp(tmp_path)
    linked = tmp_path / "a"
    project.git("worktree", "add", "-q", "-b", "side", str(linked))
    side = World(linked, linked, project.library)
    assert isinstance(open_project(linked, adopt_repository=True), Opened)
    _build(side, _save(side, "0.1.0"))
    cache = _cache(project)
    before = _files(cache)
    assert sorted(entry["pn"] for rows in _entries(project).values() for entry in rows) == LAMP_PARTS

    project.git("worktree", "remove", str(linked))
    project.git("worktree", "prune")
    project.git("gc", "--quiet", "--prune=now")

    assert not linked.exists()
    assert _files(cache) == before
    _edit(project.folder / "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.2")
    done, kernel = _build(project, _save(project, "0.2.0"))
    assert kernel.parts == ["LMP-0004"]
    assert _states(done) == {pn: "built" if pn == "LMP-0004" else "reused" for pn in LAMP_PARTS}


def test_wb30_an_entry_evicted_while_a_build_checks_it_is_built_again_and_the_build_finishes(
    tmp_path: Path,
) -> None:
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    first, _ = _build(project, version, parts=["LMP-0001"])
    kept = _files(first.job.folder)
    cache = _part_cache(project)
    seen: list[Evicted] = []

    def during(point: str) -> None:
        if point == "cache.reading(LMP-0001)":
            seen.append(evict(cache, keep=0))

    with fault_hook(during):
        done, kernel = _build(project, version, parts=["LMP-0001"])

    assert [each.count for each in seen] == [1]
    assert kernel.parts == ["LMP-0001"]
    assert _states(done) == {"LMP-0001": "built"}
    assert [each.subject for each in done.findings if each.code == "cache.entry_damaged"] == ["LMP-0001"]
    assert [entry["made_by"]["job"] for entry in _entries(project)["LMP-0001"]] == [done.job_id]
    assert _files(first.job.folder) == kept


def _contender(folder: Path) -> KernelResult:
    """The results of the entry in ``folder`` with other measurements, as another build of its key gives them."""
    entry = PartCacheEntry.model_validate_json((folder / "entry.json").read_bytes(), strict=True)
    outputs = [
        CachedOutput(row.role, Path(row.path).name, (folder / row.path).read_bytes()) for row in entry.outputs
    ]
    commit = entry.made_by.version_commit
    return KernelResult(entry.key_document, outputs, b'{"other": true}', True, True, commit, new_ulid())


def test_an_entry_marked_not_reusable_while_a_build_verifies_it_is_built_again(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    first, _ = _build(project, version, parts=["LMP-0001"])
    folder = _cache(project) / _rows(first)["LMP-0001"]["key"]
    cache = _part_cache(project)
    seen: list[str] = []

    def during(point: str) -> None:
        if point == "cache.verifying(LMP-0001)":  # entry.json read reusable, its files not yet hashed
            seen.append(store(cache, _contender(folder)).outcome)

    with fault_hook(during):
        done, kernel = _build(project, version, parts=["LMP-0001"])

    assert seen == ["conflict"]
    assert kernel.parts == ["LMP-0001"]
    assert _states(done) == {"LMP-0001": "built"}
    assert _rows(done)["LMP-0001"]["source"] == "built"


@dataclass
class _Locks(Accessor):
    """An :class:`Accessor` that serves the host's lock check (``LockCheck``): the lock of each provider in ``stale``
    reads changed, and every ask is kept in ``asked``."""

    stale: set[str] = field(default_factory=set)
    asked: list[tuple[str, ...]] = field(default_factory=list)

    def check_locks(self, names: Any) -> Any:
        self.asked.append(tuple(names))
        hit = next((name for name in names if name in self.stale), None)
        return None if hit is None else host_failure(PROVIDER_ENVIRONMENT_FAILED, f"{hit}'s lock changed")


def _assert_not_reused_unkeyed(done: BuildDone, provider: str) -> None:
    """``LMP-0001`` fails with ``build.source_changed``, the build has no receipt, and it names ``provider``'s key as
    the reason nothing of it is reused."""
    (row,) = (each for each in done.rows if each["pn"] == "LMP-0001")
    assert (row["state"], row["error"]["code"]) == ("failed", "build.source_changed"), row
    assert not (done.job.folder / "receipt.json").exists()
    named = {each.subject for each in (*done.errors, *done.findings) if each.code == "kernel.reuse_unkeyed"}
    assert provider in named, done.findings


def test_a_lock_changed_while_a_build_verifies_an_entry_credits_no_reused_part(tmp_path: Path) -> None:
    """Bead bhn-ret52: the kernel's lock is read before the lookup, then changes once the entry's ``entry.json`` read
    reusable and before its files are hashed (``cache.verifying``). The hit is credited only once the locks its key
    names are read again, so the part isn't reused. The gate is the fault point, so no timing decides it."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    _build(project, version, parts=["LMP-0001"])
    keys = _Locks()
    changed: list[str] = []

    def during(point: str) -> None:
        if point == "cache.verifying(LMP-0001)":
            assert keys.asked, "the lock was read before the lookup"
            keys.stale.add("kernel-cadquery")
            changed.append(point)

    with fault_hook(during):
        done, _ = _run(project, version, keys, parts=["LMP-0001"])

    assert changed == ["cache.verifying(LMP-0001)"], changed
    _assert_not_reused_unkeyed(done, "kernel-cadquery")


def test_a_lock_changed_as_a_verified_hit_is_placed_credits_no_reused_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-ret52: the kernel's lock changes once the hit verified and was placed, as its files are staged, before
    ``reused`` is recorded. The locks are read again before the hit is credited, so the part isn't reused and nothing
    it staged is published. The gate is the staging call, so no timing decides it."""
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")
    _build(project, version, parts=["LMP-0001"])
    keys = _Locks()
    real = build_job.stage_reused
    changed: list[str] = []

    def stage_then_change(job: Any, out_dir: Path, placed: Any) -> Any:
        staged = real(job, out_dir, placed)
        keys.stale.add("kernel-cadquery")
        changed.append(placed.pn)
        return staged

    monkeypatch.setattr(build_job, "stage_reused", stage_then_change)
    done, _ = _run(project, version, keys, parts=["LMP-0001"])

    assert changed == ["LMP-0001"], changed
    _assert_not_reused_unkeyed(done, "kernel-cadquery")
    assert not [each for each in (done.job.folder / "step").glob("LMP-0001*")], "nothing staged is published"


def _other_volume(pn: str, record: dict[str, Any]) -> None:
    record["metrics"]["volume_mm3"] = 1300.0


@pytest.mark.parametrize("other", [False, True], ids=["equal results", "other measurements"])
def test_wb31_two_jobs_that_miss_one_key_keep_the_first_entry_and_flag_other_results(
    tmp_path: Path, other: bool
) -> None:
    project = _lamp(tmp_path)
    first = _save(project, "0.1.0")
    _edit(project.folder / "flow.toml", "tolerance_pct = 10", "tolerance_pct = 15")  # outside LMP-0004's key
    second = _save(project, "0.2.0")
    jobs: list[BuildDone] = []

    def during(point: str) -> None:
        if point == "dispatched(LMP-0004)" and not started:
            started.append(point)
            jobs.append(_build(project, first, parts=["LMP-0004"])[0])  # job A runs to its end

    started: list[str] = []
    with fault_hook(during):
        b, _ = _build(project, second, parts=["LMP-0004"], tamper=_other_volume if other else None)

    (a,) = jobs
    (entry,) = _entries(project)["LMP-0004"]
    row = _rows(b)["LMP-0004"]
    assert entry["key"] == row["key"] == _rows(a)["LMP-0004"]["key"]
    assert entry["made_by"]["job"] == a.job_id
    assert row["source"] == "built"
    assert entry["measurements_sha256"] == _rows(a)["LMP-0004"]["measurements_sha256"]
    conflicts = [each.subject for each in b.findings if each.code == "cache.store_conflict"]
    assert (entry["reusable"], conflicts) == ((False, ["LMP-0004"]) if other else (True, []))
    assert (row["measurements_sha256"] != entry["measurements_sha256"]) is other
    _, kernel = _build(project, second, parts=["LMP-0004"])
    assert kernel.parts == (["LMP-0004"] if other else [])


def test_wb32_a_staged_font_overwritten_before_dispatch_fails_the_part_and_stores_nothing(
    tmp_path: Path,
) -> None:
    project = _lamp(tmp_path)
    version = _save(project, "0.1.0")

    def during(point: str) -> None:
        if point == "staged(LMP-0001)":
            (copy,) = project.folder.glob(f".benchhand/tmp/job-*/source/{FONT}")
            copy.write_bytes(b"other bytes than the font's\n")

    with fault_hook(during):
        done, kernel = _run(project, version, parts=["LMP-0001"])

    assert kernel.parts == ["LMP-0001"]
    assert _states(done) == {"LMP-0001": "failed"}
    assert [each.code for each in done.errors] == ["kernel.font_unusable"]
    assert _entries(project) == {}


def _mounted(tmp_path: Path) -> tuple[World, str]:
    """The lamp with ``j-007`` mounting the bushing into the base at its seat, and ``mount`` in its build list."""
    project = _lamp(tmp_path)
    seat = 'child = "base-bushing"\n'
    _edit(project.folder / "assembly.toml", seat, seat + "mount = { point = [3.935, 0.0, 21.5] }\n")
    _edit(project.folder / "flow.toml", '  "joint_sweep",\n', '  "joint_sweep",\n  "mount",\n')
    return project, _save(project, "0.1.0")


@pytest.mark.parametrize(
    ("warm", "role"),
    [
        pytest.param(True, "kernel/*/parts/LMP-0001/part.step", id="the parent's reused STEP"),
        pytest.param(False, "step/LMP-0001.step", id="the parent's fresh STEP"),
        pytest.param(False, "assemble/models/assembly/scene.step", id="a scene file"),
    ],
)
def test_a_file_the_mount_was_measured_from_lost_before_the_measurement_withdraws_the_mount_on_every_surface(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, warm: bool, role: str
) -> None:
    """PR #1903 review r1 (P2): the mount passed over LMP-0001's STEP and the scene, then one of them is removed just
    before the build's measurement. The build has no receipt, and ``j-007`` reads unknown with
    ``build.output_changed`` in ``checks.json``, the build's checks and the report. The old code failed the part or
    the assembly there but published the mount's pass verbatim, and the report it had rendered before."""
    project, version = _mounted(tmp_path)
    if warm:
        _build(project, version)
    measure = build_job._measured  # noqa: SLF001

    def lost(job: Any, plan: Any) -> Any:
        (found,) = job.folder.glob(role)
        found.unlink()
        return measure(job, plan)

    monkeypatch.setattr(build_job, "_measured", lost)

    done, kernel = _run(project, version)

    assert (kernel.parts == []) is warm
    assert done.failed
    assert not (done.job.folder / "receipt.json").exists()
    assert late_lost(done, "mount") == [
        (surface, "j-007", "unknown", "build.output_changed")
        for surface in ("checks", "checks.json", "report")
    ]
