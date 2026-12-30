# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part and assembly reuse keys (spec 016, FR-020, FR-058, FR-059; research R4, R17; bead bhn-12iil).

Ported from the prototype's ``test_store.py``: the key changes with every build input and never with output paths,
and a stored record stands in only for a successful build with the files it needs. The reuse-rule cases of the plan
run against a fake of spec 010's preflight accessor, ``ProviderHost.preflight``, which computes each key with spec
010's own ``environment_key``; the host's own preflight is tested in ``api/provider_discovery/``.
"""

from __future__ import annotations

import ast
import copy
import dataclasses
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
    EnvironmentKeys,
    Runtime,
    assembly_key,
    decide_reuse,
    matches,
    part_files,
    part_key,
    reuse_unkeyed,
    runtime,
    runtime_of,
    stands_in,
)
from benchhand_core.providers import PinnedDistribution, Preflight, ProviderHost
from benchhand_core.providers.diagnostics import PROVIDER_ENVIRONMENT_FAILED, host_failure
from benchhand_core.providers.environments.key import (
    EnvironmentKey,
    IndexSource,
    ResolvedDistribution,
    environment_key,
)
from benchhand_core.providers.manifests import load_manifest
from repo_support import CHECKOUT

PROVIDER = "kernel-build123d"
CODE = "benchhand-kernel"
ENTRY = ("python", "-m", "benchhand_kernel")
"""The shipped kernel manifests' launch command, the kernel wheel's own entry point."""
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

    def preflight(self, name: str) -> Preflight:
        self.asked.append(name)
        distributions = self.sets.get(name)
        if distributions is None:
            raise host_failure(PROVIDER_ENVIRONMENT_FAILED, f"{name} has no environment key")
        key = environment_key("3.12.16", "linux-x86_64", distributions)
        return Preflight(name, key, _pinned(distributions), command=ENTRY, safe_path=True)


class FixedEnvironmentKeys:
    """An accessor that gives one answer for every provider: a stated key over a stated set."""

    def __init__(
        self,
        key: str,
        distributions: tuple[ResolvedDistribution, ...],
        command: tuple[str, ...] | None = None,
    ) -> None:
        self.key = EnvironmentKey(key)
        self.distributions = _pinned(distributions)
        self.command = ENTRY if command is None else command

    def preflight(self, name: str) -> Preflight:
        return Preflight(name, self.key, self.distributions, command=self.command, safe_path=True)


def _pinned(distributions: tuple[ResolvedDistribution, ...]) -> tuple[PinnedDistribution, ...]:
    return tuple(PinnedDistribution(each.name, each.version, each.sha256) for each in distributions)


def _kernel_wheel(sha256: str = KERNEL_WHEEL) -> ResolvedDistribution:
    return ResolvedDistribution(CODE, "0.3.0", (sha256,), PYPI)


def _covered(*, wheel: str = KERNEL_WHEEL, extra: tuple[ResolvedDistribution, ...] = ()) -> Runtime:
    accessor = FakeEnvironmentKeys({PROVIDER: (_kernel_wheel(wheel), BUILD123D, OCP, *extra)})
    return runtime(PROVIDER, CODE, accessor)


def _request(**changes: Any) -> KernelPartRequest:
    return KernelPartRequest.model_validate({**copy.deepcopy(REQUEST), **changes})


def _record(part_key_value: str | None, outputs: list[dict[str, str]], **readback: bool) -> PartBuildRecord:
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
    assert stands_in(_record(key, outputs), key, tmp_path)

    different = part_key(
        _request(manufacture={"state": "bent", "tolerance": {"rel": 0.001}}), FILES, _covered()
    )
    assert not stands_in(_record(key, outputs), different, tmp_path)
    assert not stands_in(_record(key, outputs, valid=False), key, tmp_path)
    assert not stands_in(_record(key, outputs, solids_match=False), key, tmp_path)
    assert not stands_in(None, key, tmp_path)
    missing = [
        *outputs,
        {"path": "parts/LMP-0003.manufacture.step", "sha256": "8" * 64, "step_data_sha256": "9" * 64},
    ]
    assert not stands_in(_record(key, missing), key, tmp_path)
    outside = [outputs[0], {"path": "../escaped.glb", "sha256": outputs[1]["sha256"]}]
    (tmp_path.parent / "escaped.glb").write_bytes(b"glTF")
    assert not stands_in(_record(key, outside), key, tmp_path)
    (tmp_path / "parts" / "LMP-0003.glb").write_bytes(b"glTF edited")
    assert not stands_in(_record(key, outputs), key, tmp_path)


def test_a_record_that_lists_no_glb_or_no_step_never_stands_in(tmp_path: Path) -> None:
    key = part_key(_request(), FILES, _covered())
    step, glb = _stored_outputs(tmp_path)
    assert stands_in(_record(key, [step, glb]), key, tmp_path)

    assert not stands_in(_record(key, [step]), key, tmp_path)
    assert not stands_in(_record(key, [glb]), key, tmp_path)
    (tmp_path / "parts" / "LMP-0003.glb").unlink()
    assert not stands_in(_record(key, [step, glb]), key, tmp_path)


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
    assert stands_in(_record(key, [step, glb, manufacture]), key, tmp_path)

    assert not stands_in(_record(key, [manufacture, glb]), key, tmp_path)
    (tmp_path / "parts" / "LMP-0003.step").unlink()
    assert not stands_in(_record(key, [manufacture, glb]), key, tmp_path)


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
    assert not decide_reuse(_record(covered_key, _stored_outputs(tmp_path)), None, tmp_path, ()).reused
    assert reuse_unkeyed(unkeyed) == Finding(
        code="kernel.reuse_unkeyed",
        severity=Severity.info,
        subject="kernel-build123d",
        message="kernel-build123d: the host has no environment key that covers its code, so nothing it built is "
        "reused and each of its parts is built again",
    )
    assert reuse_unkeyed(_covered()) is None


@pytest.mark.parametrize(
    "command",
    [
        ("python", "run_kernel.py"),
        ("python", "run_kernel.py", "-m", "benchhand_kernel"),
        ("python", "-c", "import benchhand_kernel"),
        ("python", "-m", "other_kernel"),
        ("python", "-m", "benchhand_kernel", "--mode", "other"),
        ("python", "-X", "dev", "-m", "benchhand_kernel"),
        ("benchhand-kernel",),
        (),
    ],
    ids=[
        "a python script",
        "a script before the module",
        "inline code",
        "another module",
        "an argument the key doesn't cover",
        "an interpreter option",
        "an installed script",
        "no command",
    ],
)
def test_a_launch_that_is_not_the_pinned_wheels_entry_point_keys_nothing(
    tmp_path: Path, command: tuple[str, ...]
) -> None:
    """Bead bhn-3wzdq: the environment key covers the pinned wheels and not the launch command, and the host runs
    ``python <script>`` in the same environment, so the same wheel pin under a script keys nothing."""
    pin = (_kernel_wheel(), BUILD123D, OCP)
    entry = runtime(PROVIDER, CODE, FixedEnvironmentKeys("c" * 64, pin))
    script = runtime(PROVIDER, CODE, FixedEnvironmentKeys("c" * 64, pin, command))
    stored = part_key(_request(), FILES, entry)

    assert entry == Runtime(PROVIDER, "c" * 64)
    assert script == Runtime(PROVIDER, None)
    assert part_key(_request(), FILES, script) is None
    assert assembly_key([ExportTree.model_validate(TREE)], [_geometry()], script) is None
    assert not decide_reuse(_record(stored, _stored_outputs(tmp_path)), None, tmp_path, ()).reused
    assert reuse_unkeyed(script) is not None


@pytest.mark.parametrize(
    ("manifest", "code"),
    [
        ("providers/kernel/manifests/kernel-build123d.toml", CODE),
        ("providers/kernel/manifests/kernel-cadquery.toml", CODE),
        (
            "packages/benchhand-core/src/benchhand_core/providers/builtin/solver-calculix/benchhand-provider.toml",
            "benchhand-solver-calculix",
        ),
    ],
    ids=["kernel-build123d", "kernel-cadquery", "solver-calculix"],
)
def test_each_shipped_keyed_providers_launch_command_still_keys(manifest: str, code: str) -> None:
    """The launch command of each shipped provider whose results are reused is its wheel's own entry point, so the
    command alone never unkeys it (bead bhn-3wzdq). It checks the command only, over a stated preflight answer: the
    kernels' shipped locks still hold placeholder pins, so their real preflight keys nothing (PR #1379 review r1)."""
    command = tuple(load_manifest(CHECKOUT / manifest).command)
    wheel = ResolvedDistribution(code, "0.3.0", (KERNEL_WHEEL,), PYPI)

    found = runtime(PROVIDER, code, FixedEnvironmentKeys("c" * 64, (wheel, BUILD123D), command))

    assert found == Runtime(PROVIDER, "c" * 64)


