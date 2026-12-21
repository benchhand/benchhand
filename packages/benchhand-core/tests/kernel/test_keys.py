# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part and assembly reuse keys (spec 016, FR-020, FR-058, FR-059; research R4, R17; bead bhn-12iil).

Ported from the prototype's ``test_store.py``: the key changes with every build input and never with output paths,
and a stored record stands in only for a successful build with the files it needs. The reuse-rule cases of the plan
run against a fake of spec 010's preflight accessor, which computes each key with spec 010's own
``environment_key``. ``test_the_stub_gives_no_key_and_nothing_is_reused`` runs against ``STUB(bhn-cy83)``; T025
deletes it when it swaps the accessor in.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.provider.protocol_schema import ExportTree, KernelPartRequest, PartGeometry
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord
from benchhand_core.kernel import keys
from benchhand_core.kernel.keys import (
    NO_ENVIRONMENT_KEYS,
    ResolvedEnvironment,
    Runtime,
    assembly_key,
    decide_reuse,
    matches,
    part_files,
    part_key,
    reuse_unkeyed,
    runtime,
    stands_in,
)
from benchhand_core.providers.environments.key import (
    EnvironmentKey,
    IndexSource,
    ResolvedDistribution,
    environment_key,
)
from benchhand_core.storage.hashing import snapshot

PROVIDER = "kernel-build123d"
CODE = "benchhand-kernel"
PYPI = IndexSource("https://pypi.org/simple")
KERNEL_WHEEL = "1" * 64
BUILD123D = ResolvedDistribution("build123d", "0.13.0", ("2" * 64,), PYPI)
OCP = ResolvedDistribution("cadquery-ocp-novtk", "8.0.1.1.0", ("3" * 64,), PYPI)
REQUEST: dict[str, Any] = {
    "pn": "LMP-0003",
    "name": "LMP-0003 Arm",
    "model": "/work/lamp/design/parts/LMP-0003/model.py",
    "modelFrame": "assembly_zero",
    "kernel": "build123d",
    "outputs": {
        "step": "/work/lamp/out/parts/LMP-0003/part.step",
        "glb": "/work/lamp/out/parts/LMP-0003/part.glb",
        "record": "/work/lamp/out/parts/LMP-0003/build.json",
    },
    "manufacture": {"state": "flat", "tolerance": {"rel": 0.001}},
    "expectedSolids": 1,
}
FILES = {"model.py": "a" * 64}
PLAN_INPUTS = {
    "parts/LMP-0003/model.py": "a" * 64,
    "parts/LMP-0003/part.yaml": "d" * 64,
    "tables/sizes.csv": "e" * 64,
}
"""The full input map of the plan a stored record was built from, and of the current plan unless a test says so."""
PLAN_DIGEST = keys.inputs_digest(PLAN_INPUTS)
"""Its digest, as ``build.Plan.inputs_digest`` gives it once per plan."""
PLACEMENT = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
TREE = {
    "model": "LMP-0003",
    "product": {
        "key": "product",
        "label": "LMP-0003",
        "hidden": False,
        "children": [{"occurrence": "arm", "pn": "LMP-0003", "placement": PLACEMENT}],
    },
    "scene": {
        "key": "scene",
        "label": "LMP-0003",
        "hidden": False,
        "children": [{"occurrence": "arm", "pn": "LMP-0003", "placement": PLACEMENT}],
    },
}


def _geometry(step: str = "4" * 64, glb: str = "5" * 64, source: str = "built") -> PartGeometry:
    return PartGeometry.model_validate(
        {
            "pn": "LMP-0003",
            "step": {"path": "/work/lamp/out/parts/LMP-0003/part.step", "sha256": step},
            "glb": {"path": "/work/lamp/out/parts/LMP-0003/part.glb", "sha256": glb},
            "source": source,
        }
    )


