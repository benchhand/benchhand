# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The companion's fixtures are bodies of ``contracts/serve/`` (design-v8.8-m6 §M6.2; bead bhn-bn3w.9.5).

``ui/companion/fixtures/api`` is what the page's browser and unit tests read in place of ``benchhand serve``. A fixture
that drifted from the contract would let the page pass its tests and fail on the real server, so each body is checked
here against its published schema, and the facts the schemas can't state are checked across the files: a version's
counts are the tally of its build's check rows, a compare names the versions it is between, and a version has a model
exactly when it has a kept build."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_core.preview.api_record import reading
from benchhand_core.project.explorations import concept_total
from companion_flow_support import MET, REGENERATE, capture_lamp_flow
from repo_support import CHECKOUT

ROOT = CHECKOUT / "ui" / "companion" / "fixtures"
SERVE = "https://benchhand.dev/contracts/serve/"
# The latch (every check status), the lamp (lamp-fdm's part numbers and versions, with entity changes) and the knob
# (turned parts in four materials, in the kernel's GLB shape).
PROJECTS = {"latch": ROOT, "lamp": ROOT / "lamp", "knob": ROOT / "knob"}


def _read(project: str, name: str) -> Any:
    return json.loads((PROJECTS[project] / "api" / f"{name}.json").read_text())


def _schema(name: str) -> str:
    """The contract of the fixture at ``api/<name>.json``: its route's own."""
    head = name.split("/")[0]
    if head == "parts":
        kind = "parts-index" if name.startswith("parts/index") else "part"
        return f"{SERVE}{kind}.schema.json"
    if head == "explorations" and "/" in name:
        return f"{SERVE}exploration.schema.json"
    return f"{SERVE}{head}.schema.json"


def _names(project: str) -> list[str]:
    root = PROJECTS[project] / "api"
    return sorted(each.relative_to(root).with_suffix("").as_posix() for each in root.rglob("*.json"))


CASES = [(project, name) for project in PROJECTS for name in _names(project)]


@pytest.mark.parametrize("project", PROJECTS)
def test_the_fixtures_cover_every_route_the_page_reads(project: str) -> None:
    heads = {name.split("/")[0] for name in _names(project)}
    assert heads >= {
        "project",
        "versions",
        "flow",
        "parts",
        "files",
        "checks",
        "diff",
        "requirements",
        "decisions",
        "explorations",
    }


@pytest.mark.parametrize(("project", "name"), CASES)
def test_each_fixture_is_a_valid_body_of_its_route_s_contract(project: str, name: str) -> None:
    assert violations(_schema(name), _read(project, name)) == [], (project, name)


@pytest.mark.parametrize("project", PROJECTS)
def test_a_version_s_counts_are_the_tally_of_its_build_s_check_rows_and_a_model_means_a_build(
    project: str,
) -> None:
    versions = _read(project, "versions")["versions"]
    assert any(each["build"] is not None for each in versions)
    for each in versions:
        model = PROJECTS[project] / "data" / "glb" / f"{each['version']}.glb"
        checks = PROJECTS[project] / "api" / "checks" / f"{each['version']}.json"
        assert model.is_file() == checks.is_file() == (each["build"] is not None), each["version"]
        if each["build"] is None:
            continue
        body = _read(project, f"checks/{each['version']}")
        assert body["build_commit"] == each["build"]["build_commit"]
        tally = Counter(row["status"] for row in body["checks"]["checks"])
        assert each["build"]["counts"] == {
            name: tally.get(name, 0) for name in ("pass", "fail", "warn", "unknown", "not_applicable")
        }


@pytest.mark.parametrize("project", PROJECTS)
def test_each_decision_reads_as_the_status_the_route_takes_from_its_file(project: str) -> None:
    """A decision fixture's ``status`` and ``approval`` are what ``/api/decisions`` gives for its front matter and
    body, so the page's tests never see a status a real file can't read as. The lamp holds each state the Design page
    shows: proposed, an approval that binds, and one edited after its approval."""
    decisions = _read(project, "decisions")["decisions"]
    for each in decisions:
        assert (each["status"], each["approval"]) == reading(each["decision"], each["body"]), each["path"]
    if project == "lamp":
        assert {(each["status"], each["approval"]) for each in decisions} == {
            ("proposed", "none"),
            ("accepted", "valid"),
            ("proposed", "stale"),
        }


