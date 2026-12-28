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

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.model.diff_schema import DiffInput
from benchhand_core.kernel import diffing
from benchhand_core.kernel.attach import attach, build_ref
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.common import VersionReader, resolved
from benchhand_core.kernel.diffing import diff_body
from benchhand_core.kernel.geometry_diff import step_role
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.kernel.versions import GEOMETRY_MISSING, PartFiles, ResolvedVersion
from benchhand_core.middleware import CallState, Envelope
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.calls import HookOutcome, failed
from benchhand_core.providers.diagnostics import PROVIDER_TIMEOUT, host_failure
from benchhand_core.record.finding import error
from project.save_support import World, saved, world

from kernel.test_attach import _forged, _job_files
from kernel.test_build_lock import Launching
from kernel.test_build_reuse import Accessor
from kernel.test_built_version import context
from kernel.test_drift import (
    LAMP,
    _attached,
    _before_measurement,
    _build,
    _drift,
    _edit,
    _outcomes,
    _second,
)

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
        lambda pairs: [
            {"pn": pairs[0]["pn"], "state": "unchanged", "method": "hash"}
        ],  # unchanged by hash, for a pair sent because its hashes differ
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


# PR #1408 r1 review: a v8 diff compares whole attached builds, held to the version's parts


@pytest.fixture
def fresh(tmp_path: Path) -> World:
    return world(tmp_path, lamp=True)


def _partial(project: World, version: str) -> BuildDone:
    """A build of LMP-0001 alone, which succeeds and is never attached."""
    kernel = Launching()
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    call = BuildCall(version, new_ulid(), parts=["LMP-0001"], processes=processes)
    done = build_version(project.open(), kernel, call, Accessor())
    assert isinstance(done, BuildDone) and not done.failed, done
    return done


def _job_reader(jobs: dict[str, BuildDone], asked: list[Any]) -> VersionReader:
    """A reader that credits a staged build's job directory, whatever parts it built, as the v8 reader of a
    ``{staged: <job id>}`` does."""

    def read(call: CallState, selector: Any, preflight: Any = None, parts: Any = None) -> ResolvedVersion:
        asked.append(selector)
        done = jobs[selector["staged"]]
        folder = done.job.folder
        receipt = json.loads((folder / "receipt.json").read_bytes())
        sha = {row["role"]: row["sha256"] for row in receipt["outputs"]}
        geometry = {}
        for row in receipt["parts"]:
            role = step_role(receipt["outputs"], row["pn"])
            assert role is not None
            geometry[row["pn"]] = PartFiles(row["pn"], folder / role, sha[role], folder / role, sha[role])
        unplaced = error(GEOMETRY_MISSING, "assembly", "no occurrence is placed", subject=done.job_id)
        return ResolvedVersion(done.job_id, folder, geometry, {}, unplaced)

    return read


def test_two_staged_builds_of_some_parts_are_refused_on_a_v8_project_and_nothing_is_read_or_sent(
    fresh: World,
) -> None:
    a = _partial(fresh, saved(fresh.save("the lamp")).version)
    _edit(fresh, "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.25")
    b = _partial(fresh, saved(fresh.save("a thicker cap")).version)
    asked: list[Any] = []
    link = Link()
    call = CallState(descriptor=None, context=context(fresh.folder))
    call.input = DiffInput.model_validate({"a": {"staged": a.job_id}, "b": {"staged": b.job_id}})

    found = diff_body(link, _job_reader({a.job_id: a, b.job_id: b}, asked), v8=True)(call)

    assert found.status is EnvelopeStatus.error
    assert [(each.code, each.subject) for each in found.findings] == [("kernel.geometry_missing", a.job_id)]
    assert (asked, link.requests) == ([], [])


def _publish_without(project: World, done: BuildDone, pn: str) -> None:
    """Publish ``builds/<V>`` of ``done``'s version as a commit of the right parent whose tree, receipt and passing
    ``outputs_present`` leave out ``pn`` and its outputs, with the lock and every other hash still the build's."""
    files = _job_files(done)
    receipt = json.loads(files["receipt.json"])
    dropped = {row["role"] for row in receipt["outputs"] if row.get("subject") == pn}
    assert "step/LMP-0004.step" in dropped
    receipt["parts"] = [row for row in receipt["parts"] if row["pn"] != pn]
    receipt["outputs"] = [row for row in receipt["outputs"] if row["role"] not in dropped]
    checks = json.loads(files["checks.json"])
    for each in checks["checks"]:
        if each["check"] == "outputs_present":
            assert each["status"] == "pass"
            each["report"]["outputs"] = [
                row for row in each["report"]["outputs"] if row["role"] not in dropped
            ]
    files["checks.json"] = json.dumps(checks).encode()
    receipt["checks_sha256"] = hashlib.sha256(files["checks.json"]).hexdigest()
    files["receipt.json"] = json.dumps(receipt).encode()
    kept = {role: data for role, data in files.items() if role not in dropped}
    commit = done.job.version_commit
    forged = _forged(project, kept, commit)
    pygit2.Repository(str(project.root)).references.create(
        build_ref(project.open().project_id, commit), forged
    )


