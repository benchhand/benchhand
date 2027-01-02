# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""contracts/serve: the read API's route bodies and events (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31).

Every route has a published contract whose examples validate in Python and in the generated Ajv validator, the
generated docs name each route, and the bodies that could read as a pass without one are refused: a compare
part with no answer or with no kept build, a compare whose entity diff names other versions, a requirement credited
without requirements_met's pass or with another requirement's, a checks summary that contradicts its rows, and an
event the stream doesn't send. Every binding of a valid requirements.toml is representable, and the examples give
one raw result per pair of a kept build.
"""

from __future__ import annotations

import copy
import functools
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from ajv_support import VALIDATORS, ajv_calls
from benchhand_contracts import violations
from contracts_gen.docs import render_index
from contracts_gen.sources import SCHEMAS_OUT, load_contracts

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
    "serve/explorations": "GET /api/explorations",
    "serve/exploration": "GET /api/explorations/<EX>",
    "serve/events": "GET /api/events (text/event-stream)",
    "serve/error": "any /api/ route, status 400, 404, 405, 500 or 503",
}
EVENT_TYPES = [
    "version.saved",
    "build.queued",
    "build.started",
    "build.finished",
    "build.attached",
    "build.cancelled",
    "build.failed",
    "release.composed",
    "flow.stage_changed",
    "resync",
    "feed.degraded",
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
    contracts = _serve_contracts()
    index = render_index(list(contracts.values()))
    for stem, route in ROUTES.items():
        version = contracts[stem].schema["x-version"]
        assert f"]({stem}.md): `contracts/{stem}.tsp`, version `{version}`, route `{route}`" in index


def test_the_examples_validate_in_python_and_in_ajv_and_the_fixtures_are_refused_by_both() -> None:
    calls: list[tuple[Path, str, Any]] = []
    expected: list[bool] = []
    for stem in sorted(_serve_contracts()):
        module = VALIDATORS / f"{stem}.validate.js"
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


def _budget_fallback_read_approximate() -> dict[str, Any]:
    compare = _example("serve/diff", 0)
    compare["parts"][1] = {**compare["parts"][1], "method": "approximate", "pitch_mm": 0.5}
    compare["complete"] = False
    return compare


def test_a_common_part_the_budget_did_not_reach_reads_unknown_never_approximate() -> None:
    compare = _budget_fallback_read_approximate()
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


def _waived(change: str) -> dict[str, Any]:
    """REQ-004's waived unknown, read as credited, waiving a pass, or waiving a pair whose result is fail."""
    body = _evaluated(0)
    (requirement,) = body["requirements"]
    assert requirement["outcome"]["credit"] == "waived"
    if change == "read-credited":
        requirement["outcome"]["credit"] = "credited"
    elif change == "waives-a-pass":
        requirement["outcome"]["evaluation"] = _evaluation("pass", "REQ-004")
    else:
        result = requirement["pairs"][0]["result"]
        requirement["pairs"][0]["result"] = {k: v for k, v in result.items() if k != "reason"} | {
            "status": "fail"
        }
    return body


WAIVER_MUTATIONS = ["read-credited", "waives-a-pass", "waives-a-fail"]


def test_a_waived_unknown_is_accepted() -> None:
    assert not _refused("serve/requirements", _evaluated(0))


@pytest.mark.parametrize("change", WAIVER_MUTATIONS)
def test_a_waived_unknown_stays_distinct_from_measured_credit_and_never_covers_a_fail(change: str) -> None:
    assert _refused("serve/requirements", _waived(change))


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


def _unbuilt(change: str) -> dict[str, Any]:
    """REQ-007 with no kept build: still credited, unknown but holding its result, or unknown with none."""
    body = _evaluated(1)
    body["build_commit"] = None
    (requirement,) = body["requirements"]
    if change != "credited":
        requirement["outcome"] = {
            "credit": "unknown",
            "reason": "serve.not_built",
            "message": "no kept build",
        }
    if change == "unknown":
        requirement["pairs"][0]["result"] = None
    return body


NULL_BUILD_MUTATIONS = ["credited", "holds-a-result"]


@pytest.mark.parametrize("change", NULL_BUILD_MUTATIONS)
def test_with_no_kept_build_a_requirement_can_not_be_credited_nor_hold_a_result(change: str) -> None:
    assert _refused("serve/requirements", _unbuilt(change))
    assert not _refused("serve/requirements", _unbuilt("unknown"))


def test_the_authors_met_status_alone_never_gives_credit() -> None:
    body = _example("serve/requirements", 0)
    requirement = body["requirements"][1]
    assert (requirement["requirement"]["status"], requirement["pairs"]) == ("met", [])
    requirement["outcome"] = {"credit": "credited", "evaluation": _evaluation("pass", "REQ-102")}
    assert _refused("serve/requirements", body)