def _answer(**fields: Any) -> Preflight:
    """A preflight answer over the pinned kernel wheel, launched as its entry point, and keyed unless ``fields``
    change it."""
    wheel = _kernel_wheel()
    answer = Preflight(
        PROVIDER,
        EnvironmentKey("c" * 64),
        _pinned((wheel, BUILD123D)),
        (wheel, BUILD123D),
        ("3.12.7", "linux-x86_64"),
        ENTRY,
        safe_path=True,
    )
    return dataclasses.replace(answer, **fields)


@pytest.mark.parametrize(
    "fields",
    [
        {"resolved": (dataclasses.replace(_kernel_wheel(), marker="sys_platform == 'win32'"), BUILD123D)},
        {"resolved": (dataclasses.replace(_kernel_wheel(), marker="platform_release == '6.1'"), BUILD123D)},
        {"resolved": (BUILD123D,)},
        {"safe_path": False},
        {"module_owned": False},
    ],
    ids=[
        "a pin whose marker excludes the target",
        "a pin whose marker the target can't decide",
        "a resolved set without the pin",
        "a launch with the project root on the import path",
        "a built environment whose pinned wheel doesn't hold the module",
    ],
)
def test_an_entry_point_launch_the_pinned_wheel_doesnt_run_keys_nothing(fields: dict[str, Any]) -> None:
    """PR #1379 review r1 (P0): the key covers the pinned wheel only when that wheel is installed for the target,
    the host keeps the project root off the import path, and the wheel holds the module the launch names."""
    assert runtime_of(PROVIDER, CODE, _answer()) == Runtime(PROVIDER, "c" * 64)
    unkeyed = runtime_of(PROVIDER, CODE, _answer(**fields))
    assert unkeyed == Runtime(PROVIDER, None)
    assert reuse_unkeyed(unkeyed) is not None