def _explorations(project: str) -> list[dict[str, Any]]:
    listed = _read(project, "explorations")["explorations"]
    return [_read(project, f"explorations/{each['id']}") for each in listed]


@pytest.mark.parametrize("project", PROJECTS)
def test_each_exploration_is_listed_with_its_round_count_and_its_rounds_are_numbered_from_one(
    project: str,
) -> None:
    listed = _read(project, "explorations")
    assert listed["version"] == _read(project, "versions")["previous"]
    assert listed["explorations"]
    for each, body in zip(listed["explorations"], _explorations(project), strict=True):
        assert body["exploration"] == each
        assert body["version"] == listed["version"]
        assert [r["round"]["round"] for r in body["rounds"]] == list(range(1, each["rounds"] + 1))


@pytest.mark.parametrize("project", PROJECTS)
def test_each_round_shows_its_decision_s_status_and_fates_by_the_rules_of_the_route(project: str) -> None:
    """A round's ``decision_status`` is the status ``/api/decisions`` gives its decision, its fates show only for an
    accepted or rejected one, and ``chosen`` only for an accepted one, so a fixture never shows a fate the server
    would hide (a stale approval's included)."""
    status = {each["decision"]["id"]: each["status"] for each in _read(project, "decisions")["decisions"]}
    for body in _explorations(project):
        for each in body["rounds"]:
            named = each["round"].get("decision")
            assert each["decision_status"] == (status[named] if named else None), each["path"]
            assert each["fate_shown"] is (each["decision_status"] in {"accepted", "rejected"}), each["path"]
            for concept, served in zip(each["round"]["concepts"], each["concepts"], strict=True):
                assert concept["id"] == served["id"]
                expected = concept["status"] if each["fate_shown"] else None
                if each["decision_status"] != "accepted" and expected == "chosen":
                    expected = None
                assert served["fate"] == expected, (each["path"], served["id"])


@pytest.mark.parametrize("project", PROJECTS)
def test_each_concept_total_is_the_one_concept_total_works_out_and_a_missing_score_is_incomplete(
    project: str,
) -> None:
    for body in _explorations(project):
        scale = body["exploration"]["file"].get("scale", 5)
        for each in body["rounds"]:
            criteria = [(c["id"], c["weight"]) for c in each["round"].get("criteria", [])]
            for concept, served in zip(each["round"]["concepts"], each["concepts"], strict=True):
                want = concept_total(concept.get("scores", {}), criteria, scale)
                assert served["total"]["scored"] == want.scored
                assert served["total"]["of"] == want.of
                assert served["total"]["percent"] == pytest.approx(want.percent)
                assert served["incomplete"] is (want.of > 0 and want.percent is None)


def test_the_lamp_shows_a_round_of_every_fate_state_the_page_draws() -> None:
    rounds = [each for body in _explorations("lamp") for each in body["rounds"]]
    assert {(r["decision_status"], r["fate_shown"]) for r in rounds} == {
        (None, False),
        ("proposed", False),
        ("accepted", True),
    }
    concepts = [c for r in rounds for c in r["concepts"]]
    assert any(c["incomplete"] for c in concepts)
    assert any(c["sketch"] is None for c in concepts)
    assert {c["fate"] for c in concepts} >= {None, "chosen", "dropped", "merged"}


@pytest.mark.parametrize("project", PROJECTS)
def test_each_compare_names_its_two_versions_and_each_version_s_commits(project: str) -> None:
    versions = {each["version"]: each for each in _read(project, "versions")["versions"]}
    names = [name for name in _names(project) if name.startswith("diff/")]
    assert len(names) == len(versions) * (len(versions) - 1) // 2
    for name in names:
        body = _read(project, name)
        assert name == f"diff/{body['a']['version']}-{body['b']['version']}"
        for side in ("a", "b"):
            ours = versions[body[side]["version"]]
            assert body[side]["version_commit"] == ours["version_commit"]
            assert body[side]["build_commit"] == (ours["build"] or {}).get("build_commit")


@pytest.mark.parametrize("project", PROJECTS)
def test_a_compare_with_a_version_that_has_no_build_says_unknown_for_the_parts_it_holds_never_unchanged(
    project: str,
) -> None:
    for name in (each for each in _names(project) if each.startswith("diff/")):
        body = _read(project, name)
        built = body["a"]["build_commit"] is not None and body["b"]["build_commit"] is not None
        states = {row["state"] for row in body["parts"]}
        if not built:
            assert not states & {"unchanged", "changed"}, name
        # complete is false exactly when a row is unknown or an error
        assert body["complete"] is (not states & {"unknown", "error"}), name


