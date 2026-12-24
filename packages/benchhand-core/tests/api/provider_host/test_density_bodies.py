# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's own checks of a `solver/density` call's bodies (`providers/density.py`), against a synthetic
provider that declares the hook: the input before it is sent, and the output joined with the artifacts as the
result arrives."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.providers import HookOutcome, HookRequest, call_hook

from .support import (
    KILLED_SECONDS,
    PROTOCOL_SCHEMA,
    Session,
    assert_output_invalid,
    listing,
    manifest,
)

DENSITY = ("solver", "density")
VTU = '<?xml version="1.0"?><VTKFile type="UnstructuredGrid"/>\n'
FIELD_LISTING = listing(
    "@out/topopt/density.vtu", VTU.encode(), role="density-field", mediaType="application/vnd.kitware.vtu+xml"
)
RUN = {
    "converged": True,
    "iterations": 3,
    "compliance": [412.5, 301.2, 288.9],
    "achievedVolumeFraction": 0.4,
    "elements": 2304,
    "libraryVersion": "0.3.15",
}
REFUSAL = {"converged": False, "code": "topopt.no_support", "libraryVersion": "0.3.15"}
SUGGESTION = {"status": "unknown", "reason": "a density field is a suggestion, never a check"}
NO_SUPPORT = {"status": "fail", "reason": "topopt.no_support: load case tip holds no group"}


def density_input(tmp_path: Path, **changes: Any) -> dict[str, Any]:
    """A `SolverDensityInput` whose mesh and group map are files beside `outDir`, with `changes`."""
    mesh, group_map = tmp_path / "cache" / "mesh.msh", tmp_path / "cache" / "groups.json"
    mesh.parent.mkdir(exist_ok=True)
    mesh.write_text("$MeshFormat\n", encoding="ascii")
    group_map.write_text("{}", encoding="ascii")
    return {
        "mesh": str(mesh),
        "meshSha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        "groupMap": str(group_map),
        "material": {"eMpa": 2000.0, "nu": 0.35},
        "cases": [{"id": "tip", "held": [1], "loads": [{"group": 2, "forceN": [0.0, -100.0, 0.0]}]}],
        "keep": [],
        "volumeFraction": 0.4,
        "filterRadiusMm": 7.5,
        "maxIterations": 3,
        "field": str(tmp_path / "out" / "topopt" / "density.vtu"),
        **changes,
    }


def density_call(
    session: Callable[..., Session], tmp_path: Path, result: dict[str, Any], **changes: Any
) -> tuple[HookOutcome, Session]:
    """One `solver/density` call through `call_hook`. The synthetic provider answers with `result`'s keys in place
    of its own, and writes the field when the answer lists an artifact; `changes` change the input."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    answer = {"coverage": SUGGESTION, "artifacts": [FIELD_LISTING], "output": RUN} | result
    written = [{"op": "write", "path": "@out/topopt/density.vtu", "text": VTU}] if answer["artifacts"] else []
    config = {"reply": {"hooks": [{"kind": "solver", "id": "density"}]}, "setup": written, "result": answer}
    each = session(config, manifest(DENSITY))
    each.connection.start()
    params = {"projectRoot": str(tmp_path), "outDir": str(out), "input": density_input(tmp_path, **changes)}
    request = HookRequest(*DENSITY, params)
    return call_hook([each.connection], request).result(timeout=KILLED_SECONDS), each


def test_a_run_with_its_field_is_handed_over_as_unknown(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = density_call(session, tmp_path, {})

    assert outcome.failure is None
    assert (outcome.coverage, outcome.reason) == ("unknown", SUGGESTION["reason"])
    assert outcome.result is not None
    assert outcome.result["output"] == RUN
    assert [(each.name, each.role) for each in outcome.artifacts] == [("topopt/density.vtu", "density-field")]


def test_a_refusal_without_a_field_is_handed_over_as_a_fail(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = density_call(session, tmp_path, {"coverage": NO_SUPPORT, "output": REFUSAL, "artifacts": []})

    assert outcome.failure is None
    assert (outcome.coverage, outcome.reason) == ("fail", NO_SUPPORT["reason"])


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (
            {"artifacts": []},
            "a solver/density result with run figures lacks its density-field at the input's field: "
            "topopt/density.vtu",
        ),
        (
            {"artifacts": [FIELD_LISTING | {"role": "report"}]},
            "a solver/density result with run figures lacks its density-field at the input's field: "
            "topopt/density.vtu",
        ),
        (
            {"coverage": NO_SUPPORT, "output": REFUSAL},
            "a solver/density refusal lists a density-field, but a refusal writes no field: topopt/density.vtu",
        ),
        (
            {"coverage": {"status": "pass"}},
            "a solver/density result is a pass, but a density field is a suggestion and never a check",
        ),
    ],
    ids=[
        "a run without its field",
        "a run with its field under another role",
        "a refusal with a field",
        "a pass",
    ],
)
def test_a_result_that_breaks_a_rule_joining_output_and_artifacts_is_output_invalid(
    session: Callable[..., Session], tmp_path: Path, result: dict[str, Any], expected: str
) -> None:
    outcome, _ = density_call(session, tmp_path, result)

    assert assert_output_invalid(outcome).message == expected


def test_artifacts_of_another_role_are_held_to_the_hooks_cap_before_any_is_copied(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    """The size gate leaves a role the hook doesn't write to the rules above, but still bounds it: the field and a
    report advertised one byte past the field's 64 MiB cap together are refused before either is copied."""
    report = FIELD_LISTING | {
        "path": "@out/topopt/report.txt",
        "role": "report",
        "bytes": 64 * 1024**2 + 1 - len(VTU),
    }

    outcome, _ = density_call(session, tmp_path, {"artifacts": [FIELD_LISTING, report]})

    assert outcome.failure is not None
    assert (outcome.failure.code, outcome.failure.diagnostic) == (
        "solver.reply_too_large",
        "provider-output-invalid",
    )
    assert (outcome.coverage, outcome.artifacts, outcome.result) == ("unknown", (), None)