class FakeEnvironmentKeys:
    """Spec 010's preflight accessor, faked: each provider's resolved set, keyed with spec 010's own rule. It counts
    who asks, and starts nothing."""

    def __init__(self, sets: Mapping[str, tuple[ResolvedDistribution, ...]]) -> None:
        self.sets = dict(sets)
        self.asked: list[str] = []

    def resolve_environment(self, provider: str) -> ResolvedEnvironment | None:
        self.asked.append(provider)
        distributions = self.sets.get(provider)
        if distributions is None:
            return None
        return ResolvedEnvironment(environment_key("3.12.16", "linux-x86_64", distributions), distributions)


class FixedEnvironmentKeys:
    """An accessor that gives one answer for every provider: a stated key over a stated set."""

    def __init__(self, key: str, distributions: tuple[ResolvedDistribution, ...]) -> None:
        self.answer = ResolvedEnvironment(EnvironmentKey(key), distributions)

    def resolve_environment(self, provider: str) -> ResolvedEnvironment:
        del provider
        return self.answer


def _kernel_wheel(sha256: str = KERNEL_WHEEL) -> ResolvedDistribution:
    return ResolvedDistribution(CODE, "0.3.0", (sha256,), PYPI)


def _covered(*, wheel: str = KERNEL_WHEEL, extra: tuple[ResolvedDistribution, ...] = ()) -> Runtime:
    accessor = FakeEnvironmentKeys({PROVIDER: (_kernel_wheel(wheel), BUILD123D, OCP, *extra)})
    return runtime(PROVIDER, CODE, accessor)


def _request(**changes: Any) -> KernelPartRequest:
    return KernelPartRequest.model_validate({**copy.deepcopy(REQUEST), **changes})


def _record(
    part_key_value: str | None,
    outputs: list[dict[str, str]],
    inputs: Mapping[str, str] | None = PLAN_INPUTS,
    **readback: bool,
) -> PartBuildRecord:
    record: dict[str, Any] = {
        "pn": "LMP-0003",
        "kernel": {"name": "build123d", "version": "0.13.0"},
        "outputs": outputs,
        "metrics": {
            "volume_mm3": 43070.75,
            "solids": 1,
            "faces": 42,
            "bounds_mm": {"min": [0, 0, 0], "max": [1, 1, 1]},
        },
        "readback": {"valid": True, "solids_match": True, "agreement": "agree", **readback},
        "glb": {"faces": 42, "edges_node": 1},
        "warnings": [],
    }
    if part_key_value is not None:
        record["part_key"] = part_key_value
    if inputs is not None:
        record["inputs_digest"] = keys.inputs_digest(inputs)
    return PartBuildRecord.model_validate(record)


def _stored_outputs(root: Path) -> list[dict[str, str]]:
    """A built part's STEP and GLB under ``root``, as its record names them."""
    outputs = []
    for name, data in (
        ("parts/LMP-0003.step", b"ISO-10303-21;\nDATA;\nENDSEC;\n"),
        ("parts/LMP-0003.glb", b"glTF"),
    ):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
        entry = {"path": name, "sha256": hashlib.sha256(data).hexdigest()}
        if name.endswith(".step"):
            entry["step_data_sha256"] = "6" * 64
        outputs.append(entry)
    return outputs


# ---- ported from the prototype's test_store.py -------------------------------------------------------------


def test_the_key_changes_with_every_build_input_and_never_with_output_paths() -> None:
    covered = _covered()
    base = part_key(_request(), FILES, covered)
    moved = _request(
        model="/elsewhere/design/parts/LMP-0003/model.py",
        outputs={
            "step": "/b/.benchhand/staging/build-9/parts/x.step",
            "glb": "/b/.benchhand/staging/build-9/parts/x.glb",
            "record": "/b/.benchhand/staging/build-9/parts/x.json",
        },
    )
    assert part_key(moved, FILES, covered) == base
    changed = [
        part_key(_request(name="LMP-0003 Renamed"), FILES, covered),
        part_key(_request(modelFrame="part_local"), FILES, covered),
        part_key(_request(manufacture={"state": "bent", "tolerance": {"rel": 0.001}}), FILES, covered),
        part_key(_request(kernel="cadquery"), FILES, covered),
        part_key(_request(pn="LMP-0004"), FILES, covered),
        part_key(
            _request(),
            FILES,
            _covered(extra=(ResolvedDistribution("bd-warehouse", "0.4.0", ("7" * 64,), PYPI),)),
        ),
        part_key(_request(), {"model.py": "b" * 64}, covered),
        part_key(_request(), {**FILES, "sources/vendor.step": "c" * 64}, covered),
    ]
    assert None not in changed
    assert len({base, *changed}) == 1 + len(changed)


