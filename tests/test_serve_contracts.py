# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""contracts/serve: the read API's route bodies and events (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31).

Every route has a published contract whose examples validate in Python and in the generated Ajv validator, the
generated docs name each route, and the bodies that could read as a pass without one are refused: a compare
part with no answer or with no kept build, a compare whose entity diff names other versions, a requirement credited
without requirements_met's pass, a checks summary that contradicts its rows, and an event the stream doesn't send.
"""

from __future__ import annotations

import copy
import functools
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from ajv_support import ajv_calls
from benchhand_contracts import violations
from contracts_gen.docs import render_index
from contracts_gen.sources import SCHEMAS_OUT, TYPESCRIPT_OUT, load_contracts

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVE = "https://benchhand.dev/contracts/serve/"
ROUTES = {
    "serve/project": "GET /api/project",
    "serve/versions": "GET /api/versions",
    "serve/parts-index": "GET /api/parts/index",
    "serve/part": "GET /api/parts/<PN>",
    "serve/checks": "GET /api/checks/<V>",
    "serve/flow": "GET /api/flow",
    "serve/decisions": "GET /api/decisions",
    "serve/requirements": "GET /api/requirements",
    "serve/interfaces": "GET /api/interfaces",
    "serve/bom": "GET /api/bom",
    "serve/files": "GET /api/files/<V>",
    "serve/diff": "GET /api/diff/<A>-<B>",
    "serve/events": "GET /api/events (text/event-stream)",
    "serve/error": "any /api/ route, status 400, 404, 405, 500 or 503",
}
EVENT_TYPES = [
    "version.saved",
    "build.queued",
    "build.started",
    "build.finished",
    "build.attached",
    "build.failed",
    "release.composed",
    "flow.stage_changed",
    "resync",
]


@functools.cache
def _serve_contracts() -> dict[str, Any]:
    return {c.stem: c for c in load_contracts(REPO_ROOT / SCHEMAS_OUT) if c.stem.startswith("serve/")}


def _fixture(stem: str) -> list[dict[str, Any]]:
    path = files("benchhand_contracts") / "examples" / f"{stem}.examples.json"
    return json.loads(path.read_text())["cases"]


def _example(stem: str, index: int = 0) -> dict[str, Any]:
    root = f"{SERVE}{stem.removeprefix('serve/')}.schema.json"
    (case,) = (case for case in _fixture(stem) if case["schema_id"] == root)
    return copy.deepcopy(case["valid"][index])


def _refused(stem: str, instance: Any) -> bool:
    return bool(violations(f"{SERVE}{stem.removeprefix('serve/')}.schema.json", instance))


def test_every_route_body_has_a_contract_that_names_its_route() -> None:
    contracts = _serve_contracts()
    routed = {stem: c.schema["x-route"] for stem, c in contracts.items() if "x-route" in c.schema}
    assert routed == ROUTES


def test_the_generated_docs_index_lists_each_route() -> None:
    index = render_index(list(_serve_contracts().values()))
    for stem, route in ROUTES.items():
        assert f"]({stem}.md): `contracts/{stem}.tsp`, version `0.1.0`, route `{route}`" in index


def test_the_examples_validate_in_python_and_in_ajv_and_the_fixtures_are_refused_by_both() -> None:
    calls: list[tuple[Path, str, Any]] = []
    expected: list[bool] = []
    for stem in sorted(_serve_contracts()):
        module = REPO_ROOT / TYPESCRIPT_OUT / f"{stem}.validate.js"
        for case in _fixture(stem):
            export = "validate" + (
                case["schema_id"].split("#/$defs/")[1] if "#/$defs/" in case["schema_id"] else ""
            )
            assert case["valid"], case["schema_id"]
            for instance in case["valid"]:
                assert violations(case["schema_id"], instance) == [], case["schema_id"]
                calls.append((module, export, instance))
                expected.append(True)
            for fixture in case["invalid"]:
                assert violations(case["schema_id"], fixture["instance"]), case["schema_id"]
                calls.append((module, export, fixture["instance"]))
                expected.append(False)
    assert len(calls) > len(ROUTES)
    assert ajv_calls(calls) == expected


def test_a_compare_part_with_no_answer_reads_unknown_with_its_reason() -> None:
    compare = _example("serve/diff", 1)
    assert {row["reason"] for row in compare["parts"]} == {"diff.no_geometry"}
    assert compare["complete"] is False
    assert not _refused("serve/diff", compare)


@pytest.mark.parametrize("reason", ["diff.budget_exceeded", "diff.no_geometry", "diff.provider_failed"])
def test_each_unknown_reason_is_accepted_when_both_sides_are_built(reason: str) -> None:
    compare = _example("serve/diff", 1)
    compare["b"]["build_commit"] = "5" * 40
    compare["parts"][0]["reason"] = reason
    assert not _refused("serve/diff", compare)


def test_a_compare_with_an_unknown_part_is_never_complete() -> None:
    compare = _example("serve/diff", 1)
    compare["complete"] = True
    assert _refused("serve/diff", compare)


def test_an_unknown_part_without_its_reason_is_refused() -> None:
    compare = _example("serve/diff", 1)
    del compare["parts"][0]["reason"]
    assert _refused("serve/diff", compare)


@pytest.mark.parametrize("reason", ["budget", "provider_failed", "diff.unchanged"])
def test_an_unknown_reason_outside_the_compares_three_is_refused(reason: str) -> None:
    compare = _example("serve/diff", 1)
    compare["parts"][0]["reason"] = reason
    assert _refused("serve/diff", compare)


def test_a_part_without_geometry_can_not_read_unchanged_without_a_method() -> None:
    compare = _example("serve/diff", 1)
    compare["parts"][0] = {"pn": "LMP-0001", "state": "unchanged"}
    assert _refused("serve/diff", compare)


def test_a_changed_part_gives_its_volumes_and_the_entity_diff_its_parameter() -> None:
    compare = _example("serve/diff", 0)
    (changed,) = (row for row in compare["parts"] if row["state"] == "changed")
    assert (changed["pn"], changed["method"], changed["b_only_mm3"]) == ("LMP-0004", "exact", 2410.25)
    assert [(c["key"], c["before"], c["after"]) for c in compare["entities"]["changes"]] == [
        ("LMP-0004/wall", 1.6, 2)
    ]


def _unbuilt_compare_read_unchanged() -> dict[str, Any]:
    """The second compare, B with no kept build, whose two unknown rows read unchanged by hash, and complete."""
    compare = _example("serve/diff", 1)
    assert compare["b"]["build_commit"] is None
    compare["parts"] = [{"pn": row["pn"], "state": "unchanged", "method": "hash"} for row in compare["parts"]]
    compare["complete"] = True
    return compare


def test_with_no_kept_build_an_unchanged_by_hash_answer_is_refused() -> None:
    assert _refused("serve/diff", _unbuilt_compare_read_unchanged())


@pytest.mark.parametrize("side", ["a", "b"])
@pytest.mark.parametrize(
    "row",
    [
        {
            "pn": "LMP-0004",
            "state": "changed",
            "method": "exact",
            "shared_mm3": 1.0,
            "a_only_mm3": 0.0,
            "b_only_mm3": 0.0,
        },
        {"pn": "LMP-0004", "state": "error", "method": "exact", "message": "the partition failed"},
        {
            "pn": "LMP-0004",
            "state": "unknown",
            "method": "unknown",
            "reason": "diff.budget_exceeded",
            "message": "m",
        },
    ],
)
def test_with_no_kept_build_no_comparison_answer_is_accepted(side: str, row: dict[str, Any]) -> None:
    compare = _example("serve/diff", 1)
    compare["a"]["build_commit"], compare["b"]["build_commit"] = "3" * 40, "5" * 40
    compare[side]["build_commit"] = None
    compare["parts"][1] = row
    assert _refused("serve/diff", compare)


def test_with_no_kept_build_the_added_and_removed_parts_are_still_given() -> None:
    compare = _example("serve/diff", 1)
    compare["parts"] = [{"pn": "LMP-0001", "state": "removed"}, {"pn": "LMP-0009", "state": "added"}]
    compare["complete"] = True
    assert not _refused("serve/diff", compare)


def test_a_common_part_the_budget_did_not_reach_reads_unknown_never_approximate() -> None:
    compare = _example("serve/diff", 0)
    exact = compare["parts"][1]
    compare["parts"][1] = {**exact, "method": "approximate", "pitch_mm": 0.5}
    compare["complete"] = False
    assert _refused("serve/diff", compare)
    compare["parts"][1] = {
        "pn": "LMP-0004",
        "state": "unknown",
        "method": "unknown",
        "reason": "diff.budget_exceeded",
        "message": "the 25 s budget ran out during LMP-0004's exact partition",
    }
    assert not _refused("serve/diff", compare)
    compare["complete"] = True
    assert _refused("serve/diff", compare)


@pytest.mark.parametrize(
    "to",
    [{"version": "@working"}, {"version": "0.2.0", "version_commit": "6" * 40}],
    ids=["working", "another-commit"],
)
def test_the_entity_diff_can_not_name_other_sides_than_the_compare(to: dict[str, Any]) -> None:
    assert _refused("serve/diff", _entities_to(to))


@pytest.mark.parametrize("version", ["@working", "working"])
def test_a_compare_side_is_a_saved_version(version: str) -> None:
    compare = _example("serve/diff", 0)
    compare["b"]["version"] = version
    assert _refused("serve/diff", compare)


def _evaluated(index: int) -> dict[str, Any]:
    """REQ-004 (waived), REQ-007 (credited) or REQ-101 (not credited) of the evaluated example, alone in its body."""
    body = _example("serve/requirements", 1)
    body["requirements"] = [body["requirements"][index]]
    return body


REQ_101 = 2


def _evaluation(status: str, subject: str = "REQ-101") -> dict[str, Any]:
    return {
        "milestone": "release",
        "check": "requirements_met",
        "subject": subject,
        "status": status,
        "message": f"requirements_met: {status}",
    }


def test_a_passing_60_g_mass_target_is_not_credited_against_a_50_g_requirement() -> None:
    body = _evaluated(REQ_101)
    (requirement,) = body["requirements"]
    assert requirement["requirement"]["limit"] == {"max": 50, "unit": "g"}
    (pair,) = requirement["pairs"]
    assert (pair["result"]["status"], pair["result"]["measured"]["value"]) == ("pass", 60)
    assert requirement["outcome"]["credit"] == "not_credited"
    assert not _refused("serve/requirements", body)


@pytest.mark.parametrize(
    "outcome",
    [
        {"credit": "credited"},
        {"credit": "credited", "evaluation": "raw"},
        {"credit": "credited", "evaluation": _evaluation("fail")},
        {"credit": "credited", "evaluation": _evaluation("unknown")},
        {"credit": "credited", "evaluation": {**_evaluation("pass"), "milestone": "build"}},
    ],
    ids=["no-evaluation", "raw-mass-target-pass", "evaluator-fail", "evaluator-unknown", "not-release"],
)
def test_req_101_is_never_credited_from_its_raw_passing_result(outcome: dict[str, Any]) -> None:
    body = _evaluated(REQ_101)
    (requirement,) = body["requirements"]
    if outcome.get("evaluation") == "raw":
        outcome = {**outcome, "evaluation": requirement["pairs"][0]["result"]}
    requirement["outcome"] = outcome
    assert _refused("serve/requirements", body)


def _two_pairs(outcome: dict[str, Any]) -> dict[str, Any]:
    body = _evaluated(REQ_101)
    (requirement,) = body["requirements"]
    requirement["pairs"].append({"check": "mass_target", "subject": "LMP-0005", "result": None})
    requirement["outcome"] = outcome
    return body


def test_a_required_pair_with_no_result_leaves_the_requirement_unknown_even_when_the_other_passes() -> None:
    unknown = {
        "credit": "unknown",
        "reason": "check.not_run",
        "message": "LMP-0005 has no mass_target result",
        "evaluation": {**_evaluation("unknown"), "reason": "check.not_run"},
    }
    assert not _refused("serve/requirements", _two_pairs(unknown))
    assert _refused(
        "serve/requirements", _two_pairs({"credit": "credited", "evaluation": _evaluation("pass")})
    )


def test_a_waived_unknown_stays_distinct_from_measured_credit() -> None:
    body = _evaluated(0)
    (requirement,) = body["requirements"]
    assert requirement["outcome"]["credit"] == "waived"
    assert not _refused("serve/requirements", body)
    requirement["outcome"]["credit"] = "credited"
    assert _refused("serve/requirements", body)
    requirement["outcome"] = {
        "credit": "waived",
        "evaluation": _evaluation("pass", "REQ-004"),
        "waiver_reason": "r",
    }
    assert _refused("serve/requirements", body)


def test_a_fail_is_never_waived() -> None:
    body = _evaluated(0)
    (requirement,) = body["requirements"]
    requirement["pairs"][0]["result"] = {**requirement["pairs"][0]["result"], "status": "fail"}
    del requirement["pairs"][0]["result"]["reason"]
    assert _refused("serve/requirements", body)


def test_a_credited_requirement_with_evaluator_pass_is_accepted() -> None:
    body = _evaluated(1)
    assert body["requirements"][0]["outcome"]["credit"] == "credited"
    assert not _refused("serve/requirements", body)


@pytest.mark.parametrize("change", ["no-pairs", "no-quantity"])
def test_a_requirement_with_nothing_to_measure_is_never_credited(change: str) -> None:
    body = _evaluated(1)
    (requirement,) = body["requirements"]
    if change == "no-pairs":
        requirement["pairs"] = []
    else:
        del requirement["requirement"]["quantity"]
    assert _refused("serve/requirements", body)


def test_until_requirements_met_exists_every_requirement_reads_unknown_with_its_reason() -> None:
    body = _example("serve/requirements", 0)
    assert {(r["outcome"]["credit"], r["outcome"]["reason"]) for r in body["requirements"]} == {
        ("unknown", "requirement.not_evaluated")
    }
    assert not _refused("serve/requirements", body)
    del body["requirements"][0]["outcome"]["reason"]
    assert _refused("serve/requirements", body)


def test_with_no_kept_build_a_requirement_can_not_be_credited_nor_hold_a_result() -> None:
    body = _evaluated(1)
    body["build_commit"] = None
    assert _refused("serve/requirements", body)
    (requirement,) = body["requirements"]
    requirement["outcome"] = {"credit": "unknown", "reason": "serve.not_built", "message": "no kept build"}
    assert _refused("serve/requirements", body)
    requirement["pairs"][0]["result"] = None
    assert not _refused("serve/requirements", body)


def test_the_authors_met_status_alone_never_gives_credit() -> None:
    body = _example("serve/requirements", 0)
    requirement = body["requirements"][1]
    assert (requirement["requirement"]["status"], requirement["pairs"]) == ("met", [])
    requirement["outcome"] = {"credit": "credited", "evaluation": _evaluation("pass", "REQ-102")}
    assert _refused("serve/requirements", body)


def test_the_events_are_exactly_the_stream_sends() -> None:
    cases = _fixture("serve/events")
    (root,) = (case for case in cases if case["schema_id"] == f"{SERVE}events.schema.json")
    assert [event["type"] for event in root["valid"]] == EVENT_TYPES


@pytest.mark.parametrize("event_type", ["gate.opened", "gate.decided", "record.changed", "job.queued"])
def test_an_event_the_stream_does_not_send_is_refused(event_type: str) -> None:
    assert _refused("serve/events", {"type": event_type})


def test_a_version_without_a_kept_build_has_no_check_counts() -> None:
    body = _example("serve/versions", 0)
    unbuilt = body["versions"][1]
    assert unbuilt["build"] is None
    unbuilt["build"] = {"counts": {"pass": 1, "fail": 0, "warn": 0, "unknown": 0, "not_applicable": 0}}
    assert _refused("serve/versions", body)


def test_a_version_summary_is_one_line() -> None:
    body = _example("serve/versions", 0)
    body["versions"][1]["summary"] = body["versions"][1]["message"]
    assert _refused("serve/versions", body)


def test_a_checks_body_needs_its_kept_build() -> None:
    body = _example("serve/checks")
    body["build_commit"] = None
    assert _refused("serve/checks", body)


def test_a_checks_body_holds_no_counts_that_could_contradict_its_rows() -> None:
    body = _checks_with_contradicting_counts()
    assert [row["status"] for row in body["checks"]["checks"]] == ["pass", "unknown"]
    assert _refused("serve/checks", body)


def test_an_internal_read_failure_has_an_error_body() -> None:
    body = _example("serve/error")
    body["status"] = 500
    assert not _refused("serve/error", body)
    body["status"] = 418
    assert _refused("serve/error", body)


def _entities_to(to: dict[str, Any]) -> dict[str, Any]:
    compare = _example("serve/diff", 0)
    compare["entities"]["to"] = to
    return compare


def _checks_with_contradicting_counts() -> dict[str, Any]:
    body = _example("serve/checks")
    body["build"] = {
        "build_commit": body.pop("build_commit"),
        "counts": {"pass": 2, "fail": 0, "warn": 0, "unknown": 0, "not_applicable": 0},
    }
    return body


def _req_101_credited_from_its_raw_pass() -> dict[str, Any]:
    body = _evaluated(REQ_101)
    (requirement,) = body["requirements"]
    requirement["outcome"] = {"credit": "credited", "evaluation": requirement["pairs"][0]["result"]}
    return body


def test_the_generated_ajv_validators_refuse_the_review_regressions() -> None:
    """The page validates with the generated Ajv validators, so each regression the Python tests refuse is refused
    there too, in one node run."""
    refused = {
        "serve/diff": [
            _unbuilt_compare_read_unchanged(),
            _entities_to({"version": "@working"}),
            _entities_to({"version": "0.2.0", "version_commit": "6" * 40}),
        ],
        "serve/checks": [_checks_with_contradicting_counts()],
        "serve/requirements": [
            _req_101_credited_from_its_raw_pass(),
            _two_pairs({"credit": "credited", "evaluation": _evaluation("pass")}),
        ],
    }
    calls = [
        (REPO_ROOT / TYPESCRIPT_OUT / f"{stem}.validate.js", "validate", instance)
        for stem, instances in refused.items()
        for instance in instances
    ]
    assert all(_refused(stem, instance) for stem, instances in refused.items() for instance in instances)
    assert ajv_calls(calls) == [False] * len(calls)
