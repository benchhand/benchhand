# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The outcome of a hook call, with real processes (FR-014 to FR-017, FR-065), a deadline's end through it as a value, and native Windows starting no provider (FR-069)."""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import benchhand_core.providers.deadlines as deadlines_module
import benchhand_core.providers.process as process_module
import pytest
from benchhand_contracts import Finding, validate
from benchhand_core.jobs import identity as identity_module
from benchhand_core.providers import (
    Connection,
    HookOutcome,
    HookRequest,
    ProviderFailure,
    call_hook,
    diagnostics,
    failure_finding,
    failure_findings,
    start_provider,
)
from job_support import wait_until

from .support import (
    BUILD,
    EXPORT,
    GRACE,
    KILLED_SECONDS,
    OUTPUT_INVALID,
    PROTOCOL_SCHEMA,
    SYNTHETIC,
    WAIT_SECONDS,
    Clock,
    Release,
    Session,
    assert_output_invalid,
    build_request,
    cancels,
    digest,
    hook_out_dirs,
    limits,
    listing,
    manifest,
    out_request,
    outcome_of_call,
    request_in,
    two_hooks,
)

# ---- FR-014 to FR-017, FR-065: the outcome of a hook call

FINDING_SCHEMA = "https://benchhand.dev/contracts/common/finding.schema.json"


def write(path: str, text: str) -> dict[str, str]:
    return {"op": "write", "path": path, "text": text}