def test_a_record_stands_in_only_for_a_successful_build_with_the_files_it_needs(tmp_path: Path) -> None:
    key = part_key(_request(), FILES, _covered())
    outputs = _stored_outputs(tmp_path)
    assert stands_in(_record(key, outputs), key, PLAN_DIGEST, tmp_path)

    different = part_key(
        _request(manufacture={"state": "bent", "tolerance": {"rel": 0.001}}), FILES, _covered()
    )
    assert not stands_in(_record(key, outputs), different, PLAN_DIGEST, tmp_path)
    assert not stands_in(_record(key, outputs, valid=False), key, PLAN_DIGEST, tmp_path)
    assert not stands_in(_record(key, outputs, solids_match=False), key, PLAN_DIGEST, tmp_path)
    assert not stands_in(None, key, PLAN_DIGEST, tmp_path)
    missing = [
        *outputs,
        {"path": "parts/LMP-0003.manufacture.step", "sha256": "8" * 64, "step_data_sha256": "9" * 64},
    ]
    assert not stands_in(_record(key, missing), key, PLAN_DIGEST, tmp_path)
    outside = [outputs[0], {"path": "../escaped.glb", "sha256": outputs[1]["sha256"]}]
    (tmp_path.parent / "escaped.glb").write_bytes(b"glTF")
    assert not stands_in(_record(key, outside), key, PLAN_DIGEST, tmp_path)
    (tmp_path / "parts" / "LMP-0003.glb").write_bytes(b"glTF edited")
    assert not stands_in(_record(key, outputs), key, PLAN_DIGEST, tmp_path)


def test_a_record_stands_in_only_for_a_plan_of_the_same_full_input_map(tmp_path: Path) -> None:
    """Review P1 on PR #797, FR-020: a model can read a shared table elsewhere under ``design/`` by a path relative
    to its own file, which its part key doesn't cover. Until each part's dependencies are tracked, a stored record
    stands in only when the full input map of the build it was built from is the current plan's: an edit to that
    table, to another part or a file added anywhere refuses it, though the part key matches; a record with no
    digest never stands in."""
    key = part_key(_request(), FILES, _covered())
    outputs = _stored_outputs(tmp_path)
    stored = _record(key, outputs)
    assert stands_in(stored, key, keys.inputs_digest(dict(reversed(PLAN_INPUTS.items()))), tmp_path)

    edited = {**PLAN_INPUTS, "tables/sizes.csv": "f" * 64}
    assert part_files(edited, "LMP-0003") == part_files(PLAN_INPUTS, "LMP-0003")
    assert not stands_in(stored, key, keys.inputs_digest(edited), tmp_path)
    assert not stands_in(
        stored, key, keys.inputs_digest({**PLAN_INPUTS, "parts/LMP-0004/model.py": "9" * 64}), tmp_path
    )
    assert not decide_reuse(stored, key, keys.inputs_digest(edited), tmp_path, ()).reused
    assert not stands_in(_record(key, outputs, inputs=None), key, PLAN_DIGEST, tmp_path)


