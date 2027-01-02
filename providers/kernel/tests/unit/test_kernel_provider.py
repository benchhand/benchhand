# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel providers' hooks, driven over the protocol by the conformance kit (spec 016, FR-004 to FR-007).

These run in the workspace environment, which holds no kernel. The provider names its kernel from the installed
distribution's metadata and never imports it to do so, so each test gives the provider's interpreter a folder on
``PYTHONPATH`` that holds only that distribution's metadata: the provider then reads a kernel and version as it does
in its real environment, where ``task kernel-conformance`` runs the same smoke cases.
"""

from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider import HookParamsBase, ProtocolError
from benchhand_provider.conformance import load_inputs, load_manifest, run_conformance
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment
from repo_support import CHECKOUT

MANIFESTS = CHECKOUT / "providers" / "kernel" / "manifests"
CONFORMANCE = MANIFESTS.parent / "conformance"
INPUTS = CONFORMANCE / "cadquery" / "conformance-inputs.json"
"""Both kernels' inputs hold the same ``outside`` entries; the typed ``call`` cases run in the kernel environments."""
COMMAND = [sys.executable, "-m", "benchhand_kernel"]
PROVIDERS = [("kernel-cadquery", "cadquery", "2.8.0"), ("kernel-build123d", "build123d", "0.14.0")]


def _kernel_metadata(folder: Path, *kernels: tuple[str, str]) -> Path:
    """A folder holding the installed metadata, and nothing else, of each ``(name, version)``."""
    for name, version in kernels:
        info = folder / f"{name}-{version}.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    return folder


@pytest.fixture
def cadquery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTHONPATH", str(_kernel_metadata(tmp_path / "site", ("cadquery", "2.8.0"))))


def _kit(tmp_path: Path, provider: str, inputs: dict[str, Any] | None = None) -> Kit:
    return Kit(
        command=COMMAND,
        scratch=tmp_path / "kit",
        env=provider_environment(["PYTHONPATH"]),
        manifest=load_manifest(MANIFESTS / f"{provider}.toml"),
        inputs=load_inputs(INPUTS) if inputs is None else inputs,
    )


@pytest.mark.parametrize(("provider", "kernel", "version"), PROVIDERS)
def test_the_kit_smoke_cases_pass_against_each_provider_from_its_manifest_and_inputs(
    provider: str, kernel: str, version: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(_kernel_metadata(tmp_path / "site", (kernel, version))))
    report = run_conformance(
        COMMAND,
        manifest=load_manifest(MANIFESTS / f"{provider}.toml"),
        inputs=load_inputs(CONFORMANCE / kernel / "conformance-inputs.json"),
        only=["initialize", "coverage"],
        pass_env=["PYTHONPATH"],
    )
    assert [(case.name, case.status) for case in report.results] == [
        ("initialize", "pass"),
        ("coverage", "pass"),
    ], report.to_text()
    assert report.exit_code == 0


@pytest.mark.parametrize(("provider", "kernel", "version"), PROVIDERS)
def test_the_provider_declares_the_three_kernel_hooks_and_reports_its_kernel_at_initialize(
    provider: str, kernel: str, version: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(_kernel_metadata(tmp_path / "site", (kernel, version))))
    with _kit(tmp_path, provider).ready() as (_, result):
        pass
    assert (result["provider"]["name"], result["provider"]["version"]) == (provider, "0.0.0")
    assert result["hooks"] == [
        {"kind": "kernel", "id": "build"},
        {"kind": "kernel", "id": "export"},
        {"kind": "kernel", "id": "inspect"},
        {"kind": "cli", "id": "run"},
    ]
    assert result["runtime"] == {"name": kernel, "version": version, "addons": []}
    assert result["needs"] == {"freecad": False, "chromium": False, "network": False}


TYPED_CASES = {
    "kernel/build": ["parts", "assemble"],
    "kernel/export": ["export"],
    "kernel/inspect": [
        "measure",
        "section",
        "mass_props",
        "interference",
        "inspect",
        "step_query",
        "step_query",
        "step_query",
        "diff",
    ],
}


