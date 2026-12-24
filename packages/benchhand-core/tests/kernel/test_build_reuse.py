# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build job reuses each part whose part-cache entry verifies, stores each part it built, and binds each reused
part to its version in the receipt (design-v8.7 §9 Part cache, §14 M3.9; bead bhn-ni4ib.10).

A saved ``lamp-fdm`` is built by the real ``build_version`` through its job directory, with the real part cache in
the repository's common dir. The kernel is an in-process stand-in for the ``kernel/build`` hook whose STEP bytes
are a digest of everything the part's build reads, its request without paths, its bound inputs' sha256, its
``model.py`` and ``lib/``, so a part built from other inputs gets other bytes and a reused part keeps the bytes of
the build that stored it. Spec 010's preflight accessor is faked with one environment key per provider."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Mapping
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
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from benchhand_core.kernel.build_evidence import build_evidence
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.kernel.part_key import part_key
from benchhand_core.project.load import load_part
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import PinnedDistribution, Preflight
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.diagnostics import PROVIDER_ENVIRONMENT_FAILED, host_failure
from benchhand_core.providers.environments.key import EnvironmentKey
from project.save_support import World, saved, world

from kernel.test_build_job import FakeKernel, artifact

RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
LAMP_PARTS = ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
CADQUERY, BUILD123D = "c" * 64, "b" * 64
KEYS = {"kernel-cadquery": CADQUERY, "kernel-build123d": BUILD123D}
FONT = "assets/fonts/base-engraving.ttf"
ROLES = {"step": "step", "glb": "glb", "record": "part-build", "features": "features"}


@dataclass
class Accessor:
    """Spec 010's preflight accessor, faked: the environment key of each provider ``keys`` names, over a pinned
    kernel wheel, so it covers the provider's code; a provider it doesn't name is refused."""

    keys: Mapping[str, str] = field(default_factory=lambda: dict(KEYS))

    def preflight(self, name: str) -> Preflight:
        key = self.keys.get(name)
        if key is None:
            raise host_failure(PROVIDER_ENVIRONMENT_FAILED, f"{name} has no environment key")
        wheel = PinnedDistribution("benchhand-kernel", "0.3.0", ("1" * 64,))
        return Preflight(name, EnvironmentKey(key), (wheel,))


def _read(part: KernelPartRequest) -> bytes:
    """Everything the part's build reads, as bytes: its request without paths, the sha256 of each bound input, and
    its ``model.py`` and every ``lib/`` file of the staged source."""
    model = Path(part.model)
    source = model.parents[2]
    request = part.model_dump(mode="json", by_alias=True, exclude={"model", "outputs", "inputs"})
    bound = {name: ref.sha256 for name, ref in (part.inputs or {}).items()}
    lib = {
        path.relative_to(source).as_posix(): path.read_bytes().hex()
        for path in sorted((source / "lib").rglob("*"))
        if path.is_file()
    }
    read = {"request": request, "inputs": bound, "model": model.read_bytes().hex(), "lib": lib}
    return json.dumps(read, sort_keys=True).encode()


def step_of(part: KernelPartRequest) -> bytes:
    return b"ISO-10303-21; " + hashlib.sha256(_read(part)).hexdigest().encode() + b"\n"