def test_artifact_a_regular_file_beneath_out_dir_is_handed_over_as_a_verified_copy(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    data, nested = b"solid bracket\n", b"\x00\x01\x02"
    config = {
        "setup": [
            write("@out/a.step", "solid bracket\n"),
            {"op": "write", "path": "@out/sub/b.bin", "text": "\u0000"},
        ],
        "result": {"artifacts": [listing("@out/a.step", data), listing("@out/sub/b.bin", b"\x00")]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert outcome.failure is None
    assert outcome.coverage == "pass"
    assert [(a.name, a.size, a.sha256, a.data) for a in outcome.artifacts] == [
        ("a.step", 14, digest(data), data),
        ("sub/b.bin", 1, digest(b"\x00"), b"\x00"),
    ]
    assert nested  # keeps the literal above in one place


def test_artifact_a_symlink_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    (tmp_path / "elsewhere.bin").write_bytes(b"data")
    config = {
        "setup": [{"op": "symlink", "path": "@out/a.bin", "target": str(tmp_path / "elsewhere.bin")}],
        "result": {"artifacts": [listing("@out/a.bin", b"data")]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message.startswith("the artifact path part 'a.bin' is a link")


def test_artifact_a_path_with_a_symlinked_parent_folder_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "elsewhere" / "x.bin").write_bytes(b"data")
    config = {
        "setup": [{"op": "symlink", "path": "@out/sub", "target": str(tmp_path / "elsewhere")}],
        "result": {"artifacts": [listing("@out/sub/x.bin", b"data")]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message.startswith("the artifact path part 'sub' is a link")


def test_artifact_a_nul_in_the_path_is_refused_with_output_invalid_and_the_call_resolves(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {"result": {"artifacts": [listing("@out/a\u0000b.bin", b"data")]}}
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == (
        f"the artifact {tmp_path}/out/a\x00b.bin is not a plain path beneath the request's outDir"
    )


UNFOLD = ("cad-app", "unfold")


UNFOLD_INPUT = {"step": "/project/LMP-0007.step", "kFactor": 0.44}  # `dxf` is under each call's outDir


DXF_TEXT = "0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n"


FLAT_STEP_TEXT = "ISO-10303-21;\nEND-ISO-10303-21;\n"


DXF_WRITTEN = {  # the provider writes the DXF the input names and lists it with its role
    "setup": [write("@out/LMP-0007.dxf", DXF_TEXT)],
    "artifacts": [listing("@out/LMP-0007.dxf", DXF_TEXT.encode(), role="dxf", mediaType="image/vnd.dxf")],
}


FLAT_STEP_LISTING = listing(
    "@out/LMP-0007-flat.step", FLAT_STEP_TEXT.encode(), role="flat-step", mediaType="model/step"
)


L_BRACKET_BEND = {
    "kind": "bend",
    "direction": "up",
    "angle": 90.0,
    "innerRadius": 2.0,
    "kFactor": 0.44,
    "bendAllowance": 4.523893,
    "bendDeduction": 3.476107,
    "outsideSetback": 4.0,
}


L_BRACKET_FLAT = {  # the trial's L-bracket at K 0.44, which SheetMetal unfolds to the same flat
    "thickness": 2.0,
    "flatSize": {"x": 66.523893, "y": 20.0},
    "flatArea": 1302.203535,
    "bends": [L_BRACKET_BEND],
    "warnings": [],
}


AGREED = {"agrees": True, "problems": []}


CHECKED_FLAT = L_BRACKET_FLAT | {"kModel": "K=0.44", "readback": AGREED}  # a reply that read its own DXF back


STEEL = {
    "name": "steel",
    "rmMpa": 400.0,
    "airRadiusPct": 0.16,
    "minROverT": 0.5,
    "minROverTAlongGrain": 1.0,
    "hemAllowed": True,
}


SHARP_BEND_WARNING = {"code": "SHARP_BEND_ASSUMED_RADIUS", "message": "a sharp bend was given radius 0.5"}


def unfold_config(config: dict[str, Any]) -> dict[str, Any]:
    """The synthetic provider's config for an unfold call: it declares the hook and lists `rich-unfold`, writes the
    DXF and lists it, with `config`'s `setup`, `result` and `reply` keys in place of the defaults."""
    result = {"artifacts": DXF_WRITTEN["artifacts"]} | config.get("result", {})
    reply = {"hooks": [{"kind": "cad-app", "id": "unfold"}], "features": RICH} | config.get("reply", {})
    return {"setup": DXF_WRITTEN["setup"]} | config | {"result": result, "reply": reply}


RICH = {"required": [], "optional": ["rich-unfold"]}
OLDER = {"required": [], "optional": ["progress", "cancel"]}
"""What a provider that predates the richer input lists: no `rich-unfold`."""


def unfold_params(out: Path, **input_fields: Any) -> dict[str, Any]:
    """The params of an unfold call: the default input with `input_fields` in place, and a field given as None
    left out."""
    merged = UNFOLD_INPUT | {"dxf": str(out / "LMP-0007.dxf")} | input_fields
    given = {key: value for key, value in merged.items() if value is not None}
    return {"projectRoot": str(out.parent), "outDir": str(out), "input": given}


def unfold_call(
    session: Callable[..., Session], tmp_path: Path, config: dict[str, Any], **input_fields: Any
) -> tuple[HookOutcome, Session]:
    """One `cad-app/unfold` call through `call_hook` against a synthetic provider that declares it."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    each = session(unfold_config(config), manifest(UNFOLD))
    each.connection.start()
    request = HookRequest(*UNFOLD, unfold_params(out, **input_fields))
    return call_hook([each.connection], request).result(timeout=KILLED_SECONDS), each


def test_unfold_a_pass_with_its_flat_pattern_and_an_agreeing_readback_is_handed_over(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = unfold_call(session, tmp_path, {"result": {"output": CHECKED_FLAT}})
    assert outcome.failure is None
    assert outcome.coverage == "pass"
    assert outcome.result is not None
    assert outcome.result["output"] == CHECKED_FLAT
    assert [(each.name, each.role, each.data) for each in outcome.artifacts] == [
        ("LMP-0007.dxf", "dxf", DXF_TEXT.encode())
    ]


def test_unfold_a_pass_with_its_dxf_and_requested_flat_step_is_handed_over(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {
        "setup": [*DXF_WRITTEN["setup"], write("@out/LMP-0007-flat.step", FLAT_STEP_TEXT)],
        "result": {"output": CHECKED_FLAT, "artifacts": [*DXF_WRITTEN["artifacts"], FLAT_STEP_LISTING]},
    }
    outcome, _ = unfold_call(session, tmp_path, config, flatStep=str(tmp_path / "out" / "LMP-0007-flat.step"))
    assert outcome.failure is None
    assert outcome.coverage == "pass"
    assert [(each.name, each.role) for each in outcome.artifacts] == [
        ("LMP-0007.dxf", "dxf"),
        ("LMP-0007-flat.step", "flat-step"),
    ]


def test_unfold_a_pass_without_its_dxf_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {"setup": [], "result": {"output": L_BRACKET_FLAT, "artifacts": []}}
    outcome, _ = unfold_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == (
        "a cad-app/unfold pass lacks the artifacts its input names: dxf LMP-0007.dxf"
    )


def test_unfold_a_pass_whose_dxf_is_listed_under_another_role_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    as_report = listing("@out/LMP-0007.dxf", DXF_TEXT.encode(), role="report")
    outcome, _ = unfold_call(
        session, tmp_path, {"result": {"output": L_BRACKET_FLAT, "artifacts": [as_report]}}
    )
    assert assert_output_invalid(outcome).message == (
        "a cad-app/unfold pass lacks the artifacts its input names: dxf LMP-0007.dxf"
    )


def test_unfold_a_pass_without_its_requested_flat_step_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    flat_step = str(tmp_path / "out" / "LMP-0007-flat.step")
    outcome, _ = unfold_call(session, tmp_path, {"result": {"output": L_BRACKET_FLAT}}, flatStep=flat_step)
    assert assert_output_invalid(outcome).message == (
        "a cad-app/unfold pass lacks the artifacts its input names: flat-step LMP-0007-flat.step"
    )


@pytest.mark.parametrize(
    ("field", "place"),
    [
        ("dxf", "/project/out/LMP-0007.dxf"),  # another folder
        ("dxf", "@out/../LMP-0007.dxf"),  # a `..` part
        ("flatStep", "@out"),  # outDir itself
    ],
)
def test_unfold_an_input_destination_outside_its_out_dir_is_refused_before_it_is_sent(
    session: Callable[..., Session], tmp_path: Path, field: str, place: str
) -> None:
    destination = place.replace("@out", str(tmp_path / "out"))
    outcome, each = unfold_call(
        session, tmp_path, {"result": {"output": L_BRACKET_FLAT}}, **{field: destination}
    )
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.invalid_params"
    assert outcome.failure.pointer == f"/input/{field}"
    assert outcome.failure.message == (
        f"the cad-app/unfold input {field} {destination} is not a plain path beneath the request's outDir"
    )
    assert outcome.coverage == "unknown"
    assert "cad-app/unfold" not in each.methods()


def test_call_a_changed_out_dir_after_the_call_is_sent_changes_nothing_that_is_verified(
    session: Callable[..., Session], tmp_path: Path, release: Release
) -> None:
    out, elsewhere = tmp_path / "out", tmp_path / "elsewhere"
    out.mkdir()
    elsewhere.mkdir()
    config = release.config(
        setup=[write("@out/a.bin", "data")], result={"artifacts": [listing("@out/a.bin", b"data")]}
    )
    each = session(config)
    each.connection.start()
    params = {"projectRoot": str(tmp_path), "outDir": str(out), "input": {"hold": "h"}}
    pending = call_hook([each.connection], HookRequest("kernel", "build", params))
    params["outDir"] = str(elsewhere)  # the caller's dict, changed once the call is sent
    release.release("h")
    outcome = pending.result(timeout=KILLED_SECONDS)
    assert outcome.failure is None
    assert outcome.coverage == "pass"
    assert [(each.name, each.data) for each in outcome.artifacts] == [("a.bin", b"data")]


def test_unfold_an_older_providers_pass_without_a_readback_is_handed_over_as_unknown_its_dxf_unchecked(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    """A scalar-only reply from a provider that predates the readback stays valid, but isn't credited."""
    outcome, _ = unfold_call(session, tmp_path, {"result": {"output": L_BRACKET_FLAT}})
    assert outcome.failure is None
    assert (outcome.coverage, outcome.reason) == (
        "unknown",
        "the cad-app/unfold result has no readback, so its DXF is unchecked",
    )
    assert outcome.result is not None
    assert outcome.result["output"] == L_BRACKET_FLAT


@pytest.mark.parametrize(
    ("readback", "message"),
    [
        (
            {"agrees": True, "problems": [{"code": "units", "message": "inches"}]},
            "a cad-app/unfold readback's agrees doesn't match its problems: agrees is true with 1 problems",
        ),
        (
            {"agrees": False, "problems": []},
            "a cad-app/unfold readback's agrees doesn't match its problems: agrees is false with 0 problems",
        ),
        (
            {"agrees": False, "problems": [{"code": "units", "message": "inches"}]},
            "a cad-app/unfold pass has a DXF readback that disagrees with the flat pattern",
        ),
    ],
    ids=["agrees-with-problems", "disagrees-without-problems", "pass-that-disagrees"],
)
def test_unfold_a_pass_whose_readback_contradicts_itself_or_disagrees_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path, readback: dict[str, Any], message: str
) -> None:
    outcome, _ = unfold_call(
        session, tmp_path, {"result": {"output": L_BRACKET_FLAT | {"readback": readback}}}
    )
    assert assert_output_invalid(outcome).message == message


@pytest.mark.parametrize("status", ["pass", "unknown"])
def test_unfold_an_output_without_the_check_its_input_asked_for_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path, status: str
) -> None:
    """A provider that ignored `check`, such as an older scalar-only one, has no evidence for the rules asked for."""
    coverage = {"status": status} | ({"reason": "warned"} if status == "unknown" else {})
    outcome, _ = unfold_call(
        session,
        tmp_path,
        {"result": {"coverage": coverage, "output": CHECKED_FLAT}},
        check={"material": STEEL},
    )
    assert assert_output_invalid(outcome).message == (
        "a cad-app/unfold output lacks the check its input asked for"
    )


TOOLING = {"punch": "straight_88", "die": "V12"}


PLAN = {
    "feasible": True,
    "order": [1],
    "steps": [{"bend": 1, "flip": False, "turned": False}],
    "collisions": [],
    "unchecked": [],
    "nodes": 1,
}


def check_reply(*, plan: bool, collision_not_run: bool) -> dict[str, Any]:
    """A check block of a reply: with or without a bend plan, and with or without `DFM_TOOL_COLLISION` in
    `notRun`."""
    not_run = [{"code": "DFM_TONNAGE", "needs": "check.maxForceKn"}]
    if collision_not_run:
        not_run.append({"code": "DFM_TOOL_COLLISION", "needs": "check.tooling"})
    check = {"material": "steel", "dieV": 12.0, "findings": [], "bends": [], "notRun": not_run}
    return check | ({"sequence": PLAN} if plan else {})


@pytest.mark.parametrize(
    ("asked", "check", "message"),
    [
        (
            {"tooling": TOOLING},
            check_reply(plan=False, collision_not_run=False),
            "a cad-app/unfold check has no bend plan and doesn't list DFM_TOOL_COLLISION as not run",
        ),
        (
            {},
            check_reply(plan=True, collision_not_run=False),
            "a cad-app/unfold check has a bend plan, but its input named no tooling",
        ),
        (
            {"tooling": TOOLING},
            check_reply(plan=True, collision_not_run=True),
            "a cad-app/unfold check has a bend plan and lists DFM_TOOL_COLLISION as not run",
        ),
    ],
    ids=["tooling-but-neither-plan-nor-not-run", "plan-without-tooling", "plan-and-not-run"],
)
def test_unfold_a_check_whose_bend_plan_its_input_doesnt_account_for_is_refused_with_output_invalid(
    session: Callable[..., Session],
    tmp_path: Path,
    asked: dict[str, Any],
    check: dict[str, Any],
    message: str,
) -> None:
    """A request with `sequence` and `tooling` gets a plan or `DFM_TOOL_COLLISION` in `notRun`, and a plan comes only
    with the caller's tooling: one against tools of the provider's own is no evidence about the press brake."""
    outcome, _ = unfold_call(
        session,
        tmp_path,
        {"result": {"output": CHECKED_FLAT | {"check": check}}},
        check={"material": STEEL, "sequence": True} | asked,
    )
    assert assert_output_invalid(outcome).message == message


@pytest.mark.parametrize(
    ("asked", "plan"),
    [({"tooling": TOOLING}, True), ({"tooling": TOOLING}, False), ({}, False)],
    ids=["plan-with-tooling", "not-run-with-tooling", "not-run-without-tooling"],
)
def test_unfold_a_check_with_its_plan_or_the_collision_rule_not_run_is_handed_over(
    session: Callable[..., Session], tmp_path: Path, asked: dict[str, Any], plan: bool
) -> None:
    output = CHECKED_FLAT | {"check": check_reply(plan=plan, collision_not_run=not plan)}
    outcome, _ = unfold_call(
        session, tmp_path, {"result": {"output": output}}, check={"material": STEEL, "sequence": True} | asked
    )
    assert (outcome.failure, outcome.coverage) == (None, "pass")
    assert outcome.result is not None
    assert outcome.result["output"] == output


@pytest.mark.parametrize(
    ("fields", "needs"),
    [
        ({"kFactor": None, "kTable": [{"rOverT": 0.5, "k": 0.3}, {"rOverT": 2.0, "k": 0.4}]}, ["kTable"]),
        ({"kFactor": None, "kStandard": "din6935"}, ["kStandard"]),
        ({"check": {"material": STEEL}}, ["check"]),
        ({"kFactor": None, "kStandard": "din6935", "check": {"material": STEEL}}, ["kStandard", "check"]),
    ],
    ids=["k-table", "din-6935", "check", "din-6935-and-check"],
)
def test_unfold_the_richer_input_to_a_provider_without_rich_unfold_is_unknown_and_never_sent(
    session: Callable[..., Session], tmp_path: Path, fields: dict[str, Any], needs: list[str]
) -> None:
    """C-24: an older provider would drop what it doesn't know and unfold with a K of its own, so the call is
    UNKNOWN with `sheet.provider_outdated`, naming each field, and nothing reaches the provider."""
    config = {"reply": {"features": OLDER}, "result": {"output": CHECKED_FLAT}}
    outcome, each = unfold_call(session, tmp_path, config, **fields)
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert (outcome.failure.code, outcome.failure.detail) == ("sheet.provider_outdated", {"needs": needs})
    assert outcome.failure.message == (
        f"the provider doesn't list rich-unfold, so it can't take the cad-app/unfold input's {', '.join(needs)}; "
        "the request isn't sent"
    )
    assert "cad-app/unfold" not in each.methods()


def test_unfold_a_scalar_k_request_to_a_provider_without_rich_unfold_is_sent_and_handed_over(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {"reply": {"features": OLDER}, "result": {"output": CHECKED_FLAT}}
    outcome, each = unfold_call(session, tmp_path, config)
    assert (outcome.failure, outcome.coverage) == (None, "pass")
    assert "cad-app/unfold" in each.methods()


def integer_build(
    session: Callable[..., Session], tmp_path: Path, optional: list[str], parameters: dict[str, Any]
) -> tuple[HookOutcome, Session]:
    """One `kernel/build` `parts` call with `parameters`, through `call_hook`, to a synthetic provider that lists
    the `optional` features."""
    each = session({"reply": {"features": {"required": [], "optional": optional}}}, manifest())
    each.connection.start()
    part = {"pn": "BOX-0001", "model": "parts/BOX-0001/model.py", "parameters": parameters}
    request = build_request(stage="parts", parts=[part], workers=1)
    return call_hook([each.connection], request).result(timeout=KILLED_SECONDS), each


def test_kernel_build_an_integer_parameter_to_a_provider_without_integer_parameters_is_never_sent(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    """Bead bhn-ni4ib.43: a kernel provider that predates protocol schema 2.9.0 would read `n = 20` as `20.0`, so
    the call is UNKNOWN with `kernel.provider_outdated`, whose fix is to upgrade it, and nothing reaches it."""
    outcome, each = integer_build(
        session, tmp_path, ["progress", "cancel"], {"n": 20, "w": 2.0, "flag": True}
    )
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert (outcome.failure.code, outcome.failure.detail) == (
        "kernel.provider_outdated",
        {"parts": {"BOX-0001": ["n"]}, "fix": outcome.failure.fix},
    )
    assert str(outcome.failure.fix).startswith("upgrade the kernel provider")
    assert "kernel/build" not in each.methods()


@pytest.mark.parametrize(
    ("optional", "parameters"),
    [
        (["integer-parameters"], {"n": 20}),
        (["progress", "cancel"], {"w": 20.0, "flag": True, "v": [1.0, 2.0]}),
    ],
    ids=["integer-to-a-provider-that-lists-it", "no-integer-to-an-older-provider"],
)
def test_kernel_build_is_sent_when_the_provider_lists_integer_parameters_or_the_request_holds_no_integer(
    session: Callable[..., Session], tmp_path: Path, optional: list[str], parameters: dict[str, Any]
) -> None:
    _, each = integer_build(session, tmp_path, optional, parameters)
    assert "kernel/build" in each.wait_for_methods(3)


@pytest.mark.parametrize("optional", [["progress", "cancel"], ["step-import"]], ids=["older", "step-import"])
def test_kernel_build_of_a_part_imported_as_step_is_sent_only_to_a_provider_that_lists_step_import(
    session: Callable[..., Session], tmp_path: Path, optional: list[str]
) -> None:
    """PR #1412 review r1, P0: a kernel provider that predates protocol schema 2.24.0 drops ``modelFormat`` and
    would take the STEP file for a model.py, so the call is UNKNOWN with ``kernel.provider_outdated`` and nothing
    reaches it; one that lists ``step-import`` gets the part."""
    each = session({"reply": {"features": {"required": [], "optional": optional}}}, manifest())
    each.connection.start()
    part = {"pn": "BOX-0001", "model": "parts/BOX-0001/part.step", "modelFormat": "step"}
    request = build_request(stage="parts", parts=[part], workers=1)
    outcome = call_hook([each.connection], request).result(timeout=KILLED_SECONDS)
    if "step-import" in optional:
        assert "kernel/build" in each.wait_for_methods(3)
        return
    assert outcome.failure is not None
    assert (outcome.failure.code, outcome.failure.detail) == (
        "kernel.provider_outdated",
        {"parts": {"BOX-0001": []}, "fix": outcome.failure.fix},
    )
    assert "step-import" in str(outcome.failure.fix)
    assert "kernel/build" not in each.methods()


@pytest.mark.parametrize(
    "optional", [["step-import"], ["reach-engagement"]], ids=["older", "reach-engagement"]
)
def test_kernel_inspect_tool_reach_is_sent_only_to_a_provider_that_lists_reach_engagement(
    session: Callable[..., Session], optional: list[str]
) -> None:
    """PR #1441 review r2, P0: a kernel provider before protocol schema 2.26.0 exempts the operated part and its unit
    over the whole travel, so its valid pass could hide a collision with them: the call is UNKNOWN with
    ``kernel.provider_outdated`` and nothing reaches it. One that lists ``reach-engagement`` is asked; another
    inspection still reaches the older one."""
    inspect = ("kernel", "inspect")
    reply = {
        "hooks": [{"kind": "kernel", "id": "inspect"}],
        "features": {"required": [], "optional": optional},
    }
    each = session({"reply": reply}, manifest(inspect))
    each.connection.start()
    params = {"projectRoot": "/project", "outDir": "/project/out", "input": {"operation": "tool_reach"}}
    pending = call_hook([each.connection], HookRequest(*inspect, params))
    outcome = pending.result(timeout=KILLED_SECONDS)
    if "reach-engagement" in optional:
        assert "kernel/inspect" in each.wait_for_methods(3)
        return
    assert not pending.dispatched
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.code == "kernel.provider_outdated"
    assert "reach-engagement" in str(outcome.failure.fix)
    assert "kernel/inspect" not in each.methods()
    other = {**params, "input": {"operation": "mount_distance"}}
    call_hook([each.connection], HookRequest(*inspect, other))
    assert "kernel/inspect" in each.wait_for_methods(3)


@pytest.mark.parametrize(
    "optional",
    [["reach-engagement"], ["reach-engagement", "reach-insertion"]],
    ids=["older", "reach-insertion"],
)
def test_kernel_inspect_a_reach_whose_unit_travels_is_sent_only_to_a_provider_that_lists_reach_insertion(
    session: Callable[..., Session], optional: list[str]
) -> None:
    """Bead bhn-i1lhf: a kernel provider before protocol schema 2.36.0 drops a reach's ``unit_travels`` and meets
    the travelling part as an obstacle of its own path. A request that holds one is UNKNOWN with
    ``kernel.provider_outdated`` and never sent to it; a tool reach without the field still reaches it."""
    inspect = ("kernel", "inspect")
    reply = {
        "hooks": [{"kind": "kernel", "id": "inspect"}],
        "features": {"required": [], "optional": optional},
    }
    each = session({"reply": reply}, manifest(inspect))
    each.connection.start()
    travelling = {"operation": "tool_reach", "reaches": [{"id": "seat#0", "unit_travels": True}]}
    params = {"projectRoot": "/project", "outDir": "/project/out", "input": travelling}
    pending = call_hook([each.connection], HookRequest(*inspect, params))
    outcome = pending.result(timeout=KILLED_SECONDS)
    if "reach-insertion" in optional:
        assert "kernel/inspect" in each.wait_for_methods(3)
        return
    assert not pending.dispatched
    assert outcome.failure is not None
    assert outcome.failure.code == "kernel.provider_outdated"
    assert "reach-insertion" in str(outcome.failure.fix)
    assert "kernel/inspect" not in each.methods()
    tool = {**params, "input": {"operation": "tool_reach", "reaches": [{"id": "fasten#0"}]}}
    call_hook([each.connection], HookRequest(*inspect, tool))
    assert "kernel/inspect" in each.wait_for_methods(3)


@pytest.mark.parametrize(
    ("models", "count"),
    [({"kFactor": None}, 0), ({"kStandard": "din6935"}, 2)],
    ids=["none", "two"],
)
def test_unfold_an_input_without_exactly_one_k_model_is_refused_before_it_is_sent(
    session: Callable[..., Session], tmp_path: Path, models: dict[str, Any], count: int
) -> None:
    outcome, each = unfold_call(session, tmp_path, {"result": {"output": CHECKED_FLAT}}, **models)
    assert outcome.failure is not None
    assert (outcome.failure.code, outcome.failure.pointer) == ("provider.invalid_params", "/input")
    assert outcome.failure.message == (
        f"the cad-app/unfold input must give exactly one of kFactor, kTable, kStandard; it gives {count}"
    )
    assert "cad-app/unfold" not in each.methods()


def test_unfold_a_pass_without_output_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = unfold_call(session, tmp_path, {"result_without": ["output"]})
    assert assert_output_invalid(outcome).message == "a cad-app/unfold pass has no output"


def test_unfold_a_pass_with_flatmat_warnings_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    warned = L_BRACKET_FLAT | {"warnings": [SHARP_BEND_WARNING]}
    outcome, _ = unfold_call(session, tmp_path, {"result": {"output": warned}})
    assert assert_output_invalid(outcome).message == (
        "a cad-app/unfold pass has flatmat warnings: SHARP_BEND_ASSUMED_RADIUS"
    )


def test_unfold_a_warned_flat_reported_unknown_is_handed_over_as_unknown(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    warned = L_BRACKET_FLAT | {"warnings": [SHARP_BEND_WARNING]}
    unknown = {"status": "unknown", "reason": "SHARP_BEND_ASSUMED_RADIUS"}
    outcome, _ = unfold_call(session, tmp_path, {"result": {"coverage": unknown, "output": warned}})
    assert outcome.failure is None
    assert (outcome.coverage, outcome.reason) == ("unknown", "SHARP_BEND_ASSUMED_RADIUS")


def test_unfold_a_part_flatmat_refuses_is_a_fail_without_output(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    refused = {"status": "fail", "reason": "NOT_TWO_SKINS: the solid is not a sheet"}
    outcome, _ = unfold_call(
        session, tmp_path, {"result": {"coverage": refused}, "result_without": ["output"]}
    )
    assert outcome.failure is None
    assert (outcome.coverage, outcome.reason) == ("fail", "NOT_TWO_SKINS: the solid is not a sheet")


def test_unfold_an_output_that_breaks_its_definition_is_refused_with_its_schema_path(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    folded = L_BRACKET_FLAT | {"bends": [L_BRACKET_BEND | {"kind": "fold"}]}
    outcome, _ = unfold_call(session, tmp_path, {"result": {"output": folded}})
    failure = assert_output_invalid(outcome)
    assert failure.pointer == "/output/bends/0/kind"
    assert failure.schema_path == f"{PROTOCOL_SCHEMA}#/$defs/CadAppUnfoldBend/properties/kind/enum"


def test_unfold_an_output_field_its_definition_lacks_is_dropped(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = unfold_call(session, tmp_path, {"result": {"output": L_BRACKET_FLAT | {"svg": "x"}}})
    assert outcome.failure is None
    assert outcome.result is not None
    assert outcome.result["output"] == L_BRACKET_FLAT


def test_unfold_an_input_that_breaks_its_definition_is_refused_before_it_is_sent(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, each = unfold_call(session, tmp_path, {"result": {"output": L_BRACKET_FLAT}}, kFactor=1.5)
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.invalid_params"
    assert outcome.failure.pointer == "/input/kFactor"
    assert (
        outcome.failure.schema_path
        == f"{PROTOCOL_SCHEMA}#/$defs/CadAppUnfoldInput/properties/kFactor/maximum"
    )
    assert outcome.coverage == "unknown"
    assert "cad-app/unfold" not in each.methods()


def test_artifact_a_folder_the_host_cant_read_fails_the_call_instead_of_passing_it(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads any folder")
    locked = tmp_path / "out" / "locked"
    locked.mkdir(parents=True)
    locked.chmod(0)
    try:
        config = {
            "setup": [write("@out/a.bin", "data")],
            "result": {"artifacts": [listing("@out/a.bin", b"data")]},
        }
        outcome, _ = outcome_of_call(session, tmp_path, config)
    finally:
        locked.chmod(0o700)
    assert assert_output_invalid(outcome).message.startswith("outDir can't be listed completely")


def test_artifact_a_fifo_is_refused_with_output_invalid_and_never_blocks_the_host(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {
        "setup": [{"op": "fifo", "path": "@out/pipe"}],
        "result": {"artifacts": [listing("@out/pipe", b"")]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == f"the artifact {tmp_path}/out/pipe is not a regular file"


def test_artifact_a_path_outside_out_dir_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    (tmp_path / "other.bin").write_bytes(b"data")
    config = {"result": {"artifacts": [listing(str(tmp_path / "other.bin"), b"data")]}}
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == (
        f"the artifact {tmp_path}/other.bin is not beneath the request's outDir"
    )


def test_artifact_a_dot_dot_part_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    (tmp_path / "other.bin").write_bytes(b"data")
    config = {"result": {"artifacts": [listing("@out/../other.bin", b"data")]}}
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == (
        f"the artifact {tmp_path}/out/../other.bin is not a plain path beneath the request's outDir"
    )


def test_artifact_a_file_the_result_doesnt_list_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {
        "setup": [write("@out/a.bin", "data"), write("@out/sub/extra.bin", "more")],
        "result": {"artifacts": [listing("@out/a.bin", b"data")]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert (
        assert_output_invalid(outcome).message == "outDir holds files the result doesn't list: sub/extra.bin"
    )


@pytest.mark.parametrize(("delta", "message"), [(1, "has 4 bytes, the result lists 5"), (-1, None)])
def test_artifact_a_size_off_by_one_byte_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path, delta: int, message: str | None
) -> None:
    config = {
        "setup": [write("@out/a.bin", "data")],
        "result": {"artifacts": [listing("@out/a.bin", b"data", bytes=4 + delta)]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    expected = message or "is longer than the 3 bytes the result lists"
    assert assert_output_invalid(outcome).message == f"the artifact {tmp_path}/out/a.bin {expected}"


def test_artifact_a_wrong_sha256_is_refused_with_output_invalid(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {
        "setup": [write("@out/a.bin", "data")],
        "result": {"artifacts": [listing("@out/a.bin", b"data", sha256=digest(b"date"))]},
    }
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert assert_output_invalid(outcome).message == (
        f"the artifact {tmp_path}/out/a.bin doesn't have the sha256 the result lists"
    )


def assert_no_path_in(value: Any, path: str) -> None:
    """The text of `path` is in no field of `value`: not in its repr, nor in any string or bytes leaf of its
    dataclass fields, dicts, lists and tuples."""
    assert path not in repr(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        for each in dataclasses.fields(value):
            assert_no_path_in(getattr(value, each.name), path)
    elif isinstance(value, dict):
        for key, item in value.items():
            assert_no_path_in(key, path)
            assert_no_path_in(item, path)
    elif isinstance(value, list | tuple):
        for item in value:
            assert_no_path_in(item, path)
    elif isinstance(value, str | bytes):
        assert path.encode() not in (value if isinstance(value, bytes) else value.encode())


def test_artifact_a_file_the_provider_rewrites_after_replying_is_handed_over_as_the_verified_copy(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    go, done = tmp_path / "go", tmp_path / "rewritten"
    config = {
        "setup": [write("@out/a.bin", "original")],
        "result": {"artifacts": [listing("@out/a.bin", b"original")]},
        "after_reply": {"wait_for": str(go), "ops": [write("@out/a.bin", "tampered")], "done": str(done)},
    }
    (tmp_path / "out").mkdir()
    each = session(config)
    each.connection.start()
    pending = call_hook([each.connection], out_request(tmp_path / "out"))
    assert wait_until(pending.done)  # the reply is in, and the host has its copy
    go.touch()
    assert wait_until(done.exists)
    outcome = pending.result(timeout=KILLED_SECONDS)
    assert (tmp_path / "out" / "a.bin").read_bytes() == b"tampered"  # the provider's file changed
    [artifact] = outcome.artifacts
    assert digest(artifact.data) == digest(b"original") == artifact.sha256  # the copy the host verified
    assert artifact.data == b"original"
    assert artifact.name == "a.bin"
    # the caller never gets the artifact's path, anywhere (the provider's own output may echo outDir)
    assert_no_path_in(outcome, str(tmp_path / "out" / "a.bin"))
    assert outcome.result is not None
    assert "artifacts" not in outcome.result  # the verified copies are `outcome.artifacts`, nothing else
    assert outcome.result["coverage"] == {"status": "pass"}


def test_outcome_an_unknown_result_is_unknown_with_its_reason_and_never_a_pass(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    config = {"result": {"coverage": {"status": "unknown", "reason": "no mesh for this part"}}}
    outcome, _ = outcome_of_call(session, tmp_path, config)
    assert (outcome.coverage, outcome.reason, outcome.failure) == ("unknown", "no mesh for this part", None)


def test_outcome_an_unknown_result_without_a_reason_breaks_the_schema_and_is_unknown_with_the_failure(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = outcome_of_call(session, tmp_path, {"result": {"coverage": {"status": "unknown"}}})
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.protocol_violation"
    assert outcome.failure.message == (
        "the result of the response breaks the protocol schema at /coverage: 'reason' is a required property"
    )


def test_outcome_a_failing_result_is_fail_and_a_passing_one_is_pass(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    failing, _ = outcome_of_call(
        session, tmp_path, {"result": {"coverage": {"status": "fail", "reason": "thin"}}}
    )
    assert (failing.coverage, failing.reason) == ("fail", "thin")
    passing, _ = outcome_of_call(session, tmp_path, {})
    assert (passing.coverage, passing.reason, passing.artifacts) == ("pass", None, ())


def test_outcome_input_unsupported_is_unknown_with_its_reason_and_never_a_pass(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    error = {"code": -32006, "message": "no IGES import", "data": {"code": "input-unsupported"}}
    outcome, _ = outcome_of_call(session, tmp_path, {"hook_error": error})
    assert (outcome.coverage, outcome.reason, outcome.result) == ("unknown", "no IGES import", None)
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.input_unsupported"
    assert not outcome.failure.infrastructure


def test_outcome_a_hook_no_provider_declares_is_a_host_reported_unknown_and_nothing_is_sent(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    each = session()
    each.connection.start()
    request = HookRequest(
        "kernel", "export", {"projectRoot": "/p", "outDir": str(tmp_path / "o"), "input": {}}
    )
    outcome = call_hook([each.connection], request).result(timeout=KILLED_SECONDS)
    assert (outcome.coverage, outcome.reason) == (
        "unknown",
        "no available provider declares the hook kernel/export",
    )
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.hook_missing"
    assert each.wait_for_methods(2) == ["initialize", "initialized"]  # and no kernel/export after them


def test_outcome_a_hook_with_no_provider_at_all_is_unknown_with_hook_missing(tmp_path: Path) -> None:
    outcome = call_hook([], out_request(tmp_path / "out")).result()
    assert (outcome.coverage, outcome.reason) == (
        "unknown",
        "no available provider declares the hook kernel/build",
    )
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.hook_missing"


def test_outcome_a_provider_that_isnt_started_is_not_available(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    each = session()  # never started: it declares nothing yet
    outcome = call_hook([each.connection], out_request(tmp_path / "out")).result()
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.hook_missing"


def test_outcome_external_missing_keeps_the_providers_fix(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = outcome_of_call(session, tmp_path, {"fault": "hook-error"})
    assert outcome.coverage == "unknown"
    failure = outcome.failure
    assert failure is not None
    assert (failure.code, failure.fix, failure.message) == (
        "provider.external_missing",
        "install it",
        "FreeCAD is missing",
    )
    finding = failure_finding(failure, "synthetic", "kernel", "build")
    assert (finding.code, finding.action, finding.subject) == (
        "provider.external_missing",
        "install it",
        "synthetic:kernel/build",
    )


def test_outcome_a_missing_system_command_is_a_spawn_failure_that_names_it(tmp_path: Path) -> None:
    result = start_provider(manifest(), ["benchhand-no-such-program"], project_root=tmp_path)
    assert isinstance(result, ProviderFailure)
    assert result.code == "infra.provider.spawn_failed"
    assert result.diagnostic == "provider-spawn-failed"
    assert result.message.startswith("can't start the provider 'benchhand-no-such-program': ")
    assert result.infrastructure


def test_outcome_start_failure_of_a_provider_that_answers_wrongly_is_a_value_with_the_provider_stopped(
    tmp_path: Path,
) -> None:
    config = json.dumps({"log": str(tmp_path / "log"), "fault": "exit"})
    result = start_provider(manifest(), [sys.executable, str(SYNTHETIC), config], project_root=tmp_path)
    assert isinstance(result, ProviderFailure)
    assert (result.code, result.stderr_tail) == ("infra.provider.exited", b"boom\n")


def test_outcome_a_started_provider_is_a_connection_that_calls_hooks(tmp_path: Path) -> None:
    config = json.dumps({"log": str(tmp_path / "log")})
    result = start_provider(manifest(), [sys.executable, str(SYNTHETIC), config], project_root=tmp_path)
    assert isinstance(result, Connection)
    try:
        (tmp_path / "out").mkdir()
        outcome = call_hook([result], out_request(tmp_path / "out")).result(timeout=KILLED_SECONDS)
        assert outcome.coverage == "pass"
    finally:
        result.close()


def failure_of(kind: str, tmp_path: Path, session: Callable[..., Session]) -> ProviderFailure:
    """A failure of each family, made on the production path."""
    if kind == "exit-on-hook":
        outcome, _ = outcome_of_call(session, tmp_path, {"fault": "exit-on-hook"})
    elif kind == "stray-on-hook":
        outcome, _ = outcome_of_call(session, tmp_path, {"fault": "stray-on-hook"})
    elif kind == "hook-error":
        outcome, _ = outcome_of_call(session, tmp_path, {"fault": "hook-error"})
    elif kind == "output-invalid":
        outcome, _ = outcome_of_call(
            session, tmp_path, {"result": {"artifacts": [listing("/nowhere/a", b"")]}}
        )
    elif kind == "undeclared":
        outcome = call_hook([], out_request(tmp_path / "out")).result()
    else:
        each = session({"fault": "hang"}, initialize_seconds=0.3)
        with pytest.raises(ProviderFailure) as raised:
            each.connection.start()
        return raised.value
    assert outcome.failure is not None
    return outcome.failure


FAILURES = [
    ("exit-on-hook", "infra.provider.exited"),
    ("stray-on-hook", "infra.provider.protocol_violation"),
    ("output-invalid", OUTPUT_INVALID),
    ("hang", "infra.provider.timeout"),
    ("hook-error", "provider.external_missing"),
    ("undeclared", "provider.hook_missing"),
]


@pytest.mark.parametrize(("kind", "code"), FAILURES)
def test_failure_every_start_and_transport_failure_is_infra_provider_and_every_other_code_is_provider(
    session: Callable[..., Session], tmp_path: Path, kind: str, code: str
) -> None:
    failure = failure_of(kind, tmp_path, session)
    assert failure.code == code
    assert failure.infrastructure == code.startswith("infra.provider.")
    assert code.startswith("infra.provider." if failure.infrastructure else "provider.")


@pytest.mark.parametrize(("kind", "code"), FAILURES)
def test_failure_every_provider_failure_is_a_finding_that_validates_with_a_subject_and_no_path(
    session: Callable[..., Session], tmp_path: Path, kind: str, code: str
) -> None:
    failure = failure_of(kind, tmp_path, session)
    for subject, parts in (("synthetic", ()), ("synthetic:kernel/build", ("kernel", "build"))):
        finding = failure_finding(failure, "synthetic", *parts)
        document = finding.model_dump(mode="json", exclude_none=True, by_alias=True)
        validate(FINDING_SCHEMA, document)
        assert (document["code"], document["severity"], document["subject"]) == (code, "error", subject)
        assert "path" not in document
        assert "argument" not in document
        assert "host_path" not in document


def test_failure_a_finding_carries_the_schema_path_and_the_stderr_tail_in_its_message() -> None:
    failure = ProviderFailure(
        "provider-protocol-violation",
        "infra.provider.protocol_violation",
        "the result breaks the protocol schema at /coverage",
        schema_path=f"{PROTOCOL_SCHEMA}#/x",
        stderr_tail=b"boom\n",
    )
    finding = failure_finding(failure, "synthetic")
    assert finding.message == (
        f"the result breaks the protocol schema at /coverage (schema path {PROTOCOL_SCHEMA}#/x)\n"
        "the provider's standard error ended with:\nboom\n"
    )
    assert isinstance(finding, Finding)


def test_failure_a_hook_no_provider_declares_has_a_finding_with_the_hook_as_its_subject() -> None:
    failure = call_hook([], out_request(Path("/p/out"))).result().failure
    assert failure is not None
    assert failure_finding(failure, None, "kernel", "build").subject == "host:kernel/build"


def test_failure_the_start_and_transport_failures_come_first_among_the_findings(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    missing = failure_of("hook-error", tmp_path, session)
    exited = failure_of("exit-on-hook", tmp_path, session)
    codes = [finding.code for finding in failure_findings([missing, exited], "synthetic")]
    assert codes == ["infra.provider.exited", "provider.external_missing"]


@pytest.mark.parametrize(
    "kind", ["exit-on-hook", "stray-on-hook", "hook-error", "undeclared", "output-invalid"]
)
def test_failure_no_provider_failure_escapes_a_call_as_an_exception(
    session: Callable[..., Session], tmp_path: Path, kind: str
) -> None:
    failure = failure_of(kind, tmp_path, session)  # the call, `.result()` and the conversion raise nothing
    assert isinstance(failure, ProviderFailure)


def test_failure_a_call_on_a_closed_connection_is_an_outcome_and_not_an_exception(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    each = session()
    each.connection.start()
    each.connection.close()
    outcome = call_hook([each.connection], out_request(tmp_path / "out")).result(timeout=KILLED_SECONDS)
    assert outcome.coverage == "unknown"
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.exited"


def test_outcome_a_request_that_still_waits_is_cancelled_with_nothing_sent_and_the_one_in_flight_is_untouched(
    session: Callable[..., Session], release: Release, tmp_path: Path
) -> None:
    each = session(release.config(**limits(1)))
    each.connection.start()
    running_call = call_hook([each.connection], request_in(0, hold="h0"))
    waiting = call_hook([each.connection], request_in(1, hold="h1"))
    assert waiting.cancel()
    assert cancels(each) == []  # nothing went to the provider for the waiting one
    cancelled = waiting.result(timeout=WAIT_SECONDS)
    assert (cancelled.coverage, cancelled.failure.code if cancelled.failure else None) == (
        "unknown",
        "provider.request_cancelled",
    )
    release.release("h0")
    assert running_call.result(timeout=WAIT_SECONDS).coverage == "pass"
    assert hook_out_dirs(each) == ["/project/out/0"]


def test_outcome_cancelling_a_sent_request_cancels_it_at_the_provider_and_ends_it_cancelled_within_the_grace(
    session: Callable[..., Session], release: Release, tmp_path: Path, clock: Clock
) -> None:
    each = session(release.config(), deadlines=clock.deadlines)
    each.connection.start()
    pending = call_hook([each.connection], held_out_request(tmp_path, BUILD, on_cancel="cancelled"))
    assert wait_until(lambda: "kernel/build" in each.methods())  # the request is on the wire
    assert pending.cancel()
    outcome = pending.result(timeout=WAIT_SECONDS)  # on a clock that never moves: the provider's answer
    assert (outcome.coverage, outcome.failure.code if outcome.failure else None) == (
        "unknown",
        "provider.request_cancelled",
    )
    assert cancels(each) == [2]  # initialize is 1, the hook 2
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0.3)  # the provider answered in the grace and was not killed
    assert not pending.cancel()  # the request is over


def test_failure_every_host_diagnostic_and_provider_reason_derives_a_registered_finding_code() -> None:
    from benchhand_core.codes import CODES

    infra = sorted(diagnostics.finding_code(name, infra=True) for name in diagnostics.HOST_DIAGNOSTICS)
    assert infra == [
        "infra.provider.busy",
        "infra.provider.declaration_mismatch",
        "infra.provider.environment_failed",
        "infra.provider.exited",
        "infra.provider.output_invalid",
        "infra.provider.protocol_violation",
        "infra.provider.spawn_failed",
        "infra.provider.timeout",
    ]
    reasons = [
        diagnostics.finding_code(name, infra=False)
        for name in (
            diagnostics.HOOK_MISSING,
            diagnostics.INPUT_UNSUPPORTED,
            diagnostics.EXTERNAL_MISSING,
            diagnostics.REQUEST_CANCELLED,
            diagnostics.INTERNAL_ERROR,
        )
    ]
    assert reasons == [
        "provider.hook_missing",
        "provider.input_unsupported",
        "provider.external_missing",
        "provider.request_cancelled",
        "provider.internal_error",
    ]
    assert not [code for code in (*infra, *reasons) if code not in CODES]


# ---- FR-019 to FR-021, FR-065: a deadline's end through the hook outcome, as a value


def held_out_request(tmp_path: Path, kind_and_id: tuple[str, str], **input_fields: Any) -> HookRequest:
    """A held request whose `outDir` is a real folder beneath `tmp_path`, named after its hook."""
    out = tmp_path / f"out-{kind_and_id[1]}"
    out.mkdir(exist_ok=True)
    params = {"projectRoot": str(tmp_path), "outDir": str(out), "input": {"hold": "never", **input_fields}}
    return HookRequest(*kind_and_id, params)


def test_outcome_a_timeout_and_the_kill_after_its_grace_resolve_to_unknown_outcomes_and_raise_nothing(
    session: Callable[..., Session], release: Release, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deadlines_module, "CANCEL_GRACE_SECONDS", 0.5)
    config, declared = two_hooks(release, 4, build=60, export=1)
    each = session(config, declared)
    each.connection.start()
    other = call_hook([each.connection], held_out_request(tmp_path, BUILD))
    hung = call_hook([each.connection], held_out_request(tmp_path, EXPORT))
    own, displaced = hung.result(timeout=KILLED_SECONDS), other.result(timeout=KILLED_SECONDS)
    for outcome, diagnostic in ((own, "provider-timeout"), (displaced, "provider-exited")):
        assert outcome.failure is not None
        assert (outcome.coverage, outcome.failure.diagnostic) == ("unknown", diagnostic)
        assert outcome.failure.infrastructure
        assert (outcome.result, outcome.artifacts) == (None, ())
    assert each.process.wait(0) != 0  # the grace ran out and the group was killed


@pytest.mark.parametrize("linked", [False, True], ids=["regular", "symlink"])
def test_outcome_a_reply_accepted_during_the_grace_has_its_artifacts_verified(
    session: Callable[..., Session], release: Release, tmp_path: Path, linked: bool
) -> None:
    (tmp_path / "elsewhere.bin").write_bytes(b"data")
    made = (
        {"op": "symlink", "path": "@out/a.bin", "target": str(tmp_path / "elsewhere.bin")}
        if linked
        else write("@out/a.bin", "data")
    )
    config = release.config(setup=[made], result={"artifacts": [listing("@out/a.bin", b"data")]})
    each = session(config, manifest(timeouts={"kernel/build": 1}))
    each.connection.start()
    request = held_out_request(tmp_path, BUILD, on_cancel="result", cancel_delay=0.5)
    outcome = call_hook([each.connection], request).result(timeout=GRACE + 3.0)
    assert cancels(each) == [2]  # the reply came after the cancel, within the grace
    if linked:
        assert assert_output_invalid(outcome).message.startswith("the artifact path part 'a.bin' is a link")
    else:
        assert (outcome.failure, outcome.coverage) == (None, "pass")
        assert [(a.name, a.data) for a in outcome.artifacts] == [("a.bin", b"data")]
    with pytest.raises(subprocess.TimeoutExpired):
        each.process.wait(0.1)  # a provider that answered within the grace is not killed


# ---- FR-069: native Windows starts no provider (R18)


@pytest.fixture
def native_windows(monkeypatch: pytest.MonkeyPatch) -> list[Sequence[str]]:
    """The platform patched to native Windows, and the supervisor spawn replaced by one that records its command
    and fails the test. The list holds the commands it was asked to start."""
    spawned: list[Sequence[str]] = []

    def spawn(command: Sequence[str], **_: Any) -> None:
        spawned.append(command)
        raise AssertionError("a provider was started on native Windows")

    monkeypatch.setattr(identity_module, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(identity_module.sys, "platform", "win32")
    monkeypatch.setattr(process_module, "SupervisedProcess", spawn)
    return spawned


def test_windows_start_provider_starts_no_process(
    native_windows: list[Sequence[str]], tmp_path: Path
) -> None:
    result = start_provider(manifest(), [sys.executable, str(SYNTHETIC), "{}"], project_root=tmp_path)
    assert isinstance(result, ProviderFailure)
    assert result.code == "infra.provider.platform_unsupported"
    assert native_windows == []


def test_windows_hook_call_starts_no_process(native_windows: list[Sequence[str]], tmp_path: Path) -> None:
    call_hook([], out_request(tmp_path / "out")).result()
    assert native_windows == []


def test_windows_hook_call_is_unknown_with_platform_unsupported(
    native_windows: list[Sequence[str]], tmp_path: Path
) -> None:
    outcome = call_hook([], out_request(tmp_path / "out")).result()
    assert outcome.coverage == "unknown"
    assert outcome.result is None
    assert outcome.failure is not None
    assert outcome.failure.code == "infra.provider.platform_unsupported"
    assert outcome.failure.infrastructure
    assert (
        outcome.reason
        == "providers don't run natively on this platform: process groups are POSIX only; win32 has none"
    )


def test_windows_finding_fix_names_the_container(native_windows: list[Sequence[str]], tmp_path: Path) -> None:
    outcome = call_hook([], out_request(tmp_path / "out")).result()
    assert outcome.failure is not None
    finding = failure_finding(outcome.failure, None, "kernel", "build")
    assert finding.code == "infra.provider.platform_unsupported"
    assert finding.action == "benchhand mcp --container"