@pytest.mark.parametrize("kernel", ["cadquery", "build123d"])
def test_each_kernels_inputs_hold_the_typed_cases_of_both_build_stages_export_and_every_inspect_operation(
    kernel: str, tmp_path: Path
) -> None:
    """The kit's ``call`` case puts them in the kernel's environment: ``task kernel-conformance`` (FR-007, SC-001)."""
    from benchhand_kernel.provider import HOOKS, checked_input

    kit = Kit(
        command=COMMAND,
        scratch=tmp_path,
        env={},
        inputs=load_inputs(CONFORMANCE / kernel / "conformance-inputs.json"),
    )
    ids = iter(range(1, 99))
    session: Any = types.SimpleNamespace(
        project_root=tmp_path / "project", next_id=lambda: next(ids), kit_paths=set()
    )
    typed: dict[str, list[str]] = {}
    for hook in HOOKS:
        for index in range(kit.call_count(hook.method)):
            params = kit.hook_params(session, hook.method, index=index)
            given = params["input"]
            checked_input(
                hook, HookParamsBase.model_construct(input=given)
            )  # raises when it breaks the contract
            wanted = kit.input_for(hook.method, "expect", index)
            assert wanted is not None, f"{hook.method} call {index + 1} says nothing of what it must give"
            assert wanted["coverage"] == "pass"
            typed.setdefault(hook.method, []).append(given.get("stage") or given.get("operation") or "export")
    assert typed == TYPED_CASES
    (part,) = kit.inputs["kernel/build"]["call"][0]["parts"]
    assert part["kernel"] == kernel
    assert Path(part["model"]).read_text(encoding="utf-8").count("def build(params)") == 1


@pytest.mark.usefixtures("cadquery")
def test_an_assemble_request_whose_geometry_file_is_missing_answers_unknown_with_its_finding(
    tmp_path: Path,
) -> None:
    kit = _kit(tmp_path, "kernel-cadquery")
    with kit.ready() as (session, _):
        reply = kit.checked_call(session, "kernel/build", kit.hook_params(session, "kernel/build", "outside"))
    assert reply.message["result"] == {
        "coverage": {"status": "unknown", "reason": "kernel.input_missing: the STEP of LMP-0003 is missing"},
        "artifacts": [],
    }


@pytest.mark.usefixtures("cadquery")
def test_a_served_inspect_operation_names_a_missing_input_file_without_a_kernel(tmp_path: Path) -> None:
    """The conformance input's STEP file doesn't exist: the provider answers with the one finding and the kernel it
    would have used, and never reads OCCT to say so."""
    missing = {
        "operation": "step_query",
        "step": {"path": "${projectRoot}/study/bracket.step", "sha256": "7" * 64},
        "select": {"kind": "bounds"},
    }
    kit = _kit(tmp_path, "kernel-cadquery", {"kernel/inspect": {"call": missing}})
    with kit.ready() as (session, _):
        reply = kit.checked_call(
            session, "kernel/inspect", kit.hook_params(session, "kernel/inspect", "call")
        )
    assert reply.message["result"] == {
        "coverage": {
            "status": "fail",
            "reason": "kernel.input_missing: the STEP file (bracket.step) doesn't exist",
        },
        "artifacts": [],
        "output": {
            "operation": "step_query",
            "kernel": {"name": "cadquery", "version": "2.8.0"},
            "invalid": {
                "code": "kernel.input_missing",
                "message": "the STEP file (bracket.step) doesn't exist",
            },
        },
    }


@pytest.mark.usefixtures("cadquery")
@pytest.mark.parametrize(
    ("method", "bad", "pointer"),
    [
        ("kernel/build", {"stage": "weld"}, "/input"),
        ("kernel/export", {"formats": ["stl"]}, "/input"),
        ("kernel/inspect", {"operation": "measure"}, "/input"),
    ],
)
def test_a_provider_input_that_breaks_its_contract_is_refused_with_invalid_params(
    method: str, bad: dict[str, Any], pointer: str, tmp_path: Path
) -> None:
    kit = _kit(tmp_path, "kernel-cadquery", {method: {"call": bad}})
    with kit.ready() as (session, _):
        reply = kit.checked_call(session, method, kit.hook_params(session, method))
    error = reply.message["error"]
    assert error["data"]["code"] == "invalid-params"
    assert error["data"]["detail"]["pointer"] == pointer


def _group(key: str, *children: dict[str, Any]) -> dict[str, Any]:
    return {"key": key, "label": key, "hidden": False, "children": list(children)}


def _nested(depth: int) -> dict[str, Any]:
    """A chain of ``depth`` nodes below its root, so the deepest sits at ``depth``."""
    node = _group("n")
    for _ in range(depth):
        node = _group("n", node)
    return node


def _assemble_with(side: str, tree: dict[str, Any]) -> dict[str, Any]:
    call = load_inputs(INPUTS)["kernel/build"]["outside"]
    call["trees"][0][side] = tree
    return call


def _wide(groups: int, leaves: int) -> dict[str, Any]:
    return _group(
        "scene", *[_group(f"g{n}", *[_group(f"h{m}") for m in range(leaves)]) for n in range(groups)]
    )


def _read(call: dict[str, Any]) -> Any:
    """The provider's own reading of an assemble request's ``input``, with no process in between."""
    from benchhand_kernel.provider import HOOKS, checked_input

    return checked_input(HOOKS[0], HookParamsBase.model_construct(input=call))


