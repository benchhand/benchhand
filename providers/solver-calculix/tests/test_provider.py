# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider as the host starts it, ``python -m benchhand_solver_calculix``, driven by the conformance kit."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from benchhand_provider.conformance import load_manifest, run_conformance
from benchhand_provider.conformance.cases import Kit
from benchhand_solver_calculix.notice import NOTICE
from conftest import COMMAND, MANIFEST, pinned_record, provider_kit, put_install, put_tools
from lock import LOCK, exported_lock

Folders = tuple[Path, Path, Path]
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


def _solve(kit: Kit) -> dict[str, Any]:
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "solver/solve")
        return kit.checked_call(session, "solver/solve", params).message["result"]


def test_the_provider_passes_the_cases_of_the_kit_that_need_no_solve_input() -> None:
    """PR-justified (about 20 s, the kit's own timers): the provider must start, negotiate and exit as the protocol
    says, and the manifest must agree with its ``initialize`` reply, before a hook or a manifest change merges."""
    report = run_conformance(COMMAND, manifest=load_manifest(MANIFEST), only=APPLICABLE_CASES)
    assert {case.name: case.status for case in report.results} == dict.fromkeys(APPLICABLE_CASES, "pass")
    assert report.exit_code == 0


def test_probe_with_both_stand_ins_on_path_is_unknown_because_the_versions_are_self_reported(
    tmp_path: Path, folders: Folders
) -> None:
    """The stand-ins print their banner whatever they are asked, as a program that isn't the tool would."""
    path, root, _ = folders
    put_tools(path)
    result = _cli(provider_kit(tmp_path, path, root), "probe")
    assert result["coverage"]["status"] == "unknown"
    assert result["coverage"]["reason"].startswith(
        "fea.solver_unverified: gmsh 5.0.0 and CalculiX 2.24 report"
    )
    output = result["output"]
    assert output["verified"] is False
    assert {name: tool["reportedVersion"] for name, tool in output["tools"].items()} == {
        "gmsh": "5.0.0",
        "ccx": "2.24",
    }
    assert {tool["versionSource"] for tool in output["tools"].values()} == {"self-reported"}
    assert output["tools"]["gmsh"]["sha256"] == hashlib.sha256((path / "gmsh").read_bytes()).hexdigest()
    assert output["tools"]["gmsh"]["place"] == "path"
    assert output["tools"]["gmsh"]["path"] == str(path / "gmsh")
    assert len(output["environmentKey"]) == 64
    assert output["missing"] == {}


def test_probe_with_a_freecad_install_reports_its_tools_and_where_they_came_from(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, _ = folders
    bin_folder = put_install(root)
    output = _cli(provider_kit(tmp_path, path, root), "probe")["output"]
    assert {
        name: (tool["reportedVersion"], tool["place"], tool["path"]) for name, tool in output["tools"].items()
    } == {
        "gmsh": ("4.15.0", "freecad", str(bin_folder / "gmsh")),
        "ccx": ("2.23", "freecad", str(bin_folder / "ccx")),
    }
    assert output["missing"] == {}


def test_probe_takes_the_tools_on_path_over_an_unpinned_install_and_names_why_it_skipped_it(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, _ = folders
    put_tools(path)
    put_install(root, record=pinned_record() | {"version": "1.2.0"})
    result = _cli(provider_kit(tmp_path, path, root), "probe")
    output = result["output"]
    assert {name: tool["place"] for name, tool in output["tools"].items()} == {"gmsh": "path", "ccx": "path"}
    reason = "it is FreeCAD 1.2.0, and the tools are taken only from FreeCAD 1.1.4"
    assert output["skippedInstalls"] == [{"folder": str(root / "1.1.4"), "reason": reason}]
    assert result["coverage"]["reason"].endswith(f"(skipped the FreeCAD install {root / '1.1.4'}: {reason})")


def test_probe_names_the_tool_at_an_unlisted_version_and_is_unknown_with_no_key(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, _ = folders
    put_tools(path, ccx="\n  This is Version 2.21\n")
    result = _cli(provider_kit(tmp_path, path, root), "probe")
    assert result["coverage"] == {
        "status": "unknown",
        "reason": "fea.solver_missing: the CalculiX on PATH is version 2.21, and the provider accepts 2.24, 2.23",
    }
    assert "environmentKey" not in result["output"]
    assert result["output"]["missing"] == {
        "ccx": {
            "code": "fea.solver_missing",
            "reason": "the CalculiX on PATH is version 2.21, and the provider accepts 2.24, 2.23",
        }
    }


def test_probe_gives_the_gpl_notice_naming_both_tools_and_where_upstream_publishes_their_source(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, _ = folders
    result = _cli(provider_kit(tmp_path, path, root), "probe")
    notice = result["output"]["notice"]
    assert notice == NOTICE
    for part in ("gmsh", "CalculiX", "GPL-2.0", "https://gmsh.info/src/", "https://www.dhondt.de/"):
        assert part in notice


def test_solve_with_no_solver_present_is_unknown_with_fea_solver_missing_and_no_artifact(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, _ = folders
    result = _solve(provider_kit(tmp_path, path, root))
    assert result["artifacts"] == []
    assert result["coverage"]["status"] == "unknown"
    assert result["coverage"]["reason"].startswith("fea.solver_missing: no gmsh (gmsh) in a FreeCAD install")


def test_solve_with_both_solvers_present_is_still_unknown_because_the_solve_is_not_built(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, _ = folders
    put_tools(path)
    result = _solve(provider_kit(tmp_path, path, root))
    assert result["coverage"]["status"] == "unknown"
    assert "isn't built" in result["coverage"]["reason"]
    assert "output" not in result or result["output"] is None


def test_the_manifest_declares_the_solve_and_mesh_hooks_and_the_probe_entry_with_a_uv_environment_and_a_lock() -> (
    None
):
    manifest = load_manifest(MANIFEST)
    assert manifest["hooks"] == [
        {"kind": "solver", "id": "solve"},
        {"kind": "solver", "id": "mesh"},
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