def test_a_cold_preflight_that_cant_read_the_installed_files_still_keys() -> None:
    """With no environment built yet the host can't read the wheel's files, and the launch checks them instead, so
    the preflight keys the lookup: a miss credits nothing (PR #1379 review r1)."""
    assert runtime_of(PROVIDER, CODE, _answer(module_owned=None)) == Runtime(PROVIDER, "c" * 64)
    assert runtime_of(PROVIDER, CODE, _answer(module_owned=True)) == Runtime(PROVIDER, "c" * 64)


def test_an_absent_digest_is_never_a_match(tmp_path: Path) -> None:
    key = part_key(_request(), FILES, _covered())
    assert (matches(None, None), matches(None, key), matches(key, None), matches(key, key)) == (
        False,
        False,
        False,
        True,
    )
    unkeyed_record = _record(None, _stored_outputs(tmp_path))
    assert not stands_in(unkeyed_record, key, tmp_path)
    assert not stands_in(unkeyed_record, None, tmp_path)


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
    assert "benchhand_core.middleware.digest.sorted_json_sha256" in imported
    assert not {name for name in imported if "rfc8785" in name or "importlib" in name or "metadata" in name}
    assert (
        not {"environment_key", "canonical_sha256", "canonical_json", "parse_resolved_set", "build_resolved"}
        & called
    )
    assert not {name for name in imported if ".environments.builder" in name or ".environments.lock" in name}
    assert not {name for name in imported if ".environments." in name}
    assert "benchhand_core.providers.host.Preflight" in imported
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