def test_the_inputs_digest_is_of_the_whole_map_in_any_order() -> None:
    digest_of = keys.inputs_digest
    assert digest_of(PLAN_INPUTS) == digest_of(dict(reversed(PLAN_INPUTS.items())))
    without = {path: sha256 for path, sha256 in PLAN_INPUTS.items() if path != "tables/sizes.csv"}
    changed = [
        digest_of({**PLAN_INPUTS, "tables/sizes.csv": "f" * 64}),
        digest_of({**PLAN_INPUTS, "tables/other.csv": "e" * 64}),
        digest_of(without),
        digest_of({**without, "tables/moved.csv": "e" * 64}),
    ]
    assert len({digest_of(PLAN_INPUTS), *changed}) == 1 + len(changed)


def test_a_record_that_lists_no_glb_or_no_step_never_stands_in(tmp_path: Path) -> None:
    key = part_key(_request(), FILES, _covered())
    step, glb = _stored_outputs(tmp_path)
    assert stands_in(_record(key, [step, glb]), key, PLAN_DIGEST, tmp_path)

    assert not stands_in(_record(key, [step]), key, PLAN_DIGEST, tmp_path)
    assert not stands_in(_record(key, [glb]), key, PLAN_DIGEST, tmp_path)
    (tmp_path / "parts" / "LMP-0003.glb").unlink()
    assert not stands_in(_record(key, [step, glb]), key, PLAN_DIGEST, tmp_path)


def test_a_manufacturing_step_and_a_glb_without_the_primary_step_never_stand_in(tmp_path: Path) -> None:
    key = part_key(_request(), FILES, _covered())
    step, glb = _stored_outputs(tmp_path)
    data = b"ISO-10303-21;\nDATA;\nbent;\nENDSEC;\n"
    (tmp_path / "parts" / "LMP-0003.manufacture.step").write_bytes(data)
    manufacture = {
        "path": "parts/LMP-0003.manufacture.step",
        "sha256": hashlib.sha256(data).hexdigest(),
        "step_data_sha256": "7" * 64,
    }
    assert stands_in(_record(key, [step, glb, manufacture]), key, PLAN_DIGEST, tmp_path)

    assert not stands_in(_record(key, [manufacture, glb]), key, PLAN_DIGEST, tmp_path)
    (tmp_path / "parts" / "LMP-0003.step").unlink()
    assert not stands_in(_record(key, [manufacture, glb]), key, PLAN_DIGEST, tmp_path)


# ---- the reuse rule (FR-059; research R4), against a fake of spec 010's accessor ------------------------------