@pytest.mark.parametrize("project", PROJECTS)
def test_the_parts_of_each_version_are_those_its_files_hold(project: str) -> None:
    for each in _read(project, "versions")["versions"]:
        parts = {
            row["pn"]
            for row in _read(project, f"parts/index@{each['version']}")["parts"]
            if row["supply"] == "make"
        }
        made = {
            Path(row["path"]).parts[1]
            for row in _read(project, f"files/{each['version']}")["files"]
            if "/" in row["path"]
        }
        assert parts == made, each["version"]
    newest = _read(project, "versions")["versions"][-1]["version"]
    assert _read(project, "parts/index") == _read(project, f"parts/index@{newest}")


def test_the_lamp_names_lmp_0004_changed_in_0_2_0_alone_and_unknown_where_a_build_holds_no_step() -> None:
    changed = _read("lamp", "diff/0.1.0-0.2.0")
    assert {row["pn"]: row["state"] for row in changed["parts"] if row["state"] != "unchanged"} == {
        "LMP-0004": "changed"
    }
    assert [(c["kind"], c["key"], c["before"], c["after"]) for c in changed["entities"]["changes"]] == [
        ("parameter", "LMP-0004/cap_wall", 3, 3.25)
    ]
    assert changed["complete"] is True
    # 0.3.0's build holds no STEP for LMP-0004: its geometry is unknown, never unchanged, and no other part is.
    for name in ("diff/0.2.0-0.3.0", "diff/0.1.0-0.3.0"):
        rows = {row["pn"]: row for row in _read("lamp", name)["parts"]}
        assert (rows["LMP-0004"]["state"], rows["LMP-0004"]["reason"]) == ("unknown", "diff.no_geometry")
        assert {pn for pn, row in rows.items() if row["state"] != "unchanged"} == {"LMP-0004"}
        assert _read("lamp", name)["complete"] is False


def test_every_part_file_of_the_lamp_holds_the_parameters_its_compare_reports() -> None:
    first, second = (_read("lamp", f"parts/LMP-0004@{v}")["part"]["parameters"] for v in ("0.1.0", "0.2.0"))
    assert {k: (first[k], second[k]) for k in first if first[k] != second[k]} == {"cap_wall": (3, 3.25)}


@pytest.mark.enable_socket
def test_the_lamp_s_flow_is_the_body_the_host_serves_for_lamp_fdm_at_specify_with_requirements_emptied(
    tmp_path: Path,
) -> None:
    """The flow the page's tests read for the lamp is the real ``GET /api/flow`` of a lamp-fdm copy at ``specify``
    whose requirements.toml is emptied: the shipped flow with each stage's phase, and both conditions out of
    ``specify`` unknown with their message and next action (bead bhn-bn3w.9.7). The browser tests of the band's
    popover and the flow view read this body, so the fixture can't drift from its producer."""
    status, body = capture_lamp_flow(tmp_path)

    assert status == 200  # noqa: PLR2004
    assert body == _read("lamp", "flow"), f"the lamp's flow fixture is stale: run `{REGENERATE}`"
    assert (
        body["current"],
        [(each["message"], each["next"], each["result"]) for each in body["conditions"]],
    ) == (
        "specify",
        [
            ("no requirement is written yet", "record.edit(requirements.toml)", "unknown"),
            ("no interface is written yet", "record.edit(interfaces.toml)", "unknown"),
        ],
    )


@pytest.mark.enable_socket
def test_the_flow_of_a_stage_whose_conditions_pass_is_a_valid_body_with_no_reason_and_the_fixture_is_its_capture(
    tmp_path: Path,
) -> None:
    """The record must load at a stage whose conditions have no reason (bead bhn-6fq7v): the real ``GET /api/flow``
    of a lamp-fdm copy at ``specify`` passes both conditions, leaves ``reason`` out (never ``null``, which the page's
    validator rejects) and is a body of the contract; ``tests/flow-met.json`` is that capture, which the
    browser test of the record's load reads."""
    status, body = capture_lamp_flow(tmp_path, emptied=False)

    assert status == 200  # noqa: PLR2004
    assert violations(f"{SERVE}flow.schema.json", body) == []
    assert [(each["result"], "reason" in each) for each in body["conditions"]] == [("pass", False)] * 2
    assert body == json.loads(MET.read_text()), f"the reasonless flow fixture is stale: run `{REGENERATE}`"
