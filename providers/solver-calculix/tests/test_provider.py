# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider as the host starts it, ``python -m benchhand_solver_calculix``, driven by the conformance kit."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from benchhand_contracts import violations
from benchhand_contracts.schema_ids import contract_id
from benchhand_provider.conformance import load_manifest, run_conformance
from benchhand_provider.conformance.cases import Kit
from benchhand_solver_calculix.notice import NOTICE
from conftest import COMMAND, MANIFEST, pinned_record, provider_kit, put_install, put_tools
from lock import LOCK, exported_lock

Folders = tuple[Path, Path, Path]
REPORT = contract_id("provider/probe.schema.json")
APPLICABLE_CASES = [
    "schema-refusals",
    "request-examples",
    "initialize-examples",
    "request-ids",
    "framing-recoverable",
    "framing-fatal",
    "message-limits",
    "before-initialize",
    "version-range",
    "initialize",
    "features",
    "unknown-method",
    "crash",
    "exit-in-flight",
    "shutdown",
]


def _cli(kit: Kit, command: str) -> dict[str, Any]:
    """The reply to one ``cli/run`` of ``command`` on a fresh provider."""
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "cli/run")
        params["input"] = {"command": command, "args": []}
        return kit.checked_call(session, "cli/run", params).message["result"]


def test_the_provider_passes_the_cases_of_the_kit_that_need_no_solve_input() -> None:
    """PR-justified (about 20 s, the kit's own timers): the provider must start, negotiate and exit as the protocol
    says, and the manifest must agree with its ``initialize`` reply, before a hook or a manifest change merges."""
    report = run_conformance(COMMAND, manifest=load_manifest(MANIFEST), only=APPLICABLE_CASES)
    assert {case.name: case.status for case in report.results} == dict.fromkeys(APPLICABLE_CASES, "pass")
    assert report.exit_code == 0


def _needs(output: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {need["name"]: need for need in output["needs"]}


def _shown(tmp_path: Path, place: Path) -> str:
    """``place`` as a report shows it: the kit's home folder is ``tmp_path``, and a location under it is ``~/...``."""
    return "~/" + str(place.relative_to(tmp_path))


def test_probe_with_both_stand_ins_on_path_is_ready_and_says_what_it_found(
    tmp_path: Path, folders: Folders
) -> None:
    """The stand-ins print their banner whatever they are asked, as a program that isn't the tool would: the verdict
    is ``ready`` because both ran and reported a version the provider accepts, and the report names each version and
    where it is, and is of the contract."""
    path, root, _ = folders
    put_tools(path)
    result = _cli(provider_kit(tmp_path, path, root), "probe")
    output = result["output"]
    assert violations(REPORT, output) == []
    assert result["coverage"] == {"status": "pass"}
    assert (output["provider"], output["verdict"], output["findings"]) == ("solver-calculix", "ready", [])
    assert {name: (need["state"], need["version"]) for name, need in _needs(output).items()} == {
        "gmsh": ("found", "5.0.0"),
        "ccx": ("found", "2.24"),
    }
    assert _needs(output)["gmsh"]["location"] == _shown(tmp_path, path / "gmsh")
    assert len(output["environmentKey"]) == 64


def test_probe_with_a_freecad_install_reports_its_tools_and_where_they_are(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, _ = folders
    bin_folder = put_install(root)
    output = _cli(provider_kit(tmp_path, path, root), "probe")["output"]
    assert {name: (need["version"], need["location"]) for name, need in _needs(output).items()} == {
        "gmsh": ("4.15.0", _shown(tmp_path, bin_folder / "gmsh")),
        "ccx": ("2.23", _shown(tmp_path, bin_folder / "ccx")),
    }
    assert output["verdict"] == "ready"


def test_probe_takes_the_tools_on_path_over_an_unpinned_install(tmp_path: Path, folders: Folders) -> None:
    path, root, _ = folders
    put_tools(path)
    put_install(root, record=pinned_record() | {"version": "1.2.0"})
    output = _cli(provider_kit(tmp_path, path, root), "probe")["output"]
    assert {name: need["location"] for name, need in _needs(output).items()} == {
        "gmsh": _shown(tmp_path, path / "gmsh"),
        "ccx": _shown(tmp_path, path / "ccx"),
    }


def test_probe_with_no_tool_is_missing_names_each_and_never_passes(tmp_path: Path, folders: Folders) -> None:
    path, root, _ = folders
    result = _cli(provider_kit(tmp_path, path, root), "probe")
    output = result["output"]
    assert violations(REPORT, output) == []
    assert result["coverage"]["status"] == "fail"
    assert output["verdict"] == "missing"
    assert {name: need["state"] for name, need in _needs(output).items()} == {
        "gmsh": "missing",
        "ccx": "missing",
    }
    assert {finding["code"] for finding in output["findings"]} == {"fea.solver_missing"}
    assert "environmentKey" not in output


def test_probe_names_the_tool_at_an_unlisted_version_as_missing_with_no_key_and_the_install_it_skipped(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, _ = folders
    put_tools(path, ccx="\n  This is Version 2.21\n")
    put_install(root, record=pinned_record() | {"version": "1.2.0"})
    result = _cli(provider_kit(tmp_path, path, root), "probe")
    output = result["output"]
    assert result["coverage"]["status"] == "fail"
    assert {name: need["state"] for name, need in _needs(output).items()} == {
        "gmsh": "found",
        "ccx": "missing",
    }
    (finding,) = output["findings"]
    assert finding["code"] == "fea.solver_missing"
    assert finding["message"].startswith(
        "the CalculiX on PATH is version 2.21, and the provider accepts 2.24, 2.23"
    )
    assert f"skipped the FreeCAD install {root / '1.1.4'}" in finding["message"]
    assert "environmentKey" not in output


def test_probe_gives_the_gpl_notice_naming_both_tools_and_where_upstream_publishes_their_source(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, _ = folders
    result = _cli(provider_kit(tmp_path, path, root), "probe")
    notice = result["output"]["notice"]  # the notice is there whatever the tools are
    assert notice.startswith(NOTICE)
    assert notice.endswith("neither tool was asked to mesh or solve.")  # a version is all a found tool showed
    for part in ("gmsh", "CalculiX", "GPL-2.0", "https://gmsh.info/src/", "https://www.dhondt.de/"):
        assert part in notice


def test_the_manifest_declares_the_solve_mesh_and_render_hooks_and_the_probe_entry_with_a_uv_environment_and_a_lock() -> (
    None
):
    manifest = load_manifest(MANIFEST)
    assert manifest["hooks"] == [
        {"kind": "solver", "id": "solve"},
        {"kind": "solver", "id": "mesh"},
        {"kind": "solver", "id": "render"},
        {"kind": "cli", "id": "run"},
    ]
    assert [entry["name"] for entry in manifest["cli"]] == ["probe"]
    assert manifest["environment"]["kind"] == "uv"
    assert "files" not in manifest["environment"]
    assert manifest["environment"]["lock"]["path"] == "requirements.txt"


def test_the_manifest_ships_a_lock_whose_digest_matches_its_bytes() -> None:
    digest = load_manifest(MANIFEST)["environment"]["lock"]["sha256"]
    assert digest == hashlib.sha256(LOCK.read_bytes()).hexdigest()


def test_the_lock_is_what_uv_export_writes_from_uv_lock_now() -> None:
    assert LOCK.read_text(encoding="utf-8") == exported_lock()