def test_a_result_without_output_is_output_invalid(session: Callable[..., Session], tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    config = {
        "reply": {"hooks": [{"kind": "solver", "id": "density"}]},
        "result": {"coverage": SUGGESTION},
        "result_without": ["output"],
    }
    each = session(config, manifest(DENSITY))
    each.connection.start()
    params = {"projectRoot": str(tmp_path), "outDir": str(out), "input": density_input(tmp_path)}
    outcome = call_hook([each.connection], HookRequest(*DENSITY, params)).result(timeout=KILLED_SECONDS)

    assert assert_output_invalid(outcome).message == "a solver/density result has no output"


def test_an_output_that_breaks_its_definition_is_output_invalid_with_its_schema_path(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, _ = density_call(session, tmp_path, {"output": RUN | {"achievedVolumeFraction": 1.5}})

    failure = assert_output_invalid(outcome)
    assert failure.pointer == "/output/achievedVolumeFraction"
    assert (
        failure.schema_path
        == f"{PROTOCOL_SCHEMA}#/$defs/SolverDensityOutput/properties/achievedVolumeFraction/maximum"
    )


def _refused_before_it_is_sent(outcome: HookOutcome, each: Session, pointer: str) -> str:
    assert outcome.failure is not None
    assert outcome.failure.code == "provider.invalid_params"
    assert outcome.failure.pointer == pointer
    assert outcome.coverage == "unknown"
    assert "solver/density" not in each.methods()
    return outcome.failure.message


def test_an_input_that_breaks_its_definition_is_refused_before_it_is_sent(
    session: Callable[..., Session], tmp_path: Path
) -> None:
    outcome, each = density_call(session, tmp_path, {}, volumeFraction=1.5)

    _refused_before_it_is_sent(outcome, each, "/input/volumeFraction")
    assert outcome.failure is not None
    assert (
        outcome.failure.schema_path
        == f"{PROTOCOL_SCHEMA}#/$defs/SolverDensityInput/properties/volumeFraction/maximum"
    )


@pytest.mark.parametrize("place", ["/project/out/density.vtu", "@out/../density.vtu", "@out"])
def test_a_field_outside_its_out_dir_is_refused_before_it_is_sent(
    session: Callable[..., Session], tmp_path: Path, place: str
) -> None:
    field = place.replace("@out", str(tmp_path / "out"))
    outcome, each = density_call(session, tmp_path, {}, field=field)

    assert _refused_before_it_is_sent(outcome, each, "/input/field") == (
        f"the solver/density input field {field} is not a plain path beneath the request's outDir"
    )


def _mesh_at_the_field(tmp_path: Path) -> dict[str, str]:
    """The mesh is the field's own path, beneath `outDir`."""
    field = tmp_path / "out" / "topopt" / "density.vtu"
    field.parent.mkdir(parents=True)
    field.write_text("$MeshFormat\n", encoding="ascii")
    return {"mesh": str(field)}


def _mesh_spelled_another_way(tmp_path: Path) -> dict[str, str]:
    """The mesh is the field's path through a `..` part."""
    (tmp_path / "out" / "topopt").mkdir(parents=True)
    return {"mesh": str(tmp_path / "out" / "topopt" / ".." / "topopt" / "density.vtu")}


def _mesh_through_a_link(tmp_path: Path) -> dict[str, str]:
    """The mesh is a link elsewhere that points at the field's path."""
    (tmp_path / "out" / "topopt").mkdir(parents=True)
    link = tmp_path / "mesh.msh"
    link.symlink_to(tmp_path / "out" / "topopt" / "density.vtu")
    return {"mesh": str(link)}


def _mesh_a_hard_link_of_the_field(tmp_path: Path) -> dict[str, str]:
    """The mesh is another name of the field's file."""
    field = tmp_path / "out" / "topopt" / "density.vtu"
    field.parent.mkdir(parents=True)
    field.write_text("$MeshFormat\n", encoding="ascii")
    other = tmp_path / "mesh.msh"
    os.link(field, other)
    return {"mesh": str(other)}


def _group_map_a_folder_above_the_field(tmp_path: Path) -> dict[str, str]:
    """The group map names a folder the field lies in."""
    return {"groupMap": str(tmp_path / "out" / "topopt")}


@pytest.mark.parametrize(
    ("layout", "source"),
    [
        (_mesh_at_the_field, "mesh"),
        (_mesh_spelled_another_way, "mesh"),
        (_mesh_through_a_link, "mesh"),
        (_mesh_a_hard_link_of_the_field, "mesh"),
        (_group_map_a_folder_above_the_field, "groupMap"),
    ],
    ids=["the same path", "through a dot-dot part", "through a link", "a hard link", "inside the group map"],
)
def test_a_field_that_is_an_input_it_reads_is_refused_before_it_is_sent(
    session: Callable[..., Session], tmp_path: Path, layout: Callable[[Path], dict[str, str]], source: str
) -> None:
    changes = layout(tmp_path)
    outcome, each = density_call(session, tmp_path, {}, **changes)

    field = tmp_path / "out" / "topopt" / "density.vtu"
    assert _refused_before_it_is_sent(outcome, each, "/input/field") == (
        f"the solver/density input field {field} is the input's {source} or lies inside it, so writing the field "
        "would replace a file the run reads"
    )