# ---- spec 010's preflight accessor in place of the stand-in (M3.9a, bead bhn-ni4ib.39) ---------------------------


def test_an_accessor_that_refuses_gives_no_key_and_nothing_is_reused(tmp_path: Path) -> None:
    _served: type[EnvironmentKeys] = (
        ProviderHost  # the type checker's proof that spec 010's host is the accessor
    )
    refusing = FakeEnvironmentKeys({})
    unkeyed = runtime(PROVIDER, CODE, refusing)
    covered_key = part_key(_request(), FILES, _covered())

    assert refusing.asked == [PROVIDER]
    assert unkeyed == Runtime(PROVIDER, None)
    assert part_key(_request(), FILES, unkeyed) is None
    assert assembly_key([ExportTree.model_validate(TREE)], [_geometry()], unkeyed) is None
    decision = decide_reuse(_record(covered_key, _stored_outputs(tmp_path)), None, tmp_path, ())
    assert decision == keys.ReuseDecision(False, ())
    unkeyed_finding = reuse_unkeyed(unkeyed)
    assert unkeyed_finding is not None
    assert unkeyed_finding.code == "kernel.reuse_unkeyed"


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
    folder = tmp_path / "design" / "parts" / "LMP-0003"
    for relative, data in (
        ("model.py", b"PARAMS = {}\n"),
        ("part.yaml", b"PN: LMP-0003\nfinish: bead blasted\n"),
        ("sources/vendor.step", b"ISO-10303-21;\n"),
        (".DS_Store", b"x"),
        ("__pycache__/model.cpython-312.pyc", b"x"),
        (".cad-work/scratch.py", b"x"),
    ):
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        (folder / relative).write_bytes(data)
    files = part_files(folder)
    assert files == {
        "model.py": hashlib.sha256(b"PARAMS = {}\n").hexdigest(),
        "sources/vendor.step": hashlib.sha256(b"ISO-10303-21;\n").hexdigest(),
    }
    base = part_key(_request(), files, _covered())

    (folder / "part.yaml").write_bytes(b"PN: LMP-0003\nfinish: anodised black\n")
    assert part_key(_request(), part_files(folder), _covered()) == base
    (folder / "model.py").write_bytes(b"PARAMS = {'length_mm': 120}\n")
    assert part_key(_request(), part_files(folder), _covered()) != base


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

    assert decide_reuse(stored, key, tmp_path, ()) == keys.ReuseDecision(True, ())
    assert decide_reuse(stored, key, tmp_path, (params,)) == keys.ReuseDecision(True, (params,))
    assert decide_reuse(stored, key, tmp_path, (params, header)) == keys.ReuseDecision(
        False, (params, header)
    )


def test_the_part_and_assembly_keys_keep_the_values_the_record_evidence_digest_gave() -> None:
    # Recorded with record.evidence.fingerprints.digest before M5.7 slice (e) deleted it: a stored key still matches.
    assert (
        part_key(_request(), FILES, _covered())
        == "ccc7a9ac03e91406819e41639bd53437f4093c3f05ccfb115f64d6717d2d1702"
    )
    assembly = assembly_key([ExportTree.model_validate(TREE)], [_geometry()], _covered())
    assert assembly == "f1fb48bea964312a16c7effec213c8ee4455a01556d4f4ddc26011c5400bb8b4"