@pytest.mark.parametrize(
    ("side", "tree", "reason"),
    [
        ("product", _nested(289), "the tree nests deeper than 288 levels"),
        ("scene", _nested(300), "the tree nests deeper than 288 levels"),
        ("scene", _wide(150, 150), "the tree holds more than 20,000 nodes and leaves"),
    ],
    ids=["product_depth", "scene_depth", "scene_nodes"],
)
def test_an_assemble_tree_past_the_protocols_bounds_is_refused_with_invalid_params(
    side: str, tree: dict[str, Any], reason: str
) -> None:
    with pytest.raises(ProtocolError) as refused:
        _read(_assemble_with(side, tree))
    assert refused.value.code == "invalid-params"
    assert refused.value.detail["pointer"] == f"/input/trees/0/{side}"
    assert reason in refused.value.message


@pytest.mark.usefixtures("cadquery")
def test_an_assemble_tree_past_the_node_bound_is_refused_over_the_protocol(tmp_path: Path) -> None:
    kit = _kit(
        tmp_path, "kernel-cadquery", {"kernel/build": {"outside": _assemble_with("scene", _wide(150, 150))}}
    )
    with kit.ready() as (session, _):
        reply = kit.checked_call(session, "kernel/build", kit.hook_params(session, "kernel/build", "outside"))
    error = reply.message["error"]
    assert error["data"]["code"] == "invalid-params"
    assert error["data"]["detail"] == {
        "pointer": "/input/trees/0/scene",
        "schemaPath": "#/$defs/ExportTreeNode",
    }


@pytest.mark.usefixtures("cadquery")
def test_an_export_call_with_an_assemble_stage_and_trees_past_the_node_bound_drops_both_and_answers_unknown(
    tmp_path: Path,
) -> None:
    call = load_inputs(INPUTS)["kernel/export"]["outside"]
    call["stage"] = "assemble"
    call["trees"] = [{"product": _wide(150, 150), "scene": _wide(150, 150)}]
    kit = _kit(tmp_path, "kernel-cadquery", {"kernel/export": {"call": call}})
    with kit.ready() as (session, _):
        reply = kit.checked_call(session, "kernel/export", kit.hook_params(session, "kernel/export", "call"))
    assert reply.message["result"]["coverage"] == {
        "status": "unknown",
        "reason": "kernel.input_missing: the STEP of LMP-0003 (9f86.step) doesn't exist",
    }
    assert reply.message["result"]["artifacts"] == []


def test_an_assemble_tree_at_the_node_bound_passes_the_preflight() -> None:
    read = _read(
        _assemble_with("scene", _wide(1, 19_998))
    )  # the root, one group and 19,998 below it: 20,000 nodes
    assert read.root.stage == "assemble"


@pytest.mark.parametrize(
    ("kernels", "held"),
    [((), "neither"), ((("cadquery", "2.8.0"), ("build123d", "0.13.0")), "cadquery, build123d")],
)
def test_no_provider_starts_without_exactly_one_kernel_installed(
    kernels: tuple[tuple[str, str], ...], held: str, tmp_path: Path
) -> None:
    site = _kernel_metadata(tmp_path / "site", *kernels)
    done = subprocess.run(
        COMMAND,
        input=b"",
        capture_output=True,
        env={**provider_environment([]), "PYTHONPATH": str(site)},
        timeout=60,
        check=False,
    )
    assert done.returncode == 1
    assert done.stdout == b""
    assert done.stderr.decode().strip() == (
        "benchhand-kernel: a kernel provider's environment holds exactly one of cadquery and build123d, "
        f"this one holds {held}"
    )


@pytest.mark.usefixtures("cadquery")
def test_a_diff_whose_input_files_are_missing_answers_an_error_row_for_each_without_a_kernel(
    tmp_path: Path,
) -> None:
    """The conformance input's diff names STEP files that don't exist: the provider serves the operation, its worker
    finds the missing file before it loads OCCT, and the part's row is an error with the finding's text."""
    kit = _kit(tmp_path, "kernel-cadquery")
    with kit.ready() as (session, _):
        reply = kit.checked_call(
            session, "kernel/inspect", kit.hook_params(session, "kernel/inspect", "outside")
        )
    assert reply.message["result"] == {
        "coverage": {"status": "unknown", "reason": "1 of 1 parts have no comparison: LMP-0003"},
        "artifacts": [],
        "output": {
            "operation": "diff",
            "kernel": {"name": "cadquery", "version": "2.8.0"},
            "rows": [
                {
                    "pn": "LMP-0003",
                    "state": "error",
                    "method": "exact",
                    "message": "kernel.input_missing: the STEP of LMP-0003 in version a (9f86.step) doesn't exist",
                }
            ],
        },
    }