def _record(part: KernelPartRequest, kernel: KernelName, step: bytes, glb: bytes) -> bytes:
    """The part's build record, a valid ``record/part-build`` read back valid with its declared solids."""
    record = {
        "pn": part.pn,
        "kernel": {"name": kernel.value, "version": "2.5.2"},
        "outputs": [
            {"path": f"parts/{part.pn}/part.step", "sha256": hashlib.sha256(step).hexdigest()},
            {"path": f"parts/{part.pn}/part.glb", "sha256": hashlib.sha256(glb).hexdigest()},
        ],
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
    return json.dumps(record).encode()


@dataclass
class Kernel(FakeKernel):
    """:class:`FakeKernel` whose STEP is :func:`step_of` the part and whose build record is a real one."""

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        self.asked.append((kernel, out_dir, [each.pn for each in stage.parts]))
        rows: list[dict[str, Any]] = []
        artifacts: list[VerifiedArtifact] = []
        for part in stage.parts:
            outputs = part.outputs.model_dump(by_alias=True, exclude_none=True)
            step = step_of(part)
            glb = b"glTF " + step
            files = {"step": step, "glb": glb, "features": b"{}", "record": _record(part, kernel, step, glb)}
            for key, role in ROLES.items():
                artifacts.append(artifact(out_dir, outputs[key], role, files[key]))
            record = Path(outputs["record"]).relative_to(out_dir).as_posix()
            rows.append({"pn": part.pn, "status": "pass", "warnings": [], "record": record})
        output = KernelBuildPartsOutput.model_validate(
            {"stage": "parts", "kernel": {"name": kernel.value, "version": "0.13.0"}, "parts": rows}
        )
        return KernelParts(f"kernel-{kernel.value}", output, tuple(artifacts))

    @property
    def parts(self) -> list[str]:
        """Every part the kernel was asked to build, in order."""
        return [pn for _, _, pns in self.asked for pn in pns]


def _lamp(tmp_path: Path) -> World:
    return world(tmp_path, lamp=True)


def _build(project: World, version: str, accessor: Accessor | None = None) -> tuple[BuildDone, Kernel]:
    kernel = Kernel()
    done = build_version(project.open(), kernel, BuildCall(version, new_ulid()), accessor or Accessor())
    assert isinstance(done, BuildDone), done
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
    (found,) = [
        row["sha256"]
        for row in _receipt(done)["outputs"]
        if row["subject"] == pn and row["role"].endswith(".step") and "product" not in row["role"]
    ]
    return found


def _cache(project: World) -> Path:
    store = find_store(project.folder)
    assert isinstance(store, Store)
    return project_store_dir(store, project.open().project_id) / "part-cache"


def _credit(project: World, done: BuildDone) -> object:
    return build_evidence(project.folder, done.job_id, {"payload": done.payload()})


def test_a_changed_part_alone_is_dispatched_and_every_other_made_part_is_reused(tmp_path: Path) -> None:
    """PR-justified: design-v8.7 §9 Part cache, reuse never credits a part from other inputs; it is the one test of
    a reused part keeping its stored bytes while a changed one is built, and a wrong hit is false credit."""
    project = _lamp(tmp_path)
    first, _ = _build(project, _save(project, "0.1.0"))
    _edit(project.folder / "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.2")

    done, kernel = _build(project, _save(project, "0.2.0"))

    assert kernel.parts == ["LMP-0004"]
    assert _states(done) == {pn: "built" if pn == "LMP-0004" else "reused" for pn in LAMP_PARTS}
    rows, before = _rows(done), _digests(first)
    for pn in LAMP_PARTS:
        row = rows[pn]
        document = PartKeyDocument.model_validate(row["key_document"])
        assert row["key"] == part_key(document)
        if pn == "LMP-0004":
            assert (row["source"], "entry" in row) == ("built", False)
            assert _step(done, pn) != _step(first, pn)
        else:
            assert (row["source"], row["entry"]) == ("reused", f"part-cache/{row['key']}")
            assert _step(done, pn) == _step(first, pn)
    made = {row["role"]: row for row in _receipt(done)["outputs"]}
    assert made["step/LMP-0001.step"]["producer"] == f"part-cache/{rows['LMP-0001']['key']}"
    assert made["step/LMP-0004.step"]["producer"] == "kernel-cadquery"
    assert made["step/LMP-0001.step"]["sha256"] == before["step/LMP-0001.step"]
    receipt = _receipt(done)
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    assert [(each["check"], each["subject"]) for each in checks] == [
        (pair["check"], pair["subject"]) for pair in receipt["expected"]
    ]
    assert done.assembly == "built"


def test_a_flow_change_alone_reuses_every_part_and_runs_every_check_again(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    first, _ = _build(project, _save(project, "0.1.0"))
    _edit(project.folder / "flow.toml", "tolerance_pct = 10", "tolerance_pct = 15")

    done, kernel = _build(project, _save(project, "0.2.0"))

    assert kernel.parts == []
    assert set(_states(done).values()) == {"reused"}
    assert {pn: _step(done, pn) for pn in LAMP_PARTS} == {pn: _step(first, pn) for pn in LAMP_PARTS}
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    assert [(each["check"], each["subject"]) for each in checks] == [
        (pair["check"], pair["subject"]) for pair in _receipt(done)["expected"]
    ]
    assert done.assembly == "built"


def test_a_reused_output_misses_after_a_consumed_input_changes(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    first, _ = _build(project, _save(project, "0.1.0"))
    font = project.folder / FONT
    font.write_bytes(font.read_bytes() + b"\0\0\0\0")

    done, kernel = _build(project, _save(project, "0.2.0"))

    assert kernel.parts == ["LMP-0001"]
    assert _rows(done)["LMP-0001"]["key"] != _rows(first)["LMP-0001"]["key"]
    assert _step(done, "LMP-0001") != _step(first, "LMP-0001")
    assert _receipt(done)["recipe"]["inputs"]["font"] == hashlib.sha256(font.read_bytes()).hexdigest()
    assert _states(done)["LMP-0004"] == "reused"


def test_a_reused_output_misses_after_a_lib_helper_it_imports_changes(tmp_path: Path) -> None:
    project = _lamp(tmp_path)
    helper = project.folder / "lib" / "shade.py"
    helper.parent.mkdir()
    helper.write_text("WALL = 2.4\n")
    first, _ = _build(project, _save(project, "0.1.0"))
    helper.write_text("WALL = 2.6\n")

    done, kernel = _build(project, _save(project, "0.2.0"))

    assert "LMP-0004" in kernel.parts
    assert _states(done)["LMP-0004"] == "built"
    assert _step(done, "LMP-0004") != _step(first, "LMP-0004")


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
    """The lamp with LMP-0003 built on build123d, a project of two kernels."""
    project = _lamp(tmp_path)
    toml = project.folder / "parts/LMP-0003/part.toml"
    _edit(toml, 'model = "model.py"', 'model = "model.py"\nkernel = "build123d"')
    return project


@pytest.fixture(scope="module")
def mixed(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, BuildDone]:
    """The two-kernel lamp saved as 0.1.0 and built once, so the part cache holds every part's entry."""
    project = _mixed(tmp_path_factory.mktemp("mixed"))
    version = _save(project, "0.1.0")
    first, _ = _build(project, version)
    return project, version, first


def test_a_new_environment_key_misses_every_part_of_that_kernel_alone(
    mixed: tuple[World, str, BuildDone],
) -> None:
    project, version, first = mixed
    again, unchanged = _build(project, version)
    assert unchanged.parts == []

    rekeyed, kernel = _build(project, version, Accessor({**KEYS, "kernel-build123d": "e" * 64}))

    assert kernel.parts == ["LMP-0003"]
    assert [row["key_document"]["runtime_key"] for row in _receipt(rekeyed)["parts"]] == [
        "e" * 64 if pn == "LMP-0003" else CADQUERY for pn in LAMP_PARTS
    ]
    assert [_credit(project, each) for each in (first, again, rekeyed)] == [None, None, None]


def test_an_accessor_that_refuses_reuses_nothing_and_reports_each_provider_once(
    mixed: tuple[World, str, BuildDone],
) -> None:
    project, version, _ = mixed

    done, kernel = _build(project, version, Accessor({}))

    assert sorted(kernel.parts) == LAMP_PARTS
    unkeyed = [each.subject for each in done.findings if each.code == "kernel.reuse_unkeyed"]
    assert unkeyed == ["kernel-build123d", "kernel-cadquery"]
    assert [("key" in row, row["source"]) for row in _receipt(done)["parts"]] == [(False, "built")] * 6


def test_a_damaged_entry_is_built_again_and_replaced(mixed: tuple[World, str, BuildDone]) -> None:
    project, version, _ = mixed
    built, _ = _build(project, version)  # stores every entry another test of the module evicted
    key = _rows(built)["LMP-0004"]["key"]
    stored = _cache(project) / key / "outputs" / "part.step"
    good = stored.read_bytes()
    stored.write_bytes(b"X" * len(good))

    done, kernel = _build(project, version)

    assert kernel.parts == ["LMP-0004"]
    damaged = [each for each in done.findings if each.code == "cache.entry_damaged"]
    assert [(each.subject, each.path) for each in damaged] == [("LMP-0004", f"part-cache/{key}")]
    assert stored.read_bytes() == good
    _, after = _build(project, version)
    assert after.parts == []


def test_a_reused_build_is_credited_after_every_entry_is_evicted_and_with_no_provider(
    mixed: tuple[World, str, BuildDone],
) -> None:
    project, version, _ = mixed
    done, kernel = _build(project, version)
    assert kernel.parts == []
    shutil.rmtree(_cache(project))

    assert _credit(project, done) is None
    assert {row["source"] for row in _receipt(done)["parts"]} == {"reused"}


def _rewrite(done: BuildDone, change: Any) -> None:
    path = done.job.folder / "receipt.json"
    receipt = json.loads(path.read_bytes())
    change(receipt["parts"][0])
    path.write_bytes(json.dumps(receipt).encode())


def _rekeyed_row(row: dict[str, Any]) -> None:
    """A row whose key document names another model.py, with the key of that document."""
    row["key_document"]["files"]["parts/LMP-0001/model.py"] = "0" * 64
    row["key"] = part_key(PartKeyDocument.model_validate(row["key_document"]))


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(lambda row: row.update(key="0" * 64), id="a key its document doesn't give"),
        pytest.param(_rekeyed_row, id="a key document the version's source doesn't give"),
    ],
)
def test_a_part_row_the_version_doesnt_give_gets_no_credit(
    mixed: tuple[World, str, BuildDone], change: Any
) -> None:
    project, version, _ = mixed
    done, _ = _build(project, version)
    assert _credit(project, done) is None
    _rewrite(done, change)

    found = _credit(project, done)

    assert getattr(found, "code", None) == "build.reuse_unbound"
