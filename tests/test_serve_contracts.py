# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""contracts/serve: the read API's route bodies and events (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31).

Every route has a published contract whose examples validate in Python and in the generated Ajv validator, the
generated docs name each route, and the bodies that could read as a pass without one are refused: a compare
part with no answer, a requirement credited without a passing result, and an event the stream doesn't send.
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
    "serve/error": "any /api/ route, status 400 or above",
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
def test_each_unknown_reason_is_accepted(reason: str) -> None:
    compare = _example("serve/diff", 1)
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


def _requirement(credit: str, statuses: list[str]) -> dict[str, Any]:
    body = _example("serve/requirements", 0)
    requirement = body["requirements"][0]
    template = requirement["results"][0]
    requirement["results"] = [{**template, "status": status} for status in statuses]
    for result in requirement["results"]:
        if result["status"] == "not_applicable":
            result["reason"] = "check.not_run"
    requirement["credit"] = credit
    body["requirements"] = [requirement]
    return body


@pytest.mark.parametrize(
    ("credit", "statuses"),
    [
        ("credited", ["pass"]),
        ("credited", ["pass", "pass"]),
        ("not_credited", ["pass", "fail"]),
        ("unknown", []),
        ("unknown", ["pass", "unknown"]),
        ("unknown", ["warn"]),
        ("unknown", ["not_applicable"]),
    ],
)
def test_a_credit_the_results_bear_out_is_accepted(credit: str, statuses: list[str]) -> None:
    assert not _refused("serve/requirements", _requirement(credit, statuses))


@pytest.mark.parametrize(
    ("credit", "statuses"),
    [
        ("credited", []),
        ("credited", ["pass", "unknown"]),
        ("credited", ["pass", "fail"]),
        ("credited", ["warn"]),
        ("not_credited", []),
        ("not_credited", ["pass"]),
        ("unknown", ["fail"]),
    ],
)
def test_a_credit_the_results_do_not_bear_out_is_refused(credit: str, statuses: list[str]) -> None:
    assert _refused("serve/requirements", _requirement(credit, statuses))


def test_with_no_kept_build_a_requirement_can_not_be_credited() -> None:
    body = _requirement("credited", ["pass"])
    body["build_commit"] = None
    assert _refused("serve/requirements", body)
    body["requirements"][0]["credit"] = "unknown"
    body["requirements"][0]["results"] = []
    assert not _refused("serve/requirements", body)


def test_the_authors_met_status_alone_never_gives_credit() -> None:
    body = _example("serve/requirements", 0)
    requirement = body["requirements"][1]
    assert (requirement["requirement"]["status"], requirement["results"]) == ("met", [])
    requirement["credit"] = "credited"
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
    body["build"] = None
    assert _refused("serve/checks", body)