def _req_101_given_req_007s_outcome() -> dict[str, Any]:
    """The review's swap: REQ-101's row with REQ-007's unmodified credited outcome."""
    body = _evaluated(REQ_101)
    (credited,) = _evaluated(1)["requirements"]
    assert (credited["id"], credited["outcome"]["credit"]) == ("REQ-007", "credited")
    body["requirements"][0]["outcome"] = credited["outcome"]
    return body


def test_an_outcome_can_not_credit_another_requirement_than_its_row() -> None:
    assert _refused("serve/requirements", _req_101_given_req_007s_outcome())


@pytest.mark.parametrize("subject", ["REQ-001", "REQ-111", "REQ-100", "REQ-007"])
def test_an_evaluation_whose_subject_differs_from_its_row_in_any_digit_is_refused(subject: str) -> None:
    body = _evaluated(REQ_101)
    (requirement,) = body["requirements"]
    requirement["outcome"]["evaluation"]["subject"] = subject
    assert _refused("serve/requirements", body)
    requirement["outcome"]["evaluation"]["subject"] = "REQ-101"
    assert not _refused("serve/requirements", body)


def _results_by_pair(bodies: list[dict[str, Any]]) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
    by_pair: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for body in bodies:
        rows = [pair["result"] for r in body.get("requirements", []) for pair in r["pairs"]]
        rows += body["checks"]["checks"] if "checks" in body else []
        for result in filter(None, rows):
            by_pair.setdefault((body["build_commit"], result["check"], result["subject"]), []).append(result)
    return by_pair


def test_the_examples_give_one_raw_result_per_pair_of_a_kept_build() -> None:
    """A build's checks.json holds one result per (check, subject), so every example that shows a pair of the same
    kept build shows the same result, REQ-101's 60 g mass_target on LMP-0004 included."""
    bodies = [*_fixture_bodies("serve/requirements"), *_fixture_bodies("serve/checks")]
    by_pair = _results_by_pair(bodies)
    assert len(by_pair[("5" * 40, "mass_target", "LMP-0004")]) > 2
    for pair, results in by_pair.items():
        assert all(result == results[0] for result in results), pair
    assert by_pair[("5" * 40, "mass_target", "LMP-0004")][0]["measured"]["value"] == 60


def _fixture_bodies(stem: str) -> list[dict[str, Any]]:
    return [
        copy.deepcopy(body)
        for case in _fixture(stem)
        if case["schema_id"].endswith(".schema.json")
        for body in case["valid"]
    ]


BINDINGS = [{"check": "mass_target", "subject": f"LMP-{n:04d}"} for n in range(257)]


def _unbuilt_with_every_binding() -> dict[str, Any]:
    body = _example("serve/requirements", 2)
    body["requirements"][0]["pairs"] = [{**binding, "result": None} for binding in BINDINGS]
    return body


def test_every_binding_of_a_valid_record_is_given_with_no_cap_on_the_pairs() -> None:
    (requirement,) = _example("serve/requirements", 2)["requirements"]
    record = {requirement["id"]: {**requirement["requirement"], "verified_by": BINDINGS}}
    assert violations("https://benchhand.dev/contracts/project/requirements.schema.json", record) == []
    assert not _refused("serve/requirements", _unbuilt_with_every_binding())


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


def test_the_generated_ajv_validators_agree_on_the_review_regressions() -> None:
    """The page validates with the generated Ajv validators, so each regression the Python tests refuse is refused
    there too, and each body they accept is accepted, in one node run."""
    refused = {
        "serve/diff": [
            _unbuilt_compare_read_unchanged(),
            _entities_to({"version": "@working"}),
            _entities_to({"version": "0.2.0", "version_commit": "6" * 40}),
            _budget_fallback_read_approximate(),
        ],
        "serve/checks": [_checks_with_contradicting_counts()],
        "serve/requirements": [
            _req_101_credited_from_its_raw_pass(),
            _two_pairs({"credit": "credited", "evaluation": _evaluation("pass")}),
            _req_101_given_req_007s_outcome(),
            *(_waived(change) for change in WAIVER_MUTATIONS),
            *(_unbuilt(change) for change in NULL_BUILD_MUTATIONS),
        ],
    }
    accepted = {"serve/requirements": [_unbuilt_with_every_binding(), _unbuilt("unknown")]}
    cases = [
        (stem, instance, verdict)
        for verdict, bodies in ((False, refused), (True, accepted))
        for stem, instances in bodies.items()
        for instance in instances
    ]
    assert [not _refused(stem, instance) for stem, instance, _ in cases] == [v for *_, v in cases]
    calls = [(VALIDATORS / f"{stem}.validate.js", "validate", instance) for stem, instance, _ in cases]
    assert ajv_calls(calls) == [v for *_, v in cases]