def test_a_build_whose_receipt_leaves_out_a_modelled_part_is_refused_and_the_next_drift_is_unknown_for_it(
    fresh: World,
) -> None:
    first = saved(fresh.save("the lamp")).version
    done, _ = _build(fresh, first)
    _publish_without(fresh, done, "LMP-0004")
    link = Link()

    found = _diff(fresh, link, first, first)

    assert found.status is EnvelopeStatus.error
    assert [each.code for each in found.findings] == ["kernel.geometry_missing"]
    assert "LMP-0004" in found.findings[0].message
    assert link.requests == []
    drift = _drift(_build(fresh, _second(fresh))[0])
    assert (drift.status.value, drift.reason) == ("unknown", "drift.baseline_unavailable")
    assert _outcomes(drift) == {**dict.fromkeys(LAMP, "same"), "LMP-0004": "unknown"}


def test_a_part_missing_from_the_base_receipt_that_loses_its_step_is_unknown_and_the_build_isn_t_attached(
    fresh: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The base manifest holds LMP-0004 with the same source, its receipt has no row of it, and this build loses its
    STEP at the final measurement: no other part's ``same`` may carry the check."""
    first = saved(fresh.save("the lamp")).version
    done, _ = _build(fresh, first)
    _publish_without(fresh, done, "LMP-0004")
    second = _second(fresh)
    _before_measurement(monkeypatch, "step/LMP-0004.step")

    built, _ = _build(fresh, second)

    assert built.failed
    assert getattr(attach(fresh.open(), built), "outcome", None) != "attached"
    found = _drift(built)
    assert (found.status.value, found.reason) == ("unknown", "drift.not_compared")
    assert _outcomes(found) == {**dict.fromkeys(LAMP, "same"), "LMP-0004": "unknown"}
    assert "LMP-0004" in found.message


def _publish_with_part(project: World, done: BuildDone, pn: str) -> None:
    """Publish ``builds/<V>`` of ``done``'s version as a commit of the right parent whose receipt, passing
    ``outputs_present`` and files also hold ``pn``, a copy of LMP-0004's row and outputs, which the version's manifest
    doesn't list."""
    files = _job_files(done)
    receipt = json.loads(files["receipt.json"])

    def renamed(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        copies = [
            {**row, "role": row["role"].replace("LMP-0004", pn), "subject": pn}
            for row in rows
            if row.get("subject") == "LMP-0004"
        ]
        return [*rows, *copies]

    for row in receipt["outputs"]:
        if row.get("subject") == "LMP-0004":
            files[row["role"].replace("LMP-0004", pn)] = files[row["role"]]
    receipt["parts"] = [
        *receipt["parts"],
        {**next(r for r in receipt["parts"] if r["pn"] == "LMP-0004"), "pn": pn},
    ]
    receipt["outputs"] = renamed(receipt["outputs"])
    checks = json.loads(files["checks.json"])
    for each in checks["checks"]:
        if each["check"] == "outputs_present":
            each["report"]["outputs"] = renamed(each["report"]["outputs"])
    files["checks.json"] = json.dumps(checks).encode()
    receipt["checks_sha256"] = hashlib.sha256(files["checks.json"]).hexdigest()
    files["receipt.json"] = json.dumps(receipt).encode()
    commit = done.job.version_commit
    forged = _forged(project, files, commit)
    pygit2.Repository(str(project.root)).references.create(
        build_ref(project.open().project_id, commit), forged
    )


def test_a_receipt_row_of_a_part_outside_the_version_s_manifest_is_refused_before_the_provider_is_asked(
    fresh: World,
) -> None:
    first = saved(fresh.save("the lamp")).version
    _attached(fresh, first)
    second = _second(fresh)
    done, _ = _build(fresh, second)
    _publish_with_part(fresh, done, "LMP-9999")
    link = Link()

    found = _diff(fresh, link, first, second)

    assert found.status is EnvelopeStatus.error
    assert [each.code for each in found.findings] == ["kernel.geometry_missing"]
    assert "LMP-9999" in found.findings[0].message
    assert found.payload is None
    assert link.requests == []


def test_a_build_ref_of_another_version_keeps_build_wrong_version(fresh: World) -> None:
    first = saved(fresh.save("the lamp")).version
    _attached(fresh, first)
    _edit(fresh, "parts/LMP-0004/part.toml", "cap_wall = 3.0", "cap_wall = 3.25")
    second = saved(fresh.save("a thicker cap"))
    _attached(fresh, second.version)
    repo = pygit2.Repository(str(fresh.root))
    project_id = fresh.open().project_id
    ours = next(name for name in repo.references if name.endswith("/builds/" + str(second.version_commit)))
    other = next(name for name in repo.references if "/builds/" in name and name != ours)
    repo.references[other].set_target(repo.references[ours].target)  # names the build of the second version
    assert other == build_ref(project_id, repo.references[other].name.rsplit("/", 1)[1])
    link = Link()

    found = _diff(fresh, link, first, second.version)

    assert found.status is EnvelopeStatus.error
    assert [each.code for each in found.findings] == ["build.wrong_version"]
    assert link.requests == []