def test_the_key_takes_the_environment_key_and_is_known_before_the_provider_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_process(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the key started a process")

    monkeypatch.setattr(subprocess, "Popen", no_process)
    monkeypatch.setattr(os, "fork", no_process)
    monkeypatch.setattr(os, "posix_spawn", no_process)
    accessor = FakeEnvironmentKeys({PROVIDER: (_kernel_wheel(), BUILD123D, OCP)})

    found = runtime(PROVIDER, CODE, accessor)

    assert accessor.asked == [PROVIDER]
    assert found == Runtime(
        PROVIDER, environment_key("3.12.16", "linux-x86_64", (_kernel_wheel(), BUILD123D, OCP)).digest
    )
    assert part_key(_request(), FILES, found) is not None
    pinned = runtime(PROVIDER, CODE, FixedEnvironmentKeys("c" * 64, (_kernel_wheel(),)))
    assert pinned == Runtime(PROVIDER, "c" * 64)
    # The key is the sha256 of this canonical JSON: sorted keys, no whitespace, and no path of the request.
    keyed = (
        '{"files":{"model.py":"'
        + "a" * 64
        + '"},"key":"part","request":{"expectedSolids":1,"kernel":"build123d",'
        '"manufacture":{"state":"flat","tolerance":{"rel":0.001}},"modelFrame":"assembly_zero","name":"LMP-0003 Arm",'
        '"pn":"LMP-0003"},"runtime":"' + "c" * 64 + '"}'
    )
    assert part_key(_request(), FILES, pinned) == hashlib.sha256(keyed.encode("utf-8")).hexdigest()
    assert (
        part_key(_request(), FILES, pinned)
        == "5d6d9a53803823f482deba37d7aa113f14dbb0aa68ab970cca2d8c606e3fe0a7"
    )


def test_a_changed_initialize_digest_alone_leaves_the_key_unchanged() -> None:
    accessor = FakeEnvironmentKeys({PROVIDER: (_kernel_wheel(), BUILD123D, OCP)})
    first = runtime(PROVIDER, CODE, accessor, reported_code_digest="d" * 64)
    second = runtime(PROVIDER, CODE, accessor, reported_code_digest="e" * 64)
    assert (first.reported_code_digest, second.reported_code_digest) == ("d" * 64, "e" * 64)
    assert part_key(_request(), FILES, first) == part_key(_request(), FILES, second)
    assert assembly_key([ExportTree.model_validate(TREE)], [_geometry()], first) == assembly_key(
        [ExportTree.model_validate(TREE)], [_geometry()], second
    )


@pytest.mark.parametrize(
    "distributions",
    [
        (BUILD123D, OCP),
        (ResolvedDistribution(CODE, "0.3.0", (), PYPI), BUILD123D, OCP),
    ],
    ids=["code not in the resolved set", "code without a wheel sha256"],
)
def test_a_provider_whose_code_has_no_wheel_hash_never_reuses(
    tmp_path: Path, distributions: tuple[ResolvedDistribution, ...]
) -> None:
    unkeyed = runtime(PROVIDER, CODE, FixedEnvironmentKeys("c" * 64, distributions))
    covered_key = part_key(
        _request(), FILES, runtime(PROVIDER, CODE, FixedEnvironmentKeys("c" * 64, (_kernel_wheel(),)))
    )

    assert unkeyed == Runtime(PROVIDER, None)
    assert part_key(_request(), FILES, unkeyed) is None
    assert not decide_reuse(
        _record(covered_key, _stored_outputs(tmp_path)), None, PLAN_DIGEST, tmp_path, ()
    ).reused
    assert reuse_unkeyed(unkeyed) == Finding(
        code="kernel.reuse_unkeyed",
        severity=Severity.info,
        subject="kernel-build123d",
        message="kernel-build123d: the host has no environment key that covers its code, so nothing it built is "
        "reused and each of its parts is built again",
    )
    assert reuse_unkeyed(_covered()) is None


def test_an_absent_digest_is_never_a_match(tmp_path: Path) -> None:
    key = part_key(_request(), FILES, _covered())
    assert (matches(None, None), matches(None, key), matches(key, None), matches(key, key)) == (
        False,
        False,
        False,
        True,
    )
    unkeyed_record = _record(None, _stored_outputs(tmp_path))
    assert not stands_in(unkeyed_record, key, PLAN_DIGEST, tmp_path)
    assert not stands_in(unkeyed_record, None, PLAN_DIGEST, tmp_path)


def test_keys_py_holds_no_copy_of_the_environment_key_rule() -> None:
    tree = ast.parse(Path(keys.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name if isinstance(node, ast.Import) else f"{node.module}.{alias.name}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    }
    called = {
        node.func.id if isinstance(node.func, ast.Name) else node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name | ast.Attribute)
    }
    assert "benchhand_core.record.evidence.fingerprints.digest" in imported
    assert not {name for name in imported if "rfc8785" in name or "importlib" in name or "metadata" in name}
    assert (
        not {"environment_key", "canonical_sha256", "canonical_json", "parse_resolved_set", "build_resolved"}
        & called
    )
    assert not {name for name in imported if ".environments.builder" in name or ".environments.lock" in name}
    assert {name for name in imported if ".environments.key" in name} == {
        "benchhand_core.providers.environments.key.EnvironmentKey",
        "benchhand_core.providers.environments.key.ResolvedDistribution",
    }
    # The key reads the accessor's environment key, never the distributions: the same key over another set gives the
    # same part key, and another key over the same set gives another.
    plain = part_key(
        _request(), FILES, runtime(PROVIDER, CODE, FixedEnvironmentKeys("c" * 64, (_kernel_wheel(),)))
    )
    more = runtime(PROVIDER, CODE, FixedEnvironmentKeys("c" * 64, (_kernel_wheel(), BUILD123D, OCP)))
    other = runtime(PROVIDER, CODE, FixedEnvironmentKeys("d" * 64, (_kernel_wheel(),)))
    assert part_key(_request(), FILES, more) == plain
    assert part_key(_request(), FILES, other) != plain


def test_an_assembler_whose_code_the_key_does_not_cover_never_reuses_an_assembly() -> None:
    trees, geometry = [ExportTree.model_validate(TREE)], [_geometry(source="reused")]
    folder_install = FakeEnvironmentKeys({PROVIDER: (BUILD123D, OCP)})
    assembler = runtime(PROVIDER, CODE, folder_install)
    stored = assembly_key(trees, geometry, _covered())

    assert assembly_key(trees, geometry, assembler) is None
    assert not matches(stored, assembly_key(trees, geometry, assembler))
    unkeyed = reuse_unkeyed(assembler)
    assert unkeyed is not None
    assert (unkeyed.code, unkeyed.subject) == ("kernel.reuse_unkeyed", "kernel-build123d")


def test_a_changed_assembler_wheel_misses_the_stored_assembly() -> None:
    trees = [ExportTree.model_validate(TREE)]
    stored = assembly_key(trees, [_geometry()], _covered())
    assert stored is not None
    assert matches(stored, assembly_key(trees, [_geometry(source="reused")], _covered()))
    assert not matches(stored, assembly_key(trees, [_geometry()], _covered(wheel="f" * 64)))
    assert not matches(stored, assembly_key(trees, [_geometry(step="0" * 64)], _covered()))
    moved = copy.deepcopy(TREE)
    moved["product"]["children"][0]["placement"][3] = 10.0
    assert not matches(stored, assembly_key([ExportTree.model_validate(moved)], [_geometry()], _covered()))


# ---- the stand-in for spec 010's accessor, STUB(bhn-cy83): T025 deletes this test ------------------------------


def test_the_stub_gives_no_key_and_nothing_is_reused(tmp_path: Path) -> None:
    stubbed = runtime(PROVIDER, CODE)
    covered_key = part_key(_request(), FILES, _covered())

    assert NO_ENVIRONMENT_KEYS.resolve_environment(PROVIDER) is None
    assert stubbed == Runtime(PROVIDER, None)
    assert part_key(_request(), FILES, stubbed) is None
    assert assembly_key([ExportTree.model_validate(TREE)], [_geometry()], stubbed) is None
    decision = decide_reuse(_record(covered_key, _stored_outputs(tmp_path)), None, PLAN_DIGEST, tmp_path, ())
    assert decision == keys.ReuseDecision(False, ())
    unkeyed = reuse_unkeyed(stubbed)
    assert unkeyed is not None
    assert unkeyed.code == "kernel.reuse_unkeyed"


# ---- analyze, 2026-12-18: the request fields a part's output or acceptance reads (FR-020; critique C3) ---------


def test_each_of_expected_solids_tolerance_product_name_and_font_changes_the_key() -> None:
    covered = _covered()
    base = part_key(_request(), FILES, covered, font_sha256="f" * 64)
    changed = [
        part_key(_request(expectedSolids=2), FILES, covered, font_sha256="f" * 64),
        part_key(
            _request(manufacture={"state": "flat", "tolerance": {"rel": 0.002}}),
            FILES,
            covered,
            font_sha256="f" * 64,
        ),
        part_key(
            _request(manufacture={"state": "flat", "tolerance": {"absMm3": 0.5}}),
            FILES,
            covered,
            font_sha256="f" * 64,
        ),
        part_key(_request(name="LMP-0003 Long arm"), FILES, covered, font_sha256="f" * 64),
        part_key(_request(), FILES, covered, font_sha256="e" * 64),
        part_key(_request(), FILES, covered),
    ]
    assert None not in changed
    assert len({base, *changed}) == 1 + len(changed)


def test_a_finish_only_edit_leaves_the_key_unchanged(tmp_path: Path) -> None:
    """The key's files are the part folder's files the snapshot copies, but ``part.yaml``: junk is never keyed,
    and a dot-prefixed file such as ``.cad/dimensions.json`` is, since a model can read it beside its file."""
    folder = tmp_path / "design" / "parts" / "LMP-0003"
    for relative, data in (
        ("model.py", b"PARAMS = {}\n"),
        ("part.yaml", b"PN: LMP-0003\nfinish: bead blasted\n"),
        ("sources/vendor.step", b"ISO-10303-21;\n"),
        (".DS_Store", b"x"),
        ("__pycache__/model.cpython-312.pyc", b"x"),
        (".cad/dimensions.json", b'{"width_mm": 20}\n'),
    ):
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        (folder / relative).write_bytes(data)
    (tmp_path / "design" / "parts" / "LMP-0030").mkdir()
    (tmp_path / "design" / "parts" / "LMP-0030" / "model.py").write_bytes(b"another part's\n")
    files = part_files(snapshot(tmp_path), "LMP-0003")
    assert files == {
        ".cad/dimensions.json": hashlib.sha256(b'{"width_mm": 20}\n').hexdigest(),
        "model.py": hashlib.sha256(b"PARAMS = {}\n").hexdigest(),
        "sources/vendor.step": hashlib.sha256(b"ISO-10303-21;\n").hexdigest(),
    }
    base = part_key(_request(), files, _covered())

    (folder / "part.yaml").write_bytes(b"PN: LMP-0003\nfinish: anodised black\n")
    assert part_key(_request(), part_files(snapshot(tmp_path), "LMP-0003"), _covered()) == base
    (folder / ".cad" / "dimensions.json").write_bytes(b'{"width_mm": 99}\n')
    dotted = part_key(_request(), part_files(snapshot(tmp_path), "LMP-0003"), _covered())
    assert dotted != base
    (folder / "model.py").write_bytes(b"PARAMS = {'length_mm': 120}\n")
    assert part_key(_request(), part_files(snapshot(tmp_path), "LMP-0003"), _covered()) not in (base, dotted)


def test_the_part_files_are_the_plans_and_no_later_read_of_the_live_folder(tmp_path: Path) -> None:
    """Review P1, FR-020: the key's files are taken from the plan's digests of its snapshot. A helper saved with
    other bytes after the plan leaves them as the plan hashed them, so the key is of the bytes the build runs
    from."""
    helper = tmp_path / "design" / "parts" / "LMP-0003" / "helper.py"
    helper.parent.mkdir(parents=True)
    helper.write_bytes(b"WIDTH = 20\n")
    planned = snapshot(tmp_path)

    helper.write_bytes(b"WIDTH = 99\n")

    assert part_files(planned, "LMP-0003") == {"helper.py": hashlib.sha256(b"WIDTH = 20\n").hexdigest()}


def test_a_key_hit_still_runs_the_preflight_checks(tmp_path: Path) -> None:
    key = part_key(_request(), FILES, _covered())
    stored = _record(key, _stored_outputs(tmp_path))
    params = Finding(
        code="kernel.params_mismatch",
        severity=Severity.warning,
        subject="LMP-0003",
        message="LMP-0003: PARAMS length_mm is 120 and the record's default is 125",
    )
    header = Finding(
        code="kernel.header_incompatible",
        severity=Severity.error,
        subject="LMP-0003",
        message="LMP-0003: the header pins build123d==0.12.0 and the lock holds 0.13.0",
    )

    assert decide_reuse(stored, key, PLAN_DIGEST, tmp_path, ()) == keys.ReuseDecision(True, ())
    assert decide_reuse(stored, key, PLAN_DIGEST, tmp_path, (params,)) == keys.ReuseDecision(True, (params,))
    assert decide_reuse(stored, key, PLAN_DIGEST, tmp_path, (params, header)) == keys.ReuseDecision(
        False, (params, header)
    )
