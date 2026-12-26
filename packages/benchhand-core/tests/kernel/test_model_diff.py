# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``model.diff``: the geometry diff of two saved versions from their attached builds (design-v8.7 §8; spec 016,
FR-039 to FR-042; §14 M4.4, bead bhn-hdcaj.4).

Two saved versions of lamp-fdm, 0.1.0 and 0.1.1 with only LMP-0004's ``cap_wall`` changed, are each built by the
real ``build_version`` on the in-process kernel and attached by the real ``attach``. The body runs on a link that
records the ``kernel/inspect`` request the provider would be sent and answers it as each test says, so each test
reads what the host sent and how it merged the reply."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.model.diff_schema import DiffInput
from benchhand_core.kernel import diffing
from benchhand_core.kernel.common import resolved
from benchhand_core.kernel.diffing import diff_body
from benchhand_core.kernel.link import KernelReply
from benchhand_core.middleware import CallState, Envelope
from benchhand_core.providers.calls import HookOutcome, failed
from benchhand_core.providers.diagnostics import PROVIDER_TIMEOUT, host_failure
from project.save_support import World, saved, world

from kernel.test_built_version import context
from kernel.test_drift import LAMP, _attached, _edit

Rows = Callable[[list[dict[str, Any]]], list[dict[str, Any]]]


def _exact(pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "pn": each["pn"],
            "state": "changed",
            "method": "exact",
            "shared_mm3": 9.0,
            "a_only_mm3": 1.0,
            "b_only_mm3": 2.0,
        }
        for each in pairs
    ]


@dataclass
class Link:
    """A kernel provider behind the link: it records each request and answers a diff with ``rows`` of its pairs,
    or with ``failure``."""

    rows: Rows = _exact
    failure: bool = False
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def send(self, call: CallState, hook_id: str, out_dir: Path, input_value: dict[str, Any]) -> KernelReply:
        self.requests.append((hook_id, input_value))
        # The host refuses a reply whose outDir holds a file the reply doesn't list, so it starts empty (M4.4's
        # run on the real kernel found the sides' STEP copies there)
        assert list(out_dir.iterdir()) == []
        if self.failure:
            return KernelReply(failed(host_failure(PROVIDER_TIMEOUT, "the kernel died")), "kernel-build123d")
        output = {
            "operation": "diff",
            "kernel": {"name": "build123d", "version": "0.13.0"},
            "rows": self.rows(input_value["pairs"]),
        }
        return KernelReply(HookOutcome("pass", None, {"output": output}), "kernel-build123d")


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> World:
    """lamp-fdm saved and attached as 0.1.0, then as 0.1.1 with LMP-0004's cap wall thicker, and 0.1.2, saved and
    never built."""
    project = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    _attached(project, saved(project.save("the lamp")).version)
    _edit(project, "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.25")
    _attached(project, saved(project.save("a thicker cap")).version)
    _edit(project, "parts/LMP-0004/part.toml", "cap_wall = 3.25", "cap_wall = 3.5")
    assert saved(project.save("thicker still")).version == "0.1.2"
    return project


def _diff(project: World, link: Link, a: Any = "0.1.0", b: Any = "0.1.1") -> Envelope:
    call = CallState(descriptor=None, context=context(project.folder))
    call.input = DiffInput.model_validate({"a": a, "b": b})
    return diff_body(link, resolved, v8=True)(call)


def test_a_changed_part_is_the_one_pair_sent_and_every_other_part_is_unchanged_by_hash(lamp: World) -> None:
    link = Link()

    found = _diff(lamp, link)

    assert (found.status, found.findings) == (EnvelopeStatus.ok, [])
    ((hook, request),) = link.requests
    assert hook == "inspect"
    assert request["operation"] == "diff" and 0 < request["budget_s"] <= 30  # noqa: PLR2004
    assert [pair["pn"] for pair in request["pairs"]] == ["LMP-0004"]
    for side in ("a", "b"):
        step = Path(request["pairs"][0][side]["step"]["path"])
        assert (
            step.name == "LMP-0004.step" and not step.exists()
        )  # the request root is removed after the call
    payload = found.payload or {}
    assert (payload["a"], payload["b"], payload["complete"]) == ("0.1.0", "0.1.1", True)
    rows = {row["pn"]: (row["state"], row.get("method")) for row in payload["parts"]}
    assert rows == {**dict.fromkeys(LAMP, ("unchanged", "hash")), "LMP-0004": ("changed", "exact")}
    assert [row["pn"] for row in payload["parts"]] == sorted(LAMP)


def test_two_builds_of_the_same_steps_send_nothing(lamp: World) -> None:
    link = Link()

    found = _diff(lamp, link, "0.1.1", "0.1.1")

    assert link.requests == []
    rows = {row["pn"]: row["state"] for row in (found.payload or {})["parts"]}
    assert rows == dict.fromkeys(LAMP, "unchanged")


def test_with_no_budget_left_nothing_is_sent_and_the_changed_part_is_unknown_never_unchanged(
    lamp: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(diffing.estimate, "LONG_CALL_S", 0.0)
    link = Link()

    found = _diff(lamp, link)

    assert link.requests == []
    payload = found.payload or {}
    assert (payload["budget_s"], payload["complete"]) == (0.0, False)
    (row,) = [row for row in payload["parts"] if row["pn"] == "LMP-0004"]
    assert row == {"pn": "LMP-0004", "state": "unknown", "method": "unknown", "reason": "budget"}


def test_a_provider_that_dies_leaves_the_fast_path_rows_and_an_unknown_row(lamp: World) -> None:
    found = _diff(lamp, Link(failure=True))

    assert found.status is EnvelopeStatus.ok
    assert [(each.code, each.severity.value) for each in found.findings] == [
        ("infra.provider.timeout", "warning")
    ]
    payload = found.payload or {}
    rows = {row["pn"]: row["state"] for row in payload["parts"]}
    assert rows == {**dict.fromkeys(LAMP, "unchanged"), "LMP-0004": "unknown"}
    assert payload["complete"] is False


@pytest.mark.parametrize(
    "rows",
    [
        lambda pairs: [*_exact(pairs), *_exact(pairs)],  # two rows for one part
        lambda pairs: [
            {"pn": "LMP-0001", "state": "unchanged", "method": "exact"}
        ],  # a part that wasn't sent
        lambda pairs: [{"pn": pairs[0]["pn"], "state": "added"}],  # a presence row for a part both sides have
    ],
)
def test_a_reply_without_one_usable_row_for_the_part_sent_reads_unknown_provider_failed(
    lamp: World, rows: Rows
) -> None:
    found = _diff(lamp, Link(rows=rows))

    payload = found.payload or {}
    states = {row["pn"]: row for row in payload["parts"]}
    assert states["LMP-0004"] == {
        "pn": "LMP-0004",
        "state": "unknown",
        "method": "unknown",
        "reason": "provider_failed",
    }
    assert {pn: row["state"] for pn, row in states.items() if pn != "LMP-0004"} == dict.fromkeys(
        set(LAMP) - {"LMP-0004"}, "unchanged"
    )


def test_a_saved_version_with_no_attached_build_is_refused_and_nothing_is_sent(lamp: World) -> None:
    link = Link()

    found = _diff(lamp, link, "0.1.1", "0.1.2")

    assert found.status is EnvelopeStatus.error
    assert [(each.code, each.subject) for each in found.findings] == [("kernel.geometry_missing", "0.1.2")]
    assert link.requests == []
